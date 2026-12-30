/*
 * See power_report.h.
 */
#include "power_report.h"
#include "load_control.h"

#include <sdkconfig.h>
#include <esp_attr.h>
#include <esp_core_dump.h>
#include <esp_log.h>
#include <esp_partition.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>

#include <algorithm>
#include <cstring>
#include <memory>
#include <new>

using namespace power_log;

static const char* TAG = "power";

namespace {

// Plain bytes: an object here would be initialised at every start, and that would erase what it is for.
RTC_NOINIT_ATTR alignas(4) uint8_t g_kept[sizeof(Memory)];
Memory& Kept()
{
    return *reinterpret_cast<Memory*>(g_kept);
}

portMUX_TYPE g_lock = portMUX_INITIALIZER_UNLOCKED;  // everything below; held for some microseconds
bool g_begun = false;
Run g_run;
uint32_t g_seq = 0;
RecentLow g_recent;
SinceQuestion g_since;
Volts g_now;
int g_regs[6] = {-1, -1, -1, -1, -1, -1};
SwitchOff g_switch_off;
bool g_regs_waiting = false;                         // the tower does not have them yet

std::string g_crash;  // the Dell worker only

uint32_t NowMs()
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

}  // namespace

void PowerReportBoot()
{
    const uint8_t reset = (uint8_t)esp_reset_reason();
    portENTER_CRITICAL(&g_lock);
    if (!g_begun) Begin(Kept(), reset, g_run, g_seq);
    g_begun = true;
    portEXIT_CRITICAL(&g_lock);
}

void PowerReportPowerChip(int status0, int status1, int on_source, int off_source)
{
    const int status = status0 >= 0 && status1 >= 0 ? (status0 & 0x7f) << 8 | status1 : -1;
    portENTER_CRITICAL(&g_lock);
    if (g_begun) AddPowerChip(Kept(), status, on_source, off_source);
    portEXIT_CRITICAL(&g_lock);
}

void PowerReportStep(Step step)
{
    const uint32_t now = NowMs();
    portENTER_CRITICAL(&g_lock);
    if (g_begun) {
        g_run.up_ms = g_run.step_ms = now;
        g_run.step                  = (uint8_t)step;
        SaveRun(Kept(), g_run, g_seq);
    }
    portEXIT_CRITICAL(&g_lock);
    PowerLiveStep(step);
    LoadControlStep(step);
}

void PowerReportRegs(const int (&first)[6], const SwitchOff& off)
{
    portENTER_CRITICAL(&g_lock);
    std::copy(first, first + 6, g_regs);
    g_switch_off   = off;
    g_regs_waiting = true;
    portEXIT_CRITICAL(&g_lock);
}

std::string PowerReportRegsText()
{
    int first[6];
    portENTER_CRITICAL(&g_lock);
    const bool waiting = g_regs_waiting;
    std::copy(g_regs, g_regs + 6, first);
    const SwitchOff off = g_switch_off;
    portEXIT_CRITICAL(&g_lock);
    if (!waiting) return {};
    char out[96];
    RegsText(first, off, out, sizeof(out));
    return out;
}

void PowerReportSample(int bat_mv, int sys_mv, int bus_mv, int percent, int external)
{
    const Volts v{(int16_t)bat_mv, (int16_t)sys_mv, (int16_t)bus_mv};
    const uint32_t now = NowMs();
    portENTER_CRITICAL(&g_lock);
    g_now = v;
    g_recent.Add(now, v);
    g_since.Add(v);
    g_run.low.Lowest(v);
    g_run.recent   = g_recent.Low();
    g_run.up_ms    = std::max(g_run.up_ms, now);
    g_run.percent  = (int8_t)percent;
    g_run.external = (int8_t)external;
    if (g_begun) SaveRun(Kept(), g_run, g_seq);
    portEXIT_CRITICAL(&g_lock);
}

std::string PowerReportRestart()
{
    Restart r;
    uint32_t dropped = 0;
    portENTER_CRITICAL(&g_lock);
    const bool any = g_begun && Oldest(Kept(), r, dropped);
    portEXIT_CRITICAL(&g_lock);
    if (!any) return {};
    char out[320];
    RestartText(r, dropped, out, sizeof(out));
    return out;
}

std::string PowerReportQuestion()
{
    portENTER_CRITICAL(&g_lock);
    const Volts now    = g_now;
    const Volts low    = g_since.Send();
    const int percent  = g_run.percent;
    const int external = g_run.external;
    portEXIT_CRITICAL(&g_lock);
    char out[160];
    PowerText(now, low, percent, external, out, sizeof(out));
    return out;
}

void PowerReportQuestionReached()
{
    portENTER_CRITICAL(&g_lock);
    g_since.Reached();
    portEXIT_CRITICAL(&g_lock);
}

std::string PowerReportCrash()
{
    return g_crash;
}

#if CONFIG_ESP_COREDUMP_ENABLE_TO_FLASH

void PowerReportReadCrash()
{
    const esp_err_t err = esp_core_dump_image_check();  // no dump: reads four bytes
    if (err != ESP_OK) {
        if (err == ESP_ERR_INVALID_CRC) ESP_LOGW(TAG, "a damaged core dump - ignored");
        return;
    }
    std::unique_ptr<esp_core_dump_summary_t> summary(new (std::nothrow) esp_core_dump_summary_t());
    if (!summary || esp_core_dump_get_summary(summary.get()) != ESP_OK) return;
    esp_core_dump_summary_t& s = *summary;
    s.exc_task[sizeof(s.exc_task) - 1]             = 0;
    s.app_elf_sha256[sizeof(s.app_elf_sha256) - 1] = 0;
    char out[256];
    CrashText(s.exc_task, s.exc_pc, s.ex_info.exc_cause, s.ex_info.exc_vaddr, s.exc_bt_info.bt,
              std::min<size_t>(s.exc_bt_info.depth, sizeof(s.exc_bt_info.bt) / sizeof(s.exc_bt_info.bt[0])),
              s.exc_bt_info.corrupted, reinterpret_cast<const char*>(s.app_elf_sha256), out, sizeof(out));
    g_crash = out;
    ESP_LOGW(TAG, "core dump of an earlier crash: %s", out);
}

// The tower has it: marks the dump as told, by its size 0. Zeros can be written without the slow erase; the next crash erases
// what it needs itself.
static void ForgetCrash()
{
    g_crash.clear();
    const esp_partition_t* p =
        esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_COREDUMP, nullptr);
    const uint32_t zeros[4] = {};
    if (p && esp_partition_write(p, 0, zeros, sizeof(zeros)) != ESP_OK) {
        ESP_LOGW(TAG, "could not mark the core dump as told");
    }
}

#else

void PowerReportReadCrash() {}
static void ForgetCrash() {}

#endif

void PowerReportGot(const char* confirmed)
{
    if (strstr(confirmed, "restart")) {
        portENTER_CRITICAL(&g_lock);
        if (g_begun) RemoveOldest(Kept());
        portEXIT_CRITICAL(&g_lock);
    }
    if (strstr(confirmed, "regs")) {
        portENTER_CRITICAL(&g_lock);
        g_regs_waiting = false;
        portEXIT_CRITICAL(&g_lock);
    }
    if (!g_crash.empty() && strstr(confirmed, "crash")) ForgetCrash();
}
