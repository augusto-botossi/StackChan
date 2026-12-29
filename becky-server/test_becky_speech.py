#!/usr/bin/env python3
"""
Offline tests for becky_speech.py and the server's /speech/stream route (Phase 2, speaking). No TTS service needed:
a fake synth function stands in for Kitsune.

Run:   python3 -m unittest -v test_becky_speech
"""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

import becky_speech as S
import becky_server as bs


def fake_synth(text):
    """100 ms of audio per word, each sample the word count (easy to check)."""
    words = len(text.split())
    return bytes([words, 0]) * (S.SAMPLE_RATE // 10 * words)


class SplitTests(unittest.TestCase):
    def test_abbreviations_not_cut(self):
        self.assertEqual(S.split_chunks("Dr. Smith lives in St. Louis. The U.S. Army is big."),
                         ["Dr. Smith lives in St. Louis.", "The U.S. Army is big."])

    def test_sentences(self):
        self.assertEqual(S.split_chunks("São 14 horas e 30 minutos. Hoje é quarta-feira!"),
                         ["São 14 horas e 30 minutos.", "Hoje é quarta-feira!"])

    def test_numbers_not_cut(self):
        self.assertEqual(S.split_chunks("Recklinghausen tem 25.234 habitantes. O pico tem 2.995,3 metros."),
                         ["Recklinghausen tem 25.234 habitantes.", "O pico tem 2.995,3 metros."])

    def test_long_sentence_cut_at_comma(self):
        long = ("Machado de Assis foi um escritor brasileiro, considerado por muitos o maior nome da literatura "
                "nacional, fundador da Academia Brasileira de Letras e autor de Dom Casmurro e Memórias Póstumas.")
        parts = S.split_chunks(long)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), long)
        self.assertTrue(all(len(p) <= 160 for p in parts))

    def test_long_first_sentence_cut_early(self):
        self.assertEqual(S.split_chunks("Segundo a Wikipédia, em junho de 2026, Recklinghausen tem 25.871 habitantes."),
                         ["Segundo a Wikipédia,", "em junho de 2026, Recklinghausen tem 25.871 habitantes."])

    def test_short_first_sentence_kept(self):
        self.assertEqual(S.split_chunks("Amanhã é sexta-feira, 18 de dezembro."), ["Amanhã é sexta-feira, 18 de dezembro."])

    def test_only_first_sentence_cut_early(self):
        parts = S.split_chunks("Você tem 3 compromissos amanhã. Às 9 horas, Prayer, com a família e os amigos de sempre.")
        self.assertEqual(parts, ["Você tem 3 compromissos amanhã.", "Às 9 horas, Prayer, com a família e os amigos de sempre."])

    def test_decimal_comma_never_cut(self):
        self.assertEqual(S.split_chunks("O Pico da Neblina, a montanha mais alta do Brasil, tem 2.995,30 metros de altitude."),
                         ["O Pico da Neblina,", "a montanha mais alta do Brasil, tem 2.995,30 metros de altitude."])

    def test_empty(self):
        self.assertEqual(S.split_chunks("  "), [])
        self.assertEqual(S.split_chunks(None), [])

    def test_short_answer(self):
        self.assertEqual(S.split_chunks("Não sei."), ["Não sei."])


