#include <cstdlib>
#include <iostream>

#include "hal/board/link_log.h"

namespace {

int failures = 0;

void equal(const char* what, int64_t got, int64_t want)
{
    if (got == want) return;
    std::cerr << "FAILED " << what << ": " << got << ", expected " << want << '\n';
    failures++;
}

}  // namespace

int main()
{
    LinkLog link;
    link.connected(500);  // the first connection is not the end of a loss
    equal("no loss yet", link.total_down(1000), 0);

    StallLog stall;
    stall.start(10000, link.total_down(10000));
    stall.data(10100, link.total_down(10100));
    stall.data(11000, link.total_down(11000));
    // The connection is lost 1 s later, two attempts fail, and data comes 0.5 s after it is back.
    link.disconnected(12000, 200);
    link.disconnected(12500, 201);
    link.disconnected(13000, 201);
    equal("down so far", link.last_down(14000), 2000);
    link.connected(20000);
    stall.data(20500, link.total_down(20500));
    stall.data(20600, link.total_down(20600));
    equal("drops", link.drops, 1);
    equal("reason of the loss, not of the attempts", link.reason, 200);
    equal("tries", link.tries, 2);
    equal("down", link.last_down(30000), 8000);
    equal("ago", link.since_drop(30000), 18000);
    equal("stall", stall.longest, 9500);
    equal("stall began", stall.at, 1000);
    equal("stall without connection", stall.off, 8000);

    // Connected all the time, but no data for 9 s.
    stall.start(40000, link.total_down(40000));
    stall.data(41000, link.total_down(41000));
    stall.data(50000, link.total_down(50000));
    equal("stuck download", stall.longest, 9000);
    equal("stuck download, connected", stall.off, 0);

    // Lost before the answer: only the part inside the stall counts.
    link.disconnected(60000, 8);
    stall.start(61000, link.total_down(61000));
    link.connected(63000);
    stall.data(64000, link.total_down(64000));
    equal("part of a loss", stall.off, 2000);
    equal("second loss", link.drops, 2);
    equal("tries start again", link.tries, 0);
    equal("total", link.total_down(70000), 11000);

    // A read that ran into its 5 s limit with a part of its data: the stall is counted from the last byte, in one piece.
    stall.start(80000, 0);
    stall.data(81000, 0);
    stall.data(81040, 0);   // reported at 86040, "5000 ms ago"
    stall.data(90500, 0);
    equal("one stall, not two", stall.longest, 9460);
    equal("where it began", stall.at, 1040);
    stall.data(90400, 0);   // never backwards
    equal("waiting", stall.waiting(90600), 100);

    // When to join the Wi-Fi again.
    using R = ReconnectRule;
    const auto pings = [](R& r, int n) { while (n--) r.ping(); };
    R r;
    r.answer_begins();
    r.pong();                                       // the router answers echo requests
    r.data();
    pings(r, 2);
    equal("two pings are not enough", r.check(1000000, 9000, true, false, false), R::NotYet);
    pings(r, 1);
    equal("2.4 s are not enough", r.check(1000000, 2400, true, false, false), R::NotYet);
    equal("go", r.check(1000000, 2500, true, false, false), R::Go);
    equal("never in an update", r.check(1000000, 2500, true, true, false), R::Update);
    equal("connecting already", r.check(1000000, 2500, true, false, true), R::Down);
    equal("the rest would be lost", r.check(1000000, 2500, false, false, false), R::NoResume);
    r.pong();
    equal("the radio works", r.check(1000000, 9000, true, false, false), R::Answered);
    r.data();
    pings(r, 3);
    equal("go again after data", r.check(1000000, 2500, true, false, false), R::Go);
    r.reconnected(1000000);
    pings(r, 9);
    equal("once per answer", r.check(1009000, 11500, true, false, false), R::Once);
    r.data();
    pings(r, 9);
    equal("once per answer, also after data", r.check(1100000, 9000, true, false, false), R::Once);
    r.answer_begins();
    pings(r, 3);
    equal("next answer, too soon", r.check(1029000, 3000, true, false, false), R::TooSoon);
    equal("next answer, half a minute later", r.check(1030000, 3000, true, false, false), R::Go);

    // An hour of answers in which no reconnect ever helps: three, then no more. One that helps starts the count again.
    for (const bool helps : {false, true}) {
        R u;
        u.pong();
        int kicks = 0;
        for (int64_t t = 0; t < 3600000; t += 20000) {
            u.answer_begins();
            u.data();
            pings(u, 3);
            if (u.check(t, 5000, true, false, false) != R::Go) continue;
            u.reconnected(t);
            kicks++;
            if (helps) u.data();
        }
        equal(helps ? "useful reconnects go on, at most two a minute" : "useless reconnects end", kicks, helps ? 90 : 3);
    }

    R n;
    n.answer_begins();
    pings(n, 3);
    equal("a router that never answers", n.check(5000, 5000, true, false, false), R::NeverAnswered);

    if (failures == 0) std::cout << "all link_log tests passed\n";
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
