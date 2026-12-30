/*
 * Sends the reports of power_live.h. A plain socket with time limits instead of esp_http_client: no request for memory of its
 * own, and nothing here can wait longer than kLimitMs. The stack is in PSRAM: no flash access in this task.
 */
#include "power_report.h"
#include "power_live.h"
#include "link_report.h"
#include "load_control.h"
#include "wifi_power.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/idf_additions.h>
#include <freertos/task.h>
#include <lwip/sockets.h>

#include <algorithm>
#include <atomic>

#ifndef POWER_LIVE_HOST
#define POWER_LIVE_HOST "192.168.50.100"  // the tower, as DELL_BRAIN_URL
#define POWER_LIVE_PORT 8090
#endif

using namespace power_log;

static const char* TAG = "power_live";

namespace {

constexpr int kLimitMs = 1500;  // for one whole report

portMUX_TYPE g_lock = portMUX_INITIALIZER_UNLOCKED;  // everything here; held for some microseconds
LiveSchedule g_schedule;
SinceReport g_low;                                   // lowest and highest since the last report that arrived
Volts g_now;
Meter g_meter;
StageResult g_stages[8];                             // not sent yet, oldest first
int g_stage_count = 0;
int g_percent  = -1;
uint8_t g_step = 0;
std::atomic<TaskHandle_t> g_task{nullptr};

int64_t NowMs()
{
    return esp_timer_get_time() / 1000;
}

// Waits until the socket can be written or read; false when the time is up.
bool WaitSocket(int s, bool write, int64_t end_ms)
{
    const int64_t left = end_ms - NowMs();
    if (left <= 0) return false;
    fd_set set;
    FD_ZERO(&set);
    FD_SET(s, &set);
    timeval tv = {};
    tv.tv_sec  = left / 1000;
    tv.tv_usec = (left % 1000) * 1000;
    return lwip_select(s + 1, write ? nullptr : &set, write ? &set : nullptr, nullptr, &tv) == 1;
}

// A connection to the tower, -1 = none.
int Connect(int64_t end)
{
    const int s = lwip_socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) return -1;
    sockaddr_in to     = {};
    to.sin_family      = AF_INET;
    to.sin_port        = lwip_htons(POWER_LIVE_PORT);
    to.sin_addr.s_addr = ipaddr_addr(POWER_LIVE_HOST);
    int err       = 0;
    socklen_t len = sizeof(err);
    if (lwip_fcntl(s, F_SETFL, O_NONBLOCK) >= 0 &&
        (lwip_connect(s, (sockaddr*)&to, sizeof(to)) == 0 ||
         (errno == EINPROGRESS && WaitSocket(s, true, end) &&
          lwip_getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &len) == 0 && err == 0))) {
        return s;
    }
    lwip_close(s);
    return -1;
}

LiveResult Exchange(int s, const char* request, size_t size, int64_t end)
{
    if (lwip_send(s, request, size, 0) != (int)size) return LiveResult::NoAnswer;  // far smaller than the send buffer
    // To the end of the answer: the tower closes first, so nothing of the connection is left over here.
    char head[16] = {};
    char rest[64];
    size_t got    = 0;
    for (;;) {
        if (!WaitSocket(s, false, end)) return LiveResult::NoAnswer;
        const int n = lwip_recv(s, rest, sizeof(rest), 0);
        if (n < 0) return LiveResult::NoAnswer;
        if (n == 0) return LiveAnswer(head);
        const size_t take = std::min(sizeof(head) - 1 - got, (size_t)n);
        memcpy(head + got, rest, take);
        got += take;
    }
}

int g_spare = -1;  // a connection opened in advance; this task only

void CloseSpare()
{
    if (g_spare >= 0) lwip_close(g_spare);
    g_spare = -1;
}

LiveResult Send(const char* report, const char* load)
{
    static char request[768];  // this task only
    const int n = snprintf(request, sizeof(request),
                           "GET /power HTTP/1.0\r\nHost: " POWER_LIVE_HOST "\r\nX-Becky-Live: %s%s%s\r\n\r\n", report,
                           load[0] ? "\r\nX-Becky-Load: " : "", load);
    if (n <= 0 || n >= (int)sizeof(request)) return LiveResult::NoAnswer;
    LiveResult r = LiveResult::NoAnswer;
    if (g_spare >= 0) {  // the tower may have closed it in the meantime (restart): then a new one below
        r = Exchange(g_spare, request, (size_t)n, NowMs() + kLimitMs / 2);
        CloseSpare();
        if (r != LiveResult::NoAnswer) return r;
    }
    const int64_t end = NowMs() + kLimitMs;
    const int s       = Connect(end);
    if (s < 0) return r;
    r = Exchange(s, request, (size_t)n, end);
    lwip_close(s);
    return r;
}

