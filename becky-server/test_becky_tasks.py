#!/usr/bin/env python3
"""Offline tests for becky_tasks.py, fetch_news.py and the task wiring in becky_server.py.
Run:   python3 test_becky_tasks.py"""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import becky_server as bs
import becky_tasks as bt
import fetch_news as fn

UTC = timezone.utc


def make_tasks(now, calendar_text=None, news_text=None, mtime=None, clock=12):
    d = tempfile.mkdtemp()
    cal = news = None
    if calendar_text is not None:
        cal = os.path.join(d, "calendar.txt")
        with open(cal, "w", encoding="utf-8") as f:
            f.write(calendar_text)
        t = (mtime or now).timestamp()
        os.utime(cal, (t, t))
    if news_text is not None:
        news = os.path.join(d, "news.txt")
        with open(news, "w", encoding="utf-8") as f:
            f.write(news_text)
    return bt.Tasks(calendar_path=cal, news_path=news, now_fn=lambda: now, clock=clock)


MONDAY_1430 = datetime(2026, 11, 16, 14, 30, tzinfo=UTC)   # a Monday
CAL = """# test
2026-11-16 09:30 Team meeting
2026-11-16 11:00 Budget review
2026-11-16 16:45 Call with Paul.
2026-11-17 10:00 Planning session
"""


class SpeechTests(unittest.TestCase):
    def test_spoken_time(self):
        self.assertEqual(bt.spoken_time(datetime(2026, 1, 1, 14, 30)), "2:30 PM")
        self.assertEqual(bt.spoken_time(datetime(2026, 1, 1, 0, 5)), "12:05 AM")
        self.assertEqual(bt.spoken_time(datetime(2026, 1, 1, 12, 0)), "12:00 PM")
        self.assertEqual(bt.spoken_time(datetime(2026, 1, 1, 9, 30)), "9:30 AM")
        self.assertEqual(bt.spoken_time(datetime(2026, 1, 1, 14, 30), clock=24), "14:30")


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.t = make_tasks(MONDAY_1430, CAL, "# fetched 2026-11-16 08:00\nHeadline one\n")

    def skill(self, q):
        hit = self.t.try_answer(q)
        return hit[0] if hit else None

    def test_routes(self):
        cases = {
            "What time is it?": "time", "Tell me the time": "time",
            "What day is it?": "date", "What is today's date?": "date",
            "What do I have today?": "calendar", "What do you have tomorrow?": "calendar", "What's on my calendar tomorrow?": "calendar",
            "Do I have any meetings?": "calendar", "What is my schedule?": "calendar",
            "What is my next meeting?": "next", "What's next?": "next", "What is my next reading?": "next", "When is my next meetings?": "next",
            "What are the headlines?": "news", "Any news today?": "news",
            "What time is my meeting?": "calendar",
            "What days today?": "date", "And what days to date?": "date", "What day today?": "date", "Can you tell me the day of today?": "date",
            "What's today?": "date", "Tell me the date.": "date", "What time is it now?": "time",
        }
        for q, want in cases.items():
            with self.subTest(q=q):
                self.assertEqual(self.skill(q), want)

    def test_chat_goes_to_the_model(self):
        for q in ("Where are we?", "Is the air good?", "Hello!", "What is two plus two?",
                  "How warm is it?", "Tell me a joke.",
                  "What is the date of the French Revolution?", "How many days are in a leap year?"):
            with self.subTest(q=q):
                self.assertIsNone(self.skill(q))


class TimeDateTests(unittest.TestCase):
    def test_time_and_date(self):
        t = make_tasks(MONDAY_1430)
        self.assertEqual(t.try_answer("What time is it?")[1], "It is 2:30 PM.")
        self.assertEqual(t.try_answer("What day is it?")[1], "Today is Monday, November 16.")
        t24 = make_tasks(MONDAY_1430, clock=24)
        self.assertEqual(t24.try_answer("What time is it?")[1], "It is 14:30.")


