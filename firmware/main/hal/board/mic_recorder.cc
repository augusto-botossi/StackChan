/*
 * Becky's own microphone recording for the tower's ears. See mic_recorder.h.
 */
#include "mic_recorder.h"
#include "mic_preroll.h"
#include "power_report.h"

#if MIC_RECORDER

#include <board.h>
#include <audio/audio_codec.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/idf_additions.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <mutex>

static const char* TAG = "mic_rec";

namespace {

// Ring buffer length. It must hold the whole question and the module's Whisper after it (2.7 s after a question of about
// 20 s, 2026-12-29: with 20 s in all, that question lost its first words).
constexpr int kMaxSeconds      = 30;
constexpr int kFallbackSeconds = 20;          // if PSRAM has no room for more
constexpr size_t kSpareBytes   = 256 * 1024;  // PSRAM left free when a question is copied out of the ring
// Kept before the first VAD ACTIVE (the module's VAD reports late); mic_preroll.h may add more.
constexpr int kPreMs      = 700;
constexpr int kPostMs     = 300;  // kept after the last VAD quiet
constexpr int kChunkMs    = 20;
constexpr int kSettleMs   = 200;  // the search for an earlier start stays out of this: her own voice has just ended

int16_t* g_ring = nullptr;        // PSRAM, mono samples at g_rate
size_t g_ring_len = 0;
int g_ring_rate = 0;
int g_rate = 24000;
int g_channels = 1;
std::atomic<uint64_t> g_written{0};       // samples written since the start (ring position = g_written % g_ring_len)
std::atomic<int64_t> g_first_active{-1};  // sample index of the first VAD ACTIVE since the start/reset
std::atomic<int64_t> g_last_quiet{-1};    // sample index of the last VAD quiet after speech
std::atomic<bool> g_active{false};
std::atomic<int64_t> g_oldest{0};         // the search for an earlier start does not go back past this sample
std::atomic<int64_t> g_reset_at{-1};      // sample index of the last reset, -1 = none
std::atomic<int> g_resets{0};
std::atomic<bool> g_running{false};   // recording (between Start and Stop)
std::atomic<bool> g_want{false};      // the task should read
std::atomic<bool> g_reading{false};   // the task is inside a read (Stop waits for this)
bool g_task_created = false;          // one task for the whole run (a PSRAM-stack task is never deleted)
bool g_we_enabled_input = false;

std::mutex g_kept_mutex;
std::shared_ptr<std::vector<int16_t>> g_kept;
int g_kept_rate = 24000;
std::string g_kept_report;

void RecorderTask(void*)
{
    auto* codec = Board::GetInstance().GetAudioCodec();
    std::vector<int16_t> chunk;
    uint32_t failed = 0;
    for (;;) {
        if (!g_want) {
            g_reading = false;
            if (failed) {
                ESP_LOGW(TAG, "%u reads failed during the last recording", (unsigned)failed);
                failed = 0;
            }
            vTaskDelay(pdMS_TO_TICKS(kChunkMs));
            continue;
        }
        g_reading = true;
        const int frames = g_rate * kChunkMs / 1000;
        chunk.resize((size_t)frames * g_channels);
        if (!codec || !codec->InputData(chunk)) {
            failed++;
            vTaskDelay(pdMS_TO_TICKS(kChunkMs));
            continue;
        }
        const uint64_t w = g_written.load();
        for (int i = 0; i < frames; i++) {
            g_ring[(w + i) % g_ring_len] = chunk[(size_t)i * g_channels];  // channel 0 = the microphone
        }
        g_written.store(w + frames);
    }
}

void StopTask()
{
    if (!g_running) return;
    g_want = false;
    const int64_t t0 = esp_timer_get_time();
    while (g_reading && esp_timer_get_time() - t0 < 500000) vTaskDelay(pdMS_TO_TICKS(5));
    auto* codec = Board::GetInstance().GetAudioCodec();
    if (codec && g_we_enabled_input) codec->EnableInput(false);
    g_we_enabled_input = false;
    g_running = false;
}

int64_t MsToSamples(int ms)
{
    return (int64_t)g_rate * ms / 1000;
}

}  // namespace

