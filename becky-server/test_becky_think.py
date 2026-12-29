#!/usr/bin/env python3
"""Offline tests for thinking on hard questions (becky_think.py, 2026-12-28): python3 -m unittest test_becky_think"""
import json
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import becky_server as bs
import becky_speech
import becky_think as bt


class Rule(unittest.TestCase):
    def test_hard(self):
        for q in ("My train leaves at 14:35 and the ride takes 2 hours and 50 minutes. When do I arrive?",
                  "My appointment is 3 weeks from today. What date is that?", "Think carefully: is a whale a fish?",
                  "Marco is taller than Sue. Sue is taller than Tom. Who is the shortest?",
                  "Cinco amigos dividem uma conta de 130 euros. O Rui já pagou 40. Quanto ele recebe de volta?",
                  "Que dia vai ser daqui a cinco semanas?", "Pensa bem, qual é o mais pesado?"):
            self.assertTrue(bt.looks_hard(q), q)

    def test_easy(self):
        for q in ("What is the capital of Australia?", "What is twenty-eight times eight?", "How tall is Mount Everest?",
                  "How many people died in the war between 1914 and 1918?", "When did Apollo 11 land?", "What time is it?",
                  "Quem escreveu Cem Anos de Solidão?", "Quanto é 7 vezes 8?", "Toque jazz", "", None):
            self.assertIsNone(bt.looks_hard(q), q)


    def test_only_asked_to_think(self):
        for q in ("Think carefully.", "Becky, please think hard", "Pensa bem.", "Pense com calma, por favor.",
                  "Perfeito. Think carefully.", "think quere carefully.", "Think very carefully.", "Ótimo, pensa muito bem."):
            self.assertTrue(bt.only_asked_to_think(q), q)
        for q in ("Think carefully, what is it?", "Pensa bem: e a lua?", "What do you think?", "", None):
            self.assertFalse(bt.only_asked_to_think(q), q)

    def test_is_the_question(self):
        for q in ("Who was Mozart?", "Para que serve um tatu?", "A man has two sons and a horse"):
            self.assertTrue(bt.is_the_question(q), q)
        for q in ("Never mind.", "Deixa pra lá, obrigado", "Forget it, Becky", "Hello Becky", "", "Nothing, thank you"):
            self.assertFalse(bt.is_the_question(q), q)

    def test_name(self):
        for q in ("Who invented Stack Chan?", "who invented uh stakchun", "Quem inventou o Staxan?", "O que é um staki chan?",
                  "What is a stack channel?", "Quem criou o Steck Chan?"):
            self.assertIn("StackChan", bt.fix_name(q), q)
        self.assertEqual(bt.fix_name("Hey Stack Chan, what time is it?"), "what time is it?")
        self.assertEqual(bt.fix_name("What time is it, Stack Chan?"), "What time is it?")
        for q in ("What is the stock market?", "Who is Jackie Chan?", "Play station five", "Quem foi a Statiane?", "What is a stack?",
                  "Who is Stan Chen?", "Quem inventou a estação?", "I am stuck in traffic", "What is a static charge?"):
            self.assertEqual(bt.fix_name(q), q)

    def test_stuck_at(self):
        start = "The user wants a time. 14:35 plus 2 hours is 16:35. "
        self.assertEqual(bt.stuck_at(start + "Is it Stakhanov, or not? " * 9), len(start) + 25)
        self.assertEqual(bt.stuck_at(start + ("A long block. " + "words and words " * 20) * 5) is not None, True)
        for t in ("", "short", start * 3, start + "ha " * 30, start + "".join("Step %d is done. " % i for i in range(200)),
                  start + "Is it Stakhanov, or not? " * 5):
            self.assertIsNone(bt.stuck_at(t), t[:60])


class FakeModel(BaseHTTPRequestHandler):
    bodies, delay, broken, mode = [], 0.0, 0, None

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.bodies.append(body)
        self.send_response(200)
        self.end_headers()
        if not body.get("stream"):
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "Canberra."}}]}).encode())
            return
        try:
            t = time.time()
            if FakeModel.mode == "silent":
                self.connection.settimeout(8)
                if self.connection.recv(1) == b"":       # the server hung up
                    FakeModel.broken += 1
                return
            if FakeModel.mode == "loop":
                self._ev({"reasoning_content": "The answer is 17:25. "})
                while time.time() - t < 6:
                    self._ev({"reasoning_content": "Is it 17:25, though? "})
                    time.sleep(0.01)
                self._ev({"content": "Too late."}, "stop")
                return
            if FakeModel.mode == "crash":
                self._ev({"reasoning_content": "hm "})
                return
            while time.time() - t < FakeModel.delay:
                self._ev({"reasoning_content": "hm "})
                time.sleep(0.05)
            self._ev({"content": "You arrive "})
            self._ev({"content": "at 17:25."}, "stop")
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            FakeModel.broken += 1

    def _ev(self, delta, why=None):
        self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": why}]}).encode() + b"\n\n")
        self.wfile.flush()

    def log_message(self, *a):
        pass


