#!/usr/bin/env python3
"""The rest of an answer over a new connection after a Wi-Fi loss (2026-12-29): python3 -m unittest test_becky_resume"""
import contextlib
import http.client
import io
import json
import socket
import threading
import time
import unittest

import becky_server as bs
import becky_speech as S

TEXT = "One is here. Two is here. Three is here."


def synth(text):                                     # 1.5 s, every sample different from its neighbours
    base = sum(text.encode()) * 7
    return b"".join(((base + i * 13) % 65536).to_bytes(2, "little") for i in range(24000))


WANT = b"".join(synth(t) for t in ("One is here.", "Two is here.", "Three is here."))


class Resume(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai")
        self.b.speech = S.Speech(synth=synth, log=self.log.append, lead_ms=0, gap_ms=0, pace=2.0)
        self.srv = bs.serve(self.b, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def get(self, path="/speech/stream", headers={"X-Becky-Resume": "1"}):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        c.connect()
        sock = c.sock                                # http.client lets go of it when the answer has no length
        c.request("GET", path, headers=headers)
        r = c.getresponse()
        r.sock = sock
        return r

    def rest(self, job, got):
        return self.get("/speech/stream?job=%s&from=%d" % (job, got))

    def reset(self, r):                              # what a robot does that is back with a new connection
        r.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0\0\0\0\0")
        r.close()
        r.sock.close()

    def test_nothing_lost_nothing_twice(self):
        for how in ("silent", "reset", "odd byte", "twice"):
            with self.subTest(how), contextlib.redirect_stderr(io.StringIO()):
                job = self.b.speech.start(TEXT, "pt")
                r = self.get()
                self.assertEqual(r.getheader("X-Becky-Job"), str(job.id))
                got = r.read(40001 if how == "odd byte" else 40000)
                if how == "reset":
                    self.reset(r)
                    time.sleep(0.5)
                r2 = self.rest(job.id, len(got))     # "silent": the tower has noticed nothing yet
                self.assertEqual((r2.status, r2.getheader("X-Becky-Job")), (200, str(job.id)))
                if how == "twice":
                    got += r2.read(30000)
                    r2 = self.rest(job.id, len(got))
                got += r2.read()
                self.assertEqual(len(got), len(WANT))
                self.assertTrue(got == WANT)
                self.assertFalse(job.cancel.is_set())
        self.assertTrue(any("the robot is back on a new connection" in m for m in self.log))

    def test_stuck_send(self):
        """The robot reads nothing for a while (a dead radio): the send of the tower hangs, and the new connection frees it."""
        self.b.speech.pace = 0
        self.b.speech.synth = self.b.speech._test_synth = lambda t: synth(t) * 40        # far more than the buffers take
        job = self.b.speech.start("One is here.", "pt")
        r = self.get()
        got = r.read(1000)
        time.sleep(1.0)
        before = len(job.record)
        time.sleep(0.3)
        self.assertEqual(len(job.record), before)    # it hangs
        got += self.rest(job.id, len(got)).read()
        self.assertTrue(got == synth("One is here.") * 40)

    def test_lost_after_the_last_byte_went_out(self):
        job = self.b.speech.start("One is here.", "pt")
        r = self.get()
        got = r.read()
        self.assertEqual(self.rest(job.id, len(got)).read(), b"")
        self.assertTrue(self.rest(job.id, 20000).read() == got[20000:])

    def test_while_she_thinks(self):
        job = self.b.speech.start_open("One is here.", "pt")
        r = self.get()
        got = r.read(48028)
        self.reset(r)
        r = self.rest(job.id, len(got))
        got += r.read(20000)
        self.b.speech.finish(job, "Two is here.")
        got += r.read()
        self.assertTrue(got.startswith(S.Speech.marker(1) + synth("One is here.")))
        self.assertTrue(got.endswith(S.Speech.marker(3) + synth("Two is here.")))
        for kind in (1, 2, 3):
            self.assertEqual(got.count(S.Speech.marker(kind)), 1)

    def test_refused(self):
        job = self.b.speech.start(TEXT, "pt")
        self.assertEqual(self.rest(job.id, 0).status, 404)                       # never opened
        r = self.get()
        r.read(1000)
        for path in ("?job=%d&from=9999999" % job.id, "?job=%d&from=0" % (job.id + 1), "?job=%d&from=-1" % job.id, "?job=x&from=0"):
            self.assertEqual(self.get("/speech/stream" + path).status, 404, path)
        newer = self.b.speech.start("Two is here.", "pt")
        self.assertEqual(self.rest(job.id, 1000).status, 404)                    # another question came
        self.assertTrue(self.get().read() == synth("Two is here."))
        self.assertNotEqual(newer.id, job.id)

    def test_touch_ends_it(self):
        for headers, longest in (({"X-Becky-Resume": "1"}, 1.0 + 1.5), ({}, 1.5)):
            with self.subTest(headers):
                S.Speech.RESUME_WAIT_S = 1.0
                self.addCleanup(setattr, S.Speech, "RESUME_WAIT_S", 5.0)
                job = self.b.speech.start(TEXT, "pt")
                r = self.get(headers=headers)
                self.assertEqual(r.getheader("X-Becky-Job"), str(job.id) if headers else None)
                r.read(1000)
                t = time.time()
                self.reset(r)
                self.assertTrue(job.cancel.wait(5))
                self.assertLess(time.time() - t, longest)
                self.assertTrue(job.finished or time.sleep(0.2) or job.finished)


class Log(unittest.TestCase):
    BASE = {"up": 100, "drops": 0, "stall": 9400, "at": 1400, "off": 0, "ping": 15, "pong": 0}

    def test_what_the_line_says(self):
        for extra, words in (
                ({"ps": 0, "sw": 9200, "kick": 2540, "ip": 900, "got": 1300, "res": 1},
                 ("power saving was OFF when it began, switched 9.2 s before", "AGAIN 2.5 s after the data stopped", "address after 0.9 s",
                  "sound data after 1.3 s: the reconnect ended it", "new connection (1x)")),
                ({"ps": 1, "sw": 1400, "why": 1}, ("power saving was ON when it began", "no reconnect: the tower cannot resume")),
                ({"ps": 0, "sw": 1, "kick": 2500}, ("no address in time", "the reconnect did not help")),
                ({"conn": 7000}, ("the question before took 7.0 s to connect",))):
            text = bs.link_text(dict(self.BASE, **extra))
            for w in words:
                self.assertIn(w, text)
        self.assertNotIn("power saving", bs.link_text(dict(self.BASE, stall=200, ps=0, sw=5)))

    def test_all_values_arrive(self):
        names = ("up drops reason tries down ago stall at off busy ping pong nomem low ps sw kick ip got why res conn ram block "
                 "psram").split()
        header = "; ".join("%s=%d" % (n, 999999) for n in names)
        self.assertEqual(len(bs.parse_link(header)), len(names))
        for n in names:
            self.assertIsInstance(bs.link_text({n: 5}), str)


if __name__ == "__main__":
    unittest.main()