void MicRecorderStart()
{
    if (g_running) return;
    auto* codec = Board::GetInstance().GetAudioCodec();
    if (!codec) {
        ESP_LOGW(TAG, "no audio codec - not recording");
        return;
    }
    g_rate     = codec->input_sample_rate() > 0 ? codec->input_sample_rate() : 24000;
    g_channels = codec->input_channels() > 0 ? codec->input_channels() : 1;
    if (!g_ring || g_ring_rate != g_rate) {
        if (g_ring) heap_caps_free(g_ring);
        g_ring     = nullptr;
        g_ring_len = 0;
        for (const int seconds : {kMaxSeconds, kFallbackSeconds}) {
            const size_t want = (size_t)g_rate * seconds;
            g_ring = static_cast<int16_t*>(heap_caps_malloc(want * sizeof(int16_t), MALLOC_CAP_SPIRAM));
            if (g_ring) {
                g_ring_len  = want;
                g_ring_rate = g_rate;
                break;
            }
            ESP_LOGW(TAG, "no PSRAM for a %d s buffer (%u KB)", seconds, (unsigned)(want * 2 / 1024));
        }
        if (!g_ring) {
            ESP_LOGE(TAG, "no recording buffer - not recording");
            return;
        }
    }
    g_written      = 0;
    g_first_active = -1;
    g_last_quiet   = -1;
    g_active       = false;
    g_oldest       = MsToSamples(kSettleMs);
    g_reset_at     = -1;
    g_resets       = 0;
    if (!g_task_created) {
        // Created once and never deleted; stack in PSRAM: internal RAM is scarce while the speaker runs (the Wi-Fi
        // buffers need it). Priority 2, like the radio reader.
        if (xTaskCreateWithCaps(RecorderTask, "mic_rec", 4096, nullptr, 2, nullptr, MALLOC_CAP_SPIRAM) != pdPASS) {
            ESP_LOGE(TAG, "could not create the recorder task - not recording");
            return;
        }
        g_task_created = true;
    }
    if (!codec->input_enabled()) {
        PowerReportStep(power_log::Step::MicBegin);
        codec->EnableInput(true);
        PowerReportStep(power_log::Step::MicEnd);
        g_we_enabled_input = true;
    }
    g_running = true;
    g_want    = true;
    ESP_LOGI(TAG, "recording: %d Hz, %d channel(s), keeping channel 0", g_rate, g_channels);
}

void MicRecorderCancel()
{
    StopTask();
    g_first_active = -1;
    g_last_quiet   = -1;
    g_active       = false;
}

void MicRecorderVad(bool speech_active)
{
    if (!g_running) return;
    const int64_t now = (int64_t)g_written.load();
    if (speech_active) {
        if (g_first_active.load() < 0) g_first_active = now;
        g_active = true;
    } else if (g_active) {
        g_last_quiet = now;
        g_active     = false;
    }
}

bool MicRecorderHeardSpeech(int min_ms)
{
    const int64_t first = g_first_active.load();
    if (first < 0) return false;
    const int64_t end = g_active ? (int64_t)g_written.load() : g_last_quiet.load();
    return end - first >= MsToSamples(min_ms);
}

void MicRecorderResetMarks(bool drop_before)
{
    const int64_t now = (int64_t)g_written.load();
    if (drop_before) g_oldest = now;
    g_reset_at = now;
    g_resets++;
    // The next question may have begun while the module worked on "nothing heard". Its VAD does not report the same
    // speech again, so the mark moves here instead of being lost; Finish looks back for the real start.
    g_first_active = g_active ? now : -1;
    g_last_quiet   = -1;
}