class CalendarTests(unittest.TestCase):
    def test_today(self):
        t = make_tasks(MONDAY_1430, CAL)
        self.assertEqual(
            t.try_answer("What do I have today?")[1],
            "You have 3 appointments today. At 9:30 AM, Team meeting. At 11:00 AM, Budget review. "
            "At 4:45 PM, Call with Paul.")

    def test_tomorrow(self):
        t = make_tasks(MONDAY_1430, CAL)
        self.assertEqual(t.try_answer("What do I have tomorrow?")[1],
                         "You have 1 appointment tomorrow. At 10:00 AM, Planning session.")

    def test_no_events(self):
        t = make_tasks(MONDAY_1430, "2026-11-20 10:00 Something\n")
        self.assertEqual(t.try_answer("What is on my calendar today?")[1], "You have no appointments today.")

    def test_next_appointment(self):
        t = make_tasks(MONDAY_1430, CAL)
        self.assertEqual(t.try_answer("What is my next meeting?")[1],
                         "Your next appointment is at 4:45 PM, Call with Paul.")
        late = make_tasks(datetime(2026, 11, 16, 18, 0, tzinfo=UTC), CAL)
        self.assertEqual(late.try_answer("What is my next meeting?")[1], "You have nothing more today.")

    def test_undated_lines_only_when_file_is_from_today(self):
        text = "9:30 Standup\n14:00 Review\n"
        fresh = make_tasks(MONDAY_1430, text)                       # written 'now'
        self.assertEqual(fresh.try_answer("What do I have today?")[1],
                         "You have 2 appointments today. At 9:30 AM, Standup. At 2:00 PM, Review.")
        yesterday = datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
        stale = make_tasks(MONDAY_1430, text, mtime=yesterday)      # written yesterday
        ans = stale.try_answer("What do I have today?")[1]
        self.assertIn("out of date", ans)
        self.assertNotIn("Standup", ans)

    def test_many_events_are_cut(self):
        text = "".join("2026-11-16 %02d:00 Item %d\n" % (8 + i, i) for i in range(8))
        t = make_tasks(MONDAY_1430, text)
        ans = t.try_answer("What do I have today?")[1]
        self.assertIn("You have 8 appointments today.", ans)
        self.assertTrue(ans.endswith("And 2 more."))
        self.assertNotIn("Item 7", ans)

    def test_missing_file_and_bad_lines(self):
        t = make_tasks(MONDAY_1430)
        self.assertEqual(t.try_answer("What do I have today?")[1], "I have no calendar file yet.")
        t = make_tasks(MONDAY_1430, "garbage\n2026-11-16 25:99 Impossible\n2026-11-16 10:00 Real\n")
        self.assertEqual(t.try_answer("What do I have today?")[1],
                         "You have 1 appointment today. At 10:00 AM, Real.")


class StatusTests(unittest.TestCase):
    LABELS = {"temperature": bs.temperature_label, "humidity": bs.humidity_label, "co2": bs.co2_label}
    FACTS = {"town": "Friedrichsdorf", "country": "Germany", "temperature_c": 21, "humidity_pct": 45,
             "co2_ppm": 450, "altitude_m": 199, "time": "03:00", "lat": 50.2567, "lon": 8.6416}

    def tasks(self):
        t = make_tasks(MONDAY_1430)
        t.labels = self.LABELS
        return t

    def test_everything_is_answered_by_code_with_the_server_clock(self):
        hit = self.tasks().try_answer("Tell me everything about our situation.", self.FACTS)
        self.assertEqual(hit[0], "status")
        self.assertEqual(hit[1],
            "It is 2:30 PM. We are near Friedrichsdorf, Germany. The temperature is 21 degrees, comfortable. "
            "The humidity is 45 percent, comfortable. The CO2 level is 450 ppm, good. The altitude is 199 meters.")
        self.assertNotIn("3:00", hit[1])           # the device's clock is ignored

    def test_partial_facts_and_no_facts(self):
        t = self.tasks()
        self.assertEqual(t.try_answer("What is the status?", {"temperature_c": 35.5})[1],
                         "It is 2:30 PM. The temperature is 35.5 degrees, very hot.")
        self.assertEqual(t.try_answer("Give me an overview", None)[1], "It is 2:30 PM.")

    def test_without_labels_no_verdict_words(self):
        t = make_tasks(MONDAY_1430)
        self.assertEqual(t.try_answer("everything", {"co2_ppm": 450})[1], "It is 2:30 PM. The CO2 level is 450 ppm.")

    def test_other_questions_unaffected(self):
        t = self.tasks()
        self.assertIsNone(t.try_answer("Where are we?", self.FACTS))
        self.assertEqual(t.try_answer("What time is it?", self.FACTS)[0], "time")
        self.assertEqual(t.try_answer("What is on my calendar?", self.FACTS)[0], "calendar")


