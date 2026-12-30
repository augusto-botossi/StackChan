/*
 * Becky "Dell brain" client, stage 1. See dell_brain.h.
 */
#include "dell_brain.h"
#include "hal/hal.h"
#include "place_lookup.h"
#include "radio_player.h"
#include "mic_recorder.h"
#include "link_report.h"
#include "load_control.h"
#include "power_report.h"
#include "ram_report.h"

#include <board.h>
#include <wifi_manager.h>
#include <cJSON.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/queue.h>

#include <atomic>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <strings.h>
#include <new>

#include <memory>

#ifndef DELL_BRAIN_HEALTH_URL
#define DELL_BRAIN_HEALTH_URL "http://192.168.50.100:8090/health"
#endif

#ifndef DELL_BRAIN_URL
#define DELL_BRAIN_URL "http://192.168.50.100:8090/ask_text"
#endif

#ifndef DELL_BRAIN_AUDIO_URL
#define DELL_BRAIN_AUDIO_URL "http://192.168.50.100:8090/ask_audio"
#endif

#ifndef DELL_BRAIN_ASK_TIMEOUT_MS
#define DELL_BRAIN_ASK_TIMEOUT_MS 8000  // per socket operation (was 10 s); answers take 0.2-2.5 s on the tower. A tower
                                       // that accepts the connection but never answers costs about 2 x this.
#endif

static const char* TAG = "dell_brain";
static constexpr size_t kMaxAnswerBytes = 2048;

namespace {

struct RxBuf {
    std::string data;
    bool truncated  = false;
    int64_t t0      = 0;
    int64_t t_conn  = 0;
    int64_t t_sent  = 0;
    int64_t t_first = 0;
    std::string action;  // X-Becky-Action response header
    std::string speech;  // X-Becky-Speech response header
    std::string heard;   // X-Becky-Heard (percent-encoded)
    std::string heard_lang;
    std::string got;     // X-Becky-Got: the reports the tower has written down (power_report.h)
};

esp_err_t OnHttpEvent(esp_http_client_event_t* e)
{
    auto* rx = static_cast<RxBuf*>(e->user_data);
    if (!rx) return ESP_OK;
    switch (e->event_id) {
        case HTTP_EVENT_ON_CONNECTED:
            rx->t_conn = esp_timer_get_time();
            break;
        case HTTP_EVENT_HEADERS_SENT:
            rx->t_sent = esp_timer_get_time();
            break;
        case HTTP_EVENT_ON_HEADER:
            if (e->header_key && e->header_value && strcasecmp(e->header_key, "X-Becky-Action") == 0) {
                rx->action = e->header_value;
            }
            if (e->header_key && e->header_value && strcasecmp(e->header_key, "X-Becky-Speech") == 0) {
                rx->speech = e->header_value;
            }
            if (e->header_key && e->header_value && strcasecmp(e->header_key, "X-Becky-Heard") == 0) {
                rx->heard = e->header_value;
            }
            if (e->header_key && e->header_value && strcasecmp(e->header_key, "X-Becky-Heard-Lang") == 0) {
                rx->heard_lang = e->header_value;
            }
            if (e->header_key && e->header_value && strcasecmp(e->header_key, "X-Becky-Got") == 0) {
                rx->got = e->header_value;
            }
            break;
        case HTTP_EVENT_ON_DATA:
            if (!rx->t_first) rx->t_first = esp_timer_get_time();
            if (rx->data.size() + e->data_len <= kMaxAnswerBytes) {
                rx->data.append(static_cast<const char*>(e->data), e->data_len);
            } else {
                rx->truncated = true;
            }
            break;
        default:
            break;
    }
    return ESP_OK;
}

// What the tower should write down about the power, restarts and crashes (power_report.h). Each value is far shorter than the
// client's send buffer (512 bytes), so that it always fits. True if the power values went along.
bool SetPowerHeaders(esp_http_client_handle_t client, bool question)
{
    const std::string restart = PowerReportRestart();
    if (!restart.empty()) esp_http_client_set_header(client, "X-Becky-Restart", restart.c_str());
    const std::string crash = PowerReportCrash();
    if (!crash.empty()) esp_http_client_set_header(client, "X-Becky-Crash", crash.c_str());
    const std::string regs = PowerReportRegsText();
    if (!regs.empty()) esp_http_client_set_header(client, "X-Becky-Regs", regs.c_str());
    const std::string power = question ? PowerReportQuestion() : std::string();
    if (!power.empty()) esp_http_client_set_header(client, "X-Becky-Power", power.c_str());
    return !power.empty();
}

void AddNum(cJSON* obj, const char* key, double v)
{
    if (!std::isnan(v)) cJSON_AddNumberToObject(obj, key, v);
}

void AddFacts(cJSON* facts, const DellFacts& f);

// Returns the request body, or empty string on allocation failure.
std::string BuildBody(const DellFacts& f, const std::string& question)
{
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> root(cJSON_CreateObject(), cJSON_Delete);
    if (!root) return {};
    cJSON_AddStringToObject(root.get(), "question", question.c_str());
    cJSON* facts = cJSON_AddObjectToObject(root.get(), "facts");
    if (!facts) return {};
    AddFacts(facts, f);
    char* raw = cJSON_PrintUnformatted(root.get());
    if (!raw) return {};
    std::string out(raw);
    cJSON_free(raw);
    return out;
}

// The facts alone as one line of JSON, for the X-Becky-Facts header of /ask_audio.
std::string BuildFactsJson(const DellFacts& f)
{
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> facts(cJSON_CreateObject(), cJSON_Delete);
    if (!facts) return "{}";
    AddFacts(facts.get(), f);
    char* raw = cJSON_PrintUnformatted(facts.get());
    if (!raw) return "{}";
    std::string out(raw);
    cJSON_free(raw);
    return out;
}

std::string PercentEncode(const std::string& in)
{
    static const char* hex = "0123456789ABCDEF";
    std::string out;
    for (unsigned char c : in) {
        if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~' || c == ' ') {
            out += (char)c;
        } else {
            out += '%';
            out += hex[c >> 4];
            out += hex[c & 15];
        }
    }
    return out;
}

