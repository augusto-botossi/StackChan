/*
 * Why did the robot restart? The records behind power_report.h: what she did and how the power was, kept in memory that
 * survives a restart. No ESP-IDF here, so that it can be tested on the tower. Not thread-safe, the caller locks.
 *
 * Unknown stays unknown: a value that was not read is kNone and is left out of the text, a damaged record counts as none.
 */
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace power_log {

constexpr int16_t kNone = -1;

enum class Step : uint8_t {
    Unknown, Boot, Launcher, CloudAgent, BeckyStart, Ready, WakeWord, MicBegin, MicEnd, Listening, Sending, Playing, Count
};

inline const char* StepName(uint8_t step)
{
    static const char* const kNames[] = {"unknown",  "boot",      "launcher", "cloud_agent", "becky_start", "ready",
                                         "wake_word", "mic_begin", "mic_end",  "listening",   "sending",     "playing"};
    static_assert(sizeof(kNames) / sizeof(kNames[0]) == (size_t)Step::Count);
    return step < (uint8_t)Step::Count ? kNames[step] : kNames[0];
}

// Battery, system and USB voltage in mV.
struct Volts {
    int16_t bat = kNone;
    int16_t sys = kNone;
    int16_t bus = kNone;

    void Lowest(const Volts& v)
    {
        Low(bat, v.bat);
        Low(sys, v.sys);
        Low(bus, v.bus);
    }

private:
    static void Low(int16_t& low, int16_t v)
    {
        if (v >= 0 && (low < 0 || v < low)) low = v;
    }
};

// One run of the robot, from a start to the next.
struct Run {
    uint32_t boot    = 0;      // number of the start since the memory was last lost
    uint32_t up_ms   = 0;      // last sign of life (each step, and each measurement while Becky runs)
    uint32_t step_ms = 0;      // when the last step began
    uint8_t step     = 0;
    int8_t percent   = -1;     // battery level
    int8_t external  = -1;     // 1 = external power, 0 = on battery
    uint8_t zero     = 0;
    Volts low;                 // lowest since the start
    Volts recent;              // lowest in the last seconds
};
static_assert(sizeof(Run) == 28, "no hidden padding: the checksum covers every byte");

// What is known about one restart: the run before it, why the chip started again, and the power chip's registers.
struct Restart {
    Run run;
    uint8_t have_run = 0;
    uint8_t reset    = 0;      // esp_reset_reason_t
    int16_t on       = kNone;  // AXP2101 register 0x20, power-on source
    int16_t off      = kNone;  // 0x21, power-off source
    int16_t status   = kNone;  // 0x00 and 0x01 as one number
};
static_assert(sizeof(Restart) == 36);

inline uint32_t Crc32(const void* data, size_t size)
{
    uint32_t crc = ~0u;
    for (const uint8_t *p = static_cast<const uint8_t*>(data), *end = p + size; p < end; p++) {
        crc ^= *p;
        for (int i = 0; i < 8; i++) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1)));
    }
    return ~crc;
}

// A value with a mark, a version and a checksum: after a power loss the memory holds anything.
template <typename T, uint32_t kMagic>
struct Sealed {
    uint32_t magic;
    uint32_t version_size;
    uint32_t seq;
    T value;
    uint32_t crc;

    static constexpr uint32_t kVersionSize = (1u << 16) | sizeof(T);  // raise the 1 when T changes its meaning

    void Seal(const T& v, uint32_t sequence)
    {
        magic        = kMagic;
        version_size = kVersionSize;
        seq          = sequence;
        value        = v;
        crc          = Crc32(this, offsetof(Sealed, crc));
    }
    bool Valid() const
    {
        return magic == kMagic && version_size == kVersionSize && crc == Crc32(this, offsetof(Sealed, crc));
    }
};

constexpr int kWaiting        = 3;
constexpr uint8_t kSoftware   = 3;  // ESP_RST_SW: an ordinary restart, the first to go when there is no room
struct Waiting {
    Restart restart[kWaiting];
    uint32_t count   = 0;
    uint32_t dropped = 0;
};

using SealedRun     = Sealed<Run, 0x4E555242>;
using SealedWaiting = Sealed<Waiting, 0x54494157>;