class NewsTests(unittest.TestCase):
    def test_fresh_headlines(self):
        news = "# fetched 2026-11-16 08:00\n# source x\nFirst story.\nSecond story\nThird story\n"
        t = make_tasks(MONDAY_1430, news_text=news)
        self.assertEqual(t.try_answer("What are the headlines?")[1],
                         "Here are the top headlines. First: First story. Second: Second story. Third: Third story.")

    def test_lines_in_other_scripts_are_skipped(self):
        news = ("# fetched 2026-11-16 08:00\nFirst story\n"
                "Fuvest 2027\u63d0\u524d\u516c\u5e03\u7b2c\u4e8c\u9636\u6bb5\u5f55\u53d6\u540d\u5355\n"
                "Second story\n")
        t = make_tasks(MONDAY_1430, news_text=news)
        self.assertEqual(t.try_answer("What are the headlines?")[1],
                         "Here are the top headlines. First: First story. Second: Second story.")

    def test_bbc_feed_is_credited(self):
        news = "# fetched 2026-11-16 08:00\n# source https://feeds.bbci.co.uk/news/rss.xml\nFirst story\nSecond story\n"
        t = make_tasks(MONDAY_1430, news_text=news)
        self.assertEqual(t.try_answer("What are the headlines?")[1],
                         "Here are the top headlines from BBC News. First: First story. Second: Second story.")

    def test_old_headlines_are_flagged(self):
        t = make_tasks(MONDAY_1430, news_text="# fetched 2026-11-15 06:00\nOld story\n")
        ans = t.try_answer("any news")[1]
        self.assertIn("My news is about 32 hours old.", ans)

    def test_limit_and_long_headline(self):
        lines = "# fetched 2026-11-16 14:00\n" + "\n".join("Story number %d" % i for i in range(9)) + "\n"
        t = make_tasks(MONDAY_1430, news_text=lines)
        ans = t.try_answer("news")[1]
        self.assertIn("Fifth: Story number 4.", ans)
        self.assertNotIn("Sixth", ans)
        long = "# fetched 2026-11-16 14:00\n" + " ".join("word%d" % i for i in range(40)) + "\n"
        ans = make_tasks(MONDAY_1430, news_text=long).try_answer("news")[1]
        self.assertIn("word24", ans)
        self.assertNotIn("word25", ans)

    def test_missing_or_empty(self):
        self.assertEqual(make_tasks(MONDAY_1430).try_answer("news")[1], "I have no news yet.")
        self.assertEqual(make_tasks(MONDAY_1430, news_text="# fetched 2026-11-16 08:00\n").try_answer("news")[1],
                         "I have no news yet.")


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>G1</title>
<item><title>
  Governo anuncia pacote de R$ 25 bilhões