std::string PercentDecode(const std::string& in)
{
    std::string out;
    for (size_t i = 0; i < in.size(); i++) {
        if (in[i] == '%' && i + 2 < in.size() && isxdigit((unsigned char)in[i + 1]) && isxdigit((unsigned char)in[i + 2])) {
            out += (char)strtol(in.substr(i + 1, 2).c_str(), nullptr, 16);
            i += 2;
        } else {
            out += in[i];
        }
    }
    return out;
}

void AddFacts(cJSON* facts, const DellFacts& f)
{
    if (f.town) cJSON_AddStringToObject(facts, "town", f.town);
    if (f.country) cJSON_AddStringToObject(facts, "country", f.country);
    if (f.time) cJSON_AddStringToObject(facts, "time", f.time);
    AddNum(facts, "temperature_c", f.temperature_c);
    AddNum(facts, "humidity_pct", f.humidity_pct);
    AddNum(facts, "co2_ppm", f.co2_ppm);
    AddNum(facts, "altitude_m", f.altitude_m);
    AddNum(facts, "lat", f.lat);
    AddNum(facts, "lon", f.lon);
}

void LogHeap(const char* when)
{
    ESP_LOGI(TAG, "%-14s internal free=%u largest=%u min_ever=%u", when,
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
}

}  // namespace

DellBrainResult DellBrainAsk(const DellFacts& facts, const std::string& question, std::string& answer,
                             int timeout_ms)
{
    DellBrainResult res;
    answer.clear();

    const std::string body = BuildBody(facts, question);
    if (body.empty()) {
        res.error = "could not build request body";
        return res;
    }

    RxBuf rx;
    esp_http_client_config_t cfg = {};
    cfg.url                      = DELL_BRAIN_URL;
    cfg.method                   = HTTP_METHOD_POST;
    cfg.timeout_ms               = timeout_ms;
    cfg.event_handler            = OnHttpEvent;
    cfg.user_data                = &rx;
    cfg.disable_auto_redirect    = true;
    cfg.keep_alive_enable        = false;

    const int64_t t0 = esp_timer_get_time();
    rx.t0            = t0;
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) {
        res.error = "esp_http_client_init failed";
        return res;
    }
    esp_http_client_set_header(client, "Content-Type", "application/json");
    const std::string wifi = WifiReport();
    if (!wifi.empty()) esp_http_client_set_header(client, "X-Becky-Wifi", wifi.c_str());
    const std::string link = LinkReport();
    if (!link.empty()) esp_http_client_set_header(client, "X-Becky-Link", link.c_str());
    const bool power_sent = SetPowerHeaders(client, true);
    esp_http_client_set_post_field(client, body.c_str(), body.size());

    const esp_err_t err = esp_http_client_perform(client);
    res.http_status     = esp_http_client_get_status_code(client);
    esp_http_client_cleanup(client);
    if (power_sent && res.http_status > 0) PowerReportQuestionReached();
    if (!rx.got.empty()) PowerReportGot(rx.got.c_str());
    res.total_ms = (int)((esp_timer_get_time() - t0) / 1000);
    if (rx.t_conn) res.connect_ms = (int)((rx.t_conn - t0) / 1000);
    if (rx.t_sent) res.sent_ms = (int)((rx.t_sent - t0) / 1000);
    LinkReportQuestionConnected(rx.t_conn ? res.connect_ms : res.total_ms);
    if (rx.t_first) res.first_data_ms = (int)((rx.t_first - t0) / 1000);
    res.action = rx.action;
    res.speech = rx.speech;

    if (err != ESP_OK) {
        res.error = esp_err_to_name(err);
        return res;
    }
    if (res.http_status != 200) {
        res.error  = "HTTP " + std::to_string(res.http_status);
        answer     = rx.data;  // keep the body: it may explain the error
        return res;
    }
    answer = rx.data;
    if (rx.truncated) ESP_LOGW(TAG, "answer truncated at %u bytes", (unsigned)kMaxAnswerBytes);
    res.ok = !answer.empty();
    if (!res.ok) res.error = "empty answer";
    return res;
}

