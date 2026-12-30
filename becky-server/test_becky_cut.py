#!/usr/bin/env python3
"""An answer is never cut in the middle of a sentence, a word or a number (2026-12-30: "... em 12 de outubro de 149")."""
import json, os, re, sys, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import becky_server as bs, becky_wiki, becky_tasks

FACTS = ("From Wikipedia: Cristóvão Colombo foi um navegador, explorador, cartógrafo e almirante responsável por liderar a "
         "frota que alcançou o continente americano em 12 de outubro de 1492.")
FIRST = "Cristóvão Colombo foi um navegador, explorador, cartógrafo e almirante."
CUT = FIRST + " Ele foi responsável por liderar a frota que alcançou o continente americano em 12 de outubro de 149"
WHOLE = CUT + "2."


class FakeModel(BaseHTTPRequestHandler):
    """Stops at the limit like the real server: ten tokens a word would be too kind, so the reply says where."""
    text, reason, bodies = "", "stop", []

    def do_POST(self):
        FakeModel.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        if self.path == "/api/chat":
            out = {"message": {"content": self.text}, "done_reason": self.reason, "eval_count": 9}
        else:
            out = {"choices": [{"message": {"content": self.text}, "finish_reason": self.reason}], "usage": {"completion_tokens": 9}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class FakeWiki:
    def __init__(self, passage):
        self.passage = passage

    def lookup(self, question, ex=None, **k):
        return {"title": "T", "topic": "t", "passage": self.passage, "ms": 1, "via": "title"}


class Finished(unittest.TestCase):
    def test_table(self):
        for text, want in ((CUT, FIRST), (WHOLE, FIRST),              # "1492." at the limit could be half a number
                           ("", ""), ("One. Two.", "One. Two."), ("Is it? Yes!", "Is it? Yes!"),
                           ("It is 3.1", ""), ("It is 12.", ""),
                           ("He was a sailor and a map maker, explorer, and led the fl", "He was a sailor and a map maker, explorer."),
                           ("Well, he was a sailor who led the fl", "")):
            self.assertEqual(bs.finished_part(text), want, text)

    def test_guard(self):
        out, act = bs.guard_answer("Quem foi Cristóvão Colombo?", FACTS[16:], CUT, wiki=True, lang="pt", cut=True)
        self.assertEqual((out, act), (FIRST, ["token_limit"]))
        self.assertEqual(bs.guard_answer("Quem foi Cristóvão Colombo?", FACTS, WHOLE, wiki=True, lang="pt"), (WHOLE, []))
        self.assertEqual(bs.guard_answer("What is pi?", "", "It is 3.1", open_=True, cut=True)[0], bs.REFUSAL)

    def test_conversation(self):
        self.assertEqual(bs.clean_spoken("Once there was a dragon. It lived in a ca", cut=True), "Once there was a dragon.")
        self.assertEqual(bs.clean_spoken("The dragon lived in a ca", cut=True), "")


class Length(unittest.TestCase):
    def test_one_long_sentence_stays_whole(self):
        s = "The river is " + "very " * 45 + "long in 1492."
        for kw in ({"open_": True}, {"wiki": True}):
            self.assertEqual(bs.guard_answer("How long is the river in 1492?", "The river is very long in 1492.", s, **kw), (s, []))

    def test_no_answer_ever_ends_inside_a_sentence(self):
        one = lambda n: "The river " + "is " * (n - 3) + "long."
        for a in (5, 30, 36, 59, 61, 90):
            for b in (5, 30, 36, 59, 61, 90):
                for kw in ({"open_": True}, {"wiki": True}):
                    out, _ = bs.guard_answer("How long is the river?", "The river is long.", one(a) + " " + one(b), **kw)
                    self.assertIn(out, (one(a), one(a) + " " + one(b)))

    def test_second_sentence_from_facts_up_to_60_words(self):
        two = "The river " + "is " * 25 + "long. The river " + "is " * 25 + "old."
        self.assertEqual(bs.guard_answer("Is the river old?", "The river is long and old.", two, wiki=True)[0], two)
        self.assertTrue(bs.guard_answer("How do rivers age?", "", two, open_=True)[0].endswith("long."))

    def test_abbreviations(self):
        for s in ("St. Petersburg is a city. It is in Russia.", "O Dr. Silva nasceu em 1900. Ele foi médico.",
                  "Ele morreu em 44 a.C. por causa de um golpe. Foi em Roma.", "The 1. FC Köln is a club. It is in Cologne."):
            self.assertEqual(len(bs.split_sentences(s)), 2, s)
            self.assertEqual(bs.guard_answer("Why?", "", s, open_=True)[0], s)
        self.assertEqual(len(bs.split_sentences("He came to Washington. Then he left.")), 2)
        self.assertEqual(len(becky_wiki.split_sentences("The Bundesliga, or 1. Bundesliga, is a league. It is German.")), 2)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def becky(self, backend="openai", **kw):
        return bs.Becky("m", "http://127.0.0.1:%d" % self.httpd.server_address[1], "p", timeout=5, think=False,
                        open_knowledge=True, backend=backend, **kw)

    def test_columbus(self):
        for backend in ("openai", "ollama"):
            b = self.becky(backend, wiki_pt=FakeWiki(FACTS[16:]))
            for FakeModel.text, FakeModel.reason, want in ((CUT, "length", FIRST), (WHOLE, "stop", WHOLE)):
                r = b.ask({"question": "Quem foi Cristóvão Colombo?", "lang": "pt"})
                self.assertEqual(r["answer"], want)
                self.assertEqual(r["raw"], FakeModel.text)

    def test_english(self):
        FakeModel.text, FakeModel.reason = "Columbus was a sailor. He reached America in 149", "length"
        r = self.becky(wiki=FakeWiki("Columbus was a sailor who reached America in 1492.")).ask({"question": "Who was Columbus?"})
        self.assertEqual(r["answer"], "Columbus was a sailor.")
        r = self.becky().ask({"question": "Why is the sky blue?"})
        self.assertEqual(r["answer"], "Columbus was a sailor.")

    def test_limits_leave_room(self):
        FakeModel.bodies.clear()
        FakeModel.text, FakeModel.reason = "Fine.", "stop"
        self.becky().call_model("Q?")
        self.assertGreaterEqual(FakeModel.bodies[-1]["max_tokens"], 150)

    def test_half_a_translated_question_is_not_used(self):
        FakeModel.text, FakeModel.reason = "Quem foi Cristóvão Col", "length"
        self.assertEqual(self.becky().translate_question("Who was Christopher Columbus?")[::2], (None, ["token_limit"]))

    def test_notes_answer_reports_the_cut(self):
        FakeModel.text, FakeModel.reason = CUT, "length"
        self.assertEqual(self.becky().answer_from_notes("Quem foi?", "pt", "x"), (CUT, "length"))


if __name__ == "__main__":
    unittest.main()
