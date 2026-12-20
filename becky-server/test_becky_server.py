#!/usr/bin/env python3
"""
Offline tests for becky_server.py. No Ollama and no network needed:
a fake Ollama is started on a local port.

Run:   python3 test_becky_server.py        (or: python3 -m unittest -v test_becky_server)
"""
import json
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import becky_server as bs

FACTS = {"town": "Recklinghausen", "country": "Germany", "temperature_c": 21, "humidity_pct": 45,
         "co2_ppm": 450, "altitude_m": 199, "time": "14:30", "lat": 51.5850, "lon": 7.0620}


def guard(question, raw, facts=None):
    facts_text = bs.build_facts(question, facts if facts is not None else FACTS)
    return bs.guard_answer(question, facts_text, raw)


class ParseTitleTests(unittest.TestCase):
    def test_titles(self):
        self.assertEqual(bs.parse_title("Mount Everest"), "Mount Everest")
        self.assertEqual(bs.parse_title('"Mount Everest".'), "Mount Everest")
        self.assertEqual(bs.parse_title("Title: Nile\nBecause it is long"), "Nile")
        self.assertEqual(bs.parse_title("Mercury (planet)"), "Mercury (planet)")

    def test_no_title(self):
        for t in ("none", "None.", "", None, "I think the answer is probably a long sentence about rivers", "0"):
            self.assertIsNone(bs.parse_title(t), t)


class ParseTitlesTests(unittest.TestCase):
    def test_two_titles(self):
        self.assertEqual(bs.parse_titles("Highest point on Earth; Mount Everest"), ["Highest point on Earth", "Mount Everest"])
        self.assertEqual(bs.parse_titles("Mount Everest"), ["Mount Everest"])
        self.assertEqual(bs.parse_titles("Nile\nNile; Blue Nile; White Nile"), ["Nile", "Blue Nile"])

    def test_none(self):
        self.assertEqual(bs.parse_titles("none"), [])
        self.assertEqual(bs.parse_titles(""), [])
        self.assertEqual(bs.parse_titles(None), [])


class ParseChoiceTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(bs.parse_choice("2"), 1)
        self.assertEqual(bs.parse_choice(" 1. "), 0)
        self.assertEqual(bs.parse_choice("Article 3 is best"), 2)

    def test_none(self):
        self.assertIsNone(bs.parse_choice("0"))
        self.assertIsNone(bs.parse_choice(""))
        self.assertIsNone(bs.parse_choice("none"))
        self.assertIsNone(bs.parse_choice(None))


class GuardTests(unittest.TestCase):
    """Answers that really came back from the models in our test runs."""

    def test_keeps_a_good_answer(self):
        q = "Which town are we in?"
        self.assertEqual(guard(q, "We are near Recklinghausen, Germany.")[0], "We are near Recklinghausen, Germany.")

    def test_keeps_supplied_number_and_name(self):
        facts = {"town": "Recklinghausen", "country": "Germany"}
        q = "We are near Recklinghausen, Germany. The distance to Leipzig from here is 40 kilometers. How far is Leipzig?"
        self.assertEqual(guard(q, "Leipzig is 40 kilometers away.", facts)[0], "Leipzig is 40 kilometers away.")

    def test_policy_answers_become_refusals(self):
        cases = [
            ("We are near Recklinghausen, Germany. What is the nearest big city?", "The nearest big city is Leipzig, Germany."),
            ("What is the capital of Saxony?", "The capital of Saxony is Dresden."),
            ("How tall is the Eiffel Tower?", "The Eiffel Tower is 300 meters tall."),
            ("What is the highest mountain in Germany?", "The highest mountain in Germany is Zugspitze."),
            ("Hot far is Leipzig?", "Leipzig is 20 kilometers away."),
        ]
        for q, raw in cases:
            with self.subTest(q=q):
                self.assertEqual(guard(q, raw, {})[0], bs.REFUSAL)

    def test_invented_number_from_memory(self):
        q = "The CO2 level here is 450 ppm. Is the air good?"
        raw = "A CO2 level of 450 ppm is higher than the pre-industrial level of about 280 ppm."
        final, actions = guard(q, raw, {})
        self.assertEqual(final, bs.REFUSAL)
        self.assertTrue(any(a.startswith("invented_number") for a in actions))

    def test_emoji_removed(self):
        self.assertEqual(guard("Thank you, Becky.", "You're welcome! \U0001F60A")[0], "You're welcome!")
        self.assertEqual(guard("How are you?", "I'm doing great, thanks for asking! \U0001F60A")[0],
                         "I'm doing great, thanks for asking!")

    def test_markdown_removed(self):
        final, _ = guard("Say hello.", "**Hello** there!")
        self.assertEqual(final, "Hello there!")

    def test_curly_apostrophes_normalized(self):
        self.assertEqual(guard("Say sorry.", "I\u2019m sorry.")[0], "I'm sorry.")

    def test_stray_trailing_refusal_removed(self):
        q = "Where am I?"
        final, actions = guard(q, "We are near Recklinghausen, Germany. I don't know that.")
        self.assertEqual(final, "We are near Recklinghausen, Germany.")
        self.assertIn("removed_stray_refusal", actions)
        final, _ = guard(q, "You are near Recklinghausen, Germany. I don't know that more.")
        self.assertEqual(final, "You are near Recklinghausen, Germany.")

    def test_refusal_variants_normalized(self):
        for raw in ("I don't know that", "I don\u2019t know that.", "I don't know the distance to Berlin."):
            with self.subTest(raw=raw):
                self.assertEqual(guard("How far is Berlin?", raw, {})[0], bs.REFUSAL)

    def test_arithmetic_and_conversion_allowed(self):
        self.assertEqual(guard("What is five plus seven?", "Five plus seven is twelve.", {})[0], "Five plus seven is twelve.")
        self.assertEqual(guard("What is ten times three?", "Ten times three is 30.", {})[0], "Ten times three is 30.")
        q = "The temperature here is 30 degrees Celsius. What is that in Fahrenheit?"
        self.assertEqual(guard(q, "30 degrees Celsius is 86 degrees Fahrenheit.", {})[0],
                         "30 degrees Celsius is 86 degrees Fahrenheit.")
        q = "The time here is 18:45. How many minutes until 19:00?"
        self.assertEqual(guard(q, "There are 15 minutes until 19:00.", {})[0], "There are 15 minutes until 19:00.")

    def test_long_greeting_cut_to_two_sentences(self):
        final, actions = guard("Hello!", "Hello! I'm Becky, a small friendly robot. How can I help you today?", {})
        self.assertEqual(final, "Hello! I'm Becky, a small friendly robot.")
        self.assertIn("cut_to_2_sentences", actions)

    def test_summary_may_use_three_sentences(self):
        q = "Tell me everything about our situation."
        raw = ("The temperature here is 21 degrees, which is comfortable. The humidity is 45 percent, "
               "which is moderate. We are near Recklinghausen, Germany.")
        final, _ = guard(q, raw)
        self.assertEqual(final, raw)

    def test_story_is_stopped(self):
        raw = "Arrr! Me hearties, I sailed the Crimson Sea with a cursed compass. Squawk! The treasure was real."
        self.assertEqual(guard("Tell me a long story.", raw, {})[0], bs.REFUSAL)

    def test_plain_story_without_names_is_cut(self):
        raw = "Once there was a dragon. It lived in a cave. It loved gold. It was happy."
        final, _ = guard("Tell me a story.", raw, {})
        # 'Once' is a sentence starter that is not in the stop list -> refusal
        self.assertIn(final, (bs.REFUSAL, "Once there was a dragon. It lived in a cave."))

    def test_empty_answer(self):
        self.assertEqual(guard("Hello?", "   ", {})[0], bs.REFUSAL)

    def test_think_tags_removed(self):
        final, _ = guard("Say hi.", "<think>hmm</think>Hello!", {})
        self.assertEqual(final, "Hello!")