DellBrainResult DellBrainAskAudio(const DellFacts& facts, const std::vector<int16_t>& pcm, int sample_rate,
                                  const std::string& module_text, const std::string& mic_report, std::string& answer,
                                  int timeout_ms)
{
    DellBrainResult res;
    answer.clear();
    const std::string facts_json = BuildFactsJson(facts);
    const std::string module_enc = PercentEncode(module_text);
    const std::string rate       = std::to_string(sample_rate);

    RxBuf rx;
    esp_http_client_config_t cfg = {};
    cfg.url                      = DELL_BRAIN_AUDIO_URL;
    cfg.method                   = HTTP_METHOD_POST;
    cfg.timeout_ms               = timeout_ms;
    cfg.event_handler            = OnHttpEvent;
    cfg.user_data                = &rx;
    cfg.disable_auto_redirect    = true;
    cfg.keep_alive_enable        = false;
    cfg.buffer_size_tx           = 2048;  // the facts header can be a few hundred bytes

    const int64_t t0 = esp_timer_get_time();
    rx.t0            = t0;
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) {
        res.error = "esp_http_client_init failed";
        return res;
    }
    esp_http_client_set_header(client, "Content-Type", "application/octet-stream");
    esp_http_client_set_header(client, "X-Becky-Facts", facts_json.c_str());
    esp_http_client_set_header(client, "X-Becky-Rate", rate.c_str());
    const std::string wifi = WifiReport();
    if (!wifi.empty()) esp_http_client_set_header(client, "X-Becky-Wifi", wifi.c_str());
    const std::string link = LinkReport();
    if (!link.empty()) esp_http_client_set_header(client, "X-Becky-Link", link.c_str());
    const bool power_sent = SetPowerHeaders(client, true);
    if (!mic_report.empty()) esp_http_client_set_header(client, "X-Becky-Mic", mic_report.c_str());
    if (!module_enc.empty()) esp_http_client_set_header(client, "X-Becky-Module-Text", module_enc.c_str());
    esp_http_client_set_post_field(client, reinterpret_cast<const char*>(pcm.data()), (int)(pcm.size() * sizeof(int16_t)));

    RamReportWindowStart();  // diagnostic: the lowest free internal RAM during this upload + answer
    const esp_err_t err = esp_http_client_perform(client);
    {
        char what[48];
        snprintf(what, sizeof(what), "/ask_audio %u KB", (unsigned)(pcm.size() * sizeof(int16_t) / 1024));
        RamReportWindowEnd(what);
    }
    res.http_status     = esp_http_client_get_status_code(client);
    esp_http_client_cleanup(client);
    if (power_sent && res.http_status > 0) PowerReportQuestionReached();
    if (!rx.got.empty()) PowerReportGot(rx.got.c_str());
    res.total_ms = (int)((esp_timer_get_time() - t0) / 1000);
    if (rx.t_conn) res.connect_ms = (int)((rx.t_conn - t0) / 1000);
    if (rx.t_sent) res.sent_ms = (int)((rx.t_sent - t0) / 1000);
    LinkReportQuestionConnected(rx.t_conn ? res.connect_ms : res.total_ms);
    if (rx.t_first) res.first_data_ms = (int)((rx.t_first - t0) / 1000);
    res.action     = rx.action;
    res.speech     = rx.speech;
    res.heard      = PercentDecode(rx.heard);
    res.heard_lang = rx.heard_lang;

    if (err != ESP_OK) {
        res.error = esp_err_to_name(err);
        return res;
    }
    if (res.http_status == 204) {
        res.nothing_heard = true;
        res.error         = "the tower heard no words";
        return res;
    }
    if (res.http_status != 200) {
        res.error = "HTTP " + std::to_string(res.http_status);
        answer    = rx.data;
        return res;
    }
    answer = rx.data;
    if (rx.truncated) ESP_LOGW(TAG, "answer truncated at %u bytes", (unsigned)kMaxAnswerBytes);
    res.ok = !answer.empty();
    if (!res.ok) res.error = "empty answer";
    return res;
}

#if DELL_BRAIN_BOOT_TEST || DELL_BRAIN_ASSISTANT

