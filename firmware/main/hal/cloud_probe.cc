// Feasibility probe: Wi-Fi + HTTPS call to Gemini inside the full Becky firmware.
// Logs heap before/after each call, timing, and the reply. Throwaway code.
#include <cstring>
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/hal.h"
#include "secrets.h"

static const char* TAG = "cloud_probe";
static char s_buf[4096];
static size_t s_len;
static int64_t s_t_connected, s_t_first_data;

static void LogHeap(const char* when)
{
    ESP_LOGI(TAG, "%-22s internal free=%u largest=%u min_ever=%u | psram free=%u", when,
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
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

static void ProbeOnce(int n)
{
    static const char* body =
        R"({"system_instruction":{"parts":[{"text":"You are Becky, a small desk robot. Answer in one or two short spoken sentences."}]},)"
        R"("contents":[{"role":"user","parts":[{"text":"What is the capital of Portugal?"}]}],)"
        R"("generationConfig":{"temperature":0.6,"maxOutputTokens":300}})";

    s_len = 0; s_buf[0] = 0; s_t_connected = 0; s_t_first_data = 0;
    esp_http_client_config_t cfg = {};
    cfg.url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent";
    cfg.method = HTTP_METHOD_POST;
    cfg.event_handler = OnEvent;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.timeout_ms = 10000;

    ESP_LOGI(TAG, "---- run %d ----", n);
    LogHeap("before");
    int64_t t0 = esp_timer_get_time();
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    esp_http_client_set_header(c, "Content-Type", "application/json");
    esp_http_client_set_header(c, "x-goog-api-key", GEMINI_KEY);
    esp_http_client_set_post_field(c, body, strlen(body));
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
    ESP_LOGI(TAG, "reply: %.200s", s_buf);
    if (err != ESP_OK || status != 200) {
        // Cloud mode would speak this fixed sentence (never the model).
        ESP_LOGW(TAG, "FALLBACK after %ld ms: \"I can't reach the assistant right now.\"",
                 (long)((t1 - t0) / 1000));
    }
}

static void ProbeTask(void*)
{
    LogHeap("before wifi");
    GetHAL().startNetwork([](std::string_view msg) { ESP_LOGI(TAG, "net: %.*s", (int)msg.size(), msg.data()); });
    LogHeap("after wifi");
    // Loss test: 30 runs, 6 s apart (about 3 minutes). Switch the router or hotspot OFF
    // somewhere in the middle, wait a few runs, then switch it ON again.
    for (int i = 1; i <= 30; i++) {
        ProbeOnce(i);
        vTaskDelay(pdMS_TO_TICKS(6000));
    }
    ESP_LOGI(TAG, "probe finished");
    vTaskDelete(nullptr);
}

void CloudProbeStart()
{
    xTaskCreate(ProbeTask, "cloud_probe", 8192, nullptr, 3, nullptr);
}
