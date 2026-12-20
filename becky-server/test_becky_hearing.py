#!/usr/bin/env python3
"""
Offline tests for becky_hearing.py and the server's POST /ask_audio (Phase 2, hearing). A fake ASR service stands in
for becky_asr.py (no faster-whisper needed).

Run:   python3 -m unittest -v test_becky_hearing
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import becky_hearing as H
import becky_server as bs


class FakeASR(BaseHTTPRequestHandler):
    reply = {"text": "What time is it?", "lang": "en", "lang_prob": 0.98, "ms": 420, "model": "fake"}
    got = []

    def do_GET(self):
        self._json({"ok": True})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        FakeASR.got.append((self.path, self.rfile.read(n)))
        self._json(FakeASR.reply)

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class CleanTests(unittest.TestCase):
    def test_noise_tags(self):
        for t in ("[Music]", " [Music].", "(crying) (crying) (crying) (crying).", "[SIDE CONVERSATION].", "...", "",
                  "Legendas pela comunidade Amara.org", "Obrigado por assistir!", "Thanks for watching!"):
            self.assertEqual(H.clean_heard(t), "", t)

    def test_real_questions(self):
        for t in ("What time is it?", "Quem é Joaquim Pereira Saltimbanco?", "Toca uma bossa nova.",
                  "Play some music (jazz).", "Obrigado!"):
            self.assertEqual(H.clean_heard(t), t.strip(), t)


class StubBecky:
    model = "stub"
    radio = None
    warming = False
    speech = None

    def __init__(self):
        self.asked = []
        self.hearing = None

    def ask(self, payload):
        self.asked.append(payload)
        if payload.get("lang") == "pt":
            return {"ok": True, "lang": "pt", "answer": "São 14 horas."}
        return {"ok": True, "answer": "It is 2:30 PM."}

    def ollama_reachable(self):
        return True


class AskAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.asr = HTTPServer(("127.0.0.1", 0), FakeASR)
        threading.Thread(target=cls.asr.serve_forever, daemon=True).start()
        cls.asr_url = "http://127.0.0.1:%d" % cls.asr.server_port

    @classmethod
    def tearDownClass(cls):
        cls.asr.shutdown()
        cls.asr.server_close()

    def setUp(self):
        self.clips = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.clips)
        FakeASR.got = []
        FakeASR.reply = {"text": "What time is it?", "lang": "en", "lang_prob": 0.98, "ms": 420, "model": "fake"}
        self.becky = StubBecky()
        self.becky.hearing = H.Hearing(self.asr_url, clips_dir=self.clips)
        httpd = bs.serve(self.becky, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.base = "http://127.0.0.1:%d" % httpd.server_address[1]

    def post(self, pcm, headers=None):
        req = urllib.request.Request(self.base + "/ask_audio", data=pcm, headers=dict(headers or {}))
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8"), r.headers

    def index(self):
        with open(os.path.join(self.clips, "index.jsonl"), encoding="utf-8") as f:
            return [json.loads(l) for l in f]

    def test_english_question(self):
        pcm = b"\x01\x00" * 16000
        facts = {"town": "Recklinghausen", "temperature_c": 21}
        status, body, headers = self.post(pcm, {"X-Becky-Facts": json.dumps(facts),
                                                "X-Becky-Module-Text": urllib.parse.quote("What time is it?")})
        self.assertEqual(status, 200)
        self.assertEqual(body, "It is 2:30 PM.")
        self.assertEqual(urllib.parse.unquote(headers["X-Becky-Heard"]), "What time is it?")
        self.assertEqual(headers["X-Becky-Heard-Lang"], "en")
        self.assertEqual(self.becky.asked[0], {"question": "What time is it?", "facts": facts, "lang": None})
        self.assertEqual(FakeASR.got[0], ("/transcribe", pcm))
        rows = self.index()
        self.assertEqual(rows[0]["heard"], "What time is it?")
        self.assertEqual(rows[0]["module_text"], "What time is it?")
        self.assertEqual(rows[0]["answer"], "It is 2:30 PM.")
        self.assertEqual(rows[0]["audio_ms"], 1000)
        self.assertTrue(os.path.exists(os.path.join(self.clips, rows[0]["file"])))

    def test_stackchan_rate_passed_on(self):
        pcm = b"\x01\x00" * 24000
        self.post(pcm, {"X-Becky-Rate": "24000"})
        self.assertEqual(FakeASR.got[0], ("/transcribe?rate=24000", pcm))
        row = self.index()[0]
        self.assertEqual(row["rate"], 24000)
        self.assertEqual(row["audio_ms"], 1000)
        import wave
        with wave.open(os.path.join(self.clips, row["file"])) as w:
            self.assertEqual(w.getframerate(), 24000)

    def test_bad_rate_ignored(self):
        self.post(b"\x01\x00" * 8000, {"X-Becky-Rate": "999999"})
        self.assertEqual(FakeASR.got[0][0], "/transcribe")

    def test_portuguese_goes_to_pt_path(self):
        FakeASR.reply = {"text": "Que horas são?", "lang": "pt", "lang_prob": 0.95, "ms": 400, "model": "fake"}
        status, body, headers = self.post(b"\x01\x00" * 8000)
        self.assertEqual(body, "São 14 horas.")
        self.assertEqual(self.becky.asked[0]["lang"], "pt")
        self.assertEqual(urllib.parse.unquote(headers["X-Becky-Heard"]), "Que horas são?")

    def test_noise_is_204_and_saved(self):
        FakeASR.reply = {"text": "[Music]", "lang": "en", "lang_prob": 0.4, "ms": 300, "model": "fake"}
        status, body, headers = self.post(b"\x01\x00" * 8000)
        self.assertEqual(status, 204)
        self.assertEqual(self.becky.asked, [])
        self.assertEqual(self.index()[0]["raw"], "[Music]")

    def test_utf8_facts_header(self):
        facts = {"town": "Bad Schandau an der Röder"}
        raw = json.dumps(facts, ensure_ascii=False).encode("utf-8").decode("latin-1")   # how UTF-8 bytes arrive
        self.post(b"\x01\x00" * 8000, {"X-Becky-Facts": raw})
        self.assertEqual(self.becky.asked[0]["facts"], facts)

    def test_ears_off(self):
        self.becky.hearing = None
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post(b"\x01\x00" * 8000)
        self.assertEqual(cm.exception.code, 503)

    def test_asr_down(self):
        self.becky.hearing = H.Hearing("http://127.0.0.1:9", clips_dir=self.clips)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post(b"\x01\x00" * 8000)
        self.assertEqual(cm.exception.code, 503)
        self.assertIsNone(self.index()[0]["heard"])     # the recording is still kept


if __name__ == "__main__":
    unittest.main()


class ScriptTests(unittest.TestCase):
    def test_foreign_script(self):
        import becky_hearing as H
        self.assertTrue(H.foreign_script("Плей сам яз."))
        self.assertTrue(H.foreign_script("Play some джаз"))
        self.assertFalse(H.foreign_script("Play some jazz."))
        self.assertFalse(H.foreign_script("Onde nós estamos? Ação, pão, Gonçalves."))
        self.assertFalse(H.foreign_script("It is 12:14 PM."))
        self.assertFalse(H.foreign_script(""))