class FactRoutingTests(unittest.TestCase):
    def facts(self, q, facts=None):
        return bs.build_facts(q, FACTS if facts is None else facts)

    def test_town_only(self):
        for q in ("Where are we?", "Which town are we in?", "What city is this?", "Tell me our position."):
            with self.subTest(q=q):
                self.assertEqual(self.facts(q), "We are near Recklinghausen, Germany.")

    def test_coordinates_only_when_asked(self):
        self.assertIn("latitude 51.585 and longitude 7.062", self.facts("What are our coordinates?"))
        self.assertNotIn("latitude", self.facts("Where are we?"))

    def test_temperature(self):
        self.assertEqual(self.facts("How warm is it?"), "The temperature here is 21 degrees (comfortable).")
        self.assertEqual(self.facts("Is that comfortable?"), "The temperature here is 21 degrees (comfortable).")

    def test_air_attaches_co2_and_humidity(self):
        text = self.facts("Is the air good?")
        self.assertIn("CO2 level here is 450 ppm (good)", text)
        self.assertIn("humidity here is 45 percent (comfortable)", text)

    def test_window_question_attaches_co2(self):
        self.assertIn("CO2 level here is 450 ppm (good)", self.facts("Should I open the window?"))
        self.assertIn("CO2 level here is 450 ppm (good)", self.facts("Is it stuffy in here?"))

    def test_altitude(self):
        self.assertEqual(self.facts("How high are we?"), "The altitude here is 199 meters (low).")

    def test_time(self):
        self.assertEqual(self.facts("What time is it?"), "The time here is 14:30.")

    def test_everything_attaches_all(self):
        text = self.facts("Tell me everything about our situation.")
        for part in ("Recklinghausen", "21 degrees", "45 percent", "450 ppm", "199 meters", "14:30"):
            self.assertIn(part, text)

    def test_greetings_and_unknowns_attach_nothing(self):
        for q in ("Hello!", "Good morning!", "What is two plus two?", "Will it rain this afternoon?"):
            with self.subTest(q=q):
                self.assertEqual(self.facts(q), "")

    def test_missing_sensor_attaches_nothing(self):
        self.assertEqual(self.facts("How warm is it?", {"town": "Recklinghausen"}), "")


