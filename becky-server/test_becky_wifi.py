#!/usr/bin/env python3
"""The robot's signal strength in the logs (X-Becky-Wifi, 2026-12-29): python3 -m unittest test_becky_wifi"""
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.request

import becky_server as bs
import becky_speech as S


class Parse(unittest.TestCase):
    def test_values(self):
        p = bs.parse_wifi
        self.assertEqual(p("rssi=-67; ch=6; last_min=-81; last_empty=2"), {"rssi": -67, "ch": 6, "last_min": -81, "last_empty": 2})
        self.assertEqual(p("rssi=-67;new=5;ch=x"), {"rssi": -67})
        for bad in (None, "", "rssi", "rssi=", "rssi=abc", "rssi=5", "rssi=-999999999", ";;==;", "x" * 5000, "rssi=\u0661"):
            self.assertIsNone(p(bad), bad)

    def test_text(self):
        self.assertEqual(bs.wifi_text({"rssi": -67, "ch": 6, "last_min": -81, "last_empty": 2}),
                         "signal -67 dBm, channel 6; last answer: weakest -81 dBm, buffer empty 2x")
        self.assertEqual(bs.wifi_text({"rssi": -67}), "signal -67 dBm")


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
        self.b.speech = S.Speech("http://x", urls={"en": "http://x"}, synth=lambda text: b"\1\0" * 1600, pace=0)
        self.b.speech.available = lambda lang: True
        self.srv = bs.serve(self.b, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.dir.cleanup()

    def go(self, header):
        url, h = "http://127.0.0.1:%d" % self.srv.server_port, {"X-Becky-Wifi": header} if header else {}
        body = json.dumps({"question": "What is the largest planet?"}).encode()
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
            text = urllib.request.urlopen(urllib.request.Request(url + "/ask_text", body, h), timeout=10).read()
            sound = urllib.request.urlopen(urllib.request.Request(url + "/speech/stream", None, h), timeout=10).read()
        self.assertEqual((text, b"\1\0" * 1600 in sound), (b"Jupiter is the largest planet.", True))
        return json.loads(open(self.b.log_path).read().splitlines()[-1]), err.getvalue()

    def test_with_the_header(self):
        line, log = self.go("rssi=-67; ch=6")
        self.assertEqual(line["wifi"], {"rssi": -67, "ch": 6})
        self.assertIn("[wifi] /ask_text: signal -67 dBm, channel 6", log)
        self.assertNotIn("67", str(self.sent))                  # never for the model

    def test_older_firmware_and_nonsense(self):
        for header in (None, "nonsense; rssi=loud"):
            line, log = self.go(header)
            self.assertNotIn("wifi", line)
            self.assertNotIn("[wifi]", log)

    def test_not_the_value_of_the_question_before(self):
        self.go("rssi=-67")
        self.assertNotIn("wifi", self.go(None)[0])


if __name__ == "__main__":
    unittest.main()