class SpeechTests(unittest.TestCase):
    def make(self, synth=fake_synth, **kw):
        return S.Speech(synth=synth, log=lambda m: None, **kw)

    def collect(self, sp, job):
        out = []
        sp.stream(job, out.append)
        return b"".join(out)

    def test_stream_in_order_with_gaps(self):
        sp = self.make(gap_ms=100, lead_ms=50)
        sp.start("Um dois. Três.")
        job = sp.take()
        data = self.collect(sp, job)
        lead, gap = S._silence(50), S._silence(100)
        self.assertEqual(data, lead + fake_synth("Um dois.") + gap + fake_synth("Três."))
        self.assertEqual(job.audio_ms, 300)

    def test_each_job_streamed_once(self):
        sp = self.make()
        self.assertIsNone(sp.take())
        sp.start("Olá.")
        self.assertIsNotNone(sp.take())
        self.assertIsNone(sp.take())

    def test_new_start_cancels_old(self):
        sp = self.make()
        first = sp.start("Primeira resposta.")
        second = sp.start("Segunda resposta.")
        self.assertTrue(first.cancel.is_set())
        self.assertIs(sp.take(), second)

    def test_old_job_dropped(self):
        sp = self.make(max_age_s=0.05)
        sp.start("Olá.")
        time.sleep(0.1)
        self.assertIsNone(sp.take())

    def test_synth_error_ends_stream(self):
        calls = []

        def broken(text):
            calls.append(text)
            if len(calls) > 1:
                raise RuntimeError("boom")
            return fake_synth(text)
        sp = self.make(synth=broken, lead_ms=0)
        sp.start("Um. Dois. Três.")
        job = sp.take()
        self.assertEqual(self.collect(sp, job), fake_synth("Um."))
        self.assertIn("boom", job.error)

    def test_listener_gone_cancels(self):
        sp = self.make()
        sp.start("Um. Dois. Três.")
        job = sp.take()

        def write(_):
            raise BrokenPipeError()
        sp.stream(job, write)
        self.assertTrue(job.cancel.is_set())

    def test_empty_answer_no_job(self):
        sp = self.make()
        self.assertIsNone(sp.start(""))
        self.assertIsNone(sp.take())

    def test_pacing(self):
        # 1 s of audio at 2x real time with a 0.2 s burst: about 0.4 s; the bytes are the same as unpaced
        sp = self.make(synth=lambda text: b"\x01\x00" * S.SAMPLE_RATE, pace=2.0, burst_ms=200, lead_ms=0)
        sp.start("Um.")
        job = sp.take()
        out = []
        t = time.time()
        sp.stream(job, out.append)
        took = time.time() - t
        self.assertEqual(b"".join(out), b"\x01\x00" * S.SAMPLE_RATE)
        self.assertGreater(took, 0.3)
        self.assertLess(took, 1.0)
        self.assertTrue(all(len(p) <= 1600 for p in out))

    def test_retransmit_counter(self):
        n = S.tcp_retransmits()
        self.assertTrue(n is None or n >= 0)

    def test_unreachable_service(self):
        sp = S.Speech(url="http://127.0.0.1:9", log=lambda m: None)
        self.assertFalse(sp.available())


class StubBecky:
    """Just what make_handler needs."""
    model = "stub"
    radio = None
    warming = False

    def __init__(self, result):
        self.result = result
        self.speech = None

    def ask(self, payload):
        return dict(self.result)

    def ollama_reachable(self):
        return True