// Bring Wi-Fi up with the saved credentials. Does NOT use Hal::startNetwork(): that call never gives
// up and opens the app-setup flow on failure. Here we wait a bounded time and just report.
static bool EnsureWifi(int wait_ms)
{
    auto& wifi = WifiManager::GetInstance();
    if (wifi.IsConnected()) return true;

    // StartNetwork() only once: a second call would re-initialise the manager and restart its 60 s connect timer.
    // After a drop the Wi-Fi manager reconnects by itself, so later calls just wait.
    static bool s_started = false;
    if (!s_started) {
        s_started  = true;
        auto& board = Board::GetInstance();
        board.SetNetworkEventCallback([](NetworkEvent event, const std::string& data) {
            switch (event) {
                case NetworkEvent::Scanning: ESP_LOGI(TAG, "net: scanning"); break;
                case NetworkEvent::Connecting: ESP_LOGI(TAG, "net: connecting %s", data.c_str()); break;
                case NetworkEvent::Connected: ESP_LOGI(TAG, "net: connected %s", data.c_str()); break;
                case NetworkEvent::Disconnected: ESP_LOGW(TAG, "net: disconnected"); break;
                case NetworkEvent::WifiConfigModeEnter:
                    ESP_LOGW(TAG, "net: the Wi-Fi manager entered config (hotspot) mode");
                    break;
                default: break;
            }
        });
        board.StartNetwork();  // asynchronous
    }

    const int64_t t0 = esp_timer_get_time();
    while (!wifi.IsConnected() && (esp_timer_get_time() - t0) / 1000 < wait_ms) {
        vTaskDelay(pdMS_TO_TICKS(200));
    }
    return wifi.IsConnected();
}

#endif  // Wi-Fi helper

#if DELL_BRAIN_ASSISTANT

