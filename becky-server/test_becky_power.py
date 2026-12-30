#!/usr/bin/env python3
"""The robot's power, restarts and crashes in the logs (firmware 1.6.2.12, 2026-12-29): python3 -m unittest test_becky_power"""
import contextlib
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import becky_server as bs

POWER = "bat=3912; sys=3780; bus=4980; percent=83; ext=1; lowbat=3801; lowsys=3650; lowbus=4850"
RESTART = ("reset=9; on=04; off=08; status=2041; run=12; up=5400; step=mic_begin; for=120; percent=83; ext=0; bat=3600; sys=3500; "
           "bus=0; endbat=3700; endsys=3550; endbus=10")
CRASH = "task=mic_rec; pc=4200abcd; cause=28; addr=00000000; app=55289f342; trace=42001234,42005678"
BAD = ("", "x", "reset", "reset=", "reset=-1", "reset=9\x1b[31m", "reset=9; step=\u00e9", "reset=9" + " " * 400, ";;=;", "=9", "run=3")


class Parse(unittest.TestCase):
    def test_power(self):
        self.assertEqual(bs.parse_power(POWER)["lowsys"], 3650)
        self.assertEqual(bs.power_text(bs.parse_power(POWER)),
                         "battery 3912 mV, system 3780 mV, USB 4980 mV; battery at 83 %, external power; "
                         "lowest since the last question: battery 3801 mV, system 3650 mV, USB 4850 mV")
        self.assertEqual(bs.power_text(bs.parse_power("percent=5; ext=0")), "battery at 5 %, on battery")
        for bad in (None, "", "bat", "bat=x", "bat=-1", "bat=99999", "percent=101", "x" * 5000):
            self.assertIsNone(bs.parse_power(bad), bad)

    def test_restart(self):
        self.assertEqual(bs.restart_text(bs.parse_restart(RESTART)),
                         "RESTARTED: BROWNOUT (voltage too low) (9); the run before (no. 12) lasted at least 90 min 0 s, last step "
                         "mic_begin, 120 ms before the last sign of life; battery at 83 %, on battery; lowest battery 3600 mV, "
                         "system 3500 mV, USB 0 mV; in its last 5 s battery 3700 mV, system 3550 mV, USB 10 mV; the power chip "
                         "itself last switched on by USB power plugged in (0x04), off by system voltage too low (0x08), status 0x2041")
        self.assertEqual(bs.restart_text(bs.parse_restart("reset=1; run=unknown")),
                         "RESTARTED: power on (1); the run before is unknown (its memory was lost, as after a power loss)")
        text = bs.restart_text(bs.parse_restart("reset=99; on=00; off=c0; dropped=2; run=3; up=61; step=launcher; for=9"))
        self.assertIn("unknown reason (99)", text)
        self.assertIn("lasted at least 1 min 1 s, last step launcher", text)
        self.assertIn("no voltages measured", text)
        self.assertIn("on by none given (0x00), off by converter voltage too high + too hot (0xc0)", text)
        self.assertIn("2 restart(s) before this one not reported", text)
        for bad in (None,) + BAD:
            self.assertIsNone(bs.parse_restart(bad), bad)
        for part in RESTART.split("; "):         # any single field may be missing
            r = bs.parse_restart(RESTART.replace(part, "x=1", 1))
            self.assertEqual(r is None, part == "reset=9")
            if r:
                self.assertIsInstance(bs.restart_text(r), str)

    def test_crash(self):
        self.assertEqual(bs.crash_text(bs.parse_crash(CRASH)),
                         "CRASHED in task mic_rec at 0x4200abcd, cause 28, address 0x00000000, build 55289f342; "
                         "trace 0x42001234 0x42005678")
        self.assertIn("trace (damaged) 0x", bs.crash_text(bs.parse_crash(CRASH + "; bad=1")))
        self.assertEqual(bs.crash_text(bs.parse_crash("pc=4200abcd")), "CRASHED in task ? at 0x4200abcd")
        for bad in (None, "", "task=x", "pc=xyz", "pc=4200ABCD", "pc=4200abcd\n", CRASH + "\x07", "pc=4200abcd;" * 40):
            self.assertIsNone(bs.parse_crash(bad), bad)
        self.assertNotIn("trace", bs.parse_crash("pc=4200abcd; trace=" + ",".join(["42001234"] * 9)))

    def test_what_the_firmware_writes(self):
        """The firmware's own texts (power_log.h), if its source is next to the server's."""
        main = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "firmware", "main")
        if not os.path.exists(os.path.join(main, "hal", "board", "power_log.h")):
            self.skipTest("no firmware source here")
        code = r"""
#include "hal/board/power_log.h"
#include <cstdio>
using namespace power_log;
int main() {
    char b[320];
    Restart r; r.reset = 9; r.on = 4; r.off = 8; r.status = 0x2041; r.have_run = 1;
    for (int step = 0; step < (int)Step::Count; step++) {
        r.run = Run{12, 5400000, 5399880, (uint8_t)step, 83, 0, 0, {3600, 3500, 0}, {3700, 3550, 10}};
        RestartText(r, 2, b, sizeof(b)); puts(b);
    }
    r.run = Run{0xffffffff, 0xffffffff, 0, 0, -1, -1, 0, {}, {}}; r.on = r.off = r.status = -1;
    RestartText(r, 0xffffffff, b, sizeof(b)); puts(b);
    r.have_run = 0; RestartText(r, 0, b, sizeof(b)); puts(b);
    PowerText({3912, 3780, 4980}, {3801, 3650, 4850}, 83, 1, b, sizeof(b)); puts(b);
    const uint32_t trace[16] = {0x42001234, 0x42005678, 3, 4, 5, 6, 7, 8, 9};
    CrashText("a task; pc=1\n", 0x4200abcd, 0xffffffff, 0xffffffff, trace, 16, true, "55289f342", b, sizeof(b)); puts(b);
}"""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "t.cpp")
            with open(src, "w") as f:
                f.write(code)
            subprocess.run(["g++", "-std=c++17", "-I", main, src, "-o", src + ".bin"], check=True)
            lines = subprocess.run([src + ".bin"], check=True, capture_output=True, text=True).stdout.splitlines()
        crash, power = lines.pop(), lines.pop()
        self.assertEqual(bs.parse_power(power), bs.parse_power(POWER))
        self.assertEqual(len(bs.parse_crash(crash)), 7, crash)
        for line in lines:
            self.assertEqual(len(bs.parse_restart(line)), len(line.split(";")), line)     # every field is understood


