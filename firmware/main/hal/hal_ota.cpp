/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
// Becky: firmware updates come from the tower only (tools/wifi-update). The M5Stack / xiaozhi update server is never
// asked here: its firmware would replace this custom one (Dell brain, offline agent, radio).
//
// Everything here runs in the main task. Its stack is in internal RAM, which flash writes and NVS reads need.
#include "hal.h"
#include <mooncake_log.h>
#include <apps/common/loading_page/loading_page.h>
#include <cJSON.h>
#include <esp_app_desc.h>
#include <esp_app_format.h>
#include <esp_heap_caps.h>
#include <esp_http_client.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <psa/crypto.h>
#include <wifi_manager.h>
#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <strings.h>

// The .bin is always fetched from the same folder as the manifest, so the manifest cannot send us to another host.
#ifndef TOWER_UPDATE_MANIFEST_URL
#define TOWER_UPDATE_MANIFEST_URL "http://192.168.50.100:8096/manifest.json"
#endif

#ifndef TOWER_UPDATE_HTTP_TIMEOUT_MS
#define TOWER_UPDATE_HTTP_TIMEOUT_MS 10000  // per socket operation
#endif

#ifndef TOWER_UPDATE_DOWNLOAD_LIMIT_MS
#define TOWER_UPDATE_DOWNLOAD_LIMIT_MS 600000  // the whole download
#endif

// After a stall or a lost connection the download continues where it stopped, at most this often without real progress.
#ifndef TOWER_UPDATE_MAX_RESUMES
#define TOWER_UPDATE_MAX_RESUMES 5
#endif

// How long one of these attempts waits for Wi-Fi to come back.
#ifndef TOWER_UPDATE_WIFI_WAIT_MS
#define TOWER_UPDATE_WIFI_WAIT_MS 30000
#endif

// First start of a new version: Wi-Fi and the tower must answer within this time, or the old version comes back.
#ifndef TOWER_UPDATE_CHECK_LIMIT_MS
#define TOWER_UPDATE_CHECK_LIMIT_MS 180000
#endif

// Backstop for a new version that hangs, start-up included. Must be longer than the check above.
#ifndef TOWER_UPDATE_GUARD_MS
#define TOWER_UPDATE_GUARD_MS 240000
#endif

static const std::string_view _tag = "HAL-OTA";

namespace {

constexpr size_t kMaxManifestBytes = 2048;
constexpr size_t kChunkBytes       = 4096;
constexpr size_t kProgressBytes    = 16 * kChunkBytes;  // "real progress": the resume counter starts again
constexpr size_t kAppDescOffset    = sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t);

struct Manifest {
    std::string file;
    std::string sha256;     // of the whole file, signature included
    std::string elfSha256;  // build ID: PROJECT_VER is the same in every build
    std::string built;
    size_t size = 0;
};

struct HttpCloser {
    void operator()(esp_http_client_handle_t client) const
    {
        esp_http_client_cleanup(client);  // also closes the connection
    }
};
using HttpClient = std::unique_ptr<esp_http_client, HttpCloser>;

int64_t now_ms()
{
    return esp_timer_get_time() / 1000;
}

std::string to_hex(const uint8_t* data, size_t len)
{
    static const char* digits = "0123456789abcdef";
    std::string out;
    out.reserve(len * 2);
    for (size_t i = 0; i < len; i++) {
        out += digits[data[i] >> 4];
        out += digits[data[i] & 15];
    }
    return out;
}

bool is_sha256_hex(const std::string& s)
{
    return s.size() == 64 && std::all_of(s.begin(), s.end(), [](unsigned char c) {
               return std::isdigit(c) || (c >= 'a' && c <= 'f');
           });
}

// A plain file name: no folder, no host, no query.
bool is_safe_bin_name(const std::string& s)
{
    return s.size() > 4 && s.size() <= 96 && s.front() != '.' && s.ends_with(".bin") &&
           std::all_of(s.begin(), s.end(),
                       [](unsigned char c) { return std::isalnum(c) || c == '.' || c == '-' || c == '_'; });
}

