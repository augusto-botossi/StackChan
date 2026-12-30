/*
 * See wifi_power.h.
 */
#include "wifi_power.h"

#include <esp_log.h>
#include <esp_timer.h>
#include <esp_wifi.h>

#include <atomic>
#include <mutex>

static const char* TAG = "wifi_power";

namespace {

std::mutex g_mutex;
std::atomic<uint8_t> g_users{0};
std::atomic<int64_t> g_switched_ms{0};
wifi_ps_type_t g_before = WIFI_PS_MIN_MODEM;

// Only a real change reaches the driver.
void Set(wifi_ps_type_t want)
{
    wifi_ps_type_t now;
    if (esp_wifi_get_ps(&now) != ESP_OK || now == want) return;  // not started yet: WifiFullPowerRefresh() follows
    const esp_err_t err = esp_wifi_set_ps(want);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "power saving %d -> %d failed: %s", (int)now, (int)want, esp_err_to_name(err));
        return;
    }
    g_switched_ms = esp_timer_get_time() / 1000;
}

}  // namespace

void WifiFullPowerHold(WifiPowerUser user)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    if (g_users == 0 && esp_wifi_get_ps(&g_before) != ESP_OK) g_before = WIFI_PS_MIN_MODEM;
    g_users = g_users | static_cast<uint8_t>(user);
    Set(WIFI_PS_NONE);
}

void WifiFullPowerRelease(WifiPowerUser user)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!(g_users & static_cast<uint8_t>(user))) return;
    g_users = g_users & ~static_cast<uint8_t>(user);
    if (g_users == 0) Set(g_before);
}

void WifiFullPowerRefresh()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    if (g_users) Set(WIFI_PS_NONE);
}

bool WifiUpdateRunning()
{
    return g_users & static_cast<uint8_t>(WifiPowerUser::Update);
}

int64_t WifiPowerSwitchedMs()
{
    return g_switched_ms;
}

bool WifiPowerSavingOn()
{
    wifi_ps_type_t now;
    return esp_wifi_get_ps(&now) == ESP_OK && now != WIFI_PS_NONE;
}