// ===================================================================================================
// Stage 3: the Dell answers the real questions.
// handleAsrResult() (poll task) -> DellBrainSubmit() -> this worker (priority 1) -> Hal::deliverBrainResult() ->
// OfflineAgentModule::update() speaks it. The poll task never waits for the network.
// ===================================================================================================
namespace {

struct Job {
    uint32_t turn_id;
    std::string question;                          // the module's transcript ("" if it heard nothing usable)
    std::shared_ptr<std::vector<int16_t>> audio;   // the CoreS3's recording of the question (mic_recorder), or null
    int audio_rate = 0;
    std::string mic_report;                        // how the recording began, for the tower's log
};

std::atomic<int64_t> g_ears_off_until_ms{0};  // /ask_audio said 503/404: text only until then

QueueHandle_t g_queue = nullptr;            // one slot, holds a Job*
std::atomic<bool> g_ready{false};           // the worker finished its start-up Wi-Fi attempt
std::atomic<bool> g_internal_mode{false};   // true = use the on-module LLM, Dell skipped
int g_failures = 0;                         // worker task only: consecutive failed questions

constexpr const char* kSayUnreachable = "I cannot reach the server.";
constexpr const char* kSayInternal    = "I cannot reach the server. Using the internal module LLM now.";
// One failed turn with words from the module: say this, then the module LLM answers the same question (2026-12-20).
constexpr const char* kSayAnswerMyself = "The server is not answering. I will answer myself.";

// Everything the sensors know right now. Strings point into PlaceLookup's table (valid during the call).
DellFacts CollectFacts()
{
    DellFacts f;
    auto env = GetHAL().getEnvSensor();
    if (env) {
        auto r = env->getLastReading();
        if (r.ok) {
            f.temperature_c = r.temperatureC;
            f.humidity_pct  = r.humidityPct;
            f.co2_ppm       = r.co2EquivalentPpm;
        }
    }
    auto gps = GetHAL().getGps();
    if (gps) {
        auto fix = gps->getLastFix();
        if (fix.valid) {
            f.lat        = fix.latitude;
            f.lon        = fix.longitude;
            f.altitude_m = fix.altitudeM;
            PlaceResult place;
            if (PlaceLookup::Loaded() && PlaceLookup::Nearest(fix.latitude, fix.longitude, place)) {
                f.town    = place.name;
                f.country = place.country;
            }
        }
    }
    return f;
}

// A successful answer: arm the radio / Becky's own voice and hand the text to the agent.
void DeliverAnswer(const Job& job, const DellBrainResult& r, const std::string& answer, int elapsed)
{
    ESP_LOGI(TAG, "turn %u OK total=%d (request %d, connect %d, first_data %d) ms answer=\"%s\"",
             (unsigned)job.turn_id, elapsed, r.total_ms, r.connect_ms, r.first_data_ms, answer.c_str());
    g_failures = 0;
    if (r.action == "radio_play") {
        ESP_LOGI(TAG, "turn %u: the Dell asks for the radio", (unsigned)job.turn_id);
        RadioPlayerArm();  // the agent starts the stream when the announcement has been spoken
    }
    if (!r.speech.empty()) {
        ESP_LOGI(TAG, "turn %u: the answer comes in Becky's own voice (%s)", (unsigned)job.turn_id, r.speech.c_str());
        SpeechPlayerArm();  // speakNow() plays /speech/stream instead of MeloTTS
    }
    GetHAL().deliverBrainResult(job.turn_id, answer, false);
}

void HandleJob(const Job& job)
{
    PowerReportStep(power_log::Step::Sending);
    const int64_t t0 = esp_timer_get_time();
    std::string answer;
    DellBrainResult r;
    // Budget: Wi-Fi wait <= 5 s, then one request (DELL_BRAIN_ASK_TIMEOUT_MS = 8 s per socket operation, a hung tower
    // about 16 s); a second request only when the tower answered quickly that its ears are off. The agent gives up
    // after 25 s (OFFLINE_AGENT_EXT_TIMEOUT_MS).
    if (!EnsureWifi(5000)) {
        r.error = "no Wi-Fi";
    } else {
        DellFacts facts = CollectFacts();
        bool asked = false;
        // 1. The tower's ears: the recording, with the module's text alongside (Phase 2 hearing).
        if (job.audio && !job.audio->empty() && DellBrainEarsEnabled()) {
            r = DellBrainAskAudio(facts, *job.audio, job.audio_rate, job.question, job.mic_report, answer,
                                  DELL_BRAIN_ASK_TIMEOUT_MS);
            ESP_LOGI(TAG, "turn %u: /ask_audio %u KB at %d Hz -> http %d in %d ms, heard (%s) \"%s\", module heard \"%s\"",
                     (unsigned)job.turn_id, (unsigned)(job.audio->size() * 2 / 1024), job.audio_rate, r.http_status,
                     r.total_ms, r.heard_lang.c_str(), r.heard.c_str(), job.question.c_str());
            if (r.ok) {
                DeliverAnswer(job, r, answer, (int)((esp_timer_get_time() - t0) / 1000));
                return;
            }
            if (r.nothing_heard && job.question.empty()) {
                ESP_LOGI(TAG, "turn %u: neither the tower nor the module heard words - back to listening",
                         (unsigned)job.turn_id);
                GetHAL().deliverBrainResult(job.turn_id, "", false);  // empty answer + empty question = nothing heard
                return;
            }
            if (r.http_status == 503 || r.http_status == 404) {
                g_ears_off_until_ms = esp_timer_get_time() / 1000 + DELL_BRAIN_EARS_RETRY_MS;
                ESP_LOGW(TAG, "the tower's ears are off (http %d) - text only for the next %d min", r.http_status,
                         DELL_BRAIN_EARS_RETRY_MS / 60000);
            }
            // No module text: nothing to fall back on (r keeps the audio error). Timeout / connection error (http <= 0):
            // the tower did not answer at all, so a second request would only wait again (2026-12-19: 20 s + 10 s, the
            // agent had given up by then and Becky said nothing).
            asked = job.question.empty() || r.http_status <= 0;
        }
        // 2. The module's transcript, as before (also the fallback when the ears failed or heard nothing).
        if (!asked && !job.question.empty()) {
            r = DellBrainAsk(facts, job.question, answer, DELL_BRAIN_ASK_TIMEOUT_MS);
        }
    }
    const int elapsed = (int)((esp_timer_get_time() - t0) / 1000);

    if (r.ok) {
        DeliverAnswer(job, r, answer, elapsed);
        return;
    }

    g_failures++;
    ESP_LOGW(TAG, "turn %u FAILED after %d ms: %s (http %d) - consecutive failures %d of %d", (unsigned)job.turn_id,
             elapsed, r.error.c_str(), r.http_status, g_failures, DELL_BRAIN_FAILURES_BEFORE_FALLBACK);
    if (g_failures >= DELL_BRAIN_FAILURES_BEFORE_FALLBACK && !job.question.empty()) {
        g_failures = 0;
        g_internal_mode = true;
        ESP_LOGW(TAG, "switching to the internal module LLM%s",
                 DELL_BRAIN_PROBE_MS > 0 ? " (the Dell is checked again from time to time)" : " until reboot");
        // Announce it, then the agent answers this same question with the on-module LLM.
        GetHAL().deliverBrainResult(job.turn_id, kSayInternal, true);
    } else if (!job.question.empty()) {
        // The module heard words: it answers this question itself; the tower is asked again next turn.
        GetHAL().deliverBrainResult(job.turn_id, kSayAnswerMyself, true);
    } else {
        GetHAL().deliverBrainResult(job.turn_id, kSayUnreachable, false);
    }
}

void AssistantTask(void*)
{
    PowerReportReadCrash();
    // Get Wi-Fi up and the first TCP route warm before the first question (the first call was 170-890 ms slower).
    const int64_t t0 = esp_timer_get_time();
    const bool up    = EnsureWifi(30000);
    ESP_LOGI(TAG, "assistant: Wi-Fi %s after %ld ms", up ? "UP" : "NOT connected",
             (long)((esp_timer_get_time() - t0) / 1000));
    if (up) {
        wifi_ap_record_t ap = {};
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) ESP_LOGI(TAG, "RSSI %d dBm", (int)ap.rssi);
        std::string told = PowerReportRestart();
        bool health      = DellBrainHealth();
        ESP_LOGI(TAG, "assistant: Dell /health %s", health ? "OK" : "not reachable");
        // More restarts to tell: one with each request. An older server confirms none, then they go with the questions.
        for (int i = 1; health && i < power_log::kWaiting; i++) {
            const std::string next = PowerReportRestart();
            if (next.empty() || next == told) break;
            told   = next;
            health = DellBrainHealth();
        }
    }
    LinkReportStart();
    g_ready = true;  // from now on questions go to the Dell (until then: on-module LLM)
    int64_t last_probe_ms = esp_timer_get_time() / 1000;

