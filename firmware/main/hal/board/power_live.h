/*
 * The battery while she runs on it, sent to the tower as it happens (2026-12-29): after a power loss the robot remembers
 * nothing, the tower's log does. And the switch that decides whether a short dip may turn her off.
 *
 * 1. GET /power on the tower, only on battery, for its log only:
 *      X-Becky-Live: seq=12; up=340; why=wake; step=wake_word; percent=83; bat=3912; sys=3780; lowbat=3801; lowsys=3650
 *    seq  = number of the report since the start, up = seconds since the start, low... = lowest since the report before
 *    why  = battery (she has just lost the USB power, or was started without it), wake (the wake word) or time
 *    Every 2 s in the first minute after the USB power went or the wake word came, otherwise every 30 s; after the wake word
 *    every 0.3 s for the first 3 s. base, ma, lowbase, hima, low and the header X-Becky-Load: see load_test.h.
 *    The connection for the next report is opened in advance: at the wake word one packet is enough, sent before our own
 *    loads start. One small request at a time, from a task of its own with the lowest priority; longer and longer pauses while the tower does not answer.
 *    A tower without this path (before update16) answers 404: then 10 minutes of silence.
 *
 * 2. X-Becky-Regs, with each request until the tower confirms it ("regs" in X-Becky-Got), once per start:
 *      r22=06; r23=3f; r24=06; r25=1b; r26=08; r27=00; now=20; want=20
 *    the power chip's switch-off settings as they were found, hex; now = register 0x23 read again after the change; want = what
 *    it should be. A register that could not be read is left out.
 *
 * No ESP-IDF here, so that it can be tested on the tower. Not thread-safe, the caller locks.
 */
#pragma once

#include "load_test.h"
#include "power_log.h"

// 1 = the power chip does not switch everything off when one of its converters falls below 85 % of its voltage (register 0x23,
//     bits 0-4 = 0); the ESP32's own brownout detector then restarts her instead.
// 0 = it does, as delivered by the maker (bits = 1). For going back: the chip keeps the setting while it has a battery or USB
//     power, so older firmware alone does not bring it back.
#ifndef BECKY_IGNORE_SHORT_DIPS
#define BECKY_IGNORE_SHORT_DIPS 1
#endif

namespace power_log {

constexpr uint8_t kDcdcLowBits = 0x1f;  // AXP2101 register 0x23: DCDC1-5 too low -> power off. Bit 5 (too high) stays.

struct SwitchOff {
    int before = -1;  // -1 = could not be read, then nothing was written
    int want   = -1;
    int after  = -1;
};

// read(uint8_t&) and write(uint8_t) return true on success.
template <typename Read, typename Write>
SwitchOff SetSwitchOffBits(bool ignore_dips, Read read, Write write)
{
    SwitchOff s;
    uint8_t v = 0;
    if (!read(v)) return s;
    s.before = v;
    s.want   = ignore_dips ? (v & ~kDcdcLowBits) : (v | kDcdcLowBits);
    if (s.want != s.before) write((uint8_t)s.want);  // failed: the value read back tells
    if (read(v)) s.after = v;
    return s;
}

// The header X-Becky-Regs. first[] = registers 0x22 to 0x27 as found.
inline void RegsText(const int (&first)[6], const SwitchOff& s, char* out, size_t size)
{
    static const char* const kNames[6] = {"r22", "r23", "r24", "r25", "r26", "r27"};
    Text t(out, size);
    for (int i = 0; i < 6; i++) t.Hex(kNames[i], first[i], 2);
    t.Hex("now", s.after, 2);
    t.Hex("want", s.want, 2);
}

enum class LiveWhy : uint8_t { Time, Battery, Wake };
enum class LiveResult : uint8_t { Ok, NoAnswer, NotSupported };

// When to send. Times in ms.
class LiveSchedule {
public:
    static constexpr int64_t kFastEvery    = 2000;
    static constexpr int64_t kFastFor      = 60000;
    static constexpr int64_t kBurstEvery   = 300;      // after the wake word
    static constexpr int64_t kBurstFor     = 3000;
    static constexpr int64_t kSlowEvery    = 30000;
    static constexpr int64_t kFirstPause   = 5000;     // after a failure, then twice as long each time
    static constexpr int64_t kLongestPause = 60000;
    static constexpr int64_t kUnsupported  = 600000;

