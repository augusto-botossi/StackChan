#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>

#include "hal/board/power_log.h"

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

std::string text(const Restart& r, uint32_t dropped = 0)
{
    char b[320];
    RestartText(r, dropped, b, sizeof(b));
    return b;
}

// Memory after a power loss: anything.
Memory noise(uint8_t fill)
{
    Memory m;
    memset(static_cast<void*>(&m), fill, sizeof(m));
    return m;
}

}  // namespace

int main()
{
    equal("the usual CRC-32", Crc32("123456789", 9), 0xCBF43926u);

    // First start, memory full of anything: unknown, never zeros.
    for (int fill = 0; fill < 256; fill++) {
        Memory m = noise((uint8_t)fill);
        Run run;
        uint32_t seq = 77, dropped = 0;
        Restart r;
        equal("nothing before the start", Oldest(m, r, dropped), false);
        RemoveOldest(m);  // harmless
        AddPowerChip(m, 1, 2, 3);
        Begin(m, 1, run, seq);
        equal("one restart", Oldest(m, r, dropped), true);
        equal("unknown run", text(r, dropped), "reset=1; run=unknown");
        equal("first run", run.boot, 1u);
    }

    // A whole run, then a brownout.
    Memory m = noise(0xA5);
    Run run;
    uint32_t seq = 0, dropped = 0;
    Restart r;
    Begin(m, 1, run, seq);
    AddPowerChip(m, 0x2041, 0x04, 0x08);
    Oldest(m, r, dropped);
    equal("power chip", text(r), "reset=1; on=04; off=08; status=2041; run=unknown");
    RemoveOldest(m);
    equal("told", Oldest(m, r, dropped), false);

    run.up_ms = 5400500;
    run.step_ms = 5400380;
    run.step = (uint8_t)Step::MicBegin;
    run.percent = 83;
    run.external = 0;
    run.low.Lowest({3600, 3500, 0});
    run.recent.Lowest({3700, 3550, 10});
    SaveRun(m, run, seq);
    Memory kept = m;
    Begin(m, 9, run, seq);
    Oldest(m, r, dropped);
    equal("the run before", text(r), "reset=9; run=1; up=5400; step=mic_begin; for=120; percent=83; ext=0; bat=3600; sys=3500; "
                                     "bus=0; endbat=3700; endsys=3550; endbus=10");
    equal("the next run", run.boot, 2u);
    equal("nothing carried over", (int)run.low.bat, (int)kNone);

    // A power chip that did not answer: its values are left out.
    AddPowerChip(m, -1, -1, -1);
    Oldest(m, r, dropped);
    equal("no power chip", text(r).find("on="), std::string::npos);

    // Every single damaged byte of the newest copy is noticed, and the copy before it is used.
    const size_t newest = NewestRun(kept) - kept.run;
    const uint32_t older = kept.run[newest ^ 1].seq;
    for (size_t i = 0; i < sizeof(SealedRun); i++) {
        Memory d = kept;
        reinterpret_cast<uint8_t*>(&d.run[newest])[i] ^= 0x10;
        const SealedRun* n = NewestRun(d);
        equal("the other copy", n ? n->seq : 0u, older);
        reinterpret_cast<uint8_t*>(&d.run[newest ^ 1])[i] ^= 0x10;
        equal("both damaged", NewestRun(d) == nullptr, true);
    }
    for (size_t i = 0; i < sizeof(SealedWaiting); i++) {
        Memory d = m;
        reinterpret_cast<uint8_t*>(&d.waiting)[i] ^= 0x01;
        equal("damaged list", Oldest(d, r, dropped), false);
    }
    // The number of the write may run over.
    Memory o = noise(0);
    o.run[0].Seal(run, 0xFFFFFFFFu);
    o.run[1].Seal(run, 0u);
    equal("overflow", NewestRun(o)->seq, 0u);

    // The tower is away for many restarts: ordinary ones go first, the crash stays.
    m = noise(0xFF);
    for (int reset : {4, 3, 3, 3, 3, 9}) Begin(m, (uint8_t)reset, run, seq);
    std::string order;
    uint32_t lost = 0;
    while (Oldest(m, r, dropped)) {
        order += std::to_string(r.reset) + " ";
        lost += dropped;
        RemoveOldest(m);
    }
    equal("kept", order, "4 3 9 ");
    equal("dropped", lost, 3u);

    // Lowest values.
    RecentLow recent;
    equal("nothing yet", (int)recent.Low().bat, (int)kNone);
    recent.Add(1000, {3900, 3800, 5000});
    recent.Add(1200, {3500, kNone, 4400});
    recent.Add(5900, {3950, 3850, 5050});
    equal("still recent", (int)recent.Low().bat, 3500);
    equal("a failed reading does not count", (int)recent.Low().sys, 3800);
    recent.Add(6000, {3950, 3850, 5050});
    equal("gone after some seconds", (int)recent.Low().bat, 3950);
    recent.Add(60000, {kNone, kNone, kNone});
    equal("no old values after a break", (int)recent.Low().bat, (int)kNone);

    SinceQuestion since;
    since.Add({3500, 3400, 4400});
    equal("first", (int)since.Send().bat, 3500);
    since.Add({3900, 3800, 5000});
    equal("not reached: kept", (int)since.Send().bat, 3500);
    since.Add({3700, 3600, 4900});  // measured while the tower was answering
    since.Reached();
    equal("reached: from here on", (int)since.Send().bat, 3700);

    // Texts.
    char b[320];
    PowerText({3912, 3780, 4980}, {3801, 3650, 4850}, 83, 1, b, sizeof(b));
    equal("question", std::string(b), "bat=3912; sys=3780; bus=4980; percent=83; ext=1; lowbat=3801; lowsys=3650; lowbus=4850");
    PowerText({}, {}, -1, -1, b, sizeof(b));
    equal("nothing known, nothing sent", std::string(b), "");

    const uint32_t trace[16] = {0x42001234, 0x42005678, 0xffffffff, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13};
    CrashText("power\r\nX: y", 0x4200abcd, 28, 0, trace, 2, false, "55289f342", b, sizeof(b));
    equal("crash", std::string(b), "task=power__X__y; pc=4200abcd; cause=28; addr=00000000; app=55289f342; trace=42001234,42005678");
    CrashText("", 0xffffffff, 0xffffffff, 0xffffffff, trace, 16, true, "0123456789abcdef0123", b, sizeof(b));
    equal("the longest crash is whole", std::string(b).size() > 150 && std::string(b).substr(std::string(b).size() - 8) == "00000005", true);

    // The longest report fits; a small buffer cuts between values, never inside one.
    Restart big;
    big.have_run = 1;
    big.reset = 255;
    big.on = big.off = 255;
    big.status = 0x7fff;
    big.run = Run{0xffffffff, 0xffffffff, 0, (uint8_t)Step::CloudAgent, 100, 1, 0, {16383, 16383, 16383}, {16383, 16383, 16383}};
    const std::string whole = text(big, 0xffffffff);
    equal("whole", whole.find("endbus=16383") != std::string::npos, true);
    equal("room left", whole.size() < 300, true);
    for (size_t size = 1; size < whole.size(); size++) {
        std::string guard(size + 8, '#');
        RestartText(big, 0, guard.data(), size);
        equal("stays inside", guard.substr(size), "########");
        const std::string cut = guard.c_str();
        equal("no half value", cut.empty() || whole.find(cut.substr(cut.rfind(' ') + 1)) != std::string::npos, true);
    }
    equal("unknown step", std::string(StepName(200)), "unknown");

    if (failures == 0) std::cout << "all power_log tests passed\n";
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
