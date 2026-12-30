/*
 * See link_report.h.
 */
#include "link_report.h"
#include "link_log.h"
#include "wifi_power.h"

#include <esp_event.h>
#include <esp_attr.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <lwip/icmp.h>
#include <lwip/inet_chksum.h>
#include <lwip/ip4.h>
#include <lwip/sockets.h>

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <mutex>

static const char* TAG = "link";

namespace {

std::mutex g_mutex;
LinkLog g_link;
StallLog g_stall;       // the answer being played
StallLog g_last_stall;  // the last complete one
int g_last_low_kb  = -1;  // -1 = no answer played yet
bool g_started     = false;
bool g_stream_open = false;

// Counted while an answer plays, copied when it is over.
struct Extra {
    int64_t busy = 0;
    int ping     = 0;
    int pong     = 0;
    int nomem    = 0;
    int64_t kick = -1;                   // ms after the data stopped
    int64_t ip   = -1;                   // ms after the kick
    int64_t got  = -1;
    int why      = 0;
    int resumed  = 0;
    int ps       = -1;                   // when the longest wait began
    int64_t sw   = -1;
};
Extra g_extra;
Extra g_last_extra;
int64_t g_returned_at = 0;               // when the last read returned
std::atomic<uint32_t> g_failed_allocs{0};
uint32_t g_failed_before = 0;

ReconnectRule g_rule;
bool g_can_resume    = false;
bool g_expecting     = false;            // more data should come
int64_t g_kicked_at  = -1;               // this answer's reconnect
int g_connect_ms    = -1;
int g_ps_now         = -1;               // the wait that is going on: power saving, and
int64_t g_sw_now     = -1;               // how long before the wait it was switched

// The reconnect itself runs in the event task: it has a stack in internal RAM (the player's is in PSRAM), and the Wi-Fi
// manager connects from there as well.
ESP_EVENT_DEFINE_BASE(BECKY_LINK_EVENT);

// The probe (player task only).
constexpr int kProbeAfterMs = 1000;
constexpr int kProbeEveryMs = 500;
constexpr uint16_t kProbeId = 0xBEC7;
int g_probe_socket     = -1;
int64_t g_probe_sent   = 0;
uint16_t g_probe_first = 1;              // the first sequence number of this answer: older echoes do not count
uint16_t g_probe_next  = 1;
uint16_t g_hello_seq   = 0;              // the one sent at the start of the answer
int64_t g_hello_end    = 0;
bool g_hello_done      = false;

int64_t NowMs()
{
    return esp_timer_get_time() / 1000;
}

// Called by the allocator, possibly from an interrupt: only counts.
void IRAM_ATTR OnFailedAlloc(size_t, uint32_t caps, const char*)
{
    if (!(caps & MALLOC_CAP_SPIRAM)) g_failed_allocs.fetch_add(1, std::memory_order_relaxed);
}

void CloseProbe()
{
    if (g_probe_socket >= 0) lwip_close(g_probe_socket);
    g_probe_socket = -1;
}

// An echo request to the router, if there is one.
void SendEcho()
{
    const uint16_t seq       = g_probe_next++;
    esp_netif_ip_info_t ip   = {};
    esp_netif_t* sta         = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    if (!sta || esp_netif_get_ip_info(sta, &ip) != ESP_OK || ip.gw.addr == 0) return;
    icmp_echo_hdr echo = {};
    echo.type   = ICMP_ECHO;
    echo.id     = lwip_htons(kProbeId);
    echo.seqno  = lwip_htons(seq);
    echo.chksum = inet_chksum(&echo, sizeof(echo));
    sockaddr_in to     = {};
    to.sin_family      = AF_INET;
    to.sin_addr.s_addr = ip.gw.addr;
    lwip_sendto(g_probe_socket, &echo, sizeof(echo), MSG_DONTWAIT, (sockaddr*)&to, sizeof(to));
}

// Runs in the event task: only notes, no logging while the lock is held.
void OnEvent(void*, esp_event_base_t base, int32_t id, void* data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        const int reason = static_cast<wifi_event_sta_disconnected_t*>(data)->reason;
        std::lock_guard<std::mutex> lock(g_mutex);
        g_link.disconnected(NowMs(), reason);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        WifiFullPowerRefresh();
        std::lock_guard<std::mutex> lock(g_mutex);
        g_link.connected(NowMs());
        if (g_kicked_at >= 0 && g_extra.ip < 0) g_extra.ip = NowMs() - g_kicked_at;
    }
}

