#include <cmath>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#include "hal/board/load_test.h"

using namespace power_log;

namespace {

int failures = 0;

template <typename A, typename B>
void equal(const char* what, const A& got, const B& want)
{
    if (got == want) return;
    std::cerr << "FAILED " << what << ": " << got << ", expected " << want << '\n';
    failures++;
}

const Loads kUsual{}, kLow{true, true, true};

// A battery with 0.4 ohm up to the base and 0.2 ohm more to the head, and what the loads draw.
struct Robot {
    LoadTest t;
    int64_t now = 1000;
    bool ready = true, touched = false;
    int extra = 0;  // mA
    std::vector<StageResult> sent;

    explicit Robot(bool low_load = true) : t(low_load) {}
    int Current() const
    {
        const Loads l  = t.Want();
        const int move = !l.still && now / 1000 % 5 == 0 ? 500 : 0;
        return 300 + move + (l.leds ? 0 : 10) + (l.dim ? 0 : 60) + extra;
    }
    void Run(int64_t ms)
    {
        for (const int64_t end = now + ms; now < end; now += 50) {
            const int i = Current();
            const Volts v{(int16_t)(4000 - i * 6 / 10), (int16_t)(4010 - i * 6 / 10), kNone};
            StageResult r;
            if (t.Tick(now, ready, touched, v, Meter{(int16_t)i, (int16_t)(4000 - i * 4 / 10)}, r)) sent.push_back(r);
            touched = false;
        }
    }
};

}  // namespace