</title><link>http://x/1</link></item>
<item><title>Chuva forte atinge 3 cidades</title></item>
<item><title>Time vence por 2 a 1</title></item>
<item><title>Quarta notícia</title></item></channel></rss>""".encode("utf-8")


class FetchNewsTests(unittest.TestCase):
    def test_parse_titles(self):
        self.assertEqual(fn.parse_titles(RSS, 3),
                         ["Governo anuncia pacote de R$ 25 bilhões", "Chuva forte atinge 3 cidades",
                          "Time vence por 2 a 1"])

    def test_number_check_and_cleaning(self):
        self.assertEqual(fn.numbers("R$ 25 bilhões, 3 cidades"), ["25", "3"])
        self.assertEqual(fn.clean('**"Heavy rain hits 3 cities"** \U0001F600 '), "Heavy rain hits 3 cities")
        self.assertEqual(fn.clean("  two   spaces  "), "two spaces")

    def test_tolerant_number_rule(self):
        orig = "Iphan diz que nao foi comunicado sobre achado da 2\u00aa Guerra Mundial"
        self.assertTrue(fn.numbers_ok("World War II find, says Iphan", orig))       # no digits: fine
        self.assertTrue(fn.numbers_ok("Iphan says the 2 World War find", orig))     # digits kept: fine
        self.assertFalse(fn.numbers_ok("Iphan says the 3 World War find", orig))    # changed: refused
        self.assertFalse(fn.numbers_ok("US loses status after 25 years", "EUA perdem status apos 26 anos"))
        self.assertTrue(fn.numbers_ok("Bond: the new 007", "O novo 007"))

    def test_number_formats_compare_equal(self):
        # Portuguese decimal comma / thousands point versus English decimal point / thousands comma
        self.assertTrue(fn.numbers_ok("wins R$ 1.3 million for the 2nd time",
                                      "ganha R$ 1,3 milh\u00e3o pela 2\u00aa vez"))
        self.assertTrue(fn.numbers_ok("prize of 1,300 reais", "pr\u00eamio de 1.300 reais"))
        self.assertFalse(fn.numbers_ok("wins R$ 1.4 million", "ganha R$ 1,3 milh\u00e3o"))
        self.assertEqual(fn.numbers("R$ 25 bilh\u00f5es, 3 cidades, 1,3"), ["13", "25", "3"])

    def test_translation_safety(self):
        # a fake Ollama that answers according to the headline it is given
        answers = {"Chuva forte atinge 3 cidades": "Heavy rain hits 3 cities",
                   "Time vence por 2 a 1": "Team wins by 3 to 1",       # wrong number!
                   "Quarta notícia": ""}                                 # empty answer

        class Fake(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                text = answers.get(body["messages"][1]["content"], "x")
                data = json.dumps({"message": {"content": text}}).encode("utf-8")
                self.send_response(200); self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data)
            def log_message(self, *a): pass

        srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d" % srv.server_port
        try:
            self.assertEqual(fn.checked_translation("Chuva forte atinge 3 cidades", "m", url),
                             ("Heavy rain hits 3 cities", True))
            self.assertEqual(fn.checked_translation("Time vence por 2 a 1", "m", url),
                             ("Time vence por 2 a 1 [pt]", False))
            self.assertEqual(fn.checked_translation("Quarta notícia", "m", url),
                             ("Quarta notícia [pt]", False))
        finally:
            srv.shutdown()
        self.assertEqual(fn.checked_translation("Chuva forte atinge 3 cidades", "m", "http://127.0.0.1:9")[1], False)


class FetchNewsPtTests(unittest.TestCase):
    """v0.4 (2026-12-17): the BBC News Brasil feed, read without translation."""
    RSS_PT = """<?xml version="1.0" encoding="UTF-8"?><rss><channel><title>BBC Brasil</title>
