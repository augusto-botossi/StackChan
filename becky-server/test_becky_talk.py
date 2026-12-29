#!/usr/bin/env python3
"""Tests for becky_talk.py and its place in the server: python3 -m unittest test_becky_talk (no network, fake model)."""
import os
import tempfile
import time
import unittest

import becky_server as bs
import becky_talk as bt


class Rules(unittest.TestCase):
    def test_new_topic(self):
        for q, lang, rest in (("New topic.", "en", ""), ("Okay, new topic!", "en", ""), ("Let's change the subject.", "en", ""),
                              ("Novo assunto.", "pt", ""), ("Vamos mudar de assunto.", "pt", ""),
                              ("Novo assunto: quem foi Pelé?", "pt", "quem foi Pelé?"),
                              ("New topic, who was Pelé?", "en", "who was Pelé?")):
            self.assertEqual(bt.new_topic(q), (lang, rest), q)
        for q in ("What is the topic?", "Is that a new topic for you?", "Qual é o assunto?", "Who discovered Brazil?", ""):
            self.assertIsNone(bt.new_topic(q), q)

    def test_tells(self):
        for q in ("I want to write a short story for my daughter.", "Long day today. My boss moved the project deadline to Friday.",
                  "We love hiking, but she hurt her knee last month."):
            self.assertTrue(bt.tells(q, "en"), q)
        for q in ("Amanhã tenho reunião cedo, às oito.", "Hoje vou fazer um jantar para seis pessoas.", "Tô cansado hoje, dormi mal.",
                  "A usada não tem garantia."):
            self.assertTrue(bt.tells(q, "pt"), q)
        for q in ("What time is it?", "I want to hear the news.", "I would like to listen to jazz.", "Play some jazz.", "My agenda?"):
            self.assertFalse(bt.tells(q, "en"), q)
        for q in ("Quero ouvir as notícias.", "Que horas são?", "Toca jazz.", "O que eu tenho hoje?"):
            self.assertFalse(bt.tells(q, "pt"), q)

    def test_asks_to_write(self):
        for q in ("Book it for us.", "Put that in my calendar.", "Coloca isso na agenda.", "Me lembra amanhã".replace("Me l", "L")):
            self.assertTrue(bt.asks_to_write(q), q)
        for q in ("Set the volume to five.", "Coloca uma música.", "What is on my calendar?"):
            self.assertFalse(bt.asks_to_write(q), q)


