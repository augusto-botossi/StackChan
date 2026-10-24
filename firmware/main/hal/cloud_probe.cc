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
#include "mbedtls/ecdsa.h"
#include "mbedtls/ecdh.h"
#include "mbedtls/ecp.h"
#include "mbedtls/entropy.h"
#include "mbedtls/ctr_drbg.h"
#include "mbedtls/gcm.h"
#include "mbedtls/sha256.h"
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

static bool ProbeOnce(int n, bool tls, bool bulk = false, int timeout_ms = 10000)
{
    static const char* body =
        R"({"system_instruction":{"parts":[{"text":"You are Becky, a small desk robot. Answer in one or two short spoken sentences."}]},)"
        R"("contents":[{"role":"user","parts":[{"text":"What is the capital of Portugal?"}]}],)"
        R"("generationConfig":{"temperature":0.6,"maxOutputTokens":300}})";

    s_len = 0; s_buf[0] = 0; s_t_connected = 0; s_t_first_data = 0;
    esp_http_client_config_t cfg = {};
    if (tls) {
        cfg.url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent";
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
    cfg.timeout_ms = timeout_ms;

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
    if (tls && status != 200 && s_len > 0) ESP_LOGW(TAG, "error body: %.300s", s_buf);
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

// Set to 1: no Wi-Fi, no network. Runs TLS-style crypto in timed bursts, so touch / PMIC / BSEC
// warnings can be matched against burst start/end lines. 0: the original Wi-Fi/TLS probe.
#define CRYPTO_ONLY_TEST 0

#if CRYPTO_ONLY_TEST
static mbedtls_ctr_drbg_context s_drbg;
static mbedtls_entropy_context s_entropy;

// One "handshake-like" unit: ECDSA verify (certificate chain), ECDH (key exchange), hash + AES-GCM (records).
static void CryptoUnit(mbedtls_ecp_group_id gid, const unsigned char* hash, const unsigned char* sig, size_t slen,
                       mbedtls_ecdsa_context* key)
{
    mbedtls_ecdsa_read_signature(key, hash, 32, sig, slen);

    mbedtls_ecdh_context ecdh;
    mbedtls_ecdh_init(&ecdh);
    unsigned char buf[200], shared[80];
    size_t olen = 0;
    if (mbedtls_ecdh_setup(&ecdh, gid) == 0 &&
        mbedtls_ecdh_make_public(&ecdh, &olen, buf, sizeof(buf), mbedtls_ctr_drbg_random, &s_drbg) == 0) {
        mbedtls_ecdh_read_public(&ecdh, buf, olen);
        mbedtls_ecdh_calc_secret(&ecdh, &olen, shared, sizeof(shared), mbedtls_ctr_drbg_random, &s_drbg);
    }
    mbedtls_ecdh_free(&ecdh);
}

static void CryptoBursts(const char* name, mbedtls_ecp_group_id gid, int seconds)
{
    mbedtls_ecdsa_context key;
    mbedtls_ecdsa_init(&key);
    if (mbedtls_ecdsa_genkey(&key, gid, mbedtls_ctr_drbg_random, &s_drbg) != 0) {
        ESP_LOGE(TAG, "genkey failed for %s", name);
        return;
    }
    unsigned char hash[32], sig[200];
    size_t slen = 0;
    memset(hash, 0x5a, sizeof(hash));
    mbedtls_ecdsa_write_signature(&key, MBEDTLS_MD_SHA256, hash, 32, sig, sizeof(sig), &slen,
                                  mbedtls_ctr_drbg_random, &s_drbg);

    static unsigned char data[2048], out[2048], tag[16];
    mbedtls_gcm_context gcm;
    mbedtls_gcm_init(&gcm);
    unsigned char k[16] = {1}, iv[12] = {2};
    mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, k, 128);

    s_phase = name;
    ESP_LOGI(TAG, "BURST START %s for %d s (continuous crypto, no network)", name, seconds);
    int64_t t_end = esp_timer_get_time() + (int64_t)seconds * 1000000;
    int units = 0;
    while (esp_timer_get_time() < t_end) {
        CryptoUnit(gid, hash, sig, slen, &key);
        unsigned char h[32];
        mbedtls_sha256(data, sizeof(data), h, 0);
        mbedtls_gcm_crypt_and_tag(&gcm, MBEDTLS_GCM_ENCRYPT, sizeof(data), iv, sizeof(iv), nullptr, 0, data, out,
                                  sizeof(tag), tag);
        units++;
    }
    ESP_LOGI(TAG, "BURST END   %s: %d handshake-like units", name, units);
    mbedtls_gcm_free(&gcm);
    mbedtls_ecdsa_free(&key);
}

static void CryptoTask(void*)
{
    mbedtls_entropy_init(&s_entropy);
    mbedtls_ctr_drbg_init(&s_drbg);
    mbedtls_ctr_drbg_seed(&s_drbg, mbedtls_entropy_func, &s_entropy, nullptr, 0);
    LogHeap("crypto test start");

    xTaskCreatePinnedToCore(MonitorTask, "lag_mon0", 3072, nullptr, 5, nullptr, 0);
    xTaskCreatePinnedToCore(MonitorTask, "lag_mon1", 3072, nullptr, 5, nullptr, 1);

    s_phase = "idle";
    ESP_LOGI(TAG, "==== CRYPTO TEST: 15 s idle baseline (Wi-Fi OFF) ====");
    vTaskDelay(pdMS_TO_TICKS(15000));

    for (int round = 1; round <= 3; round++) {
        ESP_LOGI(TAG, "==== round %d ====", round);
        CryptoBursts("P256", MBEDTLS_ECP_DP_SECP256R1, 20);
        vTaskDelay(pdMS_TO_TICKS(5000));
        CryptoBursts("P384", MBEDTLS_ECP_DP_SECP384R1, 20);
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
    s_phase = "done";
    s_monitor_run = false;
    ESP_LOGI(TAG, "crypto test finished");
    vTaskDelete(nullptr);
}
#endif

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

    // Alternate blocks: Wi-Fi power save ON (default) vs OFF, 5 calls each, 4 s timeout + one retry.
    for (int round = 1; round <= 2; round++) {
        for (int ps_off = 0; ps_off <= 1; ps_off++) {
            esp_wifi_set_ps(ps_off ? WIFI_PS_NONE : WIFI_PS_MIN_MODEM);
            s_phase = ps_off ? "G_ps_off" : "B_ps_on";
            wifi_ap_record_t ap = {};
            esp_wifi_sta_get_ap_info(&ap);
            ESP_LOGI(TAG, "==== BLOCK round %d: Wi-Fi power save %s, RSSI %d, 5 TLS calls (4 s timeout + 1 retry) ====",
                     round, ps_off ? "OFF" : "ON", (int)ap.rssi);
            vTaskDelay(pdMS_TO_TICKS(2000));
            for (int i = 1; i <= 5; i++) {
                int64_t t0 = esp_timer_get_time();
                bool ok = ProbeOnce(i, true, false, 4000);
                int attempts = 1;
                if (!ok) { ok = ProbeOnce(i, true, false, 4000); attempts = 2; }
                ESP_LOGI(TAG, "RESULT %s round %d call %d: %s after %d attempt(s), %ld ms total",
                         s_phase, round, i, ok ? "OK" : "FAILED", attempts, (long)((esp_timer_get_time() - t0) / 1000));
                vTaskDelay(pdMS_TO_TICKS(6000));
            }
        }
    }
    esp_wifi_set_ps(WIFI_PS_MIN_MODEM);

    s_phase = "done";
    s_monitor_run = false;
    ESP_LOGI(TAG, "probe finished");
    vTaskDelete(nullptr);
}

void CloudProbeStart()
{
#if CRYPTO_ONLY_TEST
    xTaskCreate(CryptoTask, "crypto_test", 8192, nullptr, 1, nullptr);  // prio 1: below env sensor task (2)
    return;
#endif
    xTaskCreate(ProbeTask, "cloud_probe", 8192, nullptr, 1, nullptr);  // prio 1: below sensor tasks (2)
}
