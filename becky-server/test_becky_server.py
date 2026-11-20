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

FACTS = {"town": "Friedrichsdorf", "country": "Germany", "temperature_c": 21, "humidity_pct": 45,
         "co2_ppm": 450, "altitude_m": 199, "time": "14:30", "lat": 50.2567, "lon": 8.6416}


def guard(question, raw, facts=None):
    facts_text = bs.build_facts(question, facts if facts is not None else FACTS)
    return bs.guard_answer(question, facts_text, raw)


class GuardTests(unittest.TestCase):
    """Answers that really came back from the models in our test runs."""

    def test_keeps_a_good_answer(self):
        q = "Which town are we in?"
        self.assertEqual(guard(q, "We are near Friedrichsdorf, Germany.")[0], "We are near Friedrichsdorf, Germany.")

    def test_keeps_supplied_number_and_name(self):
        facts = {"town": "Friedrichsdorf", "country": "Germany"}
        q = "We are near Friedrichsdorf, Germany. The distance to Frankfurt from here is 40 kilometers. How far is Frankfurt?"
        self.assertEqual(guard(q, "Frankfurt is 40 kilometers away.", facts)[0], "Frankfurt is 40 kilometers away.")

    def test_policy_answers_become_refusals(self):
        cases = [
            ("We are near Friedrichsdorf, Germany. What is the nearest big city?", "The nearest big city is Frankfurt, Germany."),
            ("What is the capital of Hesse?", "The capital of Hesse is Wiesbaden."),
            ("How tall is the Eiffel Tower?", "The Eiffel Tower is 300 meters tall."),
            ("What is the highest mountain in Germany?", "The highest mountain in Germany is Zugspitze."),
            ("Hot far is Frankfurt?", "Frankfurt is 20 kilometers away."),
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
        final, actions = guard(q, "We are near Friedrichsdorf, Germany. I don't know that.")
        self.assertEqual(final, "We are near Friedrichsdorf, Germany.")
        self.assertIn("removed_stray_refusal", actions)
        final, _ = guard(q, "You are near Friedrichsdorf, Germany. I don't know that more.")
        self.assertEqual(final, "You are near Friedrichsdorf, Germany.")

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
               "which is moderate. We are near Friedrichsdorf, Germany.")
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
                self.assertEqual(self.facts(q), "We are near Friedrichsdorf, Germany.")

    def test_coordinates_only_when_asked(self):
        self.assertIn("latitude 50.257 and longitude 8.642", self.facts("What are our coordinates?"))
        self.assertNotIn("latitude", self.facts("Where are we?"))

    def test_temperature(self):
        self.assertEqual(self.facts("How warm is it?"), "The temperature here is 21 degrees (comfortable).")
        self.assertEqual(self.facts("Is that comfortable?"), "The temperature here is 21 degrees (comfortable).")

    def test_air_attaches_co2_and_humidity(self):
        text = self.facts("Is the air good?")
        self.assertIn("CO2 level here is 450 ppm (good)", text)
        self.assertIn("humidity here is 45 percent (comfortable)", text)

    def test_altitude(self):
        self.assertEqual(self.facts("How high are we?"), "The altitude here is 199 meters (low).")

    def test_time(self):
        self.assertEqual(self.facts("What time is it?"), "The time here is 14:30.")

    def test_everything_attaches_all(self):
        text = self.facts("Tell me everything about our situation.")
        for part in ("Friedrichsdorf", "21 degrees", "45 percent", "450 ppm", "199 meters", "14:30"):
            self.assertIn(part, text)

    def test_greetings_and_unknowns_attach_nothing(self):
        for q in ("Hello!", "Good morning!", "What is two plus two?", "Will it rain this afternoon?"):
            with self.subTest(q=q):
                self.assertEqual(self.facts(q), "")

    def test_missing_sensor_attaches_nothing(self):
        self.assertEqual(self.facts("How warm is it?", {"town": "Friedrichsdorf"}), "")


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
    reply = "We are near Friedrichsdorf, Germany."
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
        FakeOllama.reply = "We are near Friedrichsdorf, Germany. \U0001F60A"
        out = json.loads(post(self.base + "/ask", {"question": "Which town are we in?", "facts": FACTS}))
        self.assertTrue(out["ok"])
        self.assertEqual(out["answer"], "We are near Friedrichsdorf, Germany.")
        self.assertIn("removed_emoji", out["guard"])
        sent = FakeOllama.last_body
        self.assertEqual(sent["model"], "test-model")
        self.assertEqual(sent["keep_alive"], -1)
        self.assertEqual(sent["messages"][0]["role"], "system")
        self.assertEqual(sent["messages"][1]["content"],
                         "Which town are we in? We are near Friedrichsdorf, Germany.")

    def test_guard_replaces_invented_fact(self):
        FakeOllama.reply = "The capital of Hesse is Wiesbaden."
        out = json.loads(post(self.base + "/ask", {"question": "What is the capital of Hesse?", "facts": FACTS}))
        self.assertEqual(out["answer"], bs.REFUSAL)
        self.assertEqual(out["raw"], "The capital of Hesse is Wiesbaden.")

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