// The Wi-Fi manager sees the loss and connects again by itself, at once.
void OnReconnect(void*, esp_event_base_t, int32_t, void*)
{
    if (WifiUpdateRunning()) return;     // never during a firmware update (checked before too)
    const esp_err_t err = esp_wifi_disconnect();
    ESP_LOGW(TAG, "the router does not answer - joining the Wi-Fi again: %s", esp_err_to_name(err));
}

}  // namespace

void LinkReportStart()
{
    if (g_started) return;
    if (esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, OnEvent, nullptr) != ESP_OK ||
        esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, OnEvent, nullptr) != ESP_OK ||
        esp_event_handler_register(BECKY_LINK_EVENT, 0, OnReconnect, nullptr) != ESP_OK) {
        ESP_LOGW(TAG, "no Wi-Fi events - losses are not counted");
    }
    heap_caps_register_failed_alloc_callback(OnFailedAlloc);
    g_started = true;
}

void LinkReportStreamOpened(bool can_resume)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    const int64_t now = NowMs();
    g_stall.start(now, g_link.total_down(now));
    g_extra         = Extra();
    g_returned_at   = now;
    g_failed_before = g_failed_allocs.load();
    g_stream_open = true;
    g_expecting   = true;
    g_can_resume  = can_resume;
    g_kicked_at   = -1;
    g_rule.answer_begins();
    g_ps_now = -1;
}

void LinkReportData(int ago_ms)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    const int64_t now = NowMs();
    if (!g_stream_open) return;
    const int64_t longest = g_stall.longest;
    g_stall.data(now - ago_ms, g_link.total_down(now));
    if (ago_ms) return;                  // old data: the wait goes on
    if (g_stall.longest > longest && g_ps_now >= 0) {
        g_extra.ps = g_ps_now;
        g_extra.sw = g_sw_now;
    }
    g_ps_now = -1;
    g_rule.data();
    if (g_kicked_at >= 0 && g_extra.got < 0) g_extra.got = now - g_kicked_at;
}

void LinkReportStreamEnded()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_stream_open) return;
    // Ended while data was still missing (given up, or touched): that wait counts as well.
    const int64_t now     = NowMs();
    const int64_t longest = g_stall.longest;
    g_stall.data(now, g_link.total_down(now));
    if (g_stall.longest > longest && g_ps_now >= 0) {
        g_extra.ps = g_ps_now;
        g_extra.sw = g_sw_now;
    }
    g_expecting = false;
}

void LinkReportResumed()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    g_extra.resumed++;
}

bool LinkIsDown()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    return g_link.down();
}

void LinkReportQuestionConnected(int ms)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    g_connect_ms = ms;
}

void LinkReportReading()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    if (g_stream_open) g_extra.busy = std::max(g_extra.busy, NowMs() - g_returned_at);
}

void LinkReportReturned()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    g_returned_at = NowMs();
}