    for (;;) {
        Job* job = nullptr;
        if (xQueueReceive(g_queue, &job, pdMS_TO_TICKS(1000)) == pdTRUE && job) {
            HandleJob(*job);
            delete job;
            continue;
        }
#if DELL_BRAIN_PROBE_MS > 0
        const int64_t now_ms = esp_timer_get_time() / 1000;
        if (g_internal_mode && now_ms - last_probe_ms >= DELL_BRAIN_PROBE_MS) {
            last_probe_ms = now_ms;
            if (EnsureWifi(8000) && DellBrainHealth()) {
                g_internal_mode = false;
                g_failures      = 0;
                ESP_LOGI(TAG, "the Dell answers /health again - back to the Dell brain");
            } else {
                ESP_LOGI(TAG, "probe: the Dell is still unreachable, staying on the internal module LLM");
            }
        }
#else
        (void)last_probe_ms;
#endif
    }
}

}  // namespace

bool DellBrainEarsEnabled()
{
    return DELL_BRAIN_EARS && g_ready && !g_internal_mode && esp_timer_get_time() / 1000 >= g_ears_off_until_ms.load();
}

bool DellBrainSubmit(uint32_t turn_id, const std::string& question)
{
    if (!g_ready || g_internal_mode || !g_queue) return false;
    Job* job = new (std::nothrow) Job{turn_id, question, nullptr, 0, {}};
    if (!job) return false;
    job->audio = MicRecorderTake(job->audio_rate, &job->mic_report);  // the agent kept the recording of this question (or nothing)
    if (question.empty() && (!job->audio || job->audio->empty())) {
        delete job;
        return false;
    }
    if (xQueueSend(g_queue, &job, 0) != pdTRUE) {  // a previous question is still in flight
        delete job;
        return false;
    }
    return true;
}

bool DellBrainHealth(int timeout_ms)
{
    RxBuf rx;
    esp_http_client_config_t cfg = {};
    cfg.url                      = DELL_BRAIN_HEALTH_URL;
    cfg.method                   = HTTP_METHOD_GET;
    cfg.timeout_ms               = timeout_ms;
    cfg.event_handler            = OnHttpEvent;
    cfg.user_data                = &rx;
    cfg.disable_auto_redirect    = true;
    cfg.keep_alive_enable        = false;
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    if (!client) return false;
    SetPowerHeaders(client, false);
    const esp_err_t err = esp_http_client_perform(client);
    const int status    = esp_http_client_get_status_code(client);
    esp_http_client_cleanup(client);
    if (!rx.got.empty()) PowerReportGot(rx.got.c_str());
    return err == ESP_OK && status == 200;
}

#else  // !DELL_BRAIN_ASSISTANT

bool DellBrainSubmit(uint32_t, const std::string&) { return false; }
bool DellBrainHealth(int) { return false; }
bool DellBrainEarsEnabled() { return false; }

#endif  // DELL_BRAIN_ASSISTANT

#if DELL_BRAIN_POWER_LOG
bool StackchanPmicDiag(int* vbus_mv, int* vbat_mv, int* vsys_mv, int* raw7, bool raw);  // stackchan.cc
void StackchanPowerState(int* percent, int* external);                                 // stackchan.cc
int StackchanUsbPower();                                                               // stackchan.cc

