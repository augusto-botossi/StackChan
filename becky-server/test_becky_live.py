#!/usr/bin/env python3
"""The robot on its battery (X-Becky-Live, GET /power) and the power chip's settings (X-Becky-Regs), firmware 1.6.2.14,
2026-12-29: python3 -m unittest test_becky_live"""
import contextlib
import http.client
import io
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest

import becky_server as bs

LIVE = "seq=12; up=340; why=wake; step=wake_word; percent=83; bat=3912; sys=3780; lowbat=3801; lowsys=3650"
REGS = "r22=06; r23=3f; r24=06; r25=1b; r26=08; r27=00; now=20; want=20"


class Parse(unittest.TestCase):
    def test_live(self):
        self.assertEqual(bs.live_text(bs.parse_live(LIVE)),
                         "on battery no. 12: WAKE WORD; battery 3912 mV, system 3780 mV; battery at 83 %; lowest since the report "
                         "before: battery 3801 mV, system 3650 mV; step wake_word, 5 min 40 s after the start")
        self.assertEqual(bs.live_text(bs.parse_live("seq=1; why=battery; sys=3700")), "on battery no. 1: NOW ON BATTERY; system 3700 mV")
        for bad in (None, "", "x", "seq=1", "bat=3900", LIVE + "\n", LIVE + "\x1b[31m", LIVE.replace("83", "101"),
                    LIVE.replace("3650", "20001"), LIVE.replace("3650", "99999999999"), LIVE + " " * 400):
            self.assertTrue(bs.parse_live(bad) is None or bad == LIVE.replace("3650", "99999999999"), bad)
        self.assertNotIn("lowsys", bs.parse_live(LIVE.replace("3650", "99999999999")))     # not a number we know: left out

    def test_regs(self):
        self.assertEqual(bs.regs_text(bs.parse_regs(REGS)),
                         "power chip settings at this start: switch-off at low converter voltage: was ON (0x3f), now OFF (0x20); "
                         "switches off when the system voltage falls below 3.2 V (0x24 = 0x06); 0x22 = 0x06, 0x25 = 0x1b, "
                         "0x26 = 0x08, 0x27 = 0x00")
        self.assertIn("CHANGE FAILED, wanted 0x20", bs.regs_text(bs.parse_regs(REGS.replace("now=20", "now=3f"))))
        self.assertIn("was OFF (0x20), now ON (0x3f);", bs.regs_text(bs.parse_regs("r23=20; now=3f; want=3f; r24=00")))
        self.assertIn("could NOT be read", bs.regs_text(bs.parse_regs("r22=06")))
        for bad in (None, "", "r23=3F", "r23=3", "x=1", REGS + "\r", "r23=3f" + " " * 400):
            self.assertIsNone(bs.parse_regs(bad), bad)

    def test_current(self):
        self.assertEqual(bs.live_text(bs.parse_live("seq=2; why=time; step=ready; bat=3774; sys=3640; lowbat=3700; lowsys=3600; "
                                                    "base=3790; lowbase=3750; ma=412; hima=980; low=1")),
                         "on battery no. 2: battery 3774 mV, system 3640 mV, in the base 3790 mV, current 412 mA; lowest since the "
                         "report before: battery 3700 mV, system 3600 mV, in the base 3750 mV, current up to 980 mA; low-load mode; "
                         "step ready")
        self.assertIn("current -30 mA (charging)", bs.live_text(bs.parse_live("seq=2; bat=3774; ma=-30")))
        self.assertIsNone(bs.parse_live("seq=2; bat=3774; ma=-20000"))

    def test_load(self):
        for bad in (None, "", "x", "test=1", "stage=usual; n=3", "test=1; stage=usual; n=3; ma=1", "test=1; stage=other"):
            self.assertIsNone(bs.parse_load(bad), bad)
        c = bs.LoadComparison()

        def run(cell, cable, move=300, screen=60, stages=("usual", "still", "leds", "dim", "again"), test=1):
            lines, fall = [], 0
            for name in stages:
                i, n = 400 - (screen if name == "dim" else 0), 100
                samples = [i + (move if name in ("usual", "again") and k % 10 == 0 else 0) for k in range(n)]
                base = [4000 - fall - cell * x for x in samples]
                head = [b - cable * i for b in base]          # the servos' current does not go to the head
                mi, mb, mh = sum(samples) / n, sum(base) / n, sum(head) / n
                cov = lambda v, m: int(sum((x - mi) * (y - m) for x, y in zip(samples, v)) / n)
                lines += c.add(bs.parse_load("test=%d; stage=%s; n=%d; ma=%d; hima=%d; base=%d; bat=%d; sys=3700; lowsys=3600; vii=%d; "
                                             "vib=%d; vih=%d" % (test, name, n, mi, max(samples), mb, mh, cov(samples, mi),
                                                                 cov(base, mb), cov(head, mh))))
                fall += 10
            return lines
        good = run(0.2, 0.05)
        self.assertEqual(len(good), 6)
        self.assertEqual(good[0], "load comparison no. 1, as usual: mean current 430 mA (highest 700 mA), battery in the base 3914 mV, at "
                                  "the head 3894 mV, system 3700 mV (lowest 3600 mV); 100 samples")
        for text in ("a still head saves 30 mA; LEDs off saves 0 mA; a dimmed screen saves 60 mA", "fell by 40 mV by itself",
                     "plug about 0.20 ohm: normal", "head very roughly 0.05 ohm: normal", "(the limits are estimates)"):
            self.assertIn(text, good[5])
        self.assertIn("about 0.90 ohm: weak cell or bad contact in the base", run(0.9, 0.05)[5])
        bad_cable = run(0.2, 0.5)[5]
        self.assertIn("about 0.20 ohm: normal", bad_cable)
        self.assertIn("bad contact or cable", bad_cable)
        nothing = run(0.2, 0.05, move=0, screen=0)[5]
        self.assertIn("cell unknown", nothing)
        self.assertIn("head unknown", nothing)
        # broken off, sent twice, a stage missing, no meter
        lines = run(0.2, 0.05, stages=("usual", "still"), test=2)
        self.assertEqual(c.add(bs.parse_load("test=2; stage=still; n=0")), [])
        lines += c.add(bs.parse_load("test=2; stage=aborted; why=wake"))
        self.assertEqual(lines[2], "load comparison no. 2, broken off: the wake word came")
        self.assertIn("a still head saves 30 mA; resistance", lines[3])
        self.assertEqual(c.add(bs.parse_load("test=3; stage=aborted; why=cable")), ["load comparison no. 3, broken off: a cable was plugged in"])
        for stages in (("dim", "again"), ("again",), ("usual", "leds", "again")):
            self.assertIn("RESULT", run(0.2, 0.05, stages=stages, test=4)[-1])
        self.assertEqual(c.add(bs.parse_load("test=5; stage=usual; n=0")),
                         ["load comparison no. 5, as usual: nothing measured (no answer from the current meter)"])

    def test_limit(self):
        now = [0.0]
        limit = bs.LineLimit(burst=5, per_second=1.0, clock=lambda: now[0])
        self.assertEqual([limit.take() for _ in range(8)], [0] * 5 + [None] * 3)    # the server itself allows 20
        now[0] = 1.0
        self.assertEqual([limit.take(), limit.take()], [3, None])
        for i in range(30):                          # what the robot sends at most
            now[0] += 2.0
            self.assertIsNotNone(limit.take())

    def test_what_the_firmware_writes(self):
        main = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware", "main")
        if not os.path.exists(os.path.join(main, "hal", "board", "power_live.h")):
            self.skipTest("no firmware source here")
        code = r"""
#include "hal/board/power_live.h"
#include <cstdio>
using namespace power_log;
int main() {
    char b[280];
    for (int why = 0; why < 3; why++) for (int step = 0; step <= (int)Step::Count; step++) {
        LiveText(0xffffffff, 0xffffffff, (LiveWhy)why, step, 100, {16383, 16383, 16383}, {{16383, 16383, 16383}, 32767, -8192}, b, sizeof(b), {-8192, 32767}, true); puts(b);
    }
    LiveText(1, 2, LiveWhy::Time, 5, -1, {3900, -1, -1}, {}, b, sizeof(b)); puts(b);
    StageResult m; m.test = 255; m.n = 101; m.ma = m.hima = -8192; m.base = m.bat = m.sys = m.lowsys = 16383;
    m.vii = 67108864; m.vib = m.vih = -268435456;
    for (int i = 0; i < (int)Stage::Count; i++) { m.stage = (Stage)i; LoadText(m, b, sizeof(b)); puts(b); }
    for (int i = 1; i <= (int)Stop::Low; i++) { m.stop = (Stop)i; LoadText(m, b, sizeof(b)); puts(b); }
    m = StageResult(); LoadText(m, b, sizeof(b)); puts(b);
    uint8_t reg = 0x3f;
    const auto s = SetSwitchOffBits(true, [&](uint8_t& v) { v = reg; return true; }, [&](uint8_t v) { reg = v; return true; });
    const int first[6] = {6, 0x3f, 6, 0x1b, 8, 0};
    RegsText(first, s, b, sizeof(b)); puts(b);
}"""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "t.cpp")
            with open(src, "w") as f:
                f.write(code)
            subprocess.run(["g++", "-std=c++17", "-I", main, src, "-o", src + ".bin"], check=True)
            lines = subprocess.run([src + ".bin"], check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(lines.pop(), REGS)
        loads = [x for x in lines if x.startswith("test=")]
        self.assertEqual(len(loads), 10)
        for line in loads:
            self.assertEqual(len(bs.parse_load(line)), len(line.split(";")), line)
            bs.load_text(bs.parse_load(line))
        for line in set(lines) - set(loads):
            self.assertEqual(len(bs.parse_live(line)), len(line.split(";")), line)     # every field is understood


class OverHttp(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai",
                     log_path=os.path.join(d.name, "log"))
        b.ollama_reachable = lambda: self.asked.append(1) or True
        self.asked = []
        self.srv = bs.serve(b, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def get(self, path, headers, times=1):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            for _ in range(times):
                c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
                c.request("GET", path, headers=headers)
                r = c.getresponse()
                r.read()
                c.close()
        return r, [x for x in err.getvalue().splitlines() if not (x.startswith("[http]") and path != "/power")]

    def test_power(self):
        r, lines = self.get("/power", {"X-Becky-Live": LIVE})
        self.assertEqual((r.status, len(lines)), (204, 1))
        self.assertTrue(lines[0].startswith("[power] on battery no. 12: WAKE WORD; battery 3912 mV"))
        for bad in ("", "seq=1; bat=1 EVIL\x1b", "E" * 5000):
            r, lines = self.get("/power", {"X-Becky-Live": bad})
            self.assertEqual((r.status, len(lines)), (400, 1))
            self.assertTrue(lines[0].startswith("[http]"))
        self.assertEqual(self.get("/power", {})[0].status, 400)
        self.assertEqual(self.get("/powers", {"X-Becky-Live": LIVE})[0].status, 404)
        self.assertEqual(self.asked, [])             # never asks the model server

    def test_load(self):
        r, lines = self.get("/power", {"X-Becky-Live": LIVE, "X-Becky-Load": "test=1; stage=aborted; why=touch"})
        self.assertEqual((r.status, len(lines)), (204, 2))
        self.assertEqual(lines[1], "[power] load comparison no. 1, broken off: she was touched or moved")
        r, lines = self.get("/power", {"X-Becky-Live": LIVE, "X-Becky-Load": "\x1b[31mEVIL"})
        self.assertEqual((r.status, len(lines)), (204, 1))

    def test_opened_in_advance(self):
        s = socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5)
        time.sleep(0.5)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            s.sendall(("GET /power HTTP/1.0\r\nX-Becky-Live: %s\r\n\r\n" % LIVE).encode())
            answer = b""
            while part := s.recv(100):               # to the end, as the robot does
                answer += part
            self.assertTrue(answer.startswith(b"HTTP/1.0 204"))
            s.close()
            socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5).close()    # never used
            time.sleep(0.2)
        self.assertEqual(len(err.getvalue().splitlines()), 1, err.getvalue())

    def test_flood(self):
        r, lines = self.get("/power", {"X-Becky-Live": LIVE}, 60)
        self.assertEqual(r.status, 204)
        self.assertLessEqual(len(lines), 30)

    def test_regs_are_confirmed(self):
        r, lines = self.get("/health", {"X-Becky-Regs": REGS})
        self.assertEqual(r.headers["X-Becky-Got"], "regs")
        self.assertEqual(len(lines), 1)
        r, lines = self.get("/health", {"X-Becky-Regs": "\x1b[31mEVIL"})
        self.assertEqual((r.headers["X-Becky-Got"], lines), ("regs", ["[power] a regs report that cannot be read (9 characters)"]))
        r, lines = self.get("/health", {})
        self.assertEqual((r.headers["X-Becky-Got"], lines), (None, []))


if __name__ == "__main__":
    unittest.main()
