/*
 * What draws the battery down? (2026-12-29) Current of the whole robot (INA226 in the base) together with the voltages, and a
 * short comparison with less and less switched on. No ESP-IDF here, so that it can be tested on the tower. Not thread-safe.
 *
 * GET /power on the tower gets two more things (an older tower ignores them):
 *  1. in X-Becky-Live: base = battery voltage at the base (mV), ma = current now, lowbase and hima = lowest / highest since
 *     the report before, low=1 = the low-load mode is on. ma > 0 = the battery is being emptied. A value of the INA226 is the
 *     mean of about 51 ms: a shorter peak shows only in part. Not read = left out.
 *  2. X-Becky-Load, once for each stage of the comparison:
 *       test=1; stage=still; n=98; ma=412; hima=980; base=3790; bat=3781; sys=3800; lowsys=3640; vii=9000; vib=-3100; vih=-4000
 *     test = number of the comparison since the start, n = samples, ma/base/bat/sys = means, vii = variance of the current (mA2),
 *     vib, vih = covariance of the current with base and bat (mA x mV). -vib/vii = resistance from the cell to the base's
 *     measuring point, in ohm. The servos take their current in the base: a move says nothing about the cable to the head
 *     (vih is then about vib). For that only a load in the head counts: the step of the screen, and the wake word.
 *       test=1; stage=aborted; why=wake
 */
#pragma once

#include "power_log.h"

#include <climits>

namespace power_log {

constexpr int16_t kNoCurrent = INT16_MIN;

// One measurement of the INA226.
struct Meter {
    int16_t ma = kNoCurrent;
    int16_t mv = kNone;
};

constexpr uint16_t kMeterConfig  = 0x452F;  // mean of 16, bus 1.1 ms, shunt 2.116 ms, continuous: 51.5 ms without gaps
constexpr uint16_t kMeterDefault = 0x4127;  // as after its power-on

// Shunt register: 2.5 uV per bit over 10 mOhm = 0.25 mA. Bus register: 1.25 mV per bit.
inline Meter MeterFromRaw(uint16_t shunt, uint16_t bus)
{
    Meter m;
    m.ma = (int16_t)((int16_t)shunt / 4);
    m.mv = (int16_t)((bus & 0x7fff) * 5 / 4 > INT16_MAX ? INT16_MAX : (bus & 0x7fff) * 5 / 4);
    return m;
}

// The lowest voltages and the highest current.
struct Worst {
    Volts low;
    int16_t base = kNone;
    int16_t ma   = kNoCurrent;

    void Add(const Volts& v, const Meter& m)
    {
        low.Lowest(v);
        if (m.mv >= 0 && (base < 0 || m.mv < base)) base = m.mv;
        ma = std::max(ma, m.ma);
    }
    void Add(const Worst& w) { Add(w.low, Meter{w.ma, w.base}); }
};

// Since the last report that arrived, like SinceQuestion.
class SinceReport {
public:
    void Add(const Volts& v, const Meter& m) { _new.Add(v, m); }
    Worst Send()
    {
        _sending.Add(_new);
        _new = Worst();
        return _sending;
    }
    void Reached() { _sending = Worst(); }

private:
    Worst _new;
    Worst _sending;
};

// What is switched down.
struct Loads {
    bool still = false;  // the head does not move: the servos let go by themselves 0.2 s after their last move
    bool leds  = false;  // LEDs off
    bool dim   = false;  // screen dimmed

    bool operator==(const Loads& o) const { return still == o.still && leds == o.leds && dim == o.dim; }
    bool operator!=(const Loads& o) const { return !(*this == o); }
};

// Each stage keeps what the one before has switched down. The last one is like the first: it shows how much the battery's
// voltage has fallen by itself in the meantime.
enum class Stage : uint8_t { Usual, Still, Leds, Dim, Again, Count };
enum class Stop : uint8_t { None, Wake, Touch, Cable, Low };

inline Loads StageLoads(Stage s)
{
    if (s == Stage::Usual || s >= Stage::Again) return {};
    return {true, s >= Stage::Leds, s >= Stage::Dim};
}

struct StageResult {
    uint8_t test  = 0;
    Stage stage   = Stage::Usual;
    Stop stop     = Stop::None;  // not None: broken off in this stage, no values
    int n         = 0;
    int ma        = 0, hima = 0, base = 0, bat = 0, sys = kNone, lowsys = kNone;
    int64_t vii = 0, vib = 0, vih = 0;
};

class StageSum {
public:
    void Add(const Volts& v, const Meter& m)
    {
        if (m.ma == kNoCurrent || m.mv < 0 || v.bat < 0) return;  // only complete ones: the resistances need all three
        _n++;
        _i += m.ma;
        _b += m.mv;
        _h += v.bat;
        _ii += (int64_t)m.ma * m.ma;
        _ib += (int64_t)m.ma * m.mv;
        _ih += (int64_t)m.ma * v.bat;
        if (v.sys >= 0) {
            _s += v.sys;
            _ns++;
        }
        _worst.Add(v, m);
    }
    StageResult Result() const
    {
        StageResult r;
        r.n = _n;
        if (!_n) return r;
        r.ma     = (int)(_i / _n);
        r.base   = (int)(_b / _n);
        r.bat    = (int)(_h / _n);
        r.hima   = _worst.ma;
        r.sys    = _ns ? (int)(_s / _ns) : kNone;
        r.lowsys = _worst.low.sys;
        const int64_t nn = (int64_t)_n * _n;
        r.vii = (_n * _ii - _i * _i) / nn;
        r.vib = (_n * _ib - _i * _b) / nn;
        r.vih = (_n * _ih - _i * _h) / nn;
        return r;
    }

private:
    int _n = 0, _ns = 0;
    int64_t _i = 0, _b = 0, _h = 0, _s = 0, _ii = 0, _ib = 0, _ih = 0;
    Worst _worst;
};

// Runs the comparison, once in each stretch on battery, and says what is to be switched down at any time.
class LoadTest {
public:
    static constexpr int64_t kWait    = 5000;   // on battery and idle for so long before it begins
    static constexpr int64_t kSettle  = 2000;   // not measured at the start of a stage: a move ends, the screen fades
    static constexpr int64_t kMeasure = 5000;
    static constexpr int64_t kRetry   = 15000;  // idle for so long after it was broken off
    static constexpr int kTries       = 3;
    static constexpr int kTooLow      = 3400;   // mV, system or base