Q = "My train leaves at 14:35 and the ride takes 2 hours and 50 minutes. When do I arrive?"


class Flow(unittest.TestCase):
    def setUp(self):
        FakeModel.bodies, FakeModel.delay, FakeModel.broken, FakeModel.mode = [], 0.3, 0, None
        self.model = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.b = bs.Becky("m", "http://127.0.0.1:%d" % self.model.server_address[1], "sys", think=False, backend="openai")
        self.b.think_hard = -1
        self.said = []

        def synth(text):
            self.said.append(text)
            return b"\x00\x40" * 1600
        self.b.speech = becky_speech.Speech(synth=synth, urls={"en": "x", "pt": "x"}, log=lambda m: None, pace=0)
        self.web = bs.serve(self.b, "127.0.0.1", 0)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.web.server_address[1]

    def tearDown(self):
        for s in (self.web, self.model):
            s.shutdown()
            s.server_close()

    def post(self, path, q):
        r = urllib.request.urlopen(urllib.request.Request(self.url + path, json.dumps({"question": q}).encode()), timeout=10)
        return r.read().decode(), r.headers

    def test_ask_waits_and_has_no_limit(self):
        r = json.loads(self.post("/ask", Q)[0])
        self.assertEqual((r["answer"], r["skill"]), ("You arrive at 17:25.", "think"))
        self.assertIn("hm", r["thought"])
        self.assertNotIn("reasoning_budget_tokens", FakeModel.bodies[0])
        self.assertTrue(FakeModel.bodies[0]["chat_template_kwargs"]["enable_thinking"])

    def test_limit_is_sent(self):
        self.b.think_hard = 512
        self.post("/ask", Q)
        self.assertEqual(FakeModel.bodies[0]["reasoning_budget_tokens"], 512)
        self.assertGreaterEqual(FakeModel.bodies[0]["max_tokens"], 512 + 512)

    def test_device_hears_the_line_first_then_the_answer(self):
        FakeModel.delay = 1.0
        t = time.time()
        text, h = self.post("/ask_text", Q)
        self.assertLess(time.time() - t, 0.5)
        self.assertEqual((text, h["X-Becky-Speech"], h["X-Becky-Thinking"]), (bt.LEAD["en"], "en", "1"))
        pcm = urllib.request.urlopen(self.url + "/speech/stream", timeout=10).read()
        self.assertEqual(self.said, [bt.LEAD["en"], "You arrive at 17:25."])
        self.assertGreater(len(pcm), 32000 * 0.7)          # the wait is filled with sound data
        at = [pcm.find(becky_speech.Speech.marker(k)) for k in (1, 2, 3)]
        self.assertEqual(at[0], 0)
        self.assertTrue(0 < at[1] < at[2] and all(x % 2 == 0 for x in at), at)     # whole, on sample boundaries
        self.assertEqual([pcm.count(becky_speech.Speech.marker(k)) for k in (1, 2, 3)], [1, 1, 1])
        self.assertLess(pcm.find(b"\x00\x40" * 1600), at[1])                      # the line, then 2
        self.assertGreater(pcm.rfind(b"\x00\x40" * 1600), at[2])                  # 3, then the answer

    def test_portuguese(self):
        text, h = self.post("/ask_text", "Que dia vai ser daqui a cinco semanas?")
        self.assertEqual((text, h["X-Becky-Speech"]), (bt.LEAD["pt"], "pt"))
        urllib.request.urlopen(self.url + "/speech/stream", timeout=10).read()
        self.assertIn("Brazilian Portuguese", FakeModel.bodies[0]["messages"][0]["content"])

    def test_touch_stops_the_thinking(self):
        FakeModel.delay = 8
        self.post("/ask_text", Q)
        r = urllib.request.urlopen(self.url + "/speech/stream", timeout=10)
        r.read(100)
        r.fp.raw._sock.close() if hasattr(r.fp, "raw") else r.close()
        r.close()
        t = time.time()
        while not FakeModel.broken and time.time() - t < 5:
            time.sleep(0.05)
        self.assertEqual(FakeModel.broken, 1)

    def gone(self, seconds=3):
        t = time.time()
        while not FakeModel.broken and time.time() - t < seconds:
            time.sleep(0.05)
        return FakeModel.broken

    def test_new_question_stops_a_silent_model(self):
        FakeModel.mode = "silent"
        self.post("/ask_text", Q)
        time.sleep(0.3)
        FakeModel.mode = None
        t = time.time()
        self.post("/ask_text", "What is the capital of Australia?")
        self.assertLess(time.time() - t, 1.5)
        self.assertEqual(self.gone(), 1)

    def test_crash_is_said_briefly(self):
        FakeModel.mode = "crash"
        self.post("/ask_text", Q)
        urllib.request.urlopen(self.url + "/speech/stream", timeout=10).read()
        self.assertEqual(self.said, [bt.LEAD["en"], bs.FALLBACK_ERROR])

    def test_repeating_herself_ends_with_an_answer(self):
        FakeModel.mode = "loop"
        t = time.time()
        r = json.loads(self.post("/ask", Q)[0])
        self.assertLess(time.time() - t, 3)
        self.assertEqual((r["answer"], r["guard"][0]), ("Canberra.", "repeating"))      # the fake's plain answer
        self.assertEqual(self.gone(), 1)                                                # the model was stopped
        second = FakeModel.bodies[1]
        self.assertFalse(second["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(second["messages"][1]["content"].count("though?"), 1)
        self.assertLess(len(r["thought"]), 60)

    def test_repeat_check_can_be_switched_off(self):
        FakeModel.mode, self.b.think_repeat_check = "loop", False
        self.assertEqual(json.loads(self.post("/ask", Q)[0])["answer"], "Too late.")

    def test_no_question_yet(self):
        text, h = self.post("/ask_text", "Think carefully.")
        self.assertEqual((text, h["X-Becky-Speech"], h["X-Becky-Thinking"]), (bt.NO_QUESTION["en"], "en", None))
        text, h = self.post("/ask_text", "Pensa bem.")
        self.assertEqual((text, h["X-Becky-Speech"]), (bt.NO_QUESTION["pt"], "pt"))
        self.assertEqual(FakeModel.bodies, [])

    def test_the_question_that_follows_is_thought_about(self):
        easy = "What is the capital of Australia?"
        self.post("/ask_text", "Think carefully.")
        _, h = self.post("/ask_text", easy)
        self.assertEqual(h["X-Becky-Thinking"], "1")
        urllib.request.urlopen(self.url + "/speech/stream", timeout=10).read()
        _, h = self.post("/ask_text", easy)                       # only the next one
        self.assertIsNone(h["X-Becky-Thinking"])
        self.post("/ask_text", "Pensa bem.")
        text, h = self.post("/ask_text", "Qual é a capital da Austrália?")
        self.assertEqual((text, h["X-Becky-Thinking"]), (bt.LEAD["pt"], "1"))
        for q, wait in (("Never mind.", 60), (easy, 0)):
            self.b.THINK_NEXT = wait
            self.post("/ask_text", "Think carefully.")
            self.assertIsNone(self.post("/ask_text", q)[1]["X-Becky-Thinking"], q)

    def test_stackchan(self):
        r = json.loads(self.post("/ask", "Who invented stack chan?")[0])
        self.assertEqual((r["skill"], r["question"]), ("about", "Who invented StackChan?"))
        self.assertIn("Ishikawa", FakeModel.bodies[-1]["messages"][0]["content"])
        self.post("/ask", "Think carefully, who invented stakchun?")
        self.assertIn("Ishikawa", FakeModel.bodies[-1]["messages"][0]["content"])
        self.post("/ask", Q)
        self.assertNotIn("Ishikawa", FakeModel.bodies[-1]["messages"][0]["content"])

    def test_timeout_only_when_set(self):
        self.assertEqual(self.b.think_timeout, 0)
        FakeModel.delay, self.b.think_timeout = 6, 1
        r = json.loads(self.post("/ask", Q)[0])
        self.assertEqual((r["answer"], r["guard"]), (bt.FAILED["en"], ["timeout"]))

    def test_off_and_no_voice_take_the_quick_path(self):
        self.b.think_hard = 0
        self.post("/ask", Q)
        self.b.think_hard, self.b.speech = -1, None
        _, h = self.post("/ask_text", Q)
        self.assertIsNone(h["X-Becky-Thinking"])
        self.assertFalse(any(b.get("stream") for b in FakeModel.bodies))

    def test_easy_question_does_not_think(self):
        _, h = self.post("/ask_text", "What is the capital of Australia?")
        self.assertIsNone(h["X-Becky-Thinking"])
        self.assertFalse(any(b.get("stream") for b in FakeModel.bodies))


class Notes(unittest.TestCase):
    def test_notes_after_the_answer(self):
        self.assertEqual(bt.without_notes("You will arrive at 17:25.\nthought\n* User question: ..."), ("You will arrive at 17:25.", "* User question: ..."))
        self.assertEqual(bt.without_notes("thought\nonly notes"), ("", "only notes"))
        for t in ("I thought about it.\nThe answer is 5.", "It is 17:25.", "A thought\nfor you: rest."):
            self.assertEqual(bt.without_notes(t), (t, ""))


if __name__ == "__main__":
    unittest.main()
