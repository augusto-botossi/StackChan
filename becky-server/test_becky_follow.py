#!/usr/bin/env python3
"""Tests for becky_follow.py and its place in the server: python3 -m unittest test_becky_follow (no network, fake model)."""
import json
import os
import tempfile
import time
import unittest

import becky_follow as bf
import becky_server as bs


class PointsBack(unittest.TestCase):
    def test_follow_ups(self):
        for q in ("What year was that?", "Where was he born?", "How many people live there?", "When did she die?", "Why?",
                  "What about Canada?", "And in Germany?", "Who invented it?", "What is their capital?"):
            self.assertTrue(bf.points_back(q, "en"), q)
        for q in ("Em que ano foi isso?", "Onde ele nasceu?", "Quantas pessoas moram lá?", "Quando ela morreu?", "Por quê?",
                  "E da Argentina?", "Quando morreu?", "Onde nasceu?", "Quem era a esposa dele?", "Que país é esse?"):
            self.assertTrue(bf.points_back(q, "pt"), q)

    def test_complete_questions_cost_nothing(self):
        for q in ("Who discovered Brazil?", "What is the capital of Australia?", "How many states are there in the USA?",
                  "Is there life on Mars?", "What time is it in here?", "Play that song again", "Is it raining?", "",
                  "The chicken needs 20 minutes per 500 grams. Mine weighs one and a half kilos. How long does it cook?"):
            self.assertFalse(bf.points_back(q, "en"), q)
        for q in ("Quem descobriu o Brasil?", "Em que ano o Brasil foi descoberto?", "Está quente lá fora?",
                  "Que música é essa?", "Onde fica o Monte Everest?", "Vai chover?",
                  "A Lia tem 12 anos e o irmão tem a metade. Quantos anos ele vai ter daqui a 4 anos?"):
            self.assertFalse(bf.points_back(q, "pt"), q)


class Rewrite(unittest.TestCase):
    EX = [("Quem descobriu o Brasil?", "Pedro Álvares Cabral descobriu o Brasil.")]

    def test_checks(self):
        p = lambda raw, q="Em que ano foi isso?": bf.parse_rewrite(raw, q, self.EX)
        self.assertEqual(p("Em que ano o Brasil foi descoberto?"), "Em que ano o Brasil foi descoberto?")
        self.assertEqual(p('Last question: "Em que ano o Brasil foi descoberto"'), "Em que ano o Brasil foi descoberto?")
        for bad in ("Em que ano foi isso?", "", "Em que ano?\nEm 1500.", "Quando Vasco da Gama nasceu?",
                    "O Brasil foi descoberto em 1500?", "x" * 400):
            self.assertIsNone(p(bad), bad)

    def test_one_language_and_the_oldest_first(self):
        m = bf.messages(self.EX + [("Q2?", "A2.")], "E ele?", "pt")
        self.assertIn("Brazilian Portuguese", m[0]["content"])
        self.assertLess(m[-1]["content"].index("Cabral"), m[-1]["content"].index("Q2?"))
        self.assertNotIn("Mona Lisa", json.dumps(m))