int main()
{
    // 1. Raw values.
    equal("400 mA", MeterFromRaw(1600, 3040).ma, 400);
    equal("3.8 V", MeterFromRaw(1600, 3040).mv, 3800);
    equal("charging is negative", MeterFromRaw((uint16_t)-2800, 3040).ma, -700);
    equal("limits", MeterFromRaw(0x8000, 0xffff).ma == -8192 && MeterFromRaw(0x7fff, 0xffff).mv == 32767, true);

    // 2. Worst since the last report that arrived.
    SinceReport s;
    s.Add({3900, 3800, -1}, {400, 3950});
    s.Add({-1, -1, -1}, {900, 3700});
    s.Add({3850, -1, -1}, {});
    Worst w = s.Send();
    equal("worst", w.low.bat == 3850 && w.low.sys == 3800 && w.base == 3700 && w.ma == 900, true);
    s.Add({3950, 3950, -1}, {200, 3960});
    equal("kept until it arrives", s.Send().ma, 900);
    s.Reached();
    equal("then gone", s.Send().ma == kNoCurrent && s.Send().base == kNone, true);
    s.Add({}, {-50, 3900});
    s.Add({}, {});
    equal("negative current is known", s.Send().ma, -50);

    // 3. The whole comparison.
    Robot r;
    equal("before the first tick", r.t.Want() == kUsual, true);
    r.Run(4900);
    equal("waits", r.t.Running(), false);
    equal("as usual while it waits", r.t.Want() == kUsual, true);
    r.Run(200);
    equal("begins", r.t.Running(), true);
    const Loads want[] = {kUsual, {true, false, false}, {true, true, false}, kLow, kUsual};
    for (const Loads& l : want) {
        equal("loads of the stage", r.t.Want() == l, true);
        equal("not the low-load mode", r.t.LowLoad(), false);
        r.Run(7000);
    }
    equal("five stages", r.sent.size(), 5u);
    equal("then low", r.t.Want() == kLow && r.t.LowLoad() && !r.t.Running(), true);
    for (size_t i = 0; i < r.sent.size(); i++) {
        const StageResult& a = r.sent[i];
        equal("order", (int)a.stage, (int)i);
        equal("number", (int)a.test, 1);
        equal("5 s of samples", a.n >= 99 && a.n <= 101, true);
    }
    equal("still < usual", r.sent[1].ma < r.sent[0].ma && r.sent[0].hima == 870, true);
    equal("dim", r.sent[3].ma, 300);
    equal("again as at the beginning", std::abs(r.sent[4].ma - r.sent[0].ma) < 60, true);
    equal("0.4 ohm", std::lround(-100.0 * r.sent[0].vib / r.sent[0].vii), 40);
    equal("0.6 ohm", std::lround(-100.0 * r.sent[0].vih / r.sent[0].vii), 60);
    equal("nothing moved", r.sent[1].vii, 0);
    r.ready = false;
    r.Run(60000);
    r.ready = true;
    r.Run(600000);
    equal("once only", r.sent.size(), 5u);
    StageResult x;
    equal("cable: nothing to tell", r.t.Cable(x), false);
    equal("cable: all as usual", r.t.Want() == kUsual && !r.t.LowLoad(), true);
    r.Run(60000);
    equal("next time on battery: again", r.sent.size() == 10 && r.sent[9].test == 2, true);

    // 4. Broken off in each stage, for each reason: at once, low from then on, later again.
    for (int stage = 0; stage < 5; stage++) {
        for (int why = 1; why <= 4; why++) {
            Robot q;
            q.Run(5100 + stage * 7000 + 3000);
            equal("results before", (int)q.sent.size(), stage);
            StageResult c;
            if (why == 1) q.ready = false;
            if (why == 2) q.touched = true;
            if (why == 4) q.extra = 1600;
            if (why == 3) {
                equal("cable", q.t.Cable(c), true);
                equal("cable: usual", q.t.Want() == kUsual, true);
            } else {
                q.Run(50);
                c = q.sent.back();
                equal("low at once", q.t.Want() == kLow && q.t.LowLoad(), true);
            }
            equal("why", (int)c.stop, why);
            equal("where", (int)c.stage, stage);
            q.ready = true;
            q.extra = 0;
            const size_t before = q.sent.size();
            q.Run(14000);
            if (why != 3) equal("rests", q.t.Want() == kLow && q.sent.size() == before, true);
            q.Run(40000);
            equal("again, but not after a low voltage", q.sent.size() - before, why == 4 ? 0u : 5u);
        }
    }
    {
        Robot q;  // the wake word before it begins
        q.Run(2000);
        q.ready = false;
        q.Run(50);
        equal("wake word while it waits: low", q.t.Want() == kLow && q.sent.empty(), true);
        for (int i = 0; i < 6; i++) {
            q.ready = true;
            q.Run(18000);
            q.ready = false;
            q.Run(1000);
        }
        equal("three tries", q.sent.size(), 3u);
        equal("stays low", q.t.LowLoad(), true);
        q.ready = true;
        q.Run(100000);
        equal("no fourth", q.sent.size(), 3u);
    }
    {
        Robot q(false);  // without the low-load mode
        q.Run(60000);
        equal("compares all the same", q.sent.size(), 5u);
        equal("but nothing is switched down", q.t.Want() == kUsual && !q.t.LowLoad(), true);
    }
    {
        LoadTest t(true);  // no INA226
        std::vector<StageResult> sent;
        for (int64_t now = 0; now < 60000; now += 50) {
            StageResult a;
            if (t.Tick(now, true, false, {3800, 3800, -1}, {}, a)) sent.push_back(a);
        }
        equal("no meter: five empty stages", sent.size() == 5 && sent[0].n == 0, true);
        char b[240];
        LoadText(sent[1], b, sizeof(b));
        equal("no meter", std::string(b), "test=1; stage=still; n=0");
    }

    // 5. Texts.
    char b[240];
    LoadText(r.sent[1], b, sizeof(b));
    equal("text", std::string(b).rfind("test=1; stage=still; n=", 0), 0u);
    StageResult m;
    m.test = 255;
    m.n = 100;
    m.ma = m.hima = -8192;
    m.base = m.bat = m.sys = m.lowsys = 16383;
    m.vii = 67108864;
    m.vib = m.vih = -268435456;
    LoadText(m, b, sizeof(b));
    equal("the longest is whole", std::string(b).find("vih=-268435456") != std::string::npos, true);
    m.stop = Stop::Touch;
    LoadText(m, b, sizeof(b));
    equal("broken off", std::string(b), "test=255; stage=aborted; why=touch");

    if (failures == 0) std::cout << "all load_test tests passed\n";
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