// Everything in the memory that survives a restart. Two copies of the run, written in turn: a restart in the middle of
// a write damages only one of them.
struct Memory {
    SealedRun run[2];
    SealedWaiting waiting;
};

inline const SealedRun* NewestRun(const Memory& m)
{
    const bool a = m.run[0].Valid(), b = m.run[1].Valid();
    if (a && b) return (int32_t)(m.run[1].seq - m.run[0].seq) > 0 ? &m.run[1] : &m.run[0];
    return a ? &m.run[0] : b ? &m.run[1] : nullptr;
}

inline void SaveRun(Memory& m, const Run& run, uint32_t& seq)
{
    seq++;
    m.run[seq & 1].Seal(run, seq);
}

// Once at each start: puts the restart on the list of those the tower does not know yet, and begins the new run.
inline void Begin(Memory& m, uint8_t reset, Run& run, uint32_t& seq)
{
    Restart r;
    r.reset = reset;
    seq     = 0;
    if (const SealedRun* last = NewestRun(m)) {
        r.run      = last->value;
        r.have_run = 1;
        seq        = last->seq;
    }
    Waiting w;
    if (m.waiting.Valid() && m.waiting.value.count <= (uint32_t)kWaiting) w = m.waiting.value;
    if (w.count == (uint32_t)kWaiting) {
        int out = 0;
        for (int i = kWaiting - 1; i >= 0; i--) {
            if (w.restart[i].reset == kSoftware) out = i;
        }
        for (int i = out; i + 1 < kWaiting; i++) w.restart[i] = w.restart[i + 1];
        w.count--;
        w.dropped++;
    }
    w.restart[w.count++] = r;
    m.waiting.Seal(w, 0);

    run      = Run();
    run.boot = r.have_run ? r.run.boot + 1 : 1;
    run.step = (uint8_t)Step::Boot;
    SaveRun(m, run, seq);
}

// The power chip can only be asked a little later: adds its registers to the restart that Begin() has listed.
inline void AddPowerChip(Memory& m, int status, int on, int off)
{
    if (!m.waiting.Valid() || m.waiting.value.count < 1 || m.waiting.value.count > (uint32_t)kWaiting) return;
    Waiting w  = m.waiting.value;
    Restart& r = w.restart[w.count - 1];
    r.status   = (int16_t)status;
    r.on       = (int16_t)on;
    r.off      = (int16_t)off;
    m.waiting.Seal(w, 0);
}

// The oldest restart the tower does not know yet; false = none.
inline bool Oldest(const Memory& m, Restart& r, uint32_t& dropped)
{
    if (!m.waiting.Valid() || m.waiting.value.count < 1 || m.waiting.value.count > (uint32_t)kWaiting) return false;
    r       = m.waiting.value.restart[0];
    dropped = m.waiting.value.dropped;
    return true;
}

inline void RemoveOldest(Memory& m)
{
    if (!m.waiting.Valid() || m.waiting.value.count < 1 || m.waiting.value.count > (uint32_t)kWaiting) return;
    Waiting w = m.waiting.value;
    for (int i = 0; i + 1 < kWaiting; i++) w.restart[i] = w.restart[i + 1];
    w.restart[kWaiting - 1] = Restart();
    w.count--;
    w.dropped = 0;
    m.waiting.Seal(w, 0);
}

// The lowest voltages of the last kSeconds seconds, in one part per second.
class RecentLow {
public:
    static constexpr int kSeconds = 5;

    void Add(int64_t now_ms, const Volts& v)
    {
        const int64_t second = now_ms / 1000;
        Part& p = _part[second % kSeconds];
        if (p.second != second) p = Part{second, Volts()};
        p.low.Lowest(v);
        _now = second;
    }
    Volts Low() const
    {
        Volts out;
        for (const Part& p : _part) {
            if (p.second > _now - kSeconds) out.Lowest(p.low);
        }
        return out;
    }

private:
    struct Part {
        int64_t second = -kSeconds;
        Volts low;
    };
    Part _part[kSeconds];
    int64_t _now = 0;
};

// The lowest voltages since the question before. A question that did not reach the tower keeps its values for the next.
class SinceQuestion {
public:
    void Add(const Volts& v) { _new.Lowest(v); }
    Volts Send()
    {
        _sending.Lowest(_new);
        _new = Volts();
        return _sending;
    }
    void Reached() { _sending = Volts(); }

private:
    Volts _new;
    Volts _sending;
};