class Memory(unittest.TestCase):
    def talk(self, *turns, **kw):
        t = bt.Talk(**kw)
        for q, a, k in turns:
            t.add(q, a, k)
        return t

    def test_both_sides_in_order(self):
        t = self.talk(("Play jazz", "Playing jazz.", "other"), ("I like it.", "Me too!", "chat"))
        self.assertEqual([m["content"] for m in t.history()], ["Play jazz", "Playing jazz.", "I like it.", "Me too!"])
        self.assertTrue(t.chatting())

    def test_silence_ends_it(self):
        t = self.talk(("q", "a", "chat"))
        t.last -= 599
        self.assertTrue(t.active())
        t.last -= 2
        self.assertFalse(t.active() or t.history() or t.chatting())

    def test_a_chat_fades_after_other_questions(self):
        t = self.talk(("q", "a", "chat"), *[("w%d" % i, "a", "other") for i in range(bt.Talk.LATELY)])
        self.assertFalse(t.chatting())
        self.assertEqual(len(t.history()), 2 * (bt.Talk.LATELY + 1))        # still remembered

    def test_own_words(self):
        t = self.talk(("It's about a turtle called Bruno.", "What a lovely name!", "chat"))
        for q, topic in (("What is the capital of Australia?", "australia"), ("Who was Quentin Valmorra?", "quentin valmorra"),
                         ("How many states are there in the United States?", None),
                         ("Do you know who invented the radio telescope?", "radio telescope")):
            self.assertTrue(t.own_words(q, topic), q)
        for q, topic in (("What was the turtle's name again?", "turtle's name again"), ("Who is Bruno?", "bruno"),
                         ("How old is my daughter?", None), ("Which one has more memory?", None), ("Can you suggest a title?", None)):
            self.assertFalse(t.own_words(q, topic), q)

    def test_folding(self):
        t = self.talk(*[("question %d " % i + "x" * 300, "y" * 300, "chat") for i in range(12)], max_tokens=2000)
        old = t.to_fold()
        self.assertIsNone(t.to_fold())                       # one at a time
        t.add("newest", "a", "chat")                         # said while the summary is made
        self.assertTrue(t.folded(old, "Bruno is a turtle."))
        self.assertLessEqual(t.tokens(), 2000)
        h = t.history()
        self.assertIn("Bruno is a turtle.", h[0]["content"])
        self.assertEqual(h[-2]["content"], "newest")
        self.assertIn("question 11", h[-4]["content"])

    def test_the_notes_grow(self):
        t = self.talk(*[("q" + "x" * 300, "y" * 300, "chat") for _ in range(12)], max_tokens=2000)
        for note in ("Marta does not fly.", "The budget is 1200 euros."):
            old = t.to_fold()
            self.assertNotIn("Marta", str(t.summary_request(old)))
            self.assertTrue(t.folded(old, note))
            for _ in range(8):
                t.add("q" + "x" * 300, "y" * 300, "chat")
        self.assertEqual(t.summary, "Marta does not fly. The budget is 1200 euros.")
        t.summary = "Marta does not fly. " * 90                    # too long: written anew
        old = t.to_fold()
        self.assertIn("Marta", str(t.summary_request(old)))
        t.folded(old, "Short.")
        self.assertEqual(t.summary, "Short.")

    def test_folding_fails(self):
        t = self.talk(*[("q" + "x" * 300, "y" * 300, "chat") for _ in range(12)], max_tokens=2200)
        old, n = t.to_fold(), len(t.turns)
        self.assertFalse(t.folded(old, ""))                  # a little too long: nothing is lost
        self.assertEqual(len(t.turns), n)
        t.max_tokens = 800
        self.assertTrue(t.folded(t.to_fold(), ""))           # far too long: the oldest go
        t.clear()
        self.assertFalse(t.folded(old, "late"))              # a new topic came in between
        self.assertEqual(t.summary, "")

    def test_only_the_latest_for_thinking(self):
        t = self.talk(*[("q%d" % i, "a" * 300, "chat") for i in range(10)])
        h = t.history(250)
        self.assertEqual([h[0]["content"], len(h)], ["q8", 4])


class Clean(unittest.TestCase):
    def test_clean(self):
        c = bs.clean_spoken
        self.assertEqual(c("**Bruno** sat by the pond. He was afrai"), "Bruno sat by the pond.")
        self.assertEqual(c("1. A pond\n2. A lake"), "A pond A lake")
        self.assertEqual(c(""), "")
        self.assertLessEqual(len(c("Ten words are in this one little sentence right here. " * 40).split()), 120)


