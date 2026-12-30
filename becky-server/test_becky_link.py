#!/usr/bin/env python3
"""The robot's Wi-Fi losses and stalls in the logs (X-Becky-Link, 2026-12-29): python3 -m unittest test_becky_link"""
import contextlib
import io
import json
import socket
import os
import tempfile
import threading
import time
import unittest
import urllib.request

import becky_server as bs
import becky_speech

FULL = ("up=5400; drops=2; reason=200; tries=5; down=12400; ago=35; stall=9700; at=1000; off=9100; busy=40; ping=17; pong=3; nomem=2; low=14; ram=41; block=20; "
        "psram=2100")
VALUES = {"up": 5400, "drops": 2, "reason": 200, "tries": 5, "down": 12400, "ago": 35, "stall": 9700, "at": 1000, "off": 9100,
          "busy": 40, "ping": 17, "pong": 3, "nomem": 2, "low": 14, "ram": 41, "block": 20, "psram": 2100}


class Parse(unittest.TestCase):
    def test_values(self):
        self.assertEqual(bs.parse_link(FULL), VALUES)
        longest = "; ".join("%s=999999" % k for k in VALUES)     # longer than any real one, still read to the end
        self.assertEqual(len(bs.parse_link(longest)), len(VALUES))
        for bad in (None, "", "drops", "drops=x", "drops=-1", ";;=;", "x" * 5000):
            self.assertIsNone(bs.parse_link(bad), bad)

    def test_text(self):
        self.assertEqual(bs.link_text(VALUES), "Wi-Fi lost 2x since the start 90 min ago, the last time 35 s ago for 12.4 s "
                         "(reason 200, 5 failed attempts); last answer: longest wait for data 9.7 s, 1.0 s after the start, "
                         "9.1 s of it without Wi-Fi, the router answered 3 of 17 pings, download code away for up to 40 ms, "
                         "RAM requests failed 2x, lowest RAM 14 KB; RAM free 41 KB, largest block 20 KB, external 2100 KB")
        self.assertEqual(bs.link_text({"up": 120, "drops": 0}), "Wi-Fi never lost since the start 2 min ago")
        for k, v in VALUES.items():
            self.assertIsInstance(bs.link_text({k: v}), str)

    def test_lost_start(self):
        m = bs.parse_mic("vad=1680; pre=0; len=26000; resets=0; lost=2300")
        self.assertEqual(m["lost"], 2300)
        self.assertIn("the first 2300 ms LOST", bs.mic_text(m))


class OverHttp(unittest.TestCase):
    def test_logged_and_never_for_the_model(self):
        with tempfile.TemporaryDirectory() as d:
            b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai",
                         log_path=os.path.join(d, "log"))
            sent = []

            def post(messages, *a):
                sent.append(messages)
                return {"message": {"content": "Jupiter is the largest planet."}}
            b._post_chat = post
            srv = bs.serve(b, "127.0.0.1", 0)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                for header, want in ((FULL, VALUES), (None, None), ("nonsense", None)):
                    req = urllib.request.Request("http://127.0.0.1:%d/ask_text" % srv.server_port,
                                                 json.dumps({"question": "What is the largest planet?"}).encode(),
                                                 {"X-Becky-Link": header} if header else {})
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                        reply = urllib.request.urlopen(req, timeout=10).read()
                    self.assertEqual(reply, b"Jupiter is the largest planet.")
                    line = json.loads(open(os.path.join(d, "log")).read().splitlines()[-1])
                    self.assertEqual(line.get("link"), want)
                    self.assertEqual("[link]" in err.getvalue(), bool(want))
            finally:
                srv.shutdown()
                srv.server_close()
            for n in ("5400", "12400", "9700", "9100"):
                self.assertNotIn(n, str(sent))


class Watch(unittest.TestCase):
    """A real connection whose other end stops reading for a while."""
    def test_a_program_that_does_not_read(self):
        with socket.create_server(("127.0.0.1", 0)) as srv:
            robot = socket.socket()
            robot.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)      # before connecting: the first window
            robot.connect(srv.getsockname())
            tower, _ = srv.accept()
        self.addCleanup(robot.close)
        self.addCleanup(tower.close)
        tower.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        got = []

        def read_late():
            time.sleep(1.6)
            while sum(got) < 60000:
                got.append(len(robot.recv(65536)))
        t = threading.Thread(target=read_late)
        t.start()
        w = becky_speech.TcpWatch(tower)
        w.begin()
        tower.sendall(b"x" * 60000)
        w.end()
        text = w.close()
        t.join()
        self.assertIn("resends on this connection: ", text)
        self.assertRegex(text, r"in the longest wait: \d+ resends, \d+ packets back from the robot, \d+ bytes accepted, its window 0 to ")
        self.assertFalse(w.thread.is_alive())

    def test_no_details_no_harm(self):
        a, b = socket.socketpair()               # not a TCP connection
        with a, b:
            w = becky_speech.TcpWatch(a)
            w.begin()
            w.end()
            self.assertEqual(w.close(), "")


if __name__ == "__main__":
    unittest.main()