esp_err_t keep_content_range(esp_http_client_event_t* event)
{
    if (event->event_id == HTTP_EVENT_ON_HEADER && event->user_data &&
        strcasecmp(event->header_key, "Content-Range") == 0) {
        *static_cast<std::string*>(event->user_data) = event->header_value;
    }
    return ESP_OK;
}

// Opens a GET request and reads the headers. Null unless the answer is HTTP 200 with a Content-Length, or, from an
// offset, HTTP 206. status is 0 when there was no answer.
HttpClient http_get(const std::string& url, int64_t& contentLength, int& status, size_t offset = 0,
                    std::string* contentRange = nullptr)
{
    status                       = 0;
    esp_http_client_config_t cfg = {};
    cfg.url                      = url.c_str();
    cfg.timeout_ms               = TOWER_UPDATE_HTTP_TIMEOUT_MS;
    cfg.disable_auto_redirect    = true;
    cfg.event_handler            = keep_content_range;
    cfg.user_data                = contentRange;

    HttpClient client(esp_http_client_init(&cfg));
    if (!client) {
        return nullptr;
    }
    if (offset > 0) {
        esp_http_client_set_header(client.get(), "Range", fmt::format("bytes={}-", offset).c_str());
    }
    const esp_err_t err = esp_http_client_open(client.get(), 0);
    if (err != ESP_OK) {
        mclog::tagError(_tag, "cannot open {}: {}", url, esp_err_to_name(err));
        return nullptr;
    }
    contentLength = esp_http_client_fetch_headers(client.get());
    if (contentLength >= 0) {
        status = esp_http_client_get_status_code(client.get());
    }
    if (status != (offset > 0 ? 206 : 200) || contentLength <= 0) {
        mclog::tagError(_tag, "bad answer for {}: HTTP {}, length {}", url, status, contentLength);
        return nullptr;
    }
    return client;
}

// Reads exactly len bytes, or fails at the deadline.
bool http_read_exact(esp_http_client_handle_t client, char* buffer, size_t len, int64_t deadlineMs)
{
    size_t done = 0;
    while (done < len) {
        if (now_ms() >= deadlineMs) {
            mclog::tagError(_tag, "download took too long");
            return false;
        }
        const int n = esp_http_client_read(client, buffer + done, len - done);
        if (n <= 0) {
            mclog::tagError(_tag, "connection lost or stalled ({})", n);
            return false;
        }
        done += n;
    }
    return true;
}

bool fetch_manifest(Manifest& manifest)
{
    int64_t length = 0;
    int status     = 0;
    HttpClient client(http_get(TOWER_UPDATE_MANIFEST_URL, length, status));
    if (!client || length > static_cast<int64_t>(kMaxManifestBytes)) {
        return false;
    }
    std::string body(length, '\0');
    if (!http_read_exact(client.get(), body.data(), body.size(), now_ms() + 2 * TOWER_UPDATE_HTTP_TIMEOUT_MS)) {
        return false;
    }

    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> root(cJSON_ParseWithLength(body.data(), body.size()), cJSON_Delete);
    auto text = [&](const char* key) -> std::string {
        const cJSON* item = cJSON_GetObjectItemCaseSensitive(root.get(), key);
        return cJSON_IsString(item) ? item->valuestring : "";
    };
    const cJSON* size  = cJSON_GetObjectItemCaseSensitive(root.get(), "size");
    manifest.file      = text("file");
    manifest.sha256    = text("sha256");
    manifest.elfSha256 = text("elf_sha256");
    manifest.built     = text("built").substr(0, 32);
    if (cJSON_IsNumber(size) && size->valuedouble > 0 && size->valuedouble < 0x1000000) {
        manifest.size = static_cast<size_t>(size->valuedouble);
    }

    if (text("project") != esp_app_get_description()->project_name || !is_safe_bin_name(manifest.file) ||
        !is_sha256_hex(manifest.sha256) || !is_sha256_hex(manifest.elfSha256) || manifest.size == 0) {
        mclog::tagError(_tag, "the manifest is not valid");
        return false;
    }
    return true;
}