    // usb: 1 = there, 0 = not, -1 = not known (then the last known state counts).
    void Power(int64_t now, int usb)
    {
        if (usb < 0) return;
        const bool battery = usb == 0;
        if (battery == _battery) return;
        _battery = battery;
        _wake    = false;
        if (battery) {
            _fast_until = now + kFastFor;
            _next       = now;
            _why        = LiveWhy::Battery;
        }
    }
    void Wake(int64_t now)
    {
        if (!_battery) return;
        _fast_until  = now + kFastFor;
        _burst_until = now + kBurstFor;
        _wake        = true;
    }
    // There is something to tell; not during a pause.
    void Soon(int64_t now)
    {
        if (_battery) _next = std::min(_next, now);
    }
    bool OnBattery() const { return _battery; }

    // ms until the next report is due: 0 = now, -1 = none (USB power, or one is on its way).
    int64_t DueIn(int64_t now) const
    {
        if (!_battery || _busy) return -1;
        // The wake word does not wait for its turn, but it does wait out most of a pause: the tower may be off.
        int64_t at = _next;
        if (_wake) at = _unsupported ? _pause_until : _failed_at >= 0 ? _failed_at + kFirstPause : now;
        if (!_wake && _pause_until > at) at = _pause_until;
        return at > now ? at - now : 0;
    }
    LiveWhy Begin()
    {
        const LiveWhy why = _wake ? LiveWhy::Wake : _why;
        _busy = true;
        _wake = false;
        _why  = LiveWhy::Time;
        return why;
    }
    void Done(int64_t now, LiveResult r)
    {
        _busy = false;
        if (r == LiveResult::Ok) {
            _pause = 0;
            _pause_until = 0;
            _failed_at   = -1;
            _unsupported = false;
            _next = now + (now < _burst_until ? kBurstEvery : now < _fast_until ? kFastEvery : kSlowEvery);
            return;
        }
        _unsupported = r == LiveResult::NotSupported;
        _failed_at   = now;
        _pause       = _unsupported ? kUnsupported : _pause ? std::min(_pause * 2, kLongestPause) : kFirstPause;
        _pause_until = now + _pause;
        if (_unsupported) _pause = 0;
    }

private:
    bool _battery        = false;
    bool _busy           = false;
    bool _wake           = false;
    bool _unsupported    = false;
    LiveWhy _why         = LiveWhy::Time;
    int64_t _next        = 0;
    int64_t _fast_until  = 0;
    int64_t _burst_until = 0;
    int64_t _pause       = 0;
    int64_t _pause_until = 0;
    int64_t _failed_at   = -1;
};

// The header X-Becky-Live.
inline void LiveText(uint32_t seq, uint32_t up_s, LiveWhy why, uint8_t step, int percent, const Volts& now, const Worst& low,
                     char* out, size_t size, const Meter& meter = {}, bool low_load = false)
{
    static const char* const kWhy[] = {"time", "battery", "wake"};
    Text t(out, size);
    t.Number("seq", seq);
    t.Number("up", up_s);
    t.Add("why", kWhy[(size_t)why]);
    t.Add("step", StepName(step));
    t.Known("percent", percent);
    t.Known("bat", now.bat);
    t.Known("sys", now.sys);
    t.Known("lowbat", low.low.bat);
    t.Known("lowsys", low.low.sys);
    t.Known("base", meter.mv);
    t.Known("lowbase", low.base);
    if (meter.ma != kNoCurrent) t.Number("ma", meter.ma);
    if (low.ma != kNoCurrent) t.Number("hima", low.ma);
    if (low_load) t.Number("low", 1);
}

// The first line of the answer: "HTTP/1.0 204 No Content". An answer that is none counts as no answer.
inline LiveResult LiveAnswer(const char* text)
{
    if (strncmp(text, "HTTP/1.", 7) != 0 || !text[7] || text[8] != ' ') return LiveResult::NoAnswer;
    if (text[9] == '2') return LiveResult::Ok;
    return text[9] == '4' ? LiveResult::NotSupported : LiveResult::NoAnswer;
}

}  // namespace power_log
