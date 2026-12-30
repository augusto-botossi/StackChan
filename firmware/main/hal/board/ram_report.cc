/*
 * Becky RAM report. See ram_report.h.
 */
#include "ram_report.h"

#if RAM_REPORT

#include <sdkconfig.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_memory_utils.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/freertos_debug.h>
#if CONFIG_BT_CONTROLLER_ENABLED
#include <esp_bt.h>
#endif

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>

static const char* TAG = "ram";

namespace {

constexpr UBaseType_t kMaxTasks = 64;

std::atomic<bool> g_busy{false};
std::atomic<bool> g_window{false};
TaskStatus_t* g_status  = nullptr;  // in PSRAM, allocated on first use
TaskSnapshot_t* g_snap  = nullptr;

struct Row {
    const char* name;
    unsigned size;     // bytes (0 = unknown)
    unsigned used;     // bytes ever used (0 = unknown)
    int place;         // 0 internal, 1 PSRAM, 2 other
    unsigned prio;
    int core;
    uintptr_t base;    // lowest address of the stack
};
Row* g_rows = nullptr;

// Internal heap walk (heap_caps_walk). The callback runs with the heap locked: no logging, no allocation in it.
constexpr size_t kBigBlockBytes = 2048;
constexpr int kMaxBigBlocks     = 96;
struct BigBlock {
    uintptr_t ptr;
    unsigned size;
    uint8_t head[16];  // first bytes, as a hint to what the block is
};
struct WalkResult {
    BigBlock* big;
    int n_big;
    int big_dropped;            // big blocks beyond kMaxBigBlocks
    unsigned big_bytes;
    unsigned used_count[5];     // used blocks by size: <64, <256, <1024, <2048, >=2048 bytes
    unsigned used_bytes[5];
    unsigned free_count;
    unsigned free_bytes;
};
BigBlock* g_big = nullptr;

int SizeClass(size_t n)
{
    return n < 64 ? 0 : n < 256 ? 1 : n < 1024 ? 2 : n < kBigBlockBytes ? 3 : 4;
}

bool WalkBlock(walker_heap_into_t, walker_block_info_t b, void* user)
{
    auto* r = static_cast<WalkResult*>(user);
    if (!b.used) {
        r->free_count++;
        r->free_bytes += (unsigned)b.size;
        return true;
    }
    const int c = SizeClass(b.size);
    r->used_count[c]++;
    r->used_bytes[c] += (unsigned)b.size;
    if (b.size >= kBigBlockBytes) {
        r->big_bytes += (unsigned)b.size;
        if (r->n_big < kMaxBigBlocks) {
            BigBlock& bb = r->big[r->n_big++];
            bb.ptr  = (uintptr_t)b.ptr;
            bb.size = (unsigned)b.size;
            memcpy(bb.head, b.ptr, sizeof(bb.head));
        } else {
            r->big_dropped++;
        }
    }
    return true;
}

void HeapLine(const char* label, uint32_t caps)
{
    multi_heap_info_t i = {};
    heap_caps_get_info(&i, caps);
    ESP_LOGI(TAG, "%-12s total %4u KB, free %4u KB, largest free block %4u KB, lowest %4u KB, %u blocks in use",
             label, (unsigned)(heap_caps_get_total_size(caps) / 1024), (unsigned)(i.total_free_bytes / 1024),
             (unsigned)(i.largest_free_block / 1024), (unsigned)(i.minimum_free_bytes / 1024),
             (unsigned)i.allocated_blocks);
}

const char* PlaceName(int p)
{
    return p == 0 ? "internal" : p == 1 ? "PSRAM" : "other";
}

}  // namespace