// Aborts the hash and the OTA write unless they were finished.
struct UpdateSession {
    esp_ota_handle_t ota      = 0;
    psa_hash_operation_t hash = PSA_HASH_OPERATION_INIT;

    ~UpdateSession()
    {
        if (ota) {
            esp_ota_abort(ota);
        }
        psa_hash_abort(&hash);
    }
};

// Wi-Fi power saving off while this exists: with it on, the tower had to resend about 19% of a download.
class WifiFullPower {
public:
    WifiFullPower()
    {
        _changed = esp_wifi_get_ps(&_previous) == ESP_OK && esp_wifi_set_ps(WIFI_PS_NONE) == ESP_OK;
    }
    ~WifiFullPower()
    {
        if (_changed) {
            esp_wifi_set_ps(_previous);
        }
    }
    WifiFullPower(const WifiFullPower&)            = delete;
    WifiFullPower& operator=(const WifiFullPower&) = delete;

private:
    wifi_ps_type_t _previous = WIFI_PS_MIN_MODEM;
    bool _changed            = false;
};

enum class OpenResult { Ok, Retry, Fatal };

// Opens the image at offset. Retry means that there was no answer; any wrong answer is final, so that no byte can end
// up in the wrong place.
OpenResult open_image(const Manifest& manifest, size_t offset, HttpClient& client)
{
    const std::string manifest_url = TOWER_UPDATE_MANIFEST_URL;
    const std::string url          = manifest_url.substr(0, manifest_url.rfind('/') + 1) + manifest.file;
    int64_t length                 = 0;
    int status                     = 0;
    std::string range;
    client = http_get(url, length, status, offset, &range);
    if (!client) {
        return status == 0 ? OpenResult::Retry : OpenResult::Fatal;
    }
    if (length != static_cast<int64_t>(manifest.size - offset) ||
        (offset > 0 && range != fmt::format("bytes {}-{}/{}", offset, manifest.size - 1, manifest.size))) {
        mclog::tagError(_tag, "from {}: length {}, range '{}', the manifest says {} bytes", offset, length, range,
                        manifest.size);
        client.reset();
        return OpenResult::Fatal;
    }
    return OpenResult::Ok;
}

// The Wi-Fi manager reconnects by itself; this only waits for it.
void wait_for_wifi(int64_t deadlineMs)
{
    const int64_t limit = std::min(deadlineMs, now_ms() + TOWER_UPDATE_WIFI_WAIT_MS);
    do {
        GetHAL().delay(1000);
    } while (!WifiManager::GetInstance().IsConnected() && now_ms() < limit);
}