void LinkReportProbe()
{
    const int64_t now = NowMs();
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        if (!g_expecting) return;
        // The first time in an answer one echo request goes out at once: does this router answer at all? Not in ping=.
        if (g_probe_socket >= 0 && g_stall.waiting(now) < kProbeAfterMs && g_hello_done) return;
    }
    if (g_probe_socket < 0) {
        if (now - g_probe_sent < kProbeEveryMs) return;  // no socket free: not at every call
        g_probe_sent   = now;
        g_probe_first  = g_probe_next;
        g_hello_done   = false;
        g_probe_socket = lwip_socket(AF_INET, SOCK_RAW, IPPROTO_ICMP);
        if (g_probe_socket < 0) return;
        g_hello_seq = g_probe_next;
        g_hello_end = now + 1000;
        SendEcho();
        return;
    }
    int answers = 0;
    bool hello  = false;
    uint8_t in[64];
    for (int i = 0; i < 8; i++) {
        const int n = lwip_recv(g_probe_socket, in, sizeof(in), MSG_DONTWAIT);
        if (n <= 0) break;
        const int head = (in[0] & 0x0f) * 4;  // a raw socket delivers the IP header as well
        if (n < head + (int)sizeof(icmp_echo_hdr)) continue;
        icmp_echo_hdr echo;
        memcpy(&echo, in + head, sizeof(echo));
        const uint16_t seq = lwip_ntohs(echo.seqno);
        if (echo.type != ICMP_ER || echo.id != lwip_htons(kProbeId) || (int16_t)(seq - g_probe_first) < 0) continue;
        if (seq == g_hello_seq) {
            hello = true;
        } else {
            answers++;
        }
    }
    if (hello || now >= g_hello_end) g_hello_done = true;
    int64_t waiting;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        waiting = g_stall.waiting(now);
    }
    bool sent = false;
    if (waiting >= kProbeAfterMs && now - g_probe_sent >= kProbeEveryMs) {
        g_probe_sent = now;
        SendEcho();
        sent = true;  // also when it failed: then no answer can come either
    }
    if (!sent && !answers && !hello) return;
    const int saving       = sent ? WifiPowerSavingOn() : 0;
    const int64_t switched = WifiPowerSwitchedMs();
    bool kick = false;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        g_extra.pong += answers;
        for (int i = 0; i < answers + hello; i++) g_rule.pong();
        if (sent && g_expecting) {
            if (g_ps_now < 0) {
                g_ps_now = saving;
                g_sw_now = now - g_stall.waiting(now) - switched;
            }
            // Checked before this echo request counts: each one had at least half a second for its answer.
            const auto why = g_rule.check(now, g_stall.waiting(now), g_can_resume, WifiUpdateRunning(), g_link.down());
            if (why == ReconnectRule::Go) {
                kick         = true;
                g_kicked_at  = now;
                g_extra.kick = g_stall.waiting(now);
                g_extra.why  = 0;
                g_rule.reconnected(now);
            } else if (why != ReconnectRule::NotYet && g_extra.kick < 0) {
                g_extra.why = why;
            }
            g_extra.ping++;
            g_rule.ping();
        }
    }
    if (kick && esp_event_post(BECKY_LINK_EVENT, 0, nullptr, 0, 0) != ESP_OK) {
        ESP_LOGW(TAG, "could not ask for a reconnect");
    }
}

void LinkReportAnswerDone(int lowest_ram_kb)
{
    CloseProbe();
    std::lock_guard<std::mutex> lock(g_mutex);
    if (!g_stream_open) return;  // the stream never opened: keep the answer before
    g_stream_open = false;
    g_expecting   = false;
    g_kicked_at   = -1;
    g_last_stall  = g_stall;
    g_last_low_kb = lowest_ram_kb;
    g_extra.nomem = (int)(g_failed_allocs.load() - g_failed_before);
    g_last_extra  = g_extra;
}

std::string LinkReport()
{
    char out[440];  // the HTTP client sends at most 512 bytes per header
    int n = 0;
    auto add = [&](const char* name, int64_t value) {
        if (n >= (int)sizeof(out)) return;
        n += snprintf(out + n, sizeof(out) - n, "%s%s=%lld", n ? "; " : "", name, (long long)value);
    };
    constexpr uint32_t kInternal = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
    const int ram   = (int)(heap_caps_get_free_size(kInternal) / 1024);
    const int block = (int)(heap_caps_get_largest_free_block(kInternal) / 1024);
    const int psram = (int)(heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM) / 1024);
    std::lock_guard<std::mutex> lock(g_mutex);
    const int64_t now = NowMs();
    add("up", now / 1000);
    add("drops", g_link.drops);
    if (g_link.drops) {
        add("reason", g_link.reason);
        add("tries", g_link.tries);
        add("down", g_link.last_down(now));
        add("ago", g_link.since_drop(now) / 1000);
    }
    if (g_last_low_kb >= 0) {
        add("stall", g_last_stall.longest);
        add("at", g_last_stall.at);
        add("off", g_last_stall.off);
        add("busy", g_last_extra.busy);
        if (g_last_extra.ping) {
            add("ping", g_last_extra.ping);
            add("pong", g_last_extra.pong);
        }
        add("nomem", g_last_extra.nomem);
        add("low", g_last_low_kb);
        const auto known = [&](const char* name, int64_t value) {
            if (value >= 0) add(name, std::min<int64_t>(value, 999999));
        };
        known("ps", g_last_extra.ps);
        known("sw", g_last_extra.sw);
        known("kick", g_last_extra.kick);
        known("ip", g_last_extra.ip);
        known("got", g_last_extra.got);
        if (g_last_extra.why) add("why", g_last_extra.why);
        if (g_last_extra.resumed) add("res", g_last_extra.resumed);
    }
    if (g_connect_ms >= 0) add("conn", g_connect_ms);
    add("ram", ram);
    add("block", block);
    add("psram", psram);
    return n < (int)sizeof(out) ? std::string(out) : std::string();
}
