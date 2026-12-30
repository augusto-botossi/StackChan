#!/usr/bin/env python3
"""How the robot cut the recording, in the logs (X-Becky-Mic, 2026-12-29): python3 -m unittest test_becky_mic"""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import becky_hearing as H
import becky_server as bs

FULL = "vad=4230; pre=1480; len=3860; resets=1; since=2100"
VALUES = {"vad": 4230, "pre": 1480, "len": 3860, "resets": 1, "since": 2100}


class Parse(unittest.TestCase):
    def test_values(self):
        p = bs.parse_mic
        self.assertEqual(p(FULL), VALUES)
        self.assertEqual(p("vad=900; pre=700; len=2500; resets=0"), {"vad": 900, "pre": 700, "len": 2500, "resets": 0})
        self.assertEqual(p(" LEN = 5 ;new=5;vad=x;pre=-3"), {"len": 5})
        for bad in (None, "", "vad", "vad=", "vad=abc", "vad=-1", "vad=99999999", "vad=1.5", ";;==;", "x" * 5000, "vad=\u0661"):
            self.assertIsNone(p(bad), bad)

    def test_text(self):
        self.assertEqual(bs.mic_text(VALUES), "kept 3860 ms, from 1480 ms before speech was noticed; "
                         "noticed 4230 ms into the recording; 1 restart(s), the last 2100 ms before that")
        self.assertEqual(bs.mic_text({"vad": 600, "pre": 600, "len": 2500, "resets": 0}), "kept 2500 ms, from 600 ms before "
                         "speech was noticed; noticed 600 ms into the recording (kept from its very start); no restart")
        for k, v in VALUES.items():
            self.assertIsInstance(bs.mic_text({k: v}), str)      # any field may be missing


class OverHttp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai",
                          log_path=os.path.join(self.dir.name, "log"))
        self.sent = []

        def post(messages, *a):
            self.sent.append(messages)
            return {"message": {"content": "Jupiter is the largest planet."}}
        self.b._post_chat = post
        self.b.hearing = H.Hearing("http://127.0.0.1:9", clips_dir=self.dir.name)
        self.heard = {"text": "What is the largest planet?", "lang": None, "ms": 1}
        self.b.hearing.transcribe = lambda pcm, lang=None, rate=0: self.heard
        self.srv = bs.serve(self.b, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.dir.cleanup()

    def go(self, header, path="/ask_audio"):
        data = b"\1\0" * 8000 if path == "/ask_audio" else json.dumps({"question": "What is the largest planet?"}).encode()
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.srv.server_port, path), data,
                                     {"X-Becky-Mic": header} if header else {})
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            self.reply = urllib.request.urlopen(req, timeout=10).read()
        return self.last("log"), self.last("index.jsonl"), err.getvalue()

    def last(self, name):
        path = os.path.join(self.dir.name, name)
        return json.loads(open(path).read().splitlines()[-1]) if os.path.exists(path) else None

    def test_with_the_header(self):
        line, clip, log = self.go(FULL)
        self.assertEqual(self.reply, b"Jupiter is the largest planet.")
        self.assertEqual((line["mic"], clip["mic"]), (VALUES, VALUES))
        self.assertEqual(log.count("[mic] kept 3860 ms"), 1)
        for n in ("4230", "1480", "3860", "2100"):               # never for the model
            self.assertNotIn(n, str(self.sent))

    def test_older_firmware_and_nonsense(self):
        for header in (None, "nonsense; vad=loud"):
            line, clip, log = self.go(header)
            self.assertEqual(self.reply, b"Jupiter is the largest planet.")
            self.assertFalse("mic" in line or "mic" in clip or "[mic]" in log)

    def test_not_the_value_of_the_question_before(self):
        self.go(FULL)
        self.assertNotIn("mic", self.go(None)[0])
        self.go(FULL)
        self.assertNotIn("mic", self.go(None, "/ask")[0])

    def test_nothing_heard_and_no_ears(self):
        self.heard = {"text": "[Music]", "ms": 1}
        self.assertEqual(self.go(FULL)[1]["mic"], VALUES)

        def down(*a, **k):
            raise OSError("down")
        self.b.hearing.transcribe = down
        with self.assertRaises(urllib.error.HTTPError):
            self.go(FULL)
        self.assertEqual((self.last("index.jsonl")["heard"], self.last("index.jsonl")["mic"]), (None, VALUES))


if __name__ == "__main__":
    unittest.main()
