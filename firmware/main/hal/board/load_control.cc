/*
 * See load_control.h. All of it runs in the power_log task: no flash access, its stack is small.
 */
#include "load_control.h"
#include "battery_meter.h"
#include "hal/hal.h"
#include "hal_bridge.h"
#include "power_report.h"
#include <stackchan/stackchan.h>

#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include <atomic>

using namespace power_log;

bool StackchanBatteryVolts(int* vbat_mv, int* vsys_mv);  // stackchan.cc
int StackchanUsbPower();                                 // stackchan.cc

static const char* TAG = "load";

namespace {

constexpr int kSampleMs      = 50;
constexpr int kSamples       = 4;     // = the 200 ms of the power_log task
constexpr int kFastAfterWake = 3000;  // the head's voltages every 50 ms too
constexpr uint8_t kDimScreen = 10;    // the lowest the brightness setting falls back to by itself
constexpr uint8_t kDimLed    = 8;     // of 255, in the low-load mode; 0 while comparing

std::atomic<uint8_t> g_step{0};
std::atomic<bool> g_touched{false};
std::atomic<bool> g_low{false};
std::atomic<int64_t> g_wake_ms{INT64_MIN / 2};

// The power_log task only
LoadTest g_test(BECKY_LOW_LOAD != 0);
Loads g_is;
uint8_t g_led_limit     = 255;
int64_t g_dim_check_ms  = 0;
int g_brightness         = -1;  // before it was dimmed, -1 = not dimmed
std::atomic<bool> g_battery{false};  // also read by LoadWifiDelayMs()
bool g_listening_touch  = false;

int64_t NowMs()
{
    return esp_timer_get_time() / 1000;
}

void Apply()
{
    const Loads want = g_test.Want();
    g_low            = g_test.LowLoad();
    if (want.still != g_is.still) stackchan::motion::Servo::setHoldStill(want.still);
    const uint8_t limit = !want.leds ? 255 : g_test.LowLoad() ? kDimLed : 0;
    if (limit != g_led_limit) GetHAL().setRgbLimit(limit);
    g_led_limit = limit;
    if (want.dim) {
        // Again once a second: waking up from the sleep face brings the usual brightness back
        const int64_t now = NowMs();
        if (!g_is.dim || now - g_dim_check_ms >= 1000) {
            g_dim_check_ms = now;
            const int bright = GetHAL().getBackLightBrightness();
            if (bright > kDimScreen) {
                if (g_brightness < 0) g_brightness = bright;
                GetHAL().setBackLightBrightness(kDimScreen, false);
            }
        }
    } else if (g_brightness >= 0) {
        GetHAL().setBackLightBrightness((uint8_t)g_brightness, false);
        g_brightness = -1;
    }
    if (want != g_is) {
        ESP_LOGI(TAG, "head %s, LEDs %s, screen %s", want.still ? "still" : "free", want.leds ? "down" : "as usual",
                 want.dim ? "dim" : "as usual");
    }
    g_is = want;
}

void ListenForTouch()
{
    if (g_listening_touch) return;
    g_listening_touch = true;
    GetHAL().onHeadPetGesture.connect([](HeadPetGesture) { g_touched = true; });
    GetHAL().onImuMotionEvent.connect([](ImuMotionEvent) { g_touched = true; });
}

}  // namespace

void LoadControlPause(int usb, int percent)
{
    const TickType_t pause = pdMS_TO_TICKS(kSampleMs);
    const auto cable_back  = [] {
        g_battery = false;
        StageResult r;
        if (g_test.Cable(r)) PowerLiveStage(r);
        Apply();
        BatteryMeterEnd();
    };
    if (usb == 0) {
        g_battery = true;
    } else if (usb == 1 && g_battery) {
        cable_back();
    }
    if (!g_battery) {
        vTaskDelay(kSamples * pause);
        return;
    }
    ListenForTouch();
    for (int i = 0; i < kSamples; i++) {
        vTaskDelay(pause);
        const int64_t now = NowMs();
        const bool fast   = g_test.Running() || now - g_wake_ms < kFastAfterWake;
        const Meter m     = BatteryMeterRead();
        Volts v;
        if (fast) {
            int bat = -1, sys = -1;
            if (StackchanBatteryVolts(&bat, &sys)) v = Volts{(int16_t)bat, (int16_t)sys, kNone};
            if (StackchanUsbPower() == 1) {
                cable_back();
                return;
            }
        }
        PowerLiveMeter(v, m, percent);
        const bool touched = g_touched.exchange(false) || hal_bridge::get_touch_point().num > 0;
        StageResult r;
        if (g_test.Tick(now, g_step == (uint8_t)Step::Ready, touched, v, m, r)) PowerLiveStage(r);
        Apply();
    }
}

void LoadControlStep(Step step)
{
    if (step == Step::WakeWord) g_wake_ms = NowMs();
    g_step = (uint8_t)step;
}

bool LoadIsLow()
{
    return g_low;
}

int LoadWifiDelayMs()
{
    return BECKY_LOW_LOAD && g_battery ? 300 : 0;
}