void LiveTask(void*)
{
    uint32_t seq    = 0;
    LiveResult last = LiveResult::Ok;
    for (;;) {
        portENTER_CRITICAL(&g_lock);
        int64_t wait       = g_schedule.DueIn(NowMs());
        const bool battery = g_schedule.OnBattery();
        portEXIT_CRITICAL(&g_lock);
        if (!battery || LinkIsDown() || WifiUpdateRunning()) CloseSpare();
        if (wait == 0 && (LinkIsDown() || WifiUpdateRunning())) wait = 500;
        if (wait != 0) {
            // Woken up by the wake word and when the USB power goes
            ulTaskNotifyTake(pdTRUE, wait < 0 ? portMAX_DELAY : std::max<TickType_t>(1, pdMS_TO_TICKS(std::min<int64_t>(wait, 1000))));
            continue;
        }
        portENTER_CRITICAL(&g_lock);
        const LiveWhy why  = g_schedule.Begin();
        const Volts now    = g_now;
        const Meter meter  = g_meter;
        const Worst low    = g_low.Send();
        const bool stage   = g_stage_count > 0;
        const StageResult first = g_stages[0];
        const int percent  = g_percent;
        const uint8_t step = g_step;
        portEXIT_CRITICAL(&g_lock);
        char report[280];
        char load[240];
        load[0] = 0;
        LiveText(++seq, (uint32_t)(NowMs() / 1000), why, step, percent, now, low, report, sizeof(report), meter, LoadIsLow());
        if (stage) LoadText(first, load, sizeof(load));
        const LiveResult r = Send(report, load);
        portENTER_CRITICAL(&g_lock);
        if (r == LiveResult::Ok) g_low.Reached();
        if (r == LiveResult::Ok && stage && g_stage_count > 0 && g_stages[0].test == first.test &&
            g_stages[0].stage == first.stage && g_stages[0].stop == first.stop) {
            std::copy(g_stages + 1, g_stages + g_stage_count, g_stages);
            g_stage_count--;
        }
        g_schedule.Done(NowMs(), r);
        if (r == LiveResult::Ok && g_stage_count > 0) g_schedule.Soon(NowMs());
        const bool more = g_schedule.OnBattery();
        portEXIT_CRITICAL(&g_lock);
        if (r == LiveResult::Ok && more) g_spare = Connect(NowMs() + kLimitMs);  // for the wake word
        if (r != last) {
            ESP_LOGI(TAG, "battery reports: %s", r == LiveResult::Ok ? "the tower has them"
                                                 : r == LiveResult::NoAnswer ? "the tower does not answer"
                                                                             : "the tower does not know them");
        }
        last = r;
    }
}

void Notify()
{
    if (TaskHandle_t t = g_task) xTaskNotifyGive(t);
}

}  // namespace

void PowerLiveStart()
{
    if (g_task) return;
    TaskHandle_t t = nullptr;
    if (xTaskCreateWithCaps(LiveTask, "power_live", 4096, nullptr, 1, &t, MALLOC_CAP_SPIRAM) != pdPASS) {
        ESP_LOGW(TAG, "no task for the battery reports");
        return;
    }
    g_task = t;
}

void PowerLiveSample(int bat_mv, int sys_mv, int percent, int usb)
{
    const Volts v{(int16_t)bat_mv, (int16_t)sys_mv, kNone};
    portENTER_CRITICAL(&g_lock);
    const bool before = g_schedule.OnBattery();
    g_now     = v;
    g_percent = percent;
    g_low.Add(v, {});
    g_schedule.Power(NowMs(), usb);
    const bool begins = !before && g_schedule.OnBattery();
    if (begins) {  // what was before does not count
        g_low   = SinceReport();
        g_meter = Meter();
        g_low.Add(v, {});
    }
    portEXIT_CRITICAL(&g_lock);
    if (begins) Notify();
}

void PowerLiveMeter(const Volts& v, const Meter& m, int percent)
{
    portENTER_CRITICAL(&g_lock);
    if (v.bat >= 0 || v.sys >= 0) g_now = v;
    g_meter   = m;
    g_percent = percent;
    g_low.Add(v, m);
    portEXIT_CRITICAL(&g_lock);
}

void PowerLiveStage(const StageResult& r)
{
    portENTER_CRITICAL(&g_lock);
    constexpr int kRoom = sizeof(g_stages) / sizeof(g_stages[0]);
    if (g_stage_count == kRoom) std::copy(g_stages + 1, g_stages + kRoom, g_stages);
    else g_stage_count++;
    g_stages[g_stage_count - 1] = r;
    g_schedule.Soon(NowMs());
    portEXIT_CRITICAL(&g_lock);
    Notify();
}

void PowerLiveStep(Step step)
{
    portENTER_CRITICAL(&g_lock);
    g_step = (uint8_t)step;
    const bool wake = step == Step::WakeWord && g_schedule.OnBattery();
    if (wake) g_schedule.Wake(NowMs());
    portEXIT_CRITICAL(&g_lock);
    if (wake) Notify();
}
