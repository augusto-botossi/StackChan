/*
 * Becky radio player. See radio_player.h.
 */
#include "radio_player.h"

#if RADIO_PLAYER

#include "hal/hal.h"
#include "hal_bridge.h"
#include "link_report.h"
#include "power_report.h"
#include "load_control.h"
#include "ram_report.h"
#include "wifi_power.h"

#include <board.h>
#include <audio/audio_codec.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/idf_additions.h>
#include <freertos/stream_buffer.h>
#include <freertos/semphr.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <strings.h>
#include <utility>
#include <vector>

static const char* TAG = "radio";

namespace {

constexpr size_t kBufferBytes   = 768 * 1024;  // 24 s of audio (16 kHz mono = 32 KB/s), in PSRAM (the Wi-Fi can stall for 20-30 s)
constexpr size_t kBufferFallbackBytes = 192 * 1024;  // used if the big block is not available
constexpr size_t kPrebufferBytes = 32 * 1024;  // start playing after 1 s of audio
constexpr int    kStreamRate     = 16000;      // what the Dell sends
constexpr int    kCodecRate      = 24000;      // what the CoreS3 codec runs at (3 output samples per 2 input samples)
constexpr size_t kChunkBytes    = 2048;        // 43 ms
constexpr int kMaxConnectFails  = 60;      // x 2 s: keep trying for about 2 minutes (Wi-Fi outages, station restarts)
constexpr int kGiveUpSilenceMs  = 120000;  // stop only after 2 minutes without audio
constexpr int64_t kArmValidMs   = 60000;
// Speech mode: the Dell makes each sentence faster than she speaks it (speech_check.py: 0 ms of extra buffer needed),
// so a short prebuffer only covers Wi-Fi jitter; the stream is short, so no reconnects.
constexpr size_t kSpeechPrebufferBytes  = 9600;   // 300 ms
constexpr int    kSpeechGiveUpSilenceMs = 15000;
constexpr int    kReadTimeoutMs         = 5000;
constexpr int    kResumeTimeoutMs       = 3000;   // connecting again, and each read after it
constexpr int    kMaxResumes            = 5;      // per answer, for Wi-Fi losses of any kind
// Becky's own voice (Kitsune, already near full scale on the tower: peak 0.84) plays this many volume steps
// above the user's speaker volume, capped at 100, so it matches MeloTTS on the module. The radio keeps the
// user's volume; the setting itself is never changed. 0 = same as the radio.
constexpr int kSpeechVolumeBoost = 20;  // was 10; 2026-12-20: pt still sounded quieter than MeloTTS
constexpr int    kSpeechTailMs          = 150;    // silence after the last word, so the codec does not clip it

std::atomic<int64_t> g_armed_at_ms{0};
std::atomic<int64_t> g_speech_armed_at_ms{0};
std::atomic<SpeechPhase> g_phase{SpeechPhase::NotStarted};  // speech mode: set by the markers in the audio
std::atomic<bool> g_touched{false};      // the user stopped the player
std::atomic<bool> g_speech{false};       // true while the player runs in speech mode
// The last spoken answer, for WifiReport(): weakest signal (dBm, 0 = none yet) and times the buffer ran empty.
std::atomic<int> g_last_speech_min_rssi{0};
std::atomic<uint32_t> g_last_speech_underruns{0};
const char* g_url = RADIO_STREAM_URL;
std::atomic<bool> g_running{false};
std::atomic<bool> g_stop{false};
std::atomic<bool> g_reader_done{true};
std::atomic<bool> g_watcher_done{true};
std::atomic<bool> g_got_data{false};
std::atomic<uint32_t> g_rx_bytes{0};     // received from the Dell (diagnostics)
std::atomic<uint32_t> g_underruns{0};    // times the player found the buffer empty
StreamBufferHandle_t g_buf = nullptr;
std::function<void()> g_on_stopped;
int g_play_volume = 0;  // set by StartPlayer (the speaker volume used while playing)
int g_user_volume = 0;  // the user's volume, for the log

inline int64_t NowMs()
{
    return esp_timer_get_time() / 1000;
}

// Signal strength of the Wi-Fi link in dBm (0 if unknown); written to the log to find out what the stalls are.
int WifiRssi()
{
    wifi_ap_record_t ap = {};
    return esp_wifi_sta_get_ap_info(&ap) == ESP_OK ? ap.rssi : 0;
}

// The player's tasks are created once, with their stacks in PSRAM, and never deleted; each start wakes them up.
// Internal RAM is scarce while the speaker runs (2026-12-19: lowest free 14.2 KB right when Becky's own voice started
// after an upload, with 17 KB of these stacks created per playback); the Wi-Fi/lwIP buffers need it. Same pattern as
// mic_rec. A task with a PSRAM stack must never touch flash, not even to READ it (assert in cache_utils.c,
// esp_task_stack_is_sane_cache_disabled; crash seen 2026-12-19): getSpeakerVolume()/setSpeakerVolume() use NVS, so
// they run in StartPlayer()/WaitCuePlay() on the caller's task. The callbacks only set flags.
struct Worker {
    const char* name;
    uint32_t stack_bytes;
    UBaseType_t priority;
    void (*run)();
    TaskHandle_t task      = nullptr;
    SemaphoreHandle_t go   = nullptr;
};

void WorkerLoop(void* arg)
{
    auto* w = static_cast<Worker*>(arg);
    for (;;) {
        if (xSemaphoreTake(w->go, portMAX_DELAY) == pdTRUE) w->run();
    }
}

// Creates the worker's task the first time; true if it exists.
bool WorkerEnsure(Worker& w)
{
    if (w.task) return true;
    if (!w.go) w.go = xSemaphoreCreateBinary();
    if (!w.go) return false;
    if (xTaskCreateWithCaps(WorkerLoop, w.name, w.stack_bytes, &w, w.priority, &w.task, MALLOC_CAP_SPIRAM) != pdPASS) {
        w.task = nullptr;
        ESP_LOGE(TAG, "could not create task %s (%u bytes of PSRAM stack)", w.name, (unsigned)w.stack_bytes);
        return false;
    }
    return true;
}

void WorkerGo(Worker& w)
{
    xSemaphoreGive(w.go);
}

// Bytes of stack never touched so far (diagnostics: how much headroom each stack has).
unsigned WorkerStackFree(const Worker& w)
{
    return w.task ? (unsigned)uxTaskGetStackHighWaterMark(w.task) : 0;
}

// Response headers of the stream. X-Becky-Job: the tower keeps this answer and can send the rest over a new connection.
struct StreamHeaders {
    std::string job;
};

esp_err_t OnStreamEvent(esp_http_client_event_t* e)
{
    auto* h = static_cast<StreamHeaders*>(e->user_data);
    if (h && e->event_id == HTTP_EVENT_ON_HEADER && e->header_key && e->header_value &&
        strcasecmp(e->header_key, "X-Becky-Job") == 0) {
        const std::string value = e->header_value;
        const bool number       = !value.empty() && value.size() <= 9 &&
                            std::all_of(value.begin(), value.end(), [](char c) { return c >= '0' && c <= '9'; });
        h->job = number ? value : std::string();
    }
    return ESP_OK;
}

// Speech: the connection broke in the middle of an answer. True when the Wi-Fi is there (again) and the rest may be asked for.
// The player gives up after kSpeechGiveUpSilenceMs without data, so there is no sense in waiting longer.
bool WaitForLink(int64_t last_rx_ms)
{
    while (!g_stop && NowMs() - last_rx_ms < kSpeechGiveUpSilenceMs) {
        if (!LinkIsDown()) return true;
        vTaskDelay(pdMS_TO_TICKS(50));
    }
    return false;
}

// Reads the Dell's stream and pushes it into the stream buffer. Radio: reconnects a few times when the stream drops. Speech: one
// request; if the connection breaks, the rest is asked for from the first byte that did not arrive (?job=7&from=81920).
void ReaderRun()
{
    std::vector<uint8_t> chunk(kChunkBytes);
    int fails = 0;
    const int max_fails = g_speech ? 1 : kMaxConnectFails;
    StreamHeaders headers;
    std::string job;                 // speech: not empty = the rest can be asked for
    int resumes        = 0;
    int64_t last_rx_ms = NowMs();
    while (!g_stop && fails < max_fails) {
        std::string url = g_url;
        if (!job.empty() && resumes) url += "?job=" + job + "&from=" + std::to_string(g_rx_bytes.load());
        esp_http_client_config_t cfg = {};
        cfg.url                      = url.c_str();
        cfg.method                   = HTTP_METHOD_GET;
        cfg.timeout_ms               = resumes ? kResumeTimeoutMs : kReadTimeoutMs;
        cfg.buffer_size              = 2048;
        cfg.disable_auto_redirect    = true;
        cfg.keep_alive_enable        = false;
        cfg.event_handler            = OnStreamEvent;
        cfg.user_data                = &headers;
        esp_http_client_handle_t client = esp_http_client_init(&cfg);
        if (!client) {
            fails++;
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        const std::string wifi = g_speech ? WifiReport() : std::string();
        if (!wifi.empty()) esp_http_client_set_header(client, "X-Becky-Wifi", wifi.c_str());
        if (g_speech) esp_http_client_set_header(client, "X-Becky-Resume", "1");  // tells the tower to keep the answer a moment
        bool got_data_this_time = false;
        bool lost               = false;  // the connection broke: this was not the end of the answer
        if (esp_http_client_open(client, 0) == ESP_OK) {
            const bool answered = esp_http_client_fetch_headers(client) >= 0;
            const int status    = esp_http_client_get_status_code(client);
            if (status == 200) {
                ESP_LOGI(TAG, "stream connected");
                int64_t last_idle_log = 0;
                if (!g_speech || !resumes) last_rx_ms = NowMs();
                if (g_speech && !resumes) {
                    job = headers.job;
                    LinkReportStreamOpened(!job.empty());
                } else if (g_speech) {
                    LinkReportResumed();
                    LinkReportReturned();  // the time without a connection is not the download code's
                }
                while (!g_stop) {
                    if (g_speech) LinkReportReading();
                    const int64_t read_at = NowMs();
                    const int n = esp_http_client_read(client, reinterpret_cast<char*>(chunk.data()), chunk.size());
                    if (g_speech) LinkReportReturned();
                    if (n > 0) {
                        // A read that is not filled returns at its time limit, or when the connection breaks: then the last
                        // byte came long before.
                        const int took = (int)(NowMs() - read_at);
                        const int ago  = n < static_cast<int>(chunk.size()) && took >= 1000 ? std::min(took, cfg.timeout_ms) : 0;
                        if (NowMs() - ago - last_rx_ms >= 2000) {
                            ESP_LOGW(TAG, "data from the Dell again after %d ms (rssi %d dBm)",
                                     (int)(NowMs() - ago - last_rx_ms), WifiRssi());
                        }
                        if (g_speech) LinkReportData(ago);
                        last_rx_ms         = NowMs() - ago;
                        got_data_this_time = true;
                        g_got_data         = true;
                        g_rx_bytes += n;
                        size_t sent        = 0;
                        while (sent < static_cast<size_t>(n) && !g_stop) {
                            sent += xStreamBufferSend(g_buf, chunk.data() + sent, n - sent, pdMS_TO_TICKS(200));
                        }
                    } else if (n == 0) {
                        if (g_speech) LinkReportData();  // the end counts as data: a stall just before it shows too
                        break;  // the Dell closed the stream
                    } else if (n == -ESP_ERR_HTTP_EAGAIN) {
                        if (NowMs() - last_rx_ms >= 2000 && NowMs() - last_idle_log >= 4000) {
                            last_idle_log = NowMs();
                            ESP_LOGW(TAG, "no data from the Dell for %d ms (rssi %d dBm, buffered %u KB)",
                                     (int)(NowMs() - last_rx_ms), WifiRssi(),
                                     (unsigned)(xStreamBufferBytesAvailable(g_buf) / 1024));
                        }
                        if (NowMs() - last_rx_ms >= 20000) {
                            ESP_LOGW(TAG, "no data for 20 s - dropping this connection and asking the Dell again");
                            break;     // a half-dead connection after a Wi-Fi outage never recovers by itself
                        }
                        continue;  // read timeout, try again (re-check g_stop)
                    } else {
                        lost = true;  // error; a Wi-Fi loss always ends here, because the address is gone for a moment
                        break;
                    }
                }
            } else {
                lost = resumes && !answered;  // no answer at all: try once more; a 404 is final
                ESP_LOGW(TAG, "stream request answered HTTP %d (%s)", status,
                         g_speech ? "no speech waiting on the Dell" : "no station selected?");
            }
        } else {
            lost = resumes > 0;
            ESP_LOGW(TAG, "stream connect failed");
        }
        esp_http_client_close(client);  // the Dell notices and stops ffmpeg
        esp_http_client_cleanup(client);
        if (g_stop) break;
        if (g_speech) {
            if (!lost || job.empty() || resumes >= kMaxResumes) break;  // the stream ends with the answer
            ESP_LOGW(TAG, "the connection broke after %u KB - asking for the rest", (unsigned)(g_rx_bytes / 1024));
            vTaskDelay(pdMS_TO_TICKS(resumes ? 300 : 100));  // the event of the loss may come a moment later
            if (!WaitForLink(last_rx_ms)) break;
            resumes++;
            continue;
        }
        fails = got_data_this_time ? 0 : fails + 1;
        ESP_LOGW(TAG, "stream ended or lost, reconnect attempt %d of %d (rssi %d dBm)", fails, kMaxConnectFails, WifiRssi());
        vTaskDelay(pdMS_TO_TICKS(2000));
    }
    if (g_speech) LinkReportStreamEnded();
    g_reader_done = true;
}

// Touch on the screen or the head sensor ends the music. The screen is polled; the head comes as a signal.
void WatcherRun()
{
    // Ignore a touch that is still going on when the music starts (the finger that woke her up).
    vTaskDelay(pdMS_TO_TICKS(1500));
    int touched_samples = 0;
    while (!g_stop) {
        if (hal_bridge::get_touch_point().num > 0) {
            if (++touched_samples >= 2) {
                ESP_LOGI(TAG, "screen touched - stopping");
                g_touched = true;
                g_stop = true;
                break;
            }
        } else {
            touched_samples = 0;
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
    g_watcher_done = true;
}

Worker g_reader_worker  = {"radio_rx", 8192, 2, ReaderRun};
Worker g_watcher_worker = {"radio_touch", 3072, 1, WatcherRun};

void PlayerRun();
Worker g_player_worker  = {"radio_play", 6144, 3, PlayerRun};

void PlayerRun()
{
    auto* codec = Board::GetInstance().GetAudioCodec();
    auto head_connection = GetHAL().onHeadPetGesture.connect([](HeadPetGesture g) {
        if (g == HeadPetGesture::Press || g == HeadPetGesture::SwipeForward || g == HeadPetGesture::SwipeBackward) {
            ESP_LOGI(TAG, "head touched - stopping");
            g_touched = true;
            g_stop = true;
        }
    });
    if (codec) {

        // Wait for about 1 s of audio (or the reader giving up).
        const int64_t t0 = NowMs();
        const size_t prebuffer = g_speech ? kSpeechPrebufferBytes : kPrebufferBytes;
        const int give_up_ms   = g_speech ? kSpeechGiveUpSilenceMs : kGiveUpSilenceMs;
        while (!g_stop && xStreamBufferBytesAvailable(g_buf) < prebuffer && !g_reader_done &&
               NowMs() - t0 < 10000) {
            if (g_speech) LinkReportProbe();
            vTaskDelay(pdMS_TO_TICKS(50));
        }
        ESP_LOGI(TAG, "prebuffer: %u KB after %d ms (wanted %u KB)", (unsigned)(xStreamBufferBytesAvailable(g_buf) / 1024),
                 (int)(NowMs() - t0), (unsigned)(prebuffer / 1024));

        if (!g_stop && g_got_data) {
            // The volume was set by StartPlayer (NVS: not allowed on this PSRAM-stack task); the codec applies it here.
            codec->EnableOutput(true);
            ESP_LOGI(TAG, "playing (volume %d, user volume %d; internal RAM free %u KB, lowest %u KB)", g_play_volume,
                     g_user_volume, (unsigned)(heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024),
                     (unsigned)(heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL) / 1024));

            std::vector<uint8_t> raw(kChunkBytes);
            std::vector<int16_t> samples;
            std::vector<int16_t> silence(512, 0);
            size_t have = 0;
            int rs_phase = 0;  // resampler state
            int rs_last  = 0;
            SpeechMarkerFinder markers;
            g_phase = SpeechPhase::Answer;  // until a marker says otherwise
            int64_t last_data_ms = NowMs();
            int64_t last_log_ms  = NowMs();
            int64_t last_rssi_ms = 0;
            int min_rssi         = 0;
            uint32_t last_rx     = g_rx_bytes;
            while (!g_stop) {
                if (g_speech) LinkReportProbe();
                if (g_speech && NowMs() - last_rssi_ms >= 1000) {
                    last_rssi_ms   = NowMs();
                    const int rssi = WifiRssi();
                    if (rssi < min_rssi) min_rssi = rssi;
                }
                if (NowMs() - last_log_ms >= 5000) {
                    const uint32_t rx = g_rx_bytes;
                    ESP_LOGI(TAG, "5 s: received %u KB (%u KB/s), buffered %u KB, underruns so far %u, rssi %d dBm",
                             (unsigned)((rx - last_rx) / 1024), (unsigned)((rx - last_rx) / 5 / 1024),
                             (unsigned)(xStreamBufferBytesAvailable(g_buf) / 1024), (unsigned)g_underruns, WifiRssi());
                    last_rx     = rx;
                    last_log_ms = NowMs();
                }
                const size_t n = xStreamBufferReceive(g_buf, raw.data() + have, raw.size() - have, pdMS_TO_TICKS(100));
                have += n;
                const size_t usable = have & ~static_cast<size_t>(1);
                if (usable > 0) {
                    // 16 kHz -> 24 kHz, linear interpolation: 3 output samples per 2 input samples.
                    // 'rs_phase' (in thirds of an input sample) and 'rs_last' carry over between chunks.
                    static_assert(kCodecRate * 2 == kStreamRate * 3, "resampler is written for 16 kHz -> 24 kHz");
                    const int16_t* in = reinterpret_cast<const int16_t*>(raw.data());
                    samples.clear();
                    samples.reserve(usable / 2 * 3 / 2 + 3);
                    for (size_t i = 0; i < usable / 2; i++) {
                        const int cur = in[i];
                        SpeechPhase phase;
                        if (g_speech && markers.feed(in[i], phase)) g_phase = phase;
                        while (rs_phase < 3) {
                            samples.push_back(static_cast<int16_t>(rs_last + (cur - rs_last) * rs_phase / 3));
                            rs_phase += 2;
                        }
                        rs_phase -= 3;
                        rs_last = cur;
                    }
                    codec->OutputData(samples);
                    have -= usable;
                    if (have) raw[0] = raw[usable];
                    last_data_ms = NowMs();
                } else if (n == 0) {
                    if (g_reader_done) break;                    // station over, nothing left to play
                    g_underruns++;
                    codec->OutputData(silence);  // underrun: quiet instead of a buzz
                    if (NowMs() - last_data_ms > give_up_ms) {
                        ESP_LOGW(TAG, "no audio for %d s - giving up", give_up_ms / 1000);
                        break;
                    }
                }
            }
            if (g_speech && min_rssi < 0) {
                g_last_speech_underruns = g_underruns.load();
                g_last_speech_min_rssi  = min_rssi;
            }
            if (g_speech && !g_stop) {
                std::vector<int16_t> tail(kCodecRate * kSpeechTailMs / 1000, 0);
                codec->OutputData(tail);
            }
            codec->EnableOutput(false);
        } else if (!g_stop) {
            ESP_LOGW(TAG, "no audio arrived from the Dell");
        }
    }
    GetHAL().onHeadPetGesture.disconnect(head_connection);

    // Stop everything and wait for the other tasks.
    g_stop = true;
    const int64_t t_wait = NowMs();
    while ((!g_reader_done || !g_watcher_done) && NowMs() - t_wait < 8000) {
        vTaskDelay(pdMS_TO_TICKS(50));
    }
    if (g_buf) {
        vStreamBufferDeleteWithCaps(g_buf);
        g_buf = nullptr;
    }
    WifiFullPowerRelease(WifiPowerUser::Player);  // power saving stays off if the conversation goes on
    ESP_LOGI(TAG, "stopped (received %u KB, underruns %u; stack never used: rx %u, play %u, touch %u bytes)",
             (unsigned)(g_rx_bytes / 1024), (unsigned)g_underruns, WorkerStackFree(g_reader_worker),
             WorkerStackFree(g_player_worker), WorkerStackFree(g_watcher_worker));
    const int lowest_ram_kb = RamReportWindowEnd(g_speech ? "speech playback" : "radio playback");
    if (g_speech) LinkReportAnswerDone(lowest_ram_kb);
    auto cb = g_on_stopped;
    g_running = false;
    if (cb) cb();
}

}  // namespace

std::string WifiReport()
{
    wifi_ap_record_t ap = {};
    if (esp_wifi_sta_get_ap_info(&ap) != ESP_OK) return {};
    char out[80];
    int n = snprintf(out, sizeof(out), "rssi=%d; ch=%u", (int)ap.rssi, (unsigned)ap.primary);
    const int last_min = g_last_speech_min_rssi;
    if (last_min < 0 && n > 0 && n < (int)sizeof(out)) {
        snprintf(out + n, sizeof(out) - n, "; last_min=%d; last_empty=%u", last_min, (unsigned)g_last_speech_underruns.load());
    }
    return out;
}

void RadioPlayerArm()
{
    g_armed_at_ms = NowMs();
}

bool RadioPlayerTakeArmed()
{
    const int64_t at = g_armed_at_ms.exchange(0);
    return at != 0 && NowMs() - at < kArmValidMs;
}

void SpeechPlayerArm()
{
    g_speech_armed_at_ms = NowMs();
}

bool SpeechPlayerTakeArmed()
{
    const int64_t at = g_speech_armed_at_ms.exchange(0);
    return at != 0 && NowMs() - at < kArmValidMs;
}

static bool StartPlayer(const char* url, bool speech, std::function<void()> on_stopped);

bool RadioPlayerStart(std::function<void()> on_stopped)
{
    return StartPlayer(RADIO_STREAM_URL, false, std::move(on_stopped));
}

bool SpeechPlayerStart(std::function<void(bool got_audio)> on_stopped)
{
    // g_got_data is still valid when the player task calls on_stopped (it is reset only by the next start)
    return StartPlayer(SPEECH_STREAM_URL, true, [cb = std::move(on_stopped)]() {
        // A touch before the first sound is a stop too, not "no audio": the module must not read the text then.
        if (cb) cb(g_got_data || g_touched);
    });
}

static bool StartPlayer(const char* url, bool speech, std::function<void()> on_stopped)
{
    if (g_running.exchange(true)) return false;
    if (!WorkerEnsure(g_reader_worker) || !WorkerEnsure(g_watcher_worker) || !WorkerEnsure(g_player_worker)) {
        ESP_LOGE(TAG, "could not create the radio tasks");
        g_running = false;
        return false;
    }
    PowerReportStep(power_log::Step::Playing);
    g_url          = url;
    g_speech       = speech;
    g_stop         = false;
    g_got_data     = false;
    g_phase        = SpeechPhase::NotStarted;
    g_touched      = false;
    g_reader_done  = false;
    g_watcher_done = false;
    g_on_stopped   = std::move(on_stopped);
    g_rx_bytes     = 0;
    g_underruns    = 0;
    // Wi-Fi power save adds 100+ ms of delay per round trip, which with the small TCP window cannot sustain 48 KB/s.
    // The device is on USB power while she plays music. Restored when the player stops.
    // In a conversation it is off already (wifi_power.h).
    WifiFullPowerHold(WifiPowerUser::Player);
    g_buf          = xStreamBufferCreateWithCaps(kBufferBytes, 1, MALLOC_CAP_SPIRAM);
    if (!g_buf) g_buf = xStreamBufferCreateWithCaps(kBufferFallbackBytes, 1, MALLOC_CAP_SPIRAM);
    if (!g_buf) {
        ESP_LOGE(TAG, "no memory for the audio buffer");
        WifiFullPowerRelease(WifiPowerUser::Player);
        g_running = false;
        return false;
    }
    // The volume the user has set (never changed); speech plays a little louder, see kSpeechVolumeBoost.
    // Not permanent: AudioCodec::SetOutputVolume also stores the value as the user's volume, so a boosted value would
    // become the new base and grow with every answer (seen 2026-12-19: 70 -> 85 -> 100). Done here, not in the player
    // task: both calls read/write NVS (flash), which a PSRAM-stack task must not do.
    g_user_volume = (int)GetHAL().getSpeakerVolume();
    g_play_volume = speech ? std::min(100, g_user_volume + (LoadIsLow() ? 0 : kSpeechVolumeBoost)) : g_user_volume;
    GetHAL().setSpeakerVolume((uint8_t)g_play_volume, false);
    RamReportWindowStart();  // diagnostic: the lowest free internal RAM during this playback (ends in PlayerRun)
    ESP_LOGI(TAG, "starting %s: %s", speech ? "speech" : "radio", url);
    // The tasks already exist (above); waking them cannot fail. Each "done" flag is false while its task works.
    g_reader_done  = false;
    g_watcher_done = false;
    WorkerGo(g_reader_worker);
    WorkerGo(g_watcher_worker);
    WorkerGo(g_player_worker);
    return true;
}

SpeechPhase SpeechPlayerPhase()
{
    return g_touched ? SpeechPhase::Stopped : g_phase.load();
}

void RadioPlayerStop()
{
    g_stop = true;
}

bool RadioPlayerActive()
{
    return g_running;
}

// ---- Wait chime: two soft sine notes with a smooth envelope (no clicks), played straight through the codec. ----
namespace {
constexpr int kCueAmplitude = 24000;  // of 32767 (about -2.7 dB): clearly audible; the loudness also follows the user's speaker volume
std::atomic<bool> g_cue_running{false};

void WaitCueRun()
{
    auto* codec = Board::GetInstance().GetAudioCodec();
    if (codec && !g_running) {
        const float notes[2] = {880.0f, 1175.0f};  // the small speaker is much louder around 1 kHz than at 660 Hz
        const int note_len = kCodecRate * 170 / 1000;
        const int tail_len = kCodecRate * 60 / 1000;
        std::vector<int16_t> pcm;
        pcm.reserve(note_len * 2 + tail_len);
        for (int n = 0; n < 2; n++) {
            for (int i = 0; i < note_len; i++) {
                const float env = 0.5f * (1.0f - cosf(2.0f * 3.14159265f * i / (note_len - 1)));  // 0 -> 1 -> 0
                const float s   = sinf(2.0f * 3.14159265f * notes[n] * i / kCodecRate);
                pcm.push_back(static_cast<int16_t>(s * env * kCueAmplitude));
            }
        }
        pcm.insert(pcm.end(), tail_len, 0);
        codec->EnableOutput(true);  // the user's volume was set by WaitCuePlay (NVS: not on this PSRAM-stack task)
        std::vector<int16_t> chunk;
        for (size_t pos = 0; pos < pcm.size(); pos += 480) {
            const size_t n = std::min<size_t>(480, pcm.size() - pos);
            chunk.assign(pcm.begin() + pos, pcm.begin() + pos + n);
            codec->OutputData(chunk);
        }
        if (!g_running) codec->EnableOutput(false);
    }
    g_cue_running = false;
}
Worker g_cue_worker = {"wait_cue", 4096, 2, WaitCueRun};
}  // namespace

void WaitCuePlay()
{
    if (g_running) return;
    bool expected = false;
    if (!g_cue_running.compare_exchange_strong(expected, true)) return;
    // Back to the user's volume (a boosted own-voice answer may have left the codec louder). NVS: done here.
    GetHAL().setSpeakerVolume(GetHAL().getSpeakerVolume(), false);
    if (!WorkerEnsure(g_cue_worker)) {
        g_cue_running = false;
        return;
    }
    WorkerGo(g_cue_worker);
}

#else  // !RADIO_PLAYER

void RadioPlayerArm() {}
bool RadioPlayerTakeArmed() { return false; }
bool RadioPlayerStart(std::function<void()>) { return false; }
void SpeechPlayerArm() {}
bool SpeechPlayerTakeArmed() { return false; }
bool SpeechPlayerStart(std::function<void(bool)>) { return false; }
SpeechPhase SpeechPlayerPhase() { return SpeechPhase::NotStarted; }
void RadioPlayerStop() {}
bool RadioPlayerActive() { return false; }
void WaitCuePlay() {}

#endif