// Every 2 s: battery level, charging, and the AXP2101 voltages with the minimum seen in between (sampled every
// 200 ms, so a short dip at the wake word still shows). A line is printed at once when VBUS < 4.2 V or VSYS < 3.7 V (the PMIC holds VBUS at about 4.4 V on a weak charger: that is normal, not a dip).
// The first line also carries the PMIC power-on/off source and IRQ registers (they survive a CPU reset).
static void PowerLogTask(void*)
{
    bool first = true;
    int vbus_min = 99999, vsys_min = 99999, vbat_min = 99999;
    int64_t last_print_ms = 0;
    int last_level = -1;
    bool last_chg = false;
    for (;;) {
        int vbus = -1, vbat = -1, vsys = -1, raw[7] = {-1, -1, -1, -1, -1, -1, -1};
        const bool ok = StackchanPmicDiag(&vbus, &vbat, &vsys, raw, first);
        if (ok) {
            if (vbus >= 0 && vbus < vbus_min) vbus_min = vbus;
            if (vsys >= 0 && vsys < vsys_min) vsys_min = vsys;
            if (vbat >= 0 && vbat < vbat_min) vbat_min = vbat;
        }
        int percent = -1, external = -1;
        StackchanPowerState(&percent, &external);
        PowerReportSample(vbat, vsys, vbus, percent, external);
        const int usb = StackchanUsbPower();
        PowerLiveSample(vbat, vsys, percent, usb);
        const int64_t now_ms = esp_timer_get_time() / 1000;
        const bool dip = ok && ((vbus >= 0 && vbus < 4200) || (vsys >= 0 && vsys < 3700));
        if (first || dip || now_ms - last_print_ms >= 2000) {
            const int level = GetHAL().getBatteryLevel();
            const bool chg  = GetHAL().isBatteryCharging();
            ESP_LOGI("power", "%s batt %d%% chg=%d | vbus=%d (min %d) vsys=%d (min %d) vbat=%d (min %d) mV%s",
                     dip ? "DIP" : "ok", level, (int)chg, vbus, vbus_min, vsys, vsys_min, vbat, vbat_min,
                     (last_level >= 0 && (level < last_level - 1 || chg != last_chg)) ? "  <-- changed" : "");
            if (first) {
                ESP_LOGI("power", "pmic regs: status=%02x %02x  power_on_src=%02x  power_off_src=%02x  irq=%02x %02x %02x"
                                  "  (-1 = read failed)",
                         raw[0] & 0xFF, raw[1] & 0xFF, raw[2] & 0xFF, raw[3] & 0xFF, raw[4] & 0xFF, raw[5] & 0xFF,
                         raw[6] & 0xFF);
                first = false;
            }
            last_level = level;
            last_chg = chg;
            last_print_ms = now_ms;
            vbus_min = vsys_min = vbat_min = 99999;
        }
#if RAM_REPORT
        // Diagnostic: where the internal RAM goes; 60 s after boot, then every 5 minutes.
        static int64_t next_ram_report_ms = 60000;
        if (now_ms >= next_ram_report_ms) {
            RamReportFull(next_ram_report_ms == 60000 ? "60 s after boot" : "every 5 minutes");
            next_ram_report_ms = now_ms + 300000;
        }
#endif
        LoadControlPause(usb, percent);  // 200 ms; on battery it measures the current and keeps the load low
    }
}
#endif

void DellBrainStart()
{
#if DELL_BRAIN_POWER_LOG
    PowerLiveStart();
    xTaskCreate(PowerLogTask, "power_log", 4096, nullptr, 1, nullptr);
#endif
#if DELL_BRAIN_ASSISTANT
    g_queue = xQueueCreate(1, sizeof(Job*));
    // Priority 1: below the touch / PMIC / Env-sensor tasks. 8 KB: cJSON, std::string, HTTP client.
    xTaskCreate(AssistantTask, "dell_brain", 8192, nullptr, 1, nullptr);
#endif
    DellBrainStartBootTest();
}

#if DELL_BRAIN_BOOT_TEST

#if DELL_BRAIN_PS_EXPERIMENT
// Same call, Wi-Fi power save ON (modem sleep) vs OFF, alternating, to see where the extra time goes.
// "What time is it?" is answered by the server's code in about 0 ms, so its time is transport only.
static void RunPowerSaveExperiment(const DellFacts& facts)
{
    struct Mode {
        wifi_ps_type_t ps;
        const char* name;
    };
    const Mode kModes[] = {{WIFI_PS_MIN_MODEM, "PS_ON"}, {WIFI_PS_NONE, "PS_OFF"},
                           {WIFI_PS_MIN_MODEM, "PS_ON"}, {WIFI_PS_NONE, "PS_OFF"}};
    constexpr int kCalls = 5;
    int block = 0;
    for (const Mode& m : kModes) {
        block++;
        esp_wifi_set_ps(m.ps);
        vTaskDelay(pdMS_TO_TICKS(2000));
        wifi_ap_record_t ap = {};
        esp_wifi_sta_get_ap_info(&ap);
        ESP_LOGI(TAG, "==== block %d: %s, RSSI %d dBm, %d time questions + 1 model question ====", block, m.name,
                 (int)ap.rssi, kCalls);
        long sum_total = 0, sum_conn = 0, sum_first = 0;
        int n_ok = 0, min_total = 100000, max_total = 0;
        for (int i = 1; i <= kCalls; i++) {
            std::string a;
            const DellBrainResult r = DellBrainAsk(facts, "What time is it?", a, 5000);
            ESP_LOGI(TAG, "%s #%d %s total=%d connect=%d sent=%d first_data=%d ms", m.name, i, r.ok ? "ok" : "FAIL",
                     r.total_ms, r.connect_ms, r.sent_ms, r.first_data_ms);
            if (r.ok) {
                n_ok++;
                sum_total += r.total_ms;
                sum_conn += r.connect_ms;
                sum_first += r.first_data_ms;
                if (r.total_ms < min_total) min_total = r.total_ms;
                if (r.total_ms > max_total) max_total = r.total_ms;
            }
            vTaskDelay(pdMS_TO_TICKS(3000));
        }
        if (n_ok > 0) {
            ESP_LOGI(TAG, "SUMMARY block %d %s: ok=%d/%d avg total=%ld connect=%ld first_data=%ld min=%d max=%d ms",
                     block, m.name, n_ok, kCalls, sum_total / n_ok, sum_conn / n_ok, sum_first / n_ok, min_total,
                     max_total);
        } else {
            ESP_LOGW(TAG, "SUMMARY block %d %s: all %d calls failed", block, m.name, kCalls);
        }
        std::string a;
        const DellBrainResult r = DellBrainAsk(facts, "How is the air in here?", a, 5000);
        ESP_LOGI(TAG, "%s model question %s total=%d connect=%d sent=%d first_data=%d ms answer=\"%s\"", m.name,
                 r.ok ? "ok" : "FAIL", r.total_ms, r.connect_ms, r.sent_ms, r.first_data_ms, a.c_str());
        vTaskDelay(pdMS_TO_TICKS(3000));
    }
    esp_wifi_set_ps(WIFI_PS_MIN_MODEM);  // back to the default
    ESP_LOGI(TAG, "power save experiment finished, power save restored to ON");
}
#endif