class RouteTests(unittest.TestCase):
    def serve(self, becky):
        httpd = bs.serve(becky, "127.0.0.1", 0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return "http://127.0.0.1:%d" % httpd.server_address[1]

    def ask_text(self, base, question="Que horas são?"):
        req = urllib.request.Request(base + "/ask_text", data=json.dumps({"question": question}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.read().decode("utf-8"), r.headers

    def test_portuguese_answer_spoken(self):
        becky = StubBecky({"ok": True, "lang": "pt", "answer": "São 14 horas. Hoje é quarta-feira."})
        becky.speech = S.Speech(synth=fake_synth, log=lambda m: None, lead_ms=0, gap_ms=0)
        base = self.serve(becky)
        text, headers = self.ask_text(base)
        self.assertEqual(text, "São 14 horas. Hoje é quarta-feira.")
        self.assertEqual(headers.get("X-Becky-Speech"), "pt")
        with urllib.request.urlopen(base + "/speech/stream", timeout=5) as r:
            audio = r.read()
        self.assertEqual(audio, fake_synth("São 14 horas.") + fake_synth("Hoje é quarta-feira."))
        with self.assertRaises(urllib.error.HTTPError) as cm:      # streamed once
            urllib.request.urlopen(base + "/speech/stream", timeout=5)
        self.assertEqual(cm.exception.code, 404)

    def test_radio_answer_keeps_action(self):
        becky = StubBecky({"ok": True, "lang": "pt", "answer": "Tocando Rádio X.", "action": {"type": "radio_play"}})
        becky.speech = S.Speech(synth=fake_synth, log=lambda m: None)
        _, headers = self.ask_text(self.serve(becky), "Toca uma bossa nova")
        self.assertEqual(headers.get("X-Becky-Action"), "radio_play")
        self.assertEqual(headers.get("X-Becky-Speech"), "pt")

    def test_english_answer_not_spoken(self):
        becky = StubBecky({"ok": True, "answer": "It is 2:30 PM."})
        becky.speech = S.Speech(synth=fake_synth, log=lambda m: None)
        _, headers = self.ask_text(self.serve(becky), "What time is it?")
        self.assertIsNone(headers.get("X-Becky-Speech"))
        self.assertIsNone(headers.get("X-Becky-Action"))

    def test_english_answer_spoken_when_english_voice_on(self):
        becky = StubBecky({"ok": True, "answer": "It is 2:30 PM. Dr. Smith is here."})
        becky.speech = S.Speech(synth=fake_synth, log=lambda m: None, lead_ms=0, gap_ms=0,
                                urls={"en": "http://127.0.0.1:8095"})
        base = self.serve(becky)
        _, headers = self.ask_text(base, "What time is it?")
        self.assertEqual(headers.get("X-Becky-Speech"), "en")
        with urllib.request.urlopen(base + "/speech/stream", timeout=5) as r:
            audio = r.read()
        self.assertEqual(audio, fake_synth("It is 2:30 PM.") + fake_synth("Dr. Smith is here."))

    def test_english_only_voice_leaves_portuguese_to_module(self):
        becky = StubBecky({"ok": True, "lang": "pt", "answer": "Não sei."})
        becky.speech = S.Speech(url="", synth=fake_synth, log=lambda m: None, urls={"en": "http://127.0.0.1:8095"})
        _, headers = self.ask_text(self.serve(becky))
        self.assertIsNone(headers.get("X-Becky-Speech"))

    def test_english_service_down_falls_back(self):
        becky = StubBecky({"ok": True, "answer": "It is 2:30 PM."})
        becky.speech = S.Speech(url="", log=lambda m: None, urls={"en": "http://127.0.0.1:9"})
        _, headers = self.ask_text(self.serve(becky), "What time is it?")
        self.assertIsNone(headers.get("X-Becky-Speech"))

    def test_voice_off(self):
        becky = StubBecky({"ok": True, "lang": "pt", "answer": "Não sei."})
        base = self.serve(becky)
        _, headers = self.ask_text(base)
        self.assertIsNone(headers.get("X-Becky-Speech"))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(base + "/speech/stream", timeout=5)
        self.assertEqual(cm.exception.code, 404)

    def test_service_down_falls_back(self):
        becky = StubBecky({"ok": True, "lang": "pt", "answer": "Não sei."})
        becky.speech = S.Speech(url="http://127.0.0.1:9", log=lambda m: None)
        _, headers = self.ask_text(self.serve(becky))
        self.assertIsNone(headers.get("X-Becky-Speech"))


class QuickResend(unittest.TestCase):
    def test_only_this_connection(self):
        import socket
        a, b = socket.socket(), socket.socket()
        before = b.getsockopt(socket.IPPROTO_TCP, 16)
        S.quick_resend(a)
        self.assertEqual(a.getsockopt(socket.IPPROTO_TCP, 16), 1)
        self.assertEqual(b.getsockopt(socket.IPPROTO_TCP, 16), before)
        a.close()
        b.close()

    def test_a_socket_that_cannot_do_it(self):
        import socket
        a, b = socket.socketpair()
        S.quick_resend(a)
        a.close()
        b.close()


class ShortStart(unittest.TestCase):
    def test_short_first_sentence(self):
        import becky_speech
        c = becky_speech.split_chunks("Sim. Amanhã provavelmente vai chover em boa parte do dia, a chance é de 95 por cento.")
        self.assertEqual(c, ["Sim.", "Amanhã provavelmente vai chover em boa parte do dia,", "a chance é de 95 por cento."])
        self.assertEqual(becky_speech.split_chunks("Não. Hoje não deve chover."), ["Não.", "Hoje não deve chover."])


if __name__ == "__main__":
    unittest.main()
