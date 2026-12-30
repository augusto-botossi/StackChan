/*
 * See battery_meter.h.
 */
#include "battery_meter.h"
#include "hal_bridge.h"

#include <esp_log.h>
#include <esp_timer.h>

using namespace power_log;

static const char* TAG = "battery_meter";

namespace {

constexpr int kTimeoutMs = 50;

i2c_master_dev_handle_t g_dev = nullptr;
bool g_ready          = false;
uint16_t g_found      = kMeterDefault;
int g_failures        = 0;
int64_t g_not_before  = 0;  // ms

bool Read(uint8_t reg, uint16_t& value)
{
    uint8_t b[2];
    if (i2c_master_transmit_receive(g_dev, &reg, 1, b, 2, kTimeoutMs) != ESP_OK) return false;
    value = (uint16_t)(b[0] << 8 | b[1]);
    return true;
}

bool Write(uint8_t reg, uint16_t value)
{
    const uint8_t b[3] = {reg, (uint8_t)(value >> 8), (uint8_t)value};
    return i2c_master_transmit(g_dev, b, sizeof(b), kTimeoutMs) == ESP_OK;
}

bool SetUp()
{
    if (!g_dev) {
        i2c_device_config_t cfg = {};
        cfg.dev_addr_length     = I2C_ADDR_BIT_LEN_7;
        cfg.device_address      = 0x41;
        cfg.scl_speed_hz        = 100 * 1000;  // as the other chip in the base, over the same cable
        if (i2c_master_bus_add_device(hal_bridge::board_get_i2c_bus(), &cfg, &g_dev) != ESP_OK) {
            g_dev = nullptr;
            return false;
        }
    }
    uint16_t maker = 0, die = 0, found = 0, now = 0;
    if (!Read(0xFE, maker) || !Read(0xFF, die)) return false;
    if (maker != 0x5449 || (die & 0xFFF0) != 0x2260) {
        ESP_LOGW(TAG, "the chip at 0x41 is no INA226: %04x %04x", maker, die);
        return false;
    }
    if (!Read(0x00, found) || !Write(0x00, kMeterConfig) || !Read(0x00, now) || now != kMeterConfig) return false;
    g_found = found == kMeterConfig ? kMeterDefault : found;  // left over from a restart on battery
    ESP_LOGI(TAG, "INA226 ready, settings %04x -> %04x", found, now);
    return true;
}

}  // namespace

Meter BatteryMeterRead()
{
    const int64_t now = esp_timer_get_time() / 1000;
    if (now < g_not_before) return {};
    uint16_t shunt = 0, bus = 0;
    if (!g_ready) {
        g_ready = SetUp();
        if (g_ready) {
            g_failures   = 0;
            g_not_before = now + 110;  // the first full mean with these settings
            return {};
        }
    } else if (Read(0x01, shunt) && Read(0x02, bus)) {
        g_failures = 0;
        return MeterFromRaw(shunt, bus);
    }
    if (++g_failures >= 5 || !g_ready) {
        ESP_LOGW(TAG, "no answer from the INA226 - the current is unknown for the next 10 s");
        g_failures   = 0;
        g_not_before = now + 10000;
        g_ready      = false;
    }
    return {};
}

void BatteryMeterEnd()
{
    if (g_ready && !Write(0x00, g_found) && !Write(0x00, g_found)) ESP_LOGW(TAG, "could not put the INA226's settings back");
    g_ready      = false;
    g_failures   = 0;
    g_not_before = 0;
}