    explicit LoadTest(bool low_load) : _low_load(low_load) {}

    // Every 50 ms on battery. ready = Becky waits for the wake word. True: `out` is to be sent.
    bool Tick(int64_t now, bool ready, bool touched, const Volts& v, const Meter& m, StageResult& out)
    {
        if (!_battery) {
            _battery = true;
            _over    = false;
            _tries   = 0;
            _idle_at = -1;
        }
        const bool low = (v.sys >= 0 && v.sys < kTooLow) || (m.mv >= 0 && m.mv < kTooLow);
        if (low) _over = true;  // not again on this battery charge
        if (_running) {
            const Stop why = !ready ? Stop::Wake : touched ? Stop::Touch : low ? Stop::Low : Stop::None;
            if (why != Stop::None) return Break(why, out);
            if (now - _stage_at >= kSettle) _sum.Add(v, m);
            if (now - _stage_at < kSettle + kMeasure) return false;
            out       = _sum.Result();
            out.test  = _test;
            out.stage = _stage;
            _stage    = (Stage)((int)_stage + 1);
            _stage_at = now;
            _sum      = StageSum();
            if (_stage == Stage::Count) {
                _running = false;
                _over    = true;
            }
            return true;
        }
        if (_over) return false;
        if (!ready || touched) {
            _idle_at = -1;
            _held    = true;  // she is needed: low load from now on, the comparison waits
            return false;
        }
        if (_idle_at < 0) _idle_at = now;
        if (now - _idle_at >= (_held ? kRetry : kWait)) {
            if (++_tries >= kTries) _over = true;  // the last one; it still runs
            _running  = true;
            _held     = false;
            _stage    = Stage::Usual;
            _stage_at = now;
            _sum      = StageSum();
            _test++;
        }
        return false;
    }
    // A cable is there. True: `out` is to be sent.
    bool Cable(StageResult& out)
    {
        const bool broken = _running && Break(Stop::Cable, out);
        _battery = false;
        _held    = false;
        return broken;
    }
    // At once at the wake word, from any task: not later than the next Tick() the comparison is broken off.
    Loads Want() const
    {
        if (!_battery) return {};
        if (_running) return StageLoads(_stage);
        if (!_over && !_held) return {};  // about to begin: as usual
        return _low_load ? Loads{true, true, true} : Loads{};
    }
    bool Running() const { return _running; }
    bool LowLoad() const { return _low_load && _battery && !_running && (_over || _held); }

private:
    bool Break(Stop why, StageResult& out)
    {
        out       = StageResult();
        out.test  = _test;
        out.stage = _stage;
        out.stop  = why;
        _running  = false;
        _held     = true;
        _idle_at  = -1;
        return true;
    }

    const bool _low_load;
    bool _battery     = false;
    bool _running     = false;
    bool _over        = false;
    bool _held        = false;
    int _tries        = 0;
    uint8_t _test     = 0;
    Stage _stage      = Stage::Usual;
    int64_t _stage_at = 0;
    int64_t _idle_at  = -1;
    StageSum _sum;
};

// The header X-Becky-Load.
inline void LoadText(const StageResult& r, char* out, size_t size)
{
    static const char* const kStage[] = {"usual", "still", "leds", "dim", "again"};
    static const char* const kStop[]  = {"", "wake", "touch", "cable", "low"};
    Text t(out, size);
    t.Number("test", r.test);
    if (r.stop != Stop::None) {
        t.Add("stage", "aborted");
        t.Add("why", kStop[(size_t)r.stop]);
        return;
    }
    t.Add("stage", kStage[(size_t)r.stage]);
    t.Number("n", r.n);
    if (!r.n) return;
    t.Number("ma", r.ma);
    t.Number("hima", r.hima);
    t.Number("base", r.base);
    t.Number("bat", r.bat);
    t.Known("sys", r.sys);
    t.Known("lowsys", r.lowsys);
    t.Number("vii", r.vii);
    t.Number("vib", r.vib);
    t.Number("vih", r.vih);
}

}  // namespace power_log