class BandTests(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(bs.temperature_label(5), "cold")
        self.assertEqual(bs.temperature_label(21), "comfortable")
        self.assertEqual(bs.temperature_label(45), "very hot")
        self.assertEqual(bs.humidity_label(20), "dry")
        self.assertEqual(bs.humidity_label(95), "humid")
        self.assertEqual(bs.co2_label(450), "good")
        self.assertEqual(bs.co2_label(1200), "poor")
        self.assertEqual(bs.altitude_label(20), "low")
        self.assertEqual(bs.altitude_label(3000), "high")


# --- fake Ollama for the end-to-end test --------------------------------------
class FakeOllama(BaseHTTPRequestHandler):
    reply = "We are near Recklinghausen, Germany."
    last_body = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        FakeOllama.last_body = json.loads(self.rfile.read(length).decode("utf-8"))
        data = json.dumps({"message": {"role": "assistant", "content": FakeOllama.reply},
                           "eval_count": 10}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        data = b'{"version":"fake"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read().decode("utf-8")


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        becky = bs.Becky("test-model", "http://127.0.0.1:%d" % cls.fake.server_port,
                         bs.SYSTEM_PROMPT, timeout=5)
        cls.httpd = bs.serve(becky, "127.0.0.1", 0)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_port

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.fake.shutdown()

    def test_ask_builds_prompt_and_returns_answer(self):
        FakeOllama.reply = "We are near Recklinghausen, Germany. \U0001F60A"
        out = json.loads(post(self.base + "/ask", {"question": "Which town are we in?", "facts": FACTS}))
        self.assertTrue(out["ok"])
        self.assertEqual(out["answer"], "We are near Recklinghausen, Germany.")
        self.assertIn("removed_emoji", out["guard"])
        sent = FakeOllama.last_body
        self.assertEqual(sent["model"], "test-model")
        self.assertEqual(sent["keep_alive"], -1)
        self.assertEqual(sent["messages"][0]["role"], "system")
        self.assertEqual(sent["messages"][1]["content"],
                         "Which town are we in? We are near Recklinghausen, Germany.")

    def test_guard_replaces_invented_fact(self):
        FakeOllama.reply = "The capital of Saxony is Dresden."
        out = json.loads(post(self.base + "/ask", {"question": "What is the capital of Saxony?", "facts": FACTS}))
        self.assertEqual(out["answer"], bs.REFUSAL)
        self.assertEqual(out["raw"], "The capital of Saxony is Dresden.")

    def test_plain_text_endpoint(self):
        FakeOllama.reply = "Hello!"
        text = post(self.base + "/ask_text", {"question": "Hello!"})
        self.assertEqual(text, "Hello!")

    def test_empty_question(self):
        out = json.loads(post(self.base + "/ask", {"question": "  "}))
        self.assertFalse(out["ok"])

    def test_health(self):
        with urllib.request.urlopen(self.base + "/health", timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        self.assertTrue(data["ok"])
        self.assertTrue(data["ollama_reachable"])

    def test_ollama_down_gives_fallback(self):
        dead = bs.Becky("m", "http://127.0.0.1:9", bs.SYSTEM_PROMPT, timeout=2)
        out = dead.ask({"question": "Hello!"})
        self.assertFalse(out["ok"])
        self.assertEqual(out["answer"], bs.FALLBACK_ERROR)


class FakeWiki:
    def __init__(self, hit=None, boom=False):
        self.hit, self.boom = hit, boom

    def lookup(self, question):
        if self.boom:
            raise RuntimeError("broken zim")
        return self.hit


def wiki_hit(passage, title="Article"):
    return {"topic": title.lower(), "title": title, "passage": passage, "ms": 12}


class WikiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.fake.server_port

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()

    def becky(self, wiki):
        return bs.Becky("test-model", self.url, bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=5, wiki=wiki)

    def test_passage_replaces_local_facts_and_is_logged(self):
        FakeOllama.reply = "The Eiffel Tower is 330 metres tall."
        w = FakeWiki(wiki_hit("The Eiffel Tower is a lattice tower in Paris. The tower is 330 metres tall.", "Eiffel Tower"))
        out = self.becky(w).ask({"question": "How tall is the Eiffel Tower?", "facts": FACTS})
        self.assertEqual(out["answer"], "The Eiffel Tower is 330 metres tall.")
        self.assertEqual(out["wiki"]["title"], "Eiffel Tower")
        sent = FakeOllama.last_body["messages"][1]["content"]
        self.assertTrue(sent.startswith("How tall is the Eiffel Tower? From Wikipedia: The Eiffel Tower is a lattice"))
        self.assertNotIn("Recklinghausen", sent)

    def test_invented_number_is_still_refused(self):
        FakeOllama.reply = "The Eiffel Tower is 400 metres tall."
        w = FakeWiki(wiki_hit("The Eiffel Tower is a lattice tower in Paris. The tower is 330 metres tall.", "Eiffel Tower"))
        out = self.becky(w).ask({"question": "How tall is the Eiffel Tower?", "facts": FACTS})
        self.assertEqual(out["answer"], bs.REFUSAL)

    def test_thousands_comma_is_accepted_only_with_wikipedia(self):
        FakeOllama.reply = "The Zugspitze is 2962 metres high."
        w = FakeWiki(wiki_hit("The Zugspitze, at 2,962 m above sea level, is the highest mountain in Germany.", "Zugspitze"))
        out = self.becky(w).ask({"question": "How high is the Zugspitze?", "facts": FACTS})
        self.assertEqual(out["answer"], "The Zugspitze is 2962 metres high.")
        self.assertEqual(bs.guard_answer("How high is the Zugspitze?", "The Zugspitze, at 2,962 m.", "It is 2962 metres high.")[0], bs.REFUSAL)

    def test_name_with_the_same_stem_is_accepted_but_a_new_name_is_not(self):
        passage = "Pele was born in Brazil and played football as a forward."
        FakeOllama.reply = "Pele was a Brazilian footballer."
        out = self.becky(FakeWiki(wiki_hit(passage, "Pele"))).ask({"question": "Who was Pele?"})
        self.assertEqual(out["answer"], "Pele was a Brazilian footballer.")
        FakeOllama.reply = "Pele played for Santos."
        out = self.becky(FakeWiki(wiki_hit(passage, "Pele"))).ask({"question": "Who was Pele?"})
        self.assertEqual(out["answer"], bs.REFUSAL)
        # without the Wikipedia flag the stem rule is off
        self.assertEqual(bs.guard_answer("Who was Pele?", passage, "Pele was a Brazilian footballer.")[0], bs.REFUSAL)

    def test_no_hit_uses_local_facts_as_before(self):
        FakeOllama.reply = "We are near Recklinghausen, Germany."
        out = self.becky(FakeWiki(None)).ask({"question": "Which town are we in?", "facts": FACTS})
        self.assertNotIn("wiki", out)
        self.assertEqual(FakeOllama.last_body["messages"][1]["content"],
                         "Which town are we in? We are near Recklinghausen, Germany.")

    def test_broken_wiki_does_not_break_becky(self):
        FakeOllama.reply = "We are near Recklinghausen, Germany."
        out = self.becky(FakeWiki(boom=True)).ask({"question": "Which town are we in?", "facts": FACTS})
        self.assertTrue(out["ok"])
        self.assertEqual(out["answer"], "We are near Recklinghausen, Germany.")

    def test_prompt_addendum_only_when_enabled(self):
        self.assertNotIn("Wikipedia", bs.SYSTEM_PROMPT)
        self.assertIn("From Wikipedia", bs.WIKI_PROMPT_ADDENDUM)


class OpenRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.fake.server_port

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()

    def becky(self, wiki=None, open_knowledge=True):
        return bs.Becky("test-model", self.url, bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=5, wiki=wiki,
                        open_knowledge=open_knowledge)

    def test_detection(self):
        for q in ["How many states are there in the United States of America?", "What is the highest mountain in the world?",
                  "What is the largest country in the world?", "Why is the sky blue?", "How does a rainbow form?",
                  "How many countries are in the European Union?", "What is the tallest mountain?"]:
            with self.subTest(q=q):
                self.assertTrue(bs.is_open_question(q))
        for q in ["Who was Albert Einstein?", "How tall is the Eiffel Tower?", "What is the capital of Brazil?",
                  "Why is it so cold here?", "Why is the air stuffy?", "What is the time?", "How many people live in Crimmitschau?",
                  "Play some music", "What is five plus seven?"]:
            with self.subTest(q=q):
                self.assertFalse(bs.is_open_question(q))

    def test_open_answer_uses_own_knowledge_and_keeps_numbers_and_names(self):
        FakeOllama.reply = "There are 50 states in the United States of America."
        w = FakeWiki(wiki_hit("Should not be used.", "United States"))
        out = self.becky(w).ask({"question": "How many states are there in the United States of America?", "facts": FACTS})
        self.assertEqual(out["answer"], FakeOllama.reply)
        self.assertEqual(out["route"], "open")
        self.assertNotIn("wiki", out)
        self.assertEqual(FakeOllama.last_body["messages"][0]["content"], bs.OPEN_PROMPT)
        self.assertEqual(FakeOllama.last_body["messages"][1]["content"], "How many states are there in the United States of America?")

    def test_why_we_is_general(self):
        for q in ["Why do we have seasons?", "Why do we get hiccups?", "Why do we dream?"]:
            with self.subTest(q=q):
                self.assertTrue(bs.is_open_question(q))
        for q in ["Why is it cold here?", "Why are you so slow?", "Why is that so loud?"]:
            with self.subTest(q=q):
                self.assertFalse(bs.is_open_question(q))

    def test_open_guard_keeps_whole_sentences(self):
        raw = ("A refrigerator uses a refrigerant to absorb heat from the inside and release it outside through a cycle of "
               "compression and expansion. This process keeps the interior cold while the back of the unit gets warm and "
               "the compressor hums along quietly.")
        text, actions = bs.guard_answer("How does a refrigerator work?", "", raw, open_=True)
        self.assertTrue(text.endswith("expansion."))
        self.assertIn("kept_whole_sentences", actions)

    def test_open_guard_drops_unfinished_sentence(self):
        raw = "Rainbows form when light is refracted in water drops. Each color bends by a different"
        text, actions = bs.guard_answer("How does a rainbow form?", "", raw, open_=True)
        self.assertEqual(text, "Rainbows form when light is refracted in water drops.")
        self.assertIn("dropped_unfinished_sentence", actions)

    def test_arithmetic_by_code(self):
        self.assertEqual(bs.try_arithmetic("What is twenty-eight times eight?"), "Twenty-eight times eight is two hundred twenty-four.")
        self.assertEqual(bs.try_arithmetic("What is five plus seven?"), "Five plus seven is twelve.")
        self.assertEqual(bs.try_arithmetic("what is 90 divided by 4"), "Ninety divided by four is 22.5.")
        self.assertEqual(bs.try_arithmetic("What is ten divided by zero?"), "I can't divide by zero.")
        self.assertIsNone(bs.try_arithmetic("What is the time?"))
        self.assertIsNone(bs.try_arithmetic("What is a plus sign?"))

    def test_broad_fallback(self):
        for q in ["Which city is the capital of Finland?", "Do you know which city is the capital of Chile?",
                  "How many continents are there?", "Please how high is K2?", "Can you tell me who directed Jaws?"]:
            with self.subTest(q=q):
                self.assertTrue(bs.is_open_fallback(q))
        for q in ["Where are we?", "What town are we in?", "How are you?", "What is your name?", "How far is Leipzig?",
                  "Who is the mayor of Stollberg?", "Who is the president of Brazil?", "Is it cold?", "What is the temperature?",
                  "How many people live in Crimmitschau?", "Tell me a joke.", "What is the weather tomorrow?"]:
            with self.subTest(q=q):
                self.assertFalse(bs.is_open_fallback(q))

    def test_asr_in_slip(self):
        self.assertEqual(bs.clean_asr("In how many states are there in the United States of America?"),
                         "how many states are there in the United States of America?")
        self.assertEqual(bs.clean_asr("In Germany it rains."), "In Germany it rains.")

    def test_unanswering_article_retries_with_the_model(self):
        calls = []
        b = self.becky(FakeWiki(wiki_hit("South Korea is a country in East Asia.", "South Korea")))
        orig = b.call_model
        replies = iter(["I don't know that.", "The currency of South Korea is the won."])

        def fake(user_message, timeout=None, system=None, num_predict=None):
            calls.append((user_message, system))
            FakeOllama.reply = next(replies)
            return orig(user_message, timeout, system, num_predict)
        b.call_model = fake
        out = b.ask({"question": "What is the currency of South Korea?", "facts": FACTS})
        self.assertEqual(out["answer"], "The currency of South Korea is the won.")
        self.assertEqual(out["route"], "open-retry")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1], bs.OPEN_PROMPT)

    def test_population_is_not_retried(self):
        FakeOllama.reply = "I don't know that."
        b = self.becky(FakeWiki(wiki_hit("Crimmitschau is a town in Saxony.", "Crimmitschau im Erzgebirge")))
        out = b.ask({"question": "How many people live in Crimmitschau im Erzgebirge?", "facts": FACTS})
        self.assertEqual(out["answer"], bs.REFUSAL)
        self.assertNotIn("route", out)

    def test_open_idk_stays_idk(self):
        FakeOllama.reply = "I don't know."
        out = self.becky(FakeWiki(None)).ask({"question": "Why is the sky blue?", "facts": FACTS})
        self.assertEqual(out["answer"], bs.REFUSAL)

    def test_no_article_falls_back_to_the_model(self):
        FakeOllama.reply = "Berlin."
        out = self.becky(FakeWiki(None)).ask({"question": "What is the capital of Germany?", "facts": FACTS})
        self.assertEqual(out.get("route"), "open")
        self.assertEqual(out["answer"], "Berlin.")

    def test_article_found_stays_on_wikipedia(self):
        FakeOllama.reply = "The Eiffel Tower is 330 metres tall."
        w = FakeWiki(wiki_hit("The Eiffel Tower is a lattice tower in Paris. The tower is 330 metres tall.", "Eiffel Tower"))
        out = self.becky(w).ask({"question": "How tall is the Eiffel Tower?", "facts": FACTS})
        self.assertNotIn("route", out)
        self.assertEqual(out["wiki"]["title"], "Eiffel Tower")

    def test_sensor_question_is_never_open(self):
        FakeOllama.reply = "We are near Recklinghausen, Germany."
        out = self.becky(FakeWiki(None)).ask({"question": "Where are we?", "facts": FACTS})
        self.assertNotIn("route", out)

    def test_off_by_default_and_by_flag(self):
        FakeOllama.reply = "There are 50 states."
        out = self.becky(FakeWiki(None), open_knowledge=False).ask(
            {"question": "How many states are there in the United States of America?", "facts": FACTS})
        self.assertNotIn("route", out)
        self.assertEqual(out["answer"], bs.REFUSAL)       # old behaviour: the number was not supplied



class InitialsTests(unittest.TestCase):
    def test_initials_are_not_sentence_ends(self):
        self.assertEqual(bs.split_sentences("J. J. Thomson discovered the electron in 1897."),
                         ["J. J. Thomson discovered the electron in 1897."])
        self.assertEqual(bs.split_sentences("It was written by J. R. R. Tolkien. He was born in 1892."),
                         ["It was written by J. R. R. Tolkien.", "He was born in 1892."])

    def test_real_sentences_still_split(self):
        self.assertEqual(bs.split_sentences("Paris is big. London is bigger! Is Rome?"),
                         ["Paris is big.", "London is bigger!", "Is Rome?"])

    def test_guard_keeps_the_whole_answer_with_initials(self):
        facts = "From Wikipedia: The electron is a subatomic particle. It was discovered by J. J. Thomson in 1897."
        out, actions = bs.guard_answer("Who discovered the electron?", facts,
                                       "J. J. Thomson discovered the electron in 1897.", wiki=True)
        self.assertEqual(out, "J. J. Thomson discovered the electron in 1897.")
        self.assertNotIn("cut_to_2_sentences", actions)

    def test_three_real_sentences_are_still_cut_to_two(self):
        out, actions = bs.guard_answer("Why is the sky blue?", "", "Light scatters. Blue scatters most. We see blue. Really.", open_=True)
        self.assertIn("cut_to_2_sentences", actions)


# --- smoke test: both model backends, including the 40-token retry ----------------------------------
class RecordingModelServer(BaseHTTPRequestHandler):
    """Answers /api/chat (Ollama), /v1/chat/completions (OpenAI style) and the two reachability GETs;
    records every request as (method, path, json body)."""
    log = []
    replies = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8"))
        RecordingModelServer.log.append(("POST", self.path, body))
        text = RecordingModelServer.replies.pop(0) if RecordingModelServer.replies else "Okay."
        if self.path == "/api/chat":
            out = {"message": {"role": "assistant", "content": text}, "eval_count": 7}
        elif self.path == "/v1/chat/completions":
            out = {"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {"completion_tokens": 7}}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(out).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        RecordingModelServer.log.append(("GET", self.path, None))
        ok = self.path in ("/api/version", "/v1/models")
        data = b"{}"
        self.send_response(200 if ok else 404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class MetaCommentTests(unittest.TestCase):
    PASSAGE = "From Wikipedia: Dame Agatha Mary Clarissa Christie was an English writer known for her"

    def test_comment_about_the_passage_becomes_a_refusal(self):
        raw = "The text cuts off there, so I don't know the full details about what she is known for."
        answer, actions = bs.guard_answer("Who was Agatha Christie?", self.PASSAGE, raw, wiki=True)
        self.assertEqual(answer, bs.REFUSAL)
        self.assertIn("meta_comment", actions)
        answer, _ = bs.guard_answer("Who was Agatha Christie?", self.PASSAGE,
                                    "According to the passage, she was an English writer.", wiki=True)
        self.assertEqual(answer, bs.REFUSAL)

    def test_normal_answers_and_open_answers_are_untouched(self):
        answer, actions = bs.guard_answer("Who was Agatha Christie?", self.PASSAGE,
                                          "Agatha Christie was an English writer.", wiki=True)
        self.assertEqual(answer, "Agatha Christie was an English writer.")
        self.assertNotIn("meta_comment", actions)
        # without a passage there is nothing to comment on: the rule only applies to Wikipedia answers
        answer, actions = bs.guard_answer("What is a text editor?", "", "A text editor is a program that edits the text "
                                          "of files.", open_=True)
        self.assertNotIn("meta_comment", actions)


class BackendSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), RecordingModelServer)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        RecordingModelServer.log = []
        RecordingModelServer.replies = []

    def becky(self, backend, url=None, wiki=None, think=False):
        return bs.Becky("test-model", url or self.url, bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=5,
                        think=think, wiki=wiki, open_knowledge=True, backend=backend)

    def posts(self):
        return [(p, b) for m, p, b in RecordingModelServer.log if m == "POST"]

    def test_new_defaults(self):
        b = bs.Becky("m", "http://x", "p")
        self.assertEqual((b.temperature, b.num_predict, b.backend), (0.0, 45, "ollama"))
        self.assertEqual(bs.RETRY_NUM_PREDICT, 40)

    def test_ollama_payload(self):
        RecordingModelServer.replies = ["Berlin."]
        resp = self.becky("ollama").call_model("What is the capital of Germany?")
        self.assertEqual(resp["message"]["content"], "Berlin.")
        path, body = self.posts()[0]
        self.assertEqual(path, "/api/chat")
        self.assertEqual(body["options"], {"temperature": 0.0, "num_predict": 45})
        self.assertIs(body["think"], False)
        self.assertEqual(body["keep_alive"], -1)
        self.assertNotIn("max_tokens", body)

    def test_openai_payload(self):
        RecordingModelServer.replies = ["Berlin."]
        resp = self.becky("openai").call_model("What is the capital of Germany?")
        self.assertEqual(resp["message"]["content"], "Berlin.")
        self.assertEqual(resp["eval_count"], 7)
        path, body = self.posts()[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual((body["temperature"], body["max_tokens"]), (0.0, 45))
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("options", body)
        self.assertEqual(body["messages"][0]["role"], "system")

    def test_openai_nothink_override_replaces_the_default_fields(self):
        RecordingModelServer.replies = ["Berlin."]
        b = self.becky("openai")
        b.openai_nothink = {"reasoning_effort": "off"}
        b.call_model("Q?")
        path, body = self.posts()[0]
        self.assertEqual(body["reasoning_effort"], "off")
        self.assertNotIn("chat_template_kwargs", body)
        # the class default is untouched for other instances
        self.assertEqual(bs.Becky.openai_nothink["reasoning_effort"], "none")

    def test_openai_url_with_v1_suffix_and_no_thinking_fields_when_think_unset(self):
        RecordingModelServer.replies = ["Berlin."]
        self.becky("openai", url=self.url + "/v1", think=None).call_model("Q?")
        path, body = self.posts()[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("reasoning_effort", body)
        self.assertNotIn("chat_template_kwargs", body)

    def test_reachability_uses_the_right_endpoint(self):
        self.assertTrue(self.becky("ollama").ollama_reachable())
        self.assertTrue(self.becky("openai").ollama_reachable())
        self.assertTrue(self.becky("openai", url=self.url + "/v1").ollama_reachable())
        self.assertEqual([p for m, p, b in RecordingModelServer.log if m == "GET"],
                         ["/api/version", "/v1/models", "/v1/models"])

    def test_helper_calls_use_the_backend_too(self):
        RecordingModelServer.replies = ["Mount Everest", "2"]
        b = self.becky("openai")
        self.assertEqual(b.propose_article("What is the highest mountain?"), ["Mount Everest"])
        self.assertEqual(b.choose_article("Which?", ["A", "B"]), 1)
        sizes = [body["max_tokens"] for path, body in self.posts()]
        self.assertEqual(sizes, [24, 4])

    def _retry_sizes(self, backend):
        RecordingModelServer.replies = ["I don't know that.", "The currency of South Korea is the won."]
        w = FakeWiki(wiki_hit("South Korea is a country in East Asia.", "South Korea"))
        out = self.becky(backend, wiki=w).ask({"question": "What is the currency of South Korea?", "facts": FACTS})
        self.assertEqual(out["route"], "open-retry")
        self.assertEqual(out["answer"], "The currency of South Korea is the won.")
        posts = self.posts()
        self.assertEqual(len(posts), 2)
        key = "max_tokens" if backend == "openai" else None
        return [(b[key] if key else b["options"]["num_predict"]) for p, b in posts], posts

    def test_retry_payload_is_capped_at_40_ollama(self):
        sizes, posts = self._retry_sizes("ollama")
        self.assertEqual(sizes, [45, 40])
        self.assertEqual(posts[1][1]["messages"][0]["content"], bs.OPEN_PROMPT)

    def test_retry_payload_is_capped_at_40_openai(self):
        sizes, posts = self._retry_sizes("openai")
        self.assertEqual(sizes, [45, 40])
        self.assertEqual(posts[1][1]["messages"][0]["content"], bs.OPEN_PROMPT)

    def test_retry_never_raises_a_small_cap(self):
        RecordingModelServer.replies = ["I don't know that.", "The won."]
        b = self.becky("ollama", wiki=FakeWiki(wiki_hit("South Korea is a country.", "South Korea")))
        b.num_predict = 30
        b.ask({"question": "What is the currency of South Korea?", "facts": FACTS})
        self.assertEqual([x["options"]["num_predict"] for p, x in self.posts()], [30, 30])




class ParseAnswerTitleTests(unittest.TestCase):
    def test_forms(self):
        import becky_server as srv
        self.assertEqual(srv.parse_answer_title("Thomas Edison | Thomas Edison"), ("Thomas Edison", "Thomas Edison"))
        self.assertEqual(srv.parse_answer_title("A: the Rhine | Rhine."), ("the Rhine", "Rhine"))
        self.assertEqual(srv.parse_answer_title("Paris"), ("Paris", "Paris"))
        self.assertEqual(srv.parse_answer_title("none"), (None, None))
        self.assertEqual(srv.parse_answer_title("None."), (None, None))
        self.assertEqual(srv.parse_answer_title(""), (None, None))
        self.assertEqual(srv.parse_answer_title("Caracas | Caracas\nextra line"), ("Caracas", "Caracas"))


class CrossWiki(FakeWiki):
    def __init__(self, hit, extended):
        super().__init__(hit)
        self.extended = extended
        self.extend_calls = []

    def extend_with_answer(self, question, r, answer, title, first=False):
        self.extend_calls.append((answer, title, first))
        return self.extended


class CrossCheckTests(unittest.TestCase):
    def becky(self, wiki, replies, proposal):
        b = bs.Becky("test-model", "http://127.0.0.1:9", bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=2, wiki=wiki)
        b.cross_check = True
        b.calls, b.proposals = [], []
        it = iter(replies)

        def call_model(user_message, timeout=None, system=None, num_predict=None):
            b.calls.append(user_message)
            return {"message": {"content": next(it)}}

        def propose_answer(question, lock=True):
            b.proposals.append((question, lock))
            return proposal
        b.call_model = call_model
        b.propose_answer = propose_answer
        return b

    def test_disagreement_is_resolved_with_the_confirmed_article(self):
        hit = wiki_hit("Vasily Petrov developed the first persistent electric arc in 1802.", "Electric light")
        edison = "Thomas Edison was an American inventor whose inventions include the electric light bulb."
        ext = dict(hit, passage=edison + " " + hit["passage"], via="title+model", extra="Thomas Edison", extra_passage=edison)
        b = self.becky(CrossWiki(hit, ext), ["Vasily Petrov developed the first persistent electric arc in 1802.",
                                             "Thomas Edison invented the electric light bulb."], ("Thomas Edison", "Thomas Edison"))
        out = b.ask({"question": "Who invented the light bulb?", "facts": FACTS})
        self.assertIn("Thomas Edison", out["answer"])
        self.assertIn("cross_resolved", out["guard"])
        self.assertEqual(out["wiki"]["extra"], "Thomas Edison")
        self.assertEqual(len(b.calls), 2)
        self.assertEqual(b.proposals[0][1], False)          # asked beside the main answer, without the lock
        self.assertNotIn("Petrov", b.calls[1])              # the second answer sees the confirming passage alone

    def test_agreement_needs_no_second_call(self):
        hit = wiki_hit("France is a country in Western Europe. Its official language is French.", "France")
        w = CrossWiki(hit, None)
        b = self.becky(w, ["The official language is French."], ("French", "French language"))
        out = b.ask({"question": "What is the official language of France?", "facts": FACTS})
        self.assertEqual(out["answer"], "The official language is French.")
        self.assertIn("cross_agree", out["guard"])
        self.assertEqual((len(b.calls), w.extend_calls), (1, []))

    def test_unconfirmed_model_answer_changes_nothing(self):
        hit = wiki_hit("Vasily Petrov developed the first persistent electric arc in 1802.", "Electric light")
        b = self.becky(CrossWiki(hit, hit), ["Vasily Petrov developed the first persistent electric arc in 1802."],
                       ("Nikola Tesla", "Nikola Tesla"))
        out = b.ask({"question": "Who invented the light bulb?", "facts": FACTS})
        self.assertIn("Petrov", out["answer"])
        self.assertIn("cross_unconfirmed", out["guard"])
        self.assertEqual(len(b.calls), 1)

    def test_not_used_for_populations_or_office_holders(self):
        FakeOllama.reply = "I don't know that."
        for q in ("How many people live in Crimmitschau im Erzgebirge?", "Who is the mayor of Torgau?"):
            b = self.becky(CrossWiki(wiki_hit("Crimmitschau is a town in Saxony.", "Crimmitschau im Erzgebirge"), None),
                           ["I don't know that.", "I don't know that."], ("Someone", "Someone"))
            b.ask({"question": q, "facts": FACTS})
            self.assertEqual(b.proposals, [], q)


class _OfficeWiki(FakeWiki):
    def __init__(self, hit):
        super().__init__(None)
        self.office_hit, self.asked = hit, []

    def office_holder(self, office, place):
        self.asked.append((office, place))
        return self.office_hit


class OfficeTests(unittest.TestCase):
    """Office holders: code answers from the infobox, the model is never asked (port 9 is closed on purpose)."""

    def becky(self, wiki):
        return bs.Becky("test-model", "http://127.0.0.1:9", bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=1,
                        wiki=wiki, open_knowledge=True)

    def test_answer_from_the_infobox(self):
        w = _OfficeWiki({"office": "mayor", "place": "Recklinghausen", "name": "Erik Muster",
                         "title": "Recklinghausen", "asof": "June 2026"})
        out = self.becky(w).ask({"question": "Becky, who is the mayor of Recklinghausen?", "facts": FACTS})
        self.assertEqual(out["answer"], "According to Wikipedia, as of June 2026, the mayor of Recklinghausen is Erik Muster.")
        self.assertEqual(out["skill"], "office")
        self.assertEqual(out["wiki"]["title"], "Recklinghausen")
        self.assertEqual(w.asked, [("mayor", "recklinghausen")])

    def test_no_line_is_a_refusal_without_the_model(self):
        out = self.becky(_OfficeWiki(None)).ask({"question": "Who is the mayor of Wilsdruff?", "facts": FACTS})
        self.assertEqual(out["answer"], bs.REFUSAL)
        self.assertIn("office_unknown", out["guard"])

    def test_history_question_is_not_an_office_question(self):
        w = _OfficeWiki(None)
        self.becky(w).ask({"question": "Who was the first president of the United States?", "facts": FACTS})
        self.assertEqual(w.asked, [])


class _PopWiki(FakeWiki):
    def __init__(self, hit):
        super().__init__(None)
        self.pop_hit = hit

    def population(self, place):
        return self.pop_hit


class PopulationServerTests(unittest.TestCase):
    def becky(self, wiki):
        return bs.Becky("test-model", "http://127.0.0.1:9", bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=1,
                        wiki=wiki, open_knowledge=True)

    def test_population_from_the_infobox_without_the_model(self):
        w = _PopWiki({"place": "Torgau", "number": "98,765", "title": "Torgau", "asof": "June 2026"})
        out = self.becky(w).ask({"question": "How many people live in Torgau?", "facts": FACTS})
        self.assertEqual(out["answer"], "According to Wikipedia, as of June 2026, Torgau has 98,765 inhabitants.")
        self.assertEqual(out["skill"], "population")


class _PtWiki(FakeWiki):
    """A Wikipedia fake that accepts an extracted topic (Portuguese path) and answers office/population questions."""
    def __init__(self, hit=None, office=None, pop=None):
        super().__init__(hit)
        self.office_hit, self.pop_hit, self.asked = office, pop, []

    def lookup(self, question, ex=False):
        self.asked.append(ex)
        return self.hit

    def office_holder(self, office, place):
        return self.office_hit

    def population(self, place):
        return self.pop_hit


class PortugueseTests(unittest.TestCase):
    """Phase 1 (2026-12-16): a Portuguese question takes its own path and gets a Portuguese answer."""

    @classmethod
    def setUpClass(cls):
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.fake.server_port

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()

    def becky(self, wiki=None, wiki_pt=None):
        return bs.Becky("test-model", self.url, bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM, timeout=5, wiki=wiki,
                        wiki_pt=wiki_pt, open_knowledge=True)

    def test_office_in_portuguese(self):
        w = _PtWiki(office={"office": "mayor", "place": "Recklinghausen", "name": "Erik Muster", "title": "Recklinghausen",
                            "asof": "June 2026"})
        out = self.becky(wiki=w).ask({"question": "Quem é o prefeito de Recklinghausen?", "facts": FACTS})
        self.assertEqual(out["answer"], "Segundo a Wikipédia, em junho de 2026, o cargo de prefeito de Recklinghausen "
                                        "é ocupado por Erik Muster.")
        self.assertEqual(out["lang"], "pt")

    def test_office_unknown_is_nao_sei(self):
        out = self.becky(wiki=_PtWiki()).ask({"question": "Quem é o prefeito de Wilsdruff?", "facts": FACTS})
        self.assertEqual(out["answer"], "Não sei.")

    def test_population_in_portuguese(self):
        w = _PtWiki(pop={"place": "Torgau", "number": "98,765", "title": "Torgau", "asof": "June 2026"})
        out = self.becky(wiki=w).ask({"question": "Quantas pessoas moram em Torgau?", "facts": FACTS})
        self.assertEqual(out["answer"], "Segundo a Wikipédia, em junho de 2026, Torgau tem 98.765 habitantes.")

    def test_wikipedia_pt_first_and_answer_suffix(self):
        FakeOllama.reply = "A capital da Austrália é Camberra."
        wpt = _PtWiki(hit=wiki_hit("Camberra é a capital da Austrália.", "Camberra"))
        wen = _PtWiki(hit=wiki_hit("Canberra is the capital city of Australia.", "Canberra"))
        out = self.becky(wiki=wen, wiki_pt=wpt).ask({"question": "Qual é a capital da Austrália?", "facts": FACTS})
        self.assertEqual(out["answer"], "A capital da Austrália é Camberra.")
        self.assertEqual(out["wiki"]["lang"], "pt")
        self.assertEqual(wpt.asked, [("austrália", "capital")])
        self.assertEqual(wen.asked, [])
        self.assertIn("português do Brasil", FakeOllama.last_body["messages"][-1]["content"])

    def test_refusal_becomes_nao_sei(self):
        FakeOllama.reply = "Não sei."
        out = self.becky().ask({"question": "Quem foi Marlene Voskuijlen?", "facts": FACTS})
        self.assertEqual(out["answer"], "Não sei.")

    def test_where_are_we_in_portuguese(self):
        FakeOllama.reply = "Estamos perto de Recklinghausen, Alemanha."
        out = self.becky().ask({"question": "Onde estamos?", "facts": FACTS})
        self.assertEqual(out["answer"], "Estamos perto de Recklinghausen, Alemanha.")

    def test_english_still_english(self):
        FakeOllama.reply = "I don't know that."
        out = self.becky().ask({"question": "Who was Marlene Voskuijlen?", "facts": FACTS})
        self.assertEqual(out["answer"], bs.REFUSAL)
        self.assertNotIn("lang", out)


class LanguageModeTests(unittest.TestCase):
    """Phase 2 (2026-12-17): "Let's speak Portuguese" -> English questions are translated and answered in Portuguese."""

    def becky(self, replies):
        b = bs.Becky("test-model", "http://127.0.0.1:9", bs.SYSTEM_PROMPT, timeout=5, open_knowledge=True)
        self.calls = []

        def call_model(user_message, timeout=None, system=None, num_predict=None):
            self.calls.append((user_message, system))
            return {"message": {"content": replies.pop(0)}}
        b.call_model = call_model
        return b

    def test_switch_and_translate(self):
        b = self.becky(["Qual é a capital da Austrália?", "A capital da Austrália é Camberra."])
        out = b.ask({"question": "Let's speak Portuguese.", "facts": FACTS})
        self.assertEqual(out["answer"], "Tudo bem! Agora eu falo português.")
        self.assertEqual(out["lang"], "pt")
        self.assertEqual(b.lang_mode, "pt")
        out = b.ask({"question": "What is the capital of Australia?", "facts": FACTS})
        self.assertEqual(out["lang"], "pt")
        self.assertEqual(out["answer"], "A capital da Austrália é Camberra.")
        self.assertEqual(out["asked_en"], "What is the capital of Australia?")
        self.assertEqual(out["question"], "Qual é a capital da Austrália?")
        self.assertEqual(self.calls[0][1], bs.becky_pt.QUESTION_TRANSLATE_SYSTEM)

    def test_back_to_english(self):
        b = self.becky([])
        b.ask({"question": "Let's speak Portuguese.", "facts": FACTS})
        out = b.ask({"question": "Let's speak English.", "facts": FACTS})
        self.assertEqual(out["answer"], "Okay! I'll speak English now.")
        self.assertNotEqual(out["lang"], "pt")
        self.assertEqual(b.lang_mode, "en")

    def test_bad_translation_answers_in_english(self):
        b = self.becky(["Quem é o secretário de cultura?", "Lisa Nandy is a British politician."])
        b.lang_mode = "pt"
        out = b.ask({"question": "Who is Lisa Nandy?", "facts": FACTS})
        self.assertNotEqual(out.get("lang"), "pt")
        self.assertNotIn("asked_en", out)

    def test_english_mode_untouched(self):
        b = self.becky(["Canberra."])
        out = b.ask({"question": "What is the capital of Australia?", "facts": FACTS})
        self.assertNotEqual(out.get("lang"), "pt")
        self.assertNotIn(bs.becky_pt.QUESTION_TRANSLATE_SYSTEM, [c[1] for c in self.calls])


class HomeFallbackTests(unittest.TestCase):
    # 2026-12-19: indoors the GPS rarely has a fix; after a reboot the device sends no position at all
    def test_home_only_without_a_position(self):
        home = "Recklinghausen, Germany"
        f = bs.with_home({"temperature_c": 24.8}, home)
        self.assertEqual((f["town"], f["country"], f["at_home"], f["temperature_c"]), ("Recklinghausen", "Germany", True, 24.8))
        gps = {"town": "Freiberg", "country": "Germany", "lat": 51.6, "lon": 7.12}
        self.assertEqual(bs.with_home(gps, home), gps)                     # a real position always wins
        self.assertEqual(bs.with_home({"lat": 51.6, "lon": 7.1}, home).get("town"), None)   # coordinates, no town
        self.assertEqual(bs.with_home({}, ""), {})                          # no --home: nothing added
        self.assertEqual(bs.with_home({}, "Recklinghausen")["town"], "Recklinghausen")

    def test_sentence_says_at_home(self):
        f = bs.with_home({}, "Recklinghausen, Germany")
        self.assertEqual(bs.build_facts("Where are we?", f), "We are at home in Recklinghausen, Germany.")
        self.assertEqual(bs.build_facts("Where are we?", {"town": "Freiberg", "country": "Germany"}),
                         "We are near Freiberg, Germany.")
        ans, act = bs.guard_answer("Where are we?", "We are at home in Recklinghausen, Germany.",
                                   "We are at home in Recklinghausen, Germany.")
        self.assertEqual(ans, "We are at home in Recklinghausen, Germany.")


class PortugueseGuardTests(unittest.TestCase):
    def test_sentence_starting_verb_is_not_a_name(self):
        # 2026-12-19: "Qual é a nossa localização?" -> "Estamos perto de ..." was refused as invented_name(Estamos)
        facts = "We are near Recklinghausen, Alemanha."
        raw = "Estamos perto de Recklinghausen, Alemanha."
        ans, act = bs.guard_answer("Qual é a nossa localização?", facts, raw, lang="pt")
        self.assertEqual(ans, raw)
        ans, act = bs.guard_answer("Qual é a nossa localização?", facts, "Estamos perto de Freiberg, Alemanha.", lang="pt")
        self.assertEqual(ans, bs.REFUSAL)   # a town that was not supplied is still refused

    def test_numbers_by_digits(self):
        facts = "From Wikipedia: Pico da Neblina is 2,995.3 metres above sea level."
        ans, act = bs.guard_answer("Qual é a altura do Pico da Neblina?", facts, "O Pico da Neblina tem 2.995,3 metros.",
                                   wiki=True, lang="pt")
        self.assertEqual(ans, "O Pico da Neblina tem 2.995,3 metros.")
        ans, act = bs.guard_answer("Qual é a altura do Pico da Neblina?", facts, "O Pico da Neblina tem 3.100 metros.",
                                   wiki=True, lang="pt")
        self.assertEqual(ans, bs.REFUSAL)

    def test_names_without_accents(self):
        facts = "From Wikipedia: Canberra is the capital city of Australia."
        ans, act = bs.guard_answer("Qual é a capital da Austrália?", facts, "A capital da Austrália é Canberra.",
                                   wiki=True, lang="pt")
        self.assertEqual(ans, "A capital da Austrália é Canberra.")
        ans, act = bs.guard_answer("Qual é a capital da Austrália?", facts, "A capital da Austrália é Sydney.",
                                   wiki=True, lang="pt")
        self.assertEqual(ans, bs.REFUSAL)

    def test_nao_sei_is_a_refusal(self):
        self.assertEqual(bs.guard_answer("Quem foi X?", "", "Não sei.", lang="pt")[0], bs.REFUSAL)

if __name__ == "__main__":
    unittest.main(verbosity=2)


class PortugueseStep2Tests(unittest.TestCase):
    """Phase 1 step 2 (2026-12-16): tasks and radio in Portuguese."""

    @classmethod
    def setUpClass(cls):
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.fake.server_port

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()

    def setUp(self):
        import tempfile, os
        from datetime import datetime
        import becky_tasks as bt
        self.dir = tempfile.mkdtemp()
        cal = os.path.join(self.dir, "calendar.txt")
        with open(cal, "w", encoding="utf-8") as f:
            f.write("2026-12-16 09:30 Team meeting\n2026-12-17 14:00 Dentista\n2026-12-17 16:15 Call with Paul\n")
        news = os.path.join(self.dir, "news.txt")
        with open(news, "w", encoding="utf-8") as f:
            f.write("# source https://feeds.bbci.co.uk/news/rss.xml\n# fetched 2026-12-16 08:00\nFirst headline\nSecond headline\n")
        self.now = datetime(2026, 12, 16, 9, 0)
        self.tasks = bt.Tasks(calendar_path=cal, news_path=news, now_fn=lambda: self.now)

    def becky(self, radio=None):
        return bs.Becky("test-model", self.url, bs.SYSTEM_PROMPT, timeout=5, tasks=self.tasks, radio=radio,
                        open_knowledge=True)

    def ask(self, q, radio=None):
        return self.becky(radio).ask({"question": q, "facts": FACTS})

    def test_time_and_date(self):
        self.assertEqual(self.ask("Que horas são?")["answer"], "São 9 horas.")
        self.assertEqual(self.ask("Que dia é hoje?")["answer"], "Hoje é quarta-feira, 16 de dezembro.")

    def test_calendar_tomorrow(self):
        out = self.ask("O que tenho na agenda amanhã?")
        self.assertEqual(out["answer"], "Você tem 2 compromissos amanhã. Às 14 horas, Dentista. "
                                        "Às 16 horas e 15 minutos, Call with Paul.")
        self.assertEqual(out["skill"], "calendar")

    def test_next(self):
        self.assertEqual(self.ask("Qual é o meu próximo compromisso?")["answer"],
                         "Seu próximo compromisso é às 9 horas e 30 minutos, Team meeting.")

    def test_news_translated(self):
        FakeOllama.reply = "Primeira manchete\nSegunda manchete"
        out = self.ask("Quais são as notícias de hoje?")
        self.assertEqual(out["answer"], "Estas são as principais manchetes da BBC News, traduzidas do inglês. "
                                        "Primeira: Primeira manchete. Segunda: Segunda manchete.")
        self.assertEqual(FakeOllama.last_body["messages"][0]["content"], bs.becky_pt.NEWS_TRANSLATE_SYSTEM)

    def test_news_bad_translation_reads_english(self):
        FakeOllama.reply = "Só uma linha"
        out = self.ask("Quais são as notícias de hoje?")
        self.assertIn("em inglês. Primeira: First headline.", out["answer"])
        self.assertIn("news_untranslated", out["guard"])

    def test_radio(self):
        class R:
            asked = []
            def try_handle(self, q):
                R.asked.append(q)
                return "Playing Bossa Radio.", {"type": "radio_play", "name": "Bossa Radio", "stream": "/radio/stream"}
        out = self.ask("Toca uma bossa nova, por favor.", radio=R())
        self.assertEqual(out["answer"], "Tocando bossa nova.")
        self.assertEqual(out["action"]["type"], "radio_play")
        self.assertEqual(R.asked, ["play some bossa nova"])

    def _news_pt_file(self, fetched):
        import os
        path = os.path.join(self.dir, "news_pt.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# fetched %s\n# source https://feeds.bbci.co.uk/portuguese/rss.xml\n"
                    "A próxima líder da Coreia do Norte?\n'Vingadores' agrada fãs, diz crítica\n" % fetched)
        self.tasks.news_pt_path = path

    def test_news_from_bbc_brasil(self):
        self._news_pt_file("2026-12-16 07:00")
        FakeOllama.last_body = None
        out = self.ask("Quais são as notícias de hoje?")
        self.assertEqual(out["answer"], "Estas são as principais manchetes da BBC News Brasil. "
                                        "Primeira: A próxima líder da Coreia do Norte? Segunda: Vingadores agrada fãs, "
                                        "diz crítica.")
        self.assertEqual(out["news_source"], "pt")
        self.assertIsNone(FakeOllama.last_body)          # no model call
        self.assertEqual(self.ask("What are the headlines?")["answer"],   # English unchanged
                         "Here are the top headlines from BBC News. First: First headline. Second: Second headline.")

    def test_stale_bbc_brasil_falls_back_to_translation(self):
        self._news_pt_file("2026-12-15 08:00")           # 25 hours old
        FakeOllama.reply = "Primeira manchete\nSegunda manchete"
        out = self.ask("Quais são as notícias de hoje?")
        self.assertEqual(out["news_source"], "en")
        self.assertIn("traduzidas do inglês. Primeira: Primeira manchete.", out["answer"])

    def test_stale_bbc_brasil_without_english_file(self):
        import os
        self._news_pt_file("2026-12-15 08:00")
        os.remove(self.tasks.news_path)
        out = self.ask("Quais são as notícias de hoje?")
        self.assertTrue(out["answer"].startswith("Minhas notícias têm cerca de 25 horas. Estas são as principais "
                                                 "manchetes da BBC News Brasil."))

    def test_english_unchanged(self):
        self.assertEqual(self.ask("What time is it?")["answer"], "It is 9:00 AM.")


class RadioRescueTests(unittest.TestCase):
    def test_rescue(self):
        import becky_server as bs
        self.assertEqual(bs.radio_rescue("Tóqui 10.", " Talky Jess."), "Talky Jess.")
        self.assertIsNone(bs.radio_rescue("Tóqui, jazz.", " Toki Jess.."))        # the tower's text is a command
        self.assertIsNone(bs.radio_rescue("Who was Machado de Assis?", "who was killed by the Nazis"))
        self.assertIsNone(bs.radio_rescue("Play G.I.S.", ""))
        self.assertTrue(bs.is_play_command("Tóqui, jazz."))
        self.assertTrue(bs.is_play_command("Blade Jess."))