class InTheServer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.b = bs.Becky("m", "http://127.0.0.1:1", bs.SYSTEM_PROMPT, open_knowledge=True, backend="openai",
                          log_path=os.path.join(self.dir.name, "log"))
        self.b.tasks, self.b.talk = bs.becky_tasks.Tasks(), bt.Talk(10, 8000)
        self.sent = []

        def post(messages, temperature, num_predict, timeout):
            self.sent.append(messages)
            return {"message": {"content": "Fine."}}
        self.b._post_chat = post
        self.b.quiet_request = lambda messages, n, timeout=60: "Fine."

    def tearDown(self):
        self.dir.cleanup()

    def ask(self, q, **facts):
        return self.b.ask({"question": q, "facts": facts})

    def test_a_chat(self):
        for q in ("I want to write a short story for my daughter. It's about a turtle called Bruno.", "Can you suggest a title?",
                  "What was the turtle's name again?"):
            self.assertEqual(self.ask(q)["route"], "talk", q)
        self.assertIn("Bruno", self.sent[-1][1]["content"])
        self.assertEqual(len(self.sent), 3)                       # one request for each

    def test_what_was_read_stays_the_same(self):
        """The model server reuses what it has read: each request starts with the one before, up to its last question."""
        for q in ("I had a long day.", "My boss was angry.", "So what would you do?", "I like that."):
            self.ask(q)
        for a, b in zip(self.sent, self.sent[1:]):
            self.assertEqual(b[:len(a) - 1], a[:-1])

    def test_the_world_keeps_its_way(self):
        self.assertEqual(self.ask("Who wrote Hamlet?")["route"], "open")
        self.ask("I want to write a story about a turtle called Bruno.")
        self.assertEqual(self.ask("Who discovered Brazil?")["route"], "open")
        self.assertNotIn("Bruno", str(self.sent[-1]))             # nothing of the old topic
        self.assertEqual(self.ask("Who was Quentin Valmorra?")["route"], "open")
        self.assertEqual(self.ask("Quem descobriu o Brasil?")["route"], "open")
        self.assertEqual(self.ask("What time is it?")["skill"], "time")

    def test_the_code_does_not_take_what_is_told(self):
        for q in ("Amanhã tenho reunião cedo, às oito.", "Coloca isso na agenda.", "I have a meeting with my boss tomorrow.",
                  "Até que horas teve barulho?"):
            self.assertEqual(self.ask(q).get("route"), "talk", q)
        self.assertEqual(self.ask("Que horas são?")["skill"], "time")

    def test_sensors(self):
        self.ask("I had a long day.")
        self.assertIn("21", self.ask("Is it hot in here?", temperature_c=21)["facts"])
        self.assertNotEqual(self.ask("What is the temperature?").get("route"), "talk")        # no reading: she does not guess

    def test_words_that_also_mean_the_room(self):
        self.ask("I still have to finish the report and two presentations.")
        self.assertEqual(self.ask("What else do I have to do besides the report?", temperature_c=21).get("route"), "talk")
        self.assertEqual(self.ask("Is that sofa comfortable, do you think?", temperature_c=21).get("route"), "talk")

    def test_the_language_stays(self):
        self.ask("I don't want to rent a car.")
        self.assertIn("English", (self.ask("Okay, no car then."), self.sent[-1][-1]["content"])[1])
        self.assertIn("português", (self.ask("Tô com fome."), self.sent[-1][-1]["content"])[1])
        self.assertIn("English", (self.ask("What should I eat?"), self.sent[-1][-1]["content"])[1])

    def test_music_is_remembered(self):
        self.b.write_log({"ok": True, "question": "Play jazz", "skill": "radio", "answer": "Playing jazz."})
        self.ask("I love it.")
        self.assertEqual(self.sent[-1][1]["content"], "Play jazz")

    def test_new_topic(self):
        self.ask("My turtle is called Bruno.")
        self.assertEqual(self.ask("New topic.")["answer"], bt.NEW_TOPIC["en"])
        self.ask("I had a long day.")
        self.assertNotIn("Bruno", str(self.sent[-1]))
        self.assertEqual(self.ask("Novo assunto: quem foi Pelé?")["route"], "open")

    def test_silence(self):
        self.ask("My turtle is called Bruno.")
        self.b.talk.last -= 601
        self.ask("Can you suggest a title?")
        self.assertNotIn("Bruno", str(self.sent[-1]))

    def test_a_long_one_is_shortened(self):
        self.b.talk.max_tokens = 400
        for i in range(12):
            self.ask("I did thing number %d today, and it took me quite a long time to finish it." % i)
            time.sleep(0.02)
        self.assertLess(self.b.talk.tokens(), 500)
        self.assertTrue(self.b.talk.summary.startswith("Fine."))

    def test_a_question_stops_the_summary(self):
        """No question waits behind the summary: the connection is closed at once and nothing is lost."""
        import http.server
        import threading
        del self.b.quiet_request

        class Slow(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                time.sleep(3)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.b.ollama_url = "http://127.0.0.1:%d" % srv.server_port
        self.b.talk.max_tokens = 400
        while not self.b.talk.folding:
            self.ask("I did one more thing today, and it took me quite a long time to finish it. " * 3)
        n = len(self.b.talk.turns)
        time.sleep(0.2)
        t = time.time()
        self.assertEqual(self.ask("Can you suggest a title?")["route"], "talk")
        self.assertLess(time.time() - t, 0.5)
        time.sleep(0.3)
        self.assertEqual((len(self.b.talk.turns), self.b.talk.summary), (n + 1, ""))
        srv.shutdown()
        srv.server_close()

    def test_off(self):
        self.b.talk = None
        self.assertNotIn("route", self.ask("I want to write a story."))

    def test_not_in_a_new_file(self):
        self.ask("I had a long day.")
        self.assertEqual(os.listdir(self.dir.name), ["log"])


if __name__ == "__main__":
    unittest.main()
