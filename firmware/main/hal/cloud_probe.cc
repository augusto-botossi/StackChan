// Feasibility + stall investigation probe (throwaway). Runs in phases and logs scheduler lag
// per core, so the I2C/Env-sensor stalls can be attributed:
//   A  Wi-Fi connected, idle                     -> baseline
//   B  TLS calls from an unpinned task            -> current behaviour
//   C  TLS calls from a task pinned to core 1     -> does moving the handshake away from core 0 help?
//   D  plain HTTP GETs (no TLS)                   -> Wi-Fi traffic without handshake crypto
#include <cstring>
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/hal.h"
#include "secrets.h"

static const char* TAG = "cloud_probe";
static char s_buf[4096];
static size_t s_len;
static int64_t s_t_connected, s_t_first_data;
static const char* volatile s_phase = "boot";
static volatile bool s_monitor_run = true;

static void LogHeap(const char* when)
{
    ESP_LOGI(TAG, "%-22s internal free=%u largest=%u min_ever=%u | psram free=%u", when,
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
}

// Wakes every 10 ms and reports when it was late: direct evidence of scheduler starvation.
static void MonitorTask(void*)
{
    const int core = xPortGetCoreID();
    int64_t last = esp_timer_get_time();
    while (s_monitor_run) {
        vTaskDelay(pdMS_TO_TICKS(10));
        int64_t now = esp_timer_get_time();
        long dt = (long)((now - last) / 1000);
        last = now;
        if (dt > 50) {
            ESP_LOGW(TAG, "LAG core=%d dt=%ld ms phase=%s", core, dt, s_phase);
        }
    }
    vTaskDelete(nullptr);
}

static esp_err_t OnEvent(esp_http_client_event_t* e)
{
    if (e->event_id == HTTP_EVENT_ON_CONNECTED) s_t_connected = esp_timer_get_time();
    if (e->event_id == HTTP_EVENT_ON_DATA) {
        if (!s_t_first_data) s_t_first_data = esp_timer_get_time();
        if (s_len + e->data_len < sizeof(s_buf) - 1) {
            memcpy(s_buf + s_len, e->data, e->data_len);
            s_len += e->data_len;
            s_buf[s_len] = 0;
        }
    }
    return ESP_OK;
}

static bool ProbeOnce(int n, bool tls, bool bulk = false)
{
    static const char* body =
        R"({"system_instruction":{"parts":[{"text":"You are Becky, a small desk robot. Answer in one or two short spoken sentences."}]},)"
        R"("contents":[{"role":"user","parts":[{"text":"What is the capital of Portugal?"}]}],)"
        R"("generationConfig":{"temperature":0.6,"maxOutputTokens":300}})";

    s_len = 0; s_buf[0] = 0; s_t_connected = 0; s_t_first_data = 0;
    esp_http_client_config_t cfg = {};
    if (tls) {
        cfg.url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent";
        cfg.method = HTTP_METHOD_POST;
        cfg.crt_bundle_attach = esp_crt_bundle_attach;
    } else if (bulk) {
        cfg.url = "http://deb.debian.org/debian/ls-lR.gz";   // plain HTTP (CDN), we only read the first 300 KB
        cfg.method = HTTP_METHOD_GET;
    } else {
        cfg.url = "http://connectivitycheck.gstatic.com/generate_204";
        cfg.method = HTTP_METHOD_GET;
    }
    cfg.event_handler = OnEvent;
    cfg.timeout_ms = 10000;

    ESP_LOGI(TAG, "---- run %d phase=%s core=%d ----", n, s_phase, xPortGetCoreID());
    LogHeap("before");
    int64_t t0 = esp_timer_get_time();
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!tls && bulk) {
        esp_http_client_set_header(c, "Range", "bytes=0-299999");
    }
    if (tls) {
        esp_http_client_set_header(c, "Content-Type", "application/json");
        esp_http_client_set_header(c, "x-goog-api-key", GEMINI_KEY);
        esp_http_client_set_post_field(c, body, strlen(body));
    }
    esp_err_t err = esp_http_client_perform(c);
    int status = esp_http_client_get_status_code(c);
    int64_t t1 = esp_timer_get_time();
    LogHeap("after perform");
    esp_http_client_cleanup(c);
    LogHeap("after cleanup");
    ESP_LOGI(TAG, "err=%s status=%d connect=%ld ms first_data=%ld ms total=%ld ms bytes=%u",
             esp_err_to_name(err), status,
             s_t_connected ? (long)((s_t_connected - t0) / 1000) : -1,
             s_t_first_data ? (long)((s_t_first_data - t0) / 1000) : -1,
             (long)((t1 - t0) / 1000), (unsigned)s_len);
    if (tls) ESP_LOGI(TAG, "reply: %.120s", s_buf);
    const bool ok = (err == ESP_OK) && (!tls || status == 200);
    if (!ok) {
        ESP_LOGW(TAG, "FALLBACK after %ld ms: \"I can't reach the assistant right now.\"",
                 (long)((t1 - t0) / 1000));
    }
    return ok;
}