int MicRecorderFinish()
{
    if (!g_running) return 0;
    StopTask();
    const int64_t written = (int64_t)g_written.load();
    const int64_t first   = g_first_active.load();
    if (first < 0 || written <= 0) {
        ESP_LOGI(TAG, "finished: the module's VAD saw no speech - nothing kept");
        return 0;
    }
    int64_t end = g_active ? written : g_last_quiet.load();
    if (end < 0) end = written;
    const int64_t to = std::min<int64_t>(end + MsToSamples(kPostMs), written);
    // Nothing older than the ring holds, and no more than PSRAM has room for: a failed allocation would restart the robot.
    const size_t block = heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM);
    const int64_t room = block > kSpareBytes ? (int64_t)((block - kSpareBytes) / sizeof(int16_t)) : 0;
    const int64_t ring_start = std::max<int64_t>({written - (int64_t)g_ring_len, to - room, 0});
    const int64_t usual      = std::max<int64_t>(first - MsToSamples(kPreMs), 0);
    int64_t from = std::max(usual, ring_start);
    if (to <= from) return 0;
    from = mic_preroll::FindStart([](int64_t i) { return g_ring[(uint64_t)i % g_ring_len]; }, g_rate,
                                  std::max(ring_start, g_oldest.load()), from, first, to);
    auto out = std::make_shared<std::vector<int16_t>>();
    out->reserve((size_t)(to - from));
    int peak = 0;
    double sum_sq = 0;
    for (int64_t i = from; i < to; i++) {
        const int16_t s = g_ring[(uint64_t)i % g_ring_len];
        out->push_back(s);
        peak = std::max(peak, std::abs((int)s));
        sum_sq += (double)s * s;
    }
    const int ms  = (int)((to - from) * 1000 / g_rate);
    const int rms = out->empty() ? 0 : (int)std::sqrt(sum_sq / out->size());
    // A silent microphone (rms near 0) means the codec input is not delivering: the tower would hear nothing.
    ESP_LOGI(TAG, "finished: kept %d ms (%u KB) at %d Hz, peak %d, rms %d", ms, (unsigned)(out->size() * 2 / 1024),
             g_rate, peak, rms);
    const auto to_ms = [](int64_t samples) { return (int)(samples * 1000 / g_rate); };
    char report[120];
    int n = snprintf(report, sizeof(report), "vad=%d; pre=%d; len=%d; resets=%d", to_ms(first),
                     to_ms(std::max<int64_t>(first - from, 0)), ms, g_resets.load());
    if (from > usual && n > 0 && n < (int)sizeof(report)) {
        n += snprintf(report + n, sizeof(report) - n, "; lost=%d", to_ms(from - usual));
    }
    if (g_reset_at >= 0 && n > 0 && n < (int)sizeof(report)) {
        snprintf(report + n, sizeof(report) - n, "; since=%d", to_ms(first - g_reset_at));
    }
    ESP_LOGI(TAG, "start of the question: %s", report);
    {
        std::lock_guard<std::mutex> lock(g_kept_mutex);
        g_kept        = std::move(out);
        g_kept_rate   = g_rate;
        g_kept_report = report;
    }
    return ms;
}

std::shared_ptr<std::vector<int16_t>> MicRecorderTake(int& sample_rate, std::string* report)
{
    std::lock_guard<std::mutex> lock(g_kept_mutex);
    sample_rate = g_kept_rate;
    if (report) *report = g_kept ? g_kept_report : std::string();
    auto out    = std::move(g_kept);
    g_kept.reset();
    return out;
}

#else  // !MIC_RECORDER

void MicRecorderStart() {}
void MicRecorderCancel() {}
void MicRecorderVad(bool) {}
bool MicRecorderHeardSpeech(int) { return false; }
void MicRecorderResetMarks(bool) {}
int MicRecorderFinish() { return 0; }
std::shared_ptr<std::vector<int16_t>> MicRecorderTake(int& sample_rate, std::string* report)
{
    if (report) report->clear();
    sample_rate = 0;
    return nullptr;
}

#endif