class OverHttp(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.log = os.path.join(d.name, "log")
        self.sent = []
        b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai", log_path=self.log)

        def post(messages, *a):
            self.sent.append(messages)
            return {"message": {"content": "Jupiter is the largest planet."}}
        b._post_chat = post
        self.srv = bs.serve(b, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, path, headers, question=True):
        body = json.dumps({"question": "What is the largest planet?"}).encode() if question else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.srv.server_port, path), body, headers)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            try:
                r = urllib.request.urlopen(req, timeout=10)
            except urllib.error.HTTPError as e:
                r = e
            reply = r.read()
        return r, reply, [x for x in err.getvalue().splitlines() if x.startswith("[power]")]

    def test_question(self):
        r, reply, lines = self.ask("/ask_text", {"X-Becky-Power": POWER})
        self.assertEqual(reply, b"Jupiter is the largest planet.")
        self.assertIsNone(r.headers["X-Becky-Got"])
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(open(self.log).read().splitlines()[-1])["power"], bs.parse_power(POWER))
        # A robot with older firmware: the same answer, no line, no field, no new header.
        r, reply, lines = self.ask("/ask_text", {})
        self.assertEqual((reply, lines, r.headers["X-Becky-Got"]), (b"Jupiter is the largest planet.", [], None))
        self.assertNotIn("power", json.loads(open(self.log).read().splitlines()[-1]))
        self.assertNotIn("3912", str(self.sent))

    def test_reports_are_confirmed(self):
        for path, question in (("/health", False), ("/ask_text", True), ("/ask_audio", True)):     # here the ears are off: 503
            r, reply, lines = self.ask(path, {"X-Becky-Restart": RESTART, "X-Becky-Crash": CRASH}, question)
            self.assertEqual(r.headers["X-Becky-Got"], "restart, crash", path)
            self.assertEqual(len(lines), 2)
            self.assertTrue(lines[0].startswith("[power] RESTARTED: BROWNOUT"))
            self.assertTrue(lines[1].startswith("[power] CRASHED in task mic_rec"))
        r, reply, lines = self.ask("/health", {}, False)
        self.assertEqual((r.status, r.headers["X-Becky-Got"], lines), (200, None, []))
        self.assertTrue(json.loads(reply)["ok"])

    def test_nonsense_never_reaches_the_journal(self):
        r, reply, lines = self.ask("/health", {"X-Becky-Restart": "reset=9 \x1b[31mEVIL", "X-Becky-Crash": "E" * 5000}, False)
        self.assertEqual(r.headers["X-Becky-Got"], "restart, crash")
        self.assertEqual(lines, ["[power] a restart report that cannot be read (17 characters)",
                                 "[power] a crash report that cannot be read (5000 characters)"])


if __name__ == "__main__":
    unittest.main()