void RamReportFull(const char* when)
{
    bool expected = false;
    if (!g_busy.compare_exchange_strong(expected, true)) return;
    if (!g_status) g_status = static_cast<TaskStatus_t*>(heap_caps_calloc(kMaxTasks, sizeof(TaskStatus_t), MALLOC_CAP_SPIRAM));
    if (!g_snap) g_snap = static_cast<TaskSnapshot_t*>(heap_caps_calloc(kMaxTasks, sizeof(TaskSnapshot_t), MALLOC_CAP_SPIRAM));
    if (!g_rows) g_rows = static_cast<Row*>(heap_caps_calloc(kMaxTasks, sizeof(Row), MALLOC_CAP_SPIRAM));
    if (!g_status || !g_snap || !g_rows) {
        ESP_LOGW(TAG, "no PSRAM for the report");
        g_busy = false;
        return;
    }

    ESP_LOGI(TAG, "======== RAM report: %s ========", when);
    HeapLine("internal", MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    HeapLine("internal DMA", MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA);
    HeapLine("PSRAM", MALLOC_CAP_SPIRAM);

    // Stack ends come from the task snapshot (needs the scheduler suspended), the rest from uxTaskGetSystemState.
    vTaskSuspendAll();
    const UBaseType_t n_snap = uxTaskGetSnapshotAll(g_snap, kMaxTasks, nullptr);
    xTaskResumeAll();
    const UBaseType_t n = uxTaskGetSystemState(g_status, kMaxTasks, nullptr);
    if (n == 0) {
        ESP_LOGW(TAG, "more than %u tasks - task list skipped", (unsigned)kMaxTasks);
    }

    unsigned stack_total[3] = {0, 0, 0};
    unsigned count[3]       = {0, 0, 0};
    for (UBaseType_t k = 0; k < n; k++) {
        const TaskStatus_t& t = g_status[k];
        Row& r = g_rows[k];
        r.name = t.pcTaskName;
        r.prio = (unsigned)t.uxCurrentPriority;
#if configTASKLIST_INCLUDE_COREID
        r.core = (int)t.xCoreID;
#else
        r.core = -2;
#endif
        const void* base = t.pxStackBase;
        r.base = (uintptr_t)base;
        r.place = esp_ptr_external_ram(base) ? 1 : esp_ptr_internal(base) ? 0 : 2;
        r.size  = 0;
        for (UBaseType_t s = 0; s < n_snap; s++) {
            if (g_snap[s].pxTCB == (void*)t.xHandle && g_snap[s].pxEndOfStack) {
                // Stack grows down: pxEndOfStack is its highest word, pxStackBase its lowest byte.
                const uintptr_t end = (uintptr_t)g_snap[s].pxEndOfStack + sizeof(StackType_t);
                if (end > (uintptr_t)base) r.size = (unsigned)(end - (uintptr_t)base);
                break;
            }
        }
        const unsigned never_used = (unsigned)t.usStackHighWaterMark;  // bytes on ESP-IDF
        r.used = r.size > never_used ? r.size - never_used : 0;
        stack_total[r.place] += r.size;
        count[r.place]++;
    }
    std::sort(g_rows, g_rows + n, [](const Row& a, const Row& b) {
        return a.place != b.place ? a.place < b.place : a.size > b.size;
    });
    for (UBaseType_t k = 0; k < n; k++) {
        const Row& r = g_rows[k];
        char core[4] = "any";
        if (r.core == 0 || r.core == 1) core[0] = (char)('0' + r.core), core[1] = 0;
        ESP_LOGI(TAG, "  %-16s %-8s stack %6u B, used %6u B, prio %2u, core %s", r.name ? r.name : "?",
                 PlaceName(r.place), r.size, r.used, r.prio, core);
    }
    ESP_LOGI(TAG, "stacks: internal %u tasks %u KB, PSRAM %u tasks %u KB, other %u tasks %u KB", count[0],
             stack_total[0] / 1024, count[1], stack_total[1] / 1024, count[2], stack_total[2] / 1024);

    // What the internal heap holds besides task stacks (estimate: static stacks such as the idle tasks are not in
    // the heap, task control blocks are).
    const size_t int_total = heap_caps_get_total_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    const size_t int_free  = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    const size_t int_used  = int_total > int_free ? int_total - int_free : 0;
    const size_t other     = int_used > stack_total[0] ? int_used - stack_total[0] : 0;
    ESP_LOGI(TAG, "internal heap in use %u KB = task stacks about %u KB + everything else about %u KB "
                  "(Wi-Fi/lwIP buffers, DMA buffers, Bluetooth, LVGL, drivers, task control blocks)",
             (unsigned)(int_used / 1024), stack_total[0] / 1024, (unsigned)(other / 1024));

    // Every block of the internal heap: a size histogram, and each used block of 2 KB or more with its first bytes.
    if (!g_big) g_big = static_cast<BigBlock*>(heap_caps_calloc(kMaxBigBlocks, sizeof(BigBlock), MALLOC_CAP_SPIRAM));
    if (g_big) {
        WalkResult w = {};
        w.big = g_big;
        heap_caps_walk(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT, WalkBlock, &w);
        static const char* kClass[5] = {"< 64 B", "64-255 B", "256 B-1 KB", "1-2 KB", ">= 2 KB"};
        for (int c = 0; c < 5; c++) {
            ESP_LOGI(TAG, "used blocks %-10s %4u blocks, %4u KB", kClass[c], w.used_count[c], w.used_bytes[c] / 1024);
        }
        ESP_LOGI(TAG, "free blocks: %u, %u KB", w.free_count, w.free_bytes / 1024);
        std::sort(g_big, g_big + w.n_big, [](const BigBlock& a, const BigBlock& b) { return a.size > b.size; });
        ESP_LOGI(TAG, "used internal blocks >= %u B (%d blocks, %u KB%s), biggest first:", (unsigned)kBigBlockBytes,
                 w.n_big + w.big_dropped, w.big_bytes / 1024, w.big_dropped ? ", list cut" : "");
        for (int k = 0; k < w.n_big; k++) {
            const BigBlock& bb = g_big[k];
            const char* what = "";
            for (UBaseType_t t = 0; t < n; t++) {
                if (g_rows[t].base >= bb.ptr && g_rows[t].base < bb.ptr + bb.size) {
                    what = g_rows[t].name ? g_rows[t].name : "?";
                    break;
                }
            }
            char hex[16 * 3 + 1];
            char txt[17];
            for (int i = 0; i < 16; i++) {
                snprintf(hex + i * 3, 4, "%02x ", bb.head[i]);
                txt[i] = (bb.head[i] >= 32 && bb.head[i] < 127) ? (char)bb.head[i] : '.';
            }
            txt[16] = 0;
            ESP_LOGI(TAG, "  %6u B at 0x%08x %s%s%s| %s| %s", bb.size, (unsigned)bb.ptr, what[0] ? "(stack of " : "",
                     what, what[0] ? ") " : "", hex, txt);
        }
    }

#if CONFIG_BT_CONTROLLER_ENABLED
    const esp_bt_controller_status_t bt = esp_bt_controller_get_status();
    ESP_LOGI(TAG, "Bluetooth controller: %s", bt == ESP_BT_CONTROLLER_STATUS_ENABLED ? "ENABLED (holds RAM)"
                                              : bt == ESP_BT_CONTROLLER_STATUS_INITED ? "initialised (holds RAM)"
                                                                                      : "off");
#else
    ESP_LOGI(TAG, "Bluetooth: not in this build");
#endif
    ESP_LOGI(TAG, "======== end of RAM report ========");
    g_busy = false;
}

void RamReportWindowStart()
{
    if (g_window.exchange(true)) return;  // one window at a time
    if (heap_caps_monitor_local_minimum_free_size_start() != ESP_OK) g_window = false;
}

int RamReportWindowEnd(const char* what)
{
    if (!g_window) return 0;
    const size_t low     = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    const size_t now     = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    const size_t largest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    heap_caps_monitor_local_minimum_free_size_stop();
    g_window = false;
    ESP_LOGI(TAG, "%s: lowest free internal RAM %u KB (now %u KB, largest free block %u KB)", what,
             (unsigned)(low / 1024), (unsigned)(now / 1024), (unsigned)(largest / 1024));
    return (int)(low / 1024);
}

#else  // !RAM_REPORT

void RamReportFull(const char*) {}
void RamReportWindowStart() {}
int RamReportWindowEnd(const char*) { return 0; }

#endif