// Downloads into the inactive slot. Returns nullptr when the new version is ready to boot, else the reason. The boot
// partition changes only as the last step, so after any failure the running version stays in use.
const char* install(const Manifest& manifest, const std::function<void(std::string_view)>& onLog)
{
    const esp_partition_t* slot = esp_ota_get_next_update_partition(nullptr);
    if (!slot || manifest.size > slot->size || manifest.size < kAppDescOffset + sizeof(esp_app_desc_t)) {
        return "The file does not fit";
    }

    WifiFullPower full_power;
    std::unique_ptr<char, decltype(&heap_caps_free)> chunk(
        static_cast<char*>(heap_caps_malloc(kChunkBytes, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)), heap_caps_free);
    UpdateSession session;
    if (!chunk || psa_crypto_init() != PSA_SUCCESS || psa_hash_setup(&session.hash, PSA_ALG_SHA_256) != PSA_SUCCESS) {
        return "Not enough memory";
    }

    const int64_t deadline = now_ms() + TOWER_UPDATE_DOWNLOAD_LIMIT_MS;
    int last_progress      = -1;
    HttpClient client;
    bool started       = false;
    int resumes        = 0;
    size_t opened_from = 0;
    for (size_t done = 0; done < manifest.size;) {
        if (!client) {
            if (started) {
                if (++resumes > TOWER_UPDATE_MAX_RESUMES || now_ms() >= deadline) {
                    return "Download failed";
                }
                mclog::tagWarn(_tag, "connection lost at {} bytes, attempt {} to continue", done, resumes);
                onLog("Connection lost, continuing...");
                last_progress = -1;
                wait_for_wifi(deadline);
            }
            started     = true;
            opened_from = done;
            switch (open_image(manifest, done, client)) {
                case OpenResult::Ok:
                    break;
                case OpenResult::Retry:
                    continue;
                case OpenResult::Fatal:
                    return "Download failed";
            }
        }

        const size_t n = std::min(kChunkBytes, manifest.size - done);
        if (!http_read_exact(client.get(), chunk.get(), n, deadline)) {
            // Whatever arrived of this chunk is asked for again: only whole chunks are hashed and written.
            client.reset();
            if (done - opened_from >= kProgressBytes) {
                resumes = 0;
            }
            continue;
        }

        if (done == 0) {
            // Look at the image before the slot is touched.
            esp_app_desc_t desc;
            std::memcpy(&desc, chunk.get() + kAppDescOffset, sizeof(desc));
            if (static_cast<uint8_t>(chunk.get()[0]) != ESP_IMAGE_HEADER_MAGIC ||
                desc.magic_word != ESP_APP_DESC_MAGIC_WORD ||
                std::strncmp(desc.project_name, esp_app_get_description()->project_name, sizeof(desc.project_name)) ||
                to_hex(desc.app_elf_sha256, sizeof(desc.app_elf_sha256)) != manifest.elfSha256) {
                return "This is not StackChan firmware";
            }
            // Erases as it writes, instead of blocking for the whole slot at the start.
            const esp_err_t err = esp_ota_begin(slot, OTA_WITH_SEQUENTIAL_WRITES, &session.ota);
            if (err != ESP_OK) {
                mclog::tagError(_tag, "esp_ota_begin: {}", esp_err_to_name(err));
                return "Cannot write the update";
            }
        }

        if (psa_hash_update(&session.hash, reinterpret_cast<const uint8_t*>(chunk.get()), n) != PSA_SUCCESS) {
            return "Cannot check the update";
        }
        const esp_err_t err = esp_ota_write(session.ota, chunk.get(), n);
        if (err != ESP_OK) {
            mclog::tagError(_tag, "esp_ota_write: {}", esp_err_to_name(err));
            return "Cannot write the update";
        }

        done += n;
        const int progress = static_cast<int>(uint64_t(done) * 100 / manifest.size);
        if (progress != last_progress) {
            last_progress = progress;
            onLog(fmt::format("Downloading: {}%", progress));
        }
    }
    client.reset();

    onLog("Checking the update...");
    uint8_t digest[32];
    size_t digest_len = 0;
    if (psa_hash_finish(&session.hash, digest, sizeof(digest), &digest_len) != PSA_SUCCESS ||
        to_hex(digest, digest_len) != manifest.sha256) {
        mclog::tagError(_tag, "sha256 does not match the manifest");
        return "The file is damaged";
    }

    // Validates the image and, in a signed build, its signature against the key of the running version.
    const esp_ota_handle_t ota = session.ota;
    session.ota                = 0;  // esp_ota_end() frees the handle, also when it fails
    esp_err_t err              = esp_ota_end(ota);
    if (err != ESP_OK) {
        mclog::tagError(_tag, "esp_ota_end: {}", esp_err_to_name(err));
        return "The update was rejected";
    }
    err = esp_ota_set_boot_partition(slot);
    if (err != ESP_OK) {
        mclog::tagError(_tag, "esp_ota_set_boot_partition: {}", esp_err_to_name(err));
        return "The update was rejected";
    }
    return nullptr;
}

// Only an image installed over Wi-Fi is ever pending; one flashed by USB is not.
bool is_pending_verify()
{
    const esp_partition_t* running = esp_ota_get_running_partition();
    esp_ota_img_states_t state;
    return running && esp_ota_get_state_partition(running, &state) == ESP_OK && state == ESP_OTA_IMG_PENDING_VERIFY;
}

}  // namespace