struct PinArg {
    int n;
    bool tls;
    TaskHandle_t waiter;
};

static void PinnedTask(void* a)
{
    PinArg* p = (PinArg*)a;
    ProbeOnce(p->n, p->tls);
    xTaskNotifyGive(p->waiter);
    vTaskDelete(nullptr);
}

static void RunPinned(int n, bool tls)
{
    PinArg arg{n, tls, xTaskGetCurrentTaskHandle()};
    xTaskCreatePinnedToCore(PinnedTask, "probe_pin", 8192, &arg, 3, nullptr, 1);
    ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(30000));
}

static void ProbeTask(void*)
{
    LogHeap("before wifi");
    GetHAL().startNetwork([](std::string_view msg) { ESP_LOGI(TAG, "net: %.*s", (int)msg.size(), msg.data()); });
    LogHeap("after wifi");

    xTaskCreatePinnedToCore(MonitorTask, "lag_mon0", 3072, nullptr, 5, nullptr, 0);
    xTaskCreatePinnedToCore(MonitorTask, "lag_mon1", 3072, nullptr, 5, nullptr, 1);

    s_phase = "A_idle";
    ESP_LOGI(TAG, "==== PHASE A: Wi-Fi idle for 15 s ====");
    vTaskDelay(pdMS_TO_TICKS(15000));

    s_phase = "B_tls_unpinned";
    ESP_LOGI(TAG, "==== PHASE B: 10 TLS calls, unpinned task ====");
    for (int i = 1; i <= 10; i++) { ProbeOnce(i, true); vTaskDelay(pdMS_TO_TICKS(6000)); }

    s_phase = "E_http_bulk_no_tls";
    ESP_LOGI(TAG, "==== PHASE E: 10 plain HTTP downloads of 300 KB (sustained radio traffic, no TLS) ====");
    int bulk_fail = 0;
    for (int i = 1; i <= 10; i++) {
        bulk_fail = ProbeOnce(i, false, true) ? 0 : bulk_fail + 1;
        if (bulk_fail >= 3) {
            ESP_LOGW(TAG, "phase E: 3 failures in a row, skipping the rest (endpoint unreachable?)");
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(6000));
    }

    int8_t orig_tx = 0;
    esp_wifi_get_max_tx_power(&orig_tx);
    wifi_ap_record_t ap = {};
    esp_wifi_sta_get_ap_info(&ap);
    ESP_LOGI(TAG, "Wi-Fi max TX power was %d (0.25 dBm units), RSSI %d", (int)orig_tx, (int)ap.rssi);
    esp_wifi_set_max_tx_power(44);   // about 11 dBm
    s_phase = "F_tls_low_txpower";
    ESP_LOGI(TAG, "==== PHASE F: 10 TLS calls with Wi-Fi TX power lowered to 44 (about 11 dBm) ====");
    for (int i = 1; i <= 10; i++) { ProbeOnce(i, true); vTaskDelay(pdMS_TO_TICKS(6000)); }
    esp_wifi_set_max_tx_power(orig_tx);

    s_phase = "done";
    s_monitor_run = false;
    ESP_LOGI(TAG, "probe finished");
    vTaskDelete(nullptr);
}

void CloudProbeStart()
{
    xTaskCreate(ProbeTask, "cloud_probe", 8192, nullptr, 3, nullptr);
}