<item><title><![CDATA[Mais antiga]]></title><pubDate>Tue, 15 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title><![CDATA[Do meio]]></title><pubDate>Wed, 16 Dec 2026 19:10:41 GMT</pubDate></item>
<item><title><![CDATA[A mais nova]]></title><pubDate>Thu, 17 Dec 2026 01:24:04 GMT</pubDate></item>
<item><title><![CDATA[Sem data]]></title></item>
</channel></rss>""".encode("utf-8")

    def test_newest_first_and_age(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 17, 6, 0, tzinfo=timezone.utc)
        self.assertEqual(fn.parse_titles(self.RSS_PT, 10), ["Mais antiga", "Do meio", "A mais nova", "Sem data"])
        self.assertEqual(fn.parse_titles(self.RSS_PT, 10, newest_first=True, now=now),
                         ["A mais nova", "Do meio", "Mais antiga", "Sem data"])
        self.assertEqual(fn.parse_titles(self.RSS_PT, 10, newest_first=True, max_age_h=36, now=now),
                         ["A mais nova", "Do meio", "Sem data"])
        self.assertEqual(fn.parse_titles(self.RSS_PT, 2, newest_first=True, now=now), ["A mais nova", "Do meio"])

    def test_audio_items_and_sensitive_words(self):
        self.assertTrue(fn.is_media_item("Em áudio | 'Comecei a usar cetamina aos 14 anos'"))
        self.assertFalse(fn.is_media_item("A próxima líder da Coreia do Norte?"))
        self.assertTrue(fn.is_sensitive("'Como o homem acusado de me estuprar pode afirmar que consenti?'"))
        self.assertTrue(fn.is_sensitive("Aumento de suicídios entre jovens"))
        self.assertTrue(fn.is_sensitive("Man charged with rape"))
        self.assertFalse(fn.is_sensitive("Fim da escala 6x1: o que muda"))
        self.assertFalse(fn.is_sensitive("Grapes harvest begins"))      # 'rape' only as a whole word

    def test_dw_credit(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "news_pt.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# fetched 2026-11-16 08:00\n# source https://rss.dw.com/xml/rss-br-all\nNotícia um\n")
        t = make_tasks(MONDAY_1430, news_text="# fetched 2026-11-16 08:00\nFirst story\n")
        self.assertEqual(t.headline_items(p)[1], " from DW")

    def test_english_media_items(self):
        self.assertTrue(fn.is_media_item("Watch: Key measures in Burnham's 10-year plan"))
        self.assertTrue(fn.is_media_item("Listen: The week in politics"))
        self.assertTrue(fn.is_media_item("In pictures: Christmas markets"))
        self.assertFalse(fn.is_media_item("What's in the prime minister's 10-year plan?"))
        self.assertFalse(fn.is_media_item("Fans watch: a record crowd"))       # only at the start

    def test_question_headline_has_no_extra_period(self):
        news = "# fetched 2026-11-16 08:00\nWhat does the plan mean for you?\nSecond story\n"
        t = make_tasks(MONDAY_1430, news_text=news)
        self.assertEqual(t.try_answer("What are the headlines?")[1], "Here are the top headlines. "
                         "First: What does the plan mean for you? Second: Second story.")

    def test_second_news_file(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        p = os.path.join(d, "news_pt.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("# fetched 2026-11-16 08:00\n# source https://feeds.bbci.co.uk/portuguese/rss.xml\nNotícia um\n")
        t = make_tasks(MONDAY_1430, news_text="# fetched 2026-11-16 08:00\nFirst story\n")
        lines, credit, age_h = t.headline_items(p)
        self.assertEqual((lines, credit), (["Notícia um"], " from BBC News"))
        self.assertEqual(t.headline_items()[0], ["First story"])


class FetchNewsMainTests(unittest.TestCase):
    """Run fetch_news.main() against a fake feed and a fake Ollama."""

    @classmethod
    def setUpClass(cls):
        answers = {"Governo anuncia pacote de R$ 25 bilh\u00f5es": "Government announces R$ 25 billion package",
                   "Chuva forte atinge 3 cidades": "Heavy rain hits 4 cities",      # number changed -> refused
                   "Time vence por 2 a 1": "Team wins 2 to 1",
                   "Quarta not\u00edcia": "Fourth story"}

        class Ollama(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                text = answers.get(body["messages"][1]["content"], "Good morning")
                data = json.dumps({"message": {"content": text}}).encode("utf-8")
                self.send_response(200); self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data)
            def log_message(self, *a): pass

        class Feed(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Length", str(len(RSS)))
                self.end_headers(); self.wfile.write(RSS)
            def log_message(self, *a): pass

        cls.ollama = HTTPServer(("127.0.0.1", 0), Ollama)
        cls.feed = HTTPServer(("127.0.0.1", 0), Feed)
        for srv in (cls.ollama, cls.feed):
            threading.Thread(target=srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.ollama.shutdown(); cls.feed.shutdown()

    def run_main(self, *extra):
        import sys
        from unittest import mock
        out = os.path.join(tempfile.mkdtemp(), "news.txt")
        argv = ["fetch_news.py", "--feed", "http://127.0.0.1:%d/" % self.feed.server_port,
                "--ollama", "http://127.0.0.1:%d" % self.ollama.server_port,
                "--out", out, "--model", "m"] + list(extra)
        with mock.patch.object(sys, "argv", argv):
            code = fn.main()
        with open(out, encoding="utf-8") as f:
            lines = [l.rstrip("\n") for l in f if not l.startswith("#")]
        return code, lines

    def test_refused_headline_is_left_out_and_replaced(self):
        code, lines = self.run_main("--count", "2")
        self.assertEqual(code, 0)
        self.assertEqual(lines, ["Government announces R$ 25 billion package", "Team wins 2 to 1"])

    def test_keep_untranslated_option(self):
        code, lines = self.run_main("--count", "2", "--keep-untranslated")
        self.assertEqual(lines, ["Government announces R$ 25 billion package",
                                 "Chuva forte atinge 3 cidades [pt]"])

    def test_no_translate_keeps_originals(self):
        code, lines = self.run_main("--count", "2", "--no-translate")
        self.assertEqual(lines[1], "Chuva forte atinge 3 cidades")


class ServerWiringTests(unittest.TestCase):
    """Tasks must bypass the model; chat must still reach it."""
    calls = 0

    @classmethod
    def setUpClass(cls):
        class FakeOllama(BaseHTTPRequestHandler):
            def do_POST(self):
                ServerWiringTests.calls += 1
                self.rfile.read(int(self.headers["Content-Length"]))
                data = json.dumps({"message": {"content": "We are near Friedrichsdorf, Germany."}}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data)
            def log_message(self, *a): pass
        cls.fake = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        tasks = make_tasks(MONDAY_1430, CAL, "# fetched 2026-11-16 08:00\nHeadline one\n")
        cls.becky = bs.Becky("m", "http://127.0.0.1:%d" % cls.fake.server_port, bs.SYSTEM_PROMPT, tasks=tasks)

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()

    def test_task_does_not_call_the_model(self):
        before = ServerWiringTests.calls
        out = self.becky.ask({"question": "What time is it?"})
        self.assertEqual(out["answer"], "It is 2:30 PM.")
        self.assertEqual(out["skill"], "time")
        self.assertEqual(ServerWiringTests.calls, before)

    def test_status_via_server_uses_facts_and_not_the_model(self):
        self.becky.tasks.labels = {"co2": bs.co2_label}
        before = ServerWiringTests.calls
        out = self.becky.ask({"question": "Tell me everything about our situation.",
                              "facts": {"town": "Friedrichsdorf", "co2_ppm": 450}})
        self.assertEqual(out["skill"], "status")
        self.assertEqual(out["answer"], "It is 2:30 PM. We are near Friedrichsdorf. The CO2 level is 450 ppm, good.")
        self.assertEqual(ServerWiringTests.calls, before)

    def test_calendar_via_server(self):
        out = self.becky.ask({"question": "What do I have today?"})
        self.assertTrue(out["answer"].startswith("You have 3 appointments today."))

    def test_chat_still_reaches_the_model(self):
        before = ServerWiringTests.calls
        out = self.becky.ask({"question": "Where are we?", "facts": {"town": "Friedrichsdorf", "country": "Germany"}})
        self.assertEqual(ServerWiringTests.calls, before + 1)
        self.assertEqual(out["answer"], "We are near Friedrichsdorf, Germany.")
        self.assertNotIn("skill", out)

    def test_while_warming_up_model_questions_get_a_quick_answer_but_tasks_still_work(self):
        before = ServerWiringTests.calls
        self.becky.warming = True
        try:
            chat = self.becky.ask({"question": "Where are we?", "facts": {"town": "Friedrichsdorf"}})
            task = self.becky.ask({"question": "What time is it?"})
        finally:
            self.becky.warming = False
        self.assertFalse(chat["ok"])
        self.assertEqual(chat["answer"], bs.WARMING_MESSAGE)
        self.assertEqual(task["answer"], "It is 2:30 PM.")
        self.assertEqual(ServerWiringTests.calls, before)          # the model was not called at all

    def test_warm_up_success_clears_the_flag(self):
        self.becky.warming = True
        before = ServerWiringTests.calls
        self.assertTrue(self.becky.warm_up(attempts=1, timeout=5, pause=0))
        self.assertFalse(self.becky.warming)
        self.assertEqual(ServerWiringTests.calls, before + 1)

    def test_warm_up_retries_then_gives_up_and_clears_the_flag(self):
        dead = bs.Becky("m", "http://127.0.0.1:9", bs.SYSTEM_PROMPT, timeout=2)
        dead.warming = True
        self.assertFalse(dead.warm_up(attempts=2, timeout=2, pause=0))
        self.assertFalse(dead.warming)                             # the server is not stuck "warming"

    def test_no_tasks_object_means_old_behaviour(self):
        plain = bs.Becky("m", "http://127.0.0.1:%d" % self.fake.server_port, bs.SYSTEM_PROMPT)
        before = ServerWiringTests.calls
        plain.ask({"question": "What time is it?"})
        self.assertEqual(ServerWiringTests.calls, before + 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
