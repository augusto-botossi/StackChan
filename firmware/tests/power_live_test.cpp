#include <cstdlib>
#include <iostream>
#include <string>

#include "hal/board/power_live.h"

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

// A power chip with one register.
struct Chip {
    uint8_t reg;
    int reads_fail  = 0;      // this many reads fail first
    bool write_fail = false;
    int writes      = 0;

    SwitchOff Set(bool ignore)
    {
        return SetSwitchOffBits(ignore, [&](uint8_t& v) { if (reads_fail > 0) { reads_fail--; return false; } v = reg; return true; },
                                [&](uint8_t v) { writes++; if (write_fail) return false; reg = v; return true; });
    }
};

// Runs the schedule in steps of 100 ms; returns how many reports went out.
struct Robot {
    LiveSchedule s;
    int64_t now = 100000;
    LiveResult answer = LiveResult::Ok;
    LiveWhy last = LiveWhy::Time;
    int64_t last_at = -1;

    int Run(int64_t ms)
    {
        int sent = 0;
        for (const int64_t end = now + ms; now < end; now += 100) {
            if (s.DueIn(now) == 0) {
                last    = s.Begin();
                last_at = now;
                equal("one at a time", s.DueIn(now), -1);
                s.Done(now, answer);
                sent++;
            }
        }
        return sent;
    }
};

}  // namespace

int main()
{
    // 1. Register 0x23: for every value only bits 0-4 change.
    for (int v = 0; v < 256; v++) {
        Chip c{(uint8_t)v};
        const SwitchOff s = c.Set(true);
        equal("cleared", (int)c.reg, v & 0xe0);
        equal("before", s.before, v);
        equal("after", s.after, v & 0xe0);
        equal("written only if needed", c.writes, (v & 0x1f) ? 1 : 0);
        Chip back{(uint8_t)(v & 0xe0)};
        back.Set(false);
        equal("undo sets them", (int)back.reg, (v & 0xe0) | 0x1f);
    }
    {
        Chip c{0x3f, 9};
        const SwitchOff s = c.Set(true);
        equal("not read: not written", c.writes, 0);
        equal("not read: unchanged", (int)c.reg, 0x3f);
        equal("not read: reported", s.before == -1 && s.after == -1 && s.want == -1, true);
        Chip w{0x3f, 0, true};
        const SwitchOff f = w.Set(true);
        equal("failed write shows", f.after == 0x3f && f.want == 0x20, true);
    }
    char b[200];
    const int first[6] = {6, 0x3f, -1, 0x1b, 8, 0};
    RegsText(first, SwitchOff{0x3f, 0x20, 0x20}, b, sizeof(b));
    equal("registers", std::string(b), "r22=06; r23=3f; r25=1b; r26=08; r27=00; now=20; want=20");
    const int none[6] = {-1, -1, -1, -1, -1, -1};
    RegsText(none, SwitchOff{}, b, sizeof(b));
    equal("no register read", std::string(b), "");

    // 2. When to send.
    Robot r;
    r.s.Power(r.now, 1);
    r.s.Wake(r.now);
    equal("USB power: nothing", r.Run(600000), 0);
    r.s.Power(r.now, -1);
    equal("not known: nothing changes", r.Run(10000), 0);
    r.s.Power(r.now, 0);
    equal("unplugged: at once", r.s.DueIn(r.now), 0);
    equal("first minute", r.Run(60000), 30);
    r.Run(2000);
    equal("then slow", r.Run(300000), 10);
    equal("why", r.last == LiveWhy::Time, true);
    r.s.Wake(r.now);
    const int64_t woke = r.now;
    equal("wake word: at once", r.Run(100), 1);
    equal("wake word: said so", r.last == LiveWhy::Wake && r.last_at == woke, true);
    equal("three seconds after the wake word", r.Run(2900), 9);
    equal("a minute after the wake word", r.Run(57000), 29);
    r.s.Power(r.now, -1);
    equal("a failed reading does not stop it", r.s.OnBattery(), true);
    r.s.Power(r.now, 1);
    equal("plugged in: stops", r.Run(600000), 0);

    // The wake word while a report is on its way.
    r.s.Power(r.now, 0);
    r.s.Begin();
    r.s.Wake(r.now);
    equal("only one on its way", r.s.DueIn(r.now), -1);
    r.s.Done(r.now, LiveResult::Ok);
    equal("then the wake word at once", r.s.DueIn(r.now), 0);
    equal("as such", r.s.Begin() == LiveWhy::Wake, true);
    r.s.Done(r.now, LiveResult::Ok);

    // Something to tell.
    r.Run(70000);
    r.s.Soon(r.now);
    equal("told at once", r.s.DueIn(r.now), 0);
    r.Run(100);

    // The tower is away: 5, 10, 20, 40, 60, 60 ... s.
    r.answer = LiveResult::NoAnswer;
    r.Run(2100);
    const int in_10_min = r.Run(600000);
    equal("few tries while the tower is away", in_10_min >= 11 && in_10_min <= 13, true);
    r.Run(6000);
    r.s.Wake(r.now);
    equal("the wake word tries once", r.Run(5000), 1);
    for (int i = 0; i < 50; i++) r.s.Wake(r.now), r.Run(100);
    equal("but not more often than every 5 s", r.Run(100) <= 1, true);
    r.answer = LiveResult::Ok;
    r.Run(61000);
    r.s.Wake(r.now);
    r.Run(100);
    equal("back to normal", r.Run(10000), 13);

    // An older tower: ten minutes of silence, also after the wake word.
    r.answer = LiveResult::NotSupported;
    r.Run(2100);
    r.s.Wake(r.now);
    equal("not supported", r.Run(590000), 0);
    equal("asks again later", r.Run(20000), 1);

    // 3. Texts.
    LiveText(12, 340, LiveWhy::Wake, (uint8_t)Step::WakeWord, 83, {3912, 3780, -1}, {{3801, 3650, -1}}, b, sizeof(b));
    equal("report", std::string(b), "seq=12; up=340; why=wake; step=wake_word; percent=83; bat=3912; sys=3780; lowbat=3801; lowsys=3650");
    LiveText(1, 2, LiveWhy::Time, 5, -1, {3900, -1, -1}, {{}, 3700, -12}, b, sizeof(b), {-8, 3790}, true);
    equal("current", std::string(b), "seq=1; up=2; why=time; step=ready; bat=3900; base=3790; lowbase=3700; ma=-8; hima=-12; low=1");
    char full[280];  // as in power_live.cc
    LiveText(0xffffffff, 0xffffffff, LiveWhy::Battery, (uint8_t)Step::CloudAgent, 100, {16383, 16383, 0}, {{16383, 16383, 0}, 32767, -8191}, full,
             sizeof(full), {-8191, 32767}, true);
    equal("the longest report is whole", std::string(full).find("low=1") != std::string::npos, true);
    equal("204", LiveAnswer("HTTP/1.0 204 No") == LiveResult::Ok, true);
    equal("404", LiveAnswer("HTTP/1.0 404 No") == LiveResult::NotSupported, true);
    equal("500", LiveAnswer("HTTP/1.0 500 In") == LiveResult::NoAnswer, true);
    for (const char* bad : {"", "H", "HTTP/1.", "HTTP/1.0", "HTTP/1.0 ", "SSH-2.0-Open"}) {
        equal(bad, LiveAnswer(bad) == LiveResult::NoAnswer, true);
    }

    if (failures == 0) std::cout << "all power_live tests passed\n";
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