bool Hal::updateFirmware(std::function<void(std::string_view)> onLog, std::function<bool(std::string_view)> onConfirm)
{
    onLog("Asking the tower...");

    Manifest manifest;
    if (!fetch_manifest(manifest)) {
        onLog("The tower has no update or does not answer");
        return false;
    }

    const std::string running = to_hex(esp_app_get_description()->app_elf_sha256, 32);
    mclog::tagInfo(_tag, "running build {}, tower build {} ({} bytes)", running, manifest.elfSha256, manifest.size);
    if (manifest.elfSha256 == running) {
        onLog("Already up to date");
        return true;
    }

    std::string question = fmt::format("New version on the tower\n{}\n{:.1f} MB", manifest.built, manifest.size / 1e6);
    esp_app_desc_t failed;
    const esp_partition_t* invalid = esp_ota_get_last_invalid_partition();
    if (invalid && esp_ota_get_partition_description(invalid, &failed) == ESP_OK &&
        to_hex(failed.app_elf_sha256, 32) == manifest.elfSha256) {
        question += "\nIt failed its check last time!";
    }
    if (!onConfirm(question)) {
        onLog("Update cancelled");
        return true;
    }

    onLog("Starting the download...");
    if (const char* error = install(manifest, onLog)) {
        mclog::tagError(_tag, "update failed: {}", error);
        onLog(fmt::format("{}.\nNothing was changed.", error));
        return false;
    }

    mclog::tagInfo(_tag, "update installed, rebooting");
    onLog("Update installed, restarting...");
    delay(1500);
    reboot();
    return true;
}

void Hal::armPendingFirmwareGuard()
{
    if (!is_pending_verify()) {
        return;
    }
    // A restart while the image is still pending makes the bootloader go back to the previous version.
    esp_timer_create_args_t args = {};
    args.callback                = [](void*) { esp_restart(); };
    args.name                    = "new_fw_guard";
    esp_timer_handle_t timer     = nullptr;
    if (esp_timer_create(&args, &timer) != ESP_OK ||
        esp_timer_start_once(timer, TOWER_UPDATE_GUARD_MS * 1000ULL) != ESP_OK) {
        mclog::tagError(_tag, "cannot start the guard timer for the new version");
    }
}

void Hal::checkPendingFirmware()
{
    if (!is_pending_verify()) {
        return;
    }
    mclog::tagInfo(_tag, "first start of a new version: checking Wi-Fi and the tower");

    std::unique_ptr<view::LoadingPage> page;
    {
        LvglLockGuard lock;
        page = std::make_unique<view::LoadingPage>(0xF6F6F6, 0x26206A);
        page->setMessage("New version:\nchecking Wi-Fi and the tower...");
    }

    // Straight to the Wi-Fi manager: startNetwork() and WifiBoard give up after 60 s and open the Wi-Fi setup. The
    // station keeps scanning by itself. Both outcomes below restart, so nothing started here stays behind.
    WifiManagerConfig config;
    config.station_scan_max_interval_seconds = 15;
    auto& wifi                               = WifiManager::GetInstance();
    const int64_t deadline                   = now_ms() + TOWER_UPDATE_CHECK_LIMIT_MS;
    bool passed                              = false;
    if (wifi.Initialize(config)) {
        wifi.StartStation();
        while (!passed && now_ms() < deadline) {
            Manifest manifest;
            passed = wifi.IsConnected() && fetch_manifest(manifest);
            if (!passed) {
                delay(3000);
            }
        }
    }

    const esp_err_t err = passed ? esp_ota_mark_app_valid_cancel_rollback() : ESP_FAIL;
    mclog::tagInfo(_tag, "check {}, mark valid: {}", passed ? "passed" : "failed", esp_err_to_name(err));
    {
        LvglLockGuard lock;
        page->setMessage(err == ESP_OK ? "New version is working.\nRestarting..."
                                       : "Check failed.\nGoing back to the previous version...");
    }
    delay(2000);
    if (err == ESP_OK) {
        reboot();  // start normally, with the memory of this check free again
    }
    const esp_err_t rollback = esp_ota_mark_app_invalid_rollback_and_reboot();
    mclog::tagError(_tag, "cannot go back to the previous version: {}", esp_err_to_name(rollback));
    LvglLockGuard lock;
    page.reset();
}