// "name=value; name=value" into a fixed buffer; what does not fit is left out as a whole.
class Text {
public:
    Text(char* out, size_t size) : _out(out), _size(size) { _out[0] = 0; }

    void Add(const char* name, const char* value)
    {
        const int n = snprintf(_out + _used, _size - _used, "%s%s=%s", _used ? "; " : "", name, value);
        if (n < 0 || (size_t)n >= _size - _used) {
            _out[_used] = 0;
        } else {
            _used += (size_t)n;
        }
    }
    void Number(const char* name, long long value)
    {
        char b[24];
        snprintf(b, sizeof(b), "%lld", value);
        Add(name, b);
    }
    void Known(const char* name, int value)
    {
        if (value >= 0) Number(name, value);
    }
    void Hex(const char* name, int value, int digits)
    {
        if (value < 0) return;
        char b[12];
        snprintf(b, sizeof(b), "%0*x", digits, (unsigned)value);
        Add(name, b);
    }

private:
    char* _out;
    size_t _size;
    size_t _used = 0;
};

// The header X-Becky-Restart, see power_report.h.
inline void RestartText(const Restart& r, uint32_t dropped, char* out, size_t size)
{
    Text t(out, size);
    t.Number("reset", r.reset);
    t.Hex("on", r.on, 2);
    t.Hex("off", r.off, 2);
    t.Hex("status", r.status, 4);
    if (dropped) t.Number("dropped", dropped);
    if (!r.have_run) {
        t.Add("run", "unknown");
        return;
    }
    t.Number("run", r.run.boot);
    t.Number("up", r.run.up_ms / 1000);
    t.Add("step", StepName(r.run.step));
    t.Number("for", r.run.up_ms - r.run.step_ms);
    t.Known("percent", r.run.percent);
    t.Known("ext", r.run.external);
    t.Known("bat", r.run.low.bat);
    t.Known("sys", r.run.low.sys);
    t.Known("bus", r.run.low.bus);
    t.Known("endbat", r.run.recent.bat);
    t.Known("endsys", r.run.recent.sys);
    t.Known("endbus", r.run.recent.bus);
}

// The header X-Becky-Power, see power_report.h. Empty when nothing could be read.
inline void PowerText(const Volts& now, const Volts& low, int percent, int external, char* out, size_t size)
{
    Text t(out, size);
    t.Known("bat", now.bat);
    t.Known("sys", now.sys);
    t.Known("bus", now.bus);
    t.Known("percent", percent);
    t.Known("ext", external);
    t.Known("lowbat", low.bat);
    t.Known("lowsys", low.sys);
    t.Known("lowbus", low.bus);
}

// The header X-Becky-Crash, see power_report.h. Task names come from a dump in flash: only harmless characters pass.
inline void CrashText(const char* task, uint32_t pc, uint32_t cause, uint32_t address, const uint32_t* trace, size_t depth,
                      bool corrupted, const char* app, char* out, size_t size)
{
    const auto clean = [](const char* in, char* to, size_t n) {
        size_t i = 0;
        for (; in[i] && i + 1 < n; i++) {
            const char c  = in[i];
            const bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' ||
                            c == '-' || c == '.';
            to[i] = ok ? c : '_';
        }
        to[i] = 0;
    };
    const auto hex8 = [](uint32_t v, char* b) { snprintf(b, 9, "%08lx", (unsigned long)v); };
    Text t(out, size);
    char b[96];
    clean(task, b, 17);
    t.Add("task", b[0] ? b : "unknown");
    hex8(pc, b);
    t.Add("pc", b);
    t.Number("cause", cause);
    hex8(address, b);
    t.Add("addr", b);
    clean(app, b, 17);
    if (b[0]) t.Add("app", b);
    if (corrupted) t.Number("bad", 1);
    size_t n = 0;
    b[0]     = 0;
    for (size_t i = 0; i < std::min<size_t>(depth, 8); i++) {
        n += (size_t)snprintf(b + n, sizeof(b) - n, "%s%08lx", i ? "," : "", (unsigned long)trace[i]);
    }
    if (n) t.Add("trace", b);
}

}  // namespace power_log