class InTheServer(unittest.TestCase):
    """The model is played by a table: rewrites (temperature 0, "Last question:") and answers."""
    REWRITES = {"Em que ano foi isso?": "Em que ano o Brasil foi descoberto?", "Onde ele nasceu?": "Onde Cabral nasceu?",
                "Quem mora lá?": "Quem mora no Brasil?", "What year was that?": "What year was Brazil discovered?",
                "Where was he born?": "Where was Cabral born?", "How many states are in there?": "How many states are in Brazil?",
                "What date was that?": "What date was Brazil discovered?",
                "Think carefully, what year was that?": "What year was Brazil discovered?"}

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai",
                          log_path=os.path.join(self.dir.name, "log"))
        self.b.tasks = bs.becky_tasks.Tasks()
        self.rewrites, self.asked = [], []

        def post(messages, temperature, num_predict, timeout):
            last = messages[-1]["content"]
            if "Last question: " in last:
                q = last.split("Last question: ")[1]
                self.rewrites.append(q)
                return {"message": {"content": self.REWRITES.get(q, q)}}
            self.asked.append(last)
            return {"message": {"content": "Cabral descobriu o Brasil." if "Quem descobriu" in last else
                                "Cabral discovered Brazil." if "Who discovered" in last else "Fine."}}
        self.b._post_chat = post

    def tearDown(self):
        self.dir.cleanup()

    def ask(self, q, **facts):
        return self.b.ask({"question": q, "facts": facts})

    def test_portuguese(self):
        self.ask("Quem descobriu o Brasil?")
        for q in ("Em que ano foi isso?", "Onde ele nasceu?", "Quem mora lá?"):
            r = self.ask(q)
            self.assertEqual((r["question"], r["asked"], r["route"]), (self.REWRITES[q], q, "open"))
            self.assertIn(self.REWRITES[q], self.asked[-1])

    def test_english(self):
        self.ask("Who discovered Brazil?")
        for q in ("What year was that?", "Where was he born?", "What date was that?"):
            r = self.ask(q)
            self.assertEqual((r["question"], r["asked"], r["route"]), (self.REWRITES[q], q, "open"))
        self.assertEqual(len(self.b.exchanges), bf.KEEP_EXCHANGES)

    def test_without_an_exchange_or_too_late(self):
        self.ask("What year was that?")
        self.ask("Who discovered Brazil?")
        self.b.exchanges = [(q, a, t - bf.KEEP_SECONDS - 1) for q, a, t in self.b.exchanges]
        self.assertNotIn("asked", self.ask("What year was that?"))
        self.assertEqual(self.rewrites, [])

    def test_complete_questions_ask_the_model_once(self):
        self.ask("Who discovered Brazil?")
        self.ask("What is the largest planet?")
        self.ask("What time is it?")
        self.assertEqual((self.rewrites, len(self.asked)), ([], 2))

    def test_the_sensors_keep_their_questions(self):
        self.ask("Who discovered Brazil?")
        self.ask("Is it hot in here?", temperature_c=21)
        self.assertEqual((self.rewrites, self.b.exchanges), ([], []))
        self.ask("Is that comfortable?", temperature_c=21)
        self.assertEqual(self.rewrites, [])

    def test_a_failed_rewrite_changes_nothing(self):
        self.ask("Who discovered Brazil?")
        self.REWRITES = dict(self.REWRITES, **{"What year was that?": "What year did Vasco da Gama die?"})
        r = self.ask("What year was that?")
        self.assertEqual(r["question"], "What year was that?")
        self.assertNotIn("asked", r)

    def test_think_carefully_stays(self):
        self.ask("Who discovered Brazil?")
        self.b.think_hard = -1
        self.b.call_thinking = lambda q, lang, cancelled=None: ("In 1500.", "", "stop") if "Brazil" in q else ("?", "", "stop")
        r = self.ask("Think carefully, what year was that?")
        self.assertEqual((r["route"], r["answer"]), ("think:asked", "In 1500."))

    def test_radio_and_refusals_change_nothing(self):
        keep = [("q", "a", time.time())]
        for res in (dict(ok=True, skill="radio"), dict(ok=True, route="think:no_question", skill="think"),
                    dict(ok=True, facts=""), dict(ok=False, route="open"),
                    dict(ok=True, route="think:asked", skill="think", guard=["cancelled"])):
            self.b.exchanges = keep
            self.b.write_log(dict(res, question="x", answer="y"))
            self.assertEqual(self.b.exchanges, keep, res)

    def test_the_log_shows_both(self):
        self.ask("Quem descobriu o Brasil?")
        self.ask("Em que ano foi isso?")
        line = json.loads(open(self.b.log_path).read().splitlines()[-1])
        self.assertEqual((line["asked"], line["question"]), ("Em que ano foi isso?", "Em que ano o Brasil foi descoberto?"))


if __name__ == "__main__":
    unittest.main()