static void BootTestTask(void*)
{
    LogHeap("before wifi");
    const int64_t t0 = esp_timer_get_time();
    const bool up    = EnsureWifi(30000);
    ESP_LOGI(TAG, "Wi-Fi %s after %ld ms", up ? "UP" : "NOT connected",
             (long)((esp_timer_get_time() - t0) / 1000));
    LogHeap("after wifi");
    if (!up) {
        ESP_LOGW(TAG, "stage 1 test skipped: no Wi-Fi (check saved credentials / signal)");
        const bool queued = GetHAL().speakViaOfflineAgent("I cannot reach the server.");
        ESP_LOGI(TAG, "speech %s: I cannot reach the server.", queued ? "queued" : "NOT queued");
        vTaskDelete(nullptr);
        return;
    }
    wifi_ap_record_t ap = {};
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) ESP_LOGI(TAG, "RSSI %d dBm", (int)ap.rssi);

    vTaskDelay(pdMS_TO_TICKS(2000));  // let the link settle

    // Fixed test data, same kind of facts ask_becky.ps1 sends.
    DellFacts facts;
    facts.town          = "Recklinghausen";
    facts.country       = "Germany";
    facts.temperature_c = 21.0f;
    facts.humidity_pct  = 45.0f;
    facts.co2_ppm       = 450.0f;
    facts.altitude_m    = 190.0f;
    facts.lat           = 51.5800;
    facts.lon           = 7.0600;
    const std::string question = "How is the air in here?";

    ESP_LOGI(TAG, "POST %s question=\"%s\"", DELL_BRAIN_URL, question.c_str());
    std::string answer;
    const DellBrainResult r = DellBrainAsk(facts, question, answer, 5000);
    if (r.ok) {
        ESP_LOGI(TAG, "RESULT OK http=%d total=%d connect=%d sent=%d first_data=%d ms answer=\"%s\"", r.http_status,
                 r.total_ms, r.connect_ms, r.sent_ms, r.first_data_ms, answer.c_str());
    } else {
        ESP_LOGW(TAG, "RESULT FAILED http=%d total=%d ms error=%s body=\"%s\"", r.http_status, r.total_ms,
                 r.error.c_str(), answer.c_str());
    }
    LogHeap("after request");

    // Stage 2: speak the answer (or the failure sentence) through melotts.
    {
        const std::string to_speak = r.ok ? answer : std::string("I cannot reach the server.");
        const bool queued          = GetHAL().speakViaOfflineAgent(to_speak);
        ESP_LOGI(TAG, "speech %s: %s", queued ? "queued" : "NOT queued", to_speak.c_str());
    }
#if DELL_BRAIN_PS_EXPERIMENT
    RunPowerSaveExperiment(facts);
#endif
    vTaskDelete(nullptr);
}

#if DELL_BRAIN_SPEAK_ONLY_TEST
static void SpeakOnlyTask(void*)
{
    vTaskDelay(pdMS_TO_TICKS(3000));
    const bool queued = GetHAL().speakViaOfflineAgent("This is a speech test. The Wi-Fi is not used.");
    ESP_LOGI(TAG, "speak-only test: speech %s", queued ? "queued" : "NOT queued");
    vTaskDelete(nullptr);
}
#endif

void DellBrainStartBootTest()
{
    // Priority 1: below the touch / PMIC / Env-sensor tasks (priority 3 starved them earlier).
#if DELL_BRAIN_SPEAK_ONLY_TEST
    ESP_LOGW(TAG, "SPEAK-ONLY TEST: no Wi-Fi, no Dell request");
    xTaskCreate(SpeakOnlyTask, "dell_speak_test", 4096, nullptr, 1, nullptr);
#else
    xTaskCreate(BootTestTask, "dell_brain_test", 8192, nullptr, 1, nullptr);
#endif
}

#else

void DellBrainStartBootTest() {}

#endif  // DELL_BRAIN_BOOT_TEST
