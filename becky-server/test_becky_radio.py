import unittest
import becky_radio as br


def st(name, clicks=10, codec="MP3", ok=1, url="http://x/%s"):
    return {"name": name, "clickcount": clicks, "codec": codec, "lastcheckok": ok,
            "url_resolved": url % name.replace(" ", "")}


class FakeAPI:
    def __init__(self, by_tag=None, by_name=None, fail=False, by_country=None):
        self.by_tag, self.by_name, self.fail, self.paths = by_tag or {}, by_name or {}, fail, []
        self.by_country = by_country or {}

    def __call__(self, path):
        self.paths.append(path)
        if self.fail:
            raise OSError("down")
        if "country=" in path:
            return self.by_country.get(path.split("country=")[1].split("&")[0].replace("+", " "), [])
        if "tag=" in path:
            return self.by_tag.get(path.split("tag=")[1].split("&")[0], [])
        return self.by_name.get(path.split("name=")[1].split("&")[0].replace("+", " "), [])


class QueryTests(unittest.TestCase):
    def test_extract(self):
        self.assertEqual(br.extract_query("Play some jazz"), ("tag", "jazz"))
        self.assertEqual(br.extract_query("Can you play some classical music please?"), ("tag", "classical"))
        self.assertEqual(br.extract_query("Play the radio station Deutschlandfunk"), ("name", "deutschlandfunk"))
        self.assertEqual(br.extract_query("Play music"), ("tag", "pop"))
        self.assertEqual(br.extract_query("Play BBC Radio 4"), ("name", "bbc 4"))

    def test_clean_name(self):
        self.assertEqual(br.clean_name("  Jazz FM *** 日本 "), "Jazz FM")
        self.assertEqual(br.clean_name(""), "the station")
        self.assertTrue(len(br.clean_name("x" * 100)) <= 40)
        self.assertEqual(br.clean_name("0R - PIANO JAZZ LOUNGE Jazz Piano Lounge"), "Piano Jazz Lounge")
        self.assertEqual(br.clean_name("0 N - Christmas on Radio"), "Christmas on Radio")
        self.assertEqual(br.clean_name("Ella Radio - Smooth Bossa Nova"), "Ella Radio - Smooth Bossa Nova")
        self.assertEqual(br.clean_name("BBC Radio 1"), "BBC Radio 1")
        self.assertEqual(br.clean_name("Radio Radio Bob"), "Radio Bob")
        self.assertEqual(br.clean_name("Jazz Radio Jazz"), "Jazz Radio Jazz")      # one repeated word stays
        self.assertEqual(br.drop_repeats("Smooth Jazz Smooth Jazz"), "Smooth Jazz")
        self.assertEqual(br.clean_name('0R - PIANO JAZZ LOUNGE || Jazz, Piano, Lounge, Smooth, Chill, Relax, Soft, Acoustic, Instrumental, Evening, Romantic, Background, Coffee, Mellow, Elegant'), "Piano Jazz Lounge")
        self.assertEqual(br.clean_name("Smooth FM || Jazz"), "Smooth FM - Jazz")

    def test_pick(self):
        s = [st("A", 5), st("B", 50, ok=0), st("C", 20, "FLAC"), st("D", 30, "AAC")]
        self.assertEqual(br.pick_station(s)["name"], "D")
        self.assertIsNone(br.pick_station([st("B", 1, ok=0)]))


class CommandTests(unittest.TestCase):
    def radio(self, **kw):
        return br.Radio(fetch_json=FakeAPI(**kw))

    def test_play_genre(self):
        r = self.radio(by_tag={"jazz": [st("Jazz FM", 99), st("Smooth", 5)]})
        text, act = r.try_handle("Play some jazz")
        self.assertEqual(text, "Playing jazz.")
        self.assertEqual(act, {"type": "radio_play", "name": "Jazz FM", "stream": "/radio/stream"})
        self.assertEqual(r.current_url, "http://x/JazzFM")
        self.assertEqual(r.playing, "Jazz FM")

    def test_misheard_play(self):
        f = br.fix_misheard
        self.assertEqual(f("Please some jazz."), "play some jazz")
        self.assertEqual(f("plays some rock"), "play some rock")
        self.assertEqual(f("Talky jazz."), "play jazz")
        self.assertEqual(f("Talkie, Jess."), "play jazz")
        self.assertEqual(f("tock music of films"), "play music of films")
        self.assertEqual(f("Dock and bossa nova"), "play bossa nova")
        self.assertEqual(f("Talk Canções Brasileiras"), "play Canções Brasileiras")
        for q in ("Please stop the music", "Please tell me about jazz", "Talk radio is boring", "Please, what time is it?",
                  "Talk to me", "Please some help", "Doc, play some jazz"):
            self.assertEqual(f(q), q)
        r = self.radio(by_tag={"jazz": [st("Jazz FM", 99)]})
        self.assertEqual(r.try_handle("Talky jazz.")[0], "Playing jazz.")
        self.assertIsNone(r.try_handle("Please tell me about jazz"))

    def test_announce_what_was_asked(self):
        f = br.describe_request
        self.assertEqual(f("tag", "bossa nova", "Put on some bossa nova"), "bossa nova")
        self.assertEqual(f("name", "brazilian", "Play some Brazilian music"), "Brazilian music")
        self.assertEqual(f("tag", "pop", "Play some music"), "music")
        self.assertEqual(f("tag", "pop", "Play some pop"), "pop")
        r = self.radio(by_name={"antena 1": [st("Antena 1 - 94,7 FM", 5)]})
        self.assertEqual(r.try_handle("Play the radio station Antena 1")[0], "Playing Antena 1 - 94 7 FM.")

    def test_play_name_then_genre_fallback(self):
        r = self.radio(by_name={"unknownthing": []}, by_tag={"unknownthing": [st("Odd", 1)]})
        text, act = r.try_handle("Play the radio station unknownthing")
        self.assertEqual(act["name"], "Odd")

    def test_play_some_unknown_type(self):
        r = self.radio(by_tag={"lofi": [st("Lofi Girl", 50)]})
        text, act = r.try_handle("Play some lofi")
        self.assertEqual(act["name"], "Lofi Girl")
        r = self.radio(by_tag={"bossanova": [st("Bossa Rio", 5)]})
        self.assertEqual(r.try_handle("Put on some bossa nova")[1]["name"], "Bossa Rio")  # genre list -> joined tag

    def test_play_some_open_cascade(self):
        # tag lookup fails, the name lookup succeeds
        r = self.radio(by_name={"gospel hour": [st("Gospel Hour Radio", 5)]})
        self.assertEqual(r.try_handle("I want to hear some gospel hour")[1]["name"], "Gospel Hour Radio")
        # loose tag
        r = br.Radio(fetch_json=lambda path: [st("Chillhop", 9)] if "tagExact=false" in path else [])
        self.assertEqual(r.try_handle("Play some chillhop")[1]["name"], "Chillhop")

    def test_play_some_country(self):
        r = self.radio(by_country={"Brazil": [st("Radio Brasil", 80)]})
        text, act = r.try_handle("Play some Brazilian music")
        self.assertEqual(act["name"], "Radio Brasil")
        # country plus genre words, then the country alone
        r = self.radio(by_country={"Germany": [st("Radio Berlin", 7)]})
        self.assertEqual(r.try_handle("Play some German pop")[1]["name"], "Radio Berlin")

    def test_country_before_tag(self):
        # the tag "brazilian" finds a station somewhere else; the country lookup must win
        r = self.radio(by_tag={"brazilian": [st("Odd Station", 999)]}, by_country={"Brazil": [st("Radio Brasil", 5)]})
        self.assertEqual(r.try_handle("Play some Brazilian song")[1]["name"], "Radio Brasil")
        self.assertIn("Radio Brasil", r.last_info)

    def test_music_requests_skip_news_and_talk(self):
        news = st("Jovem News", 900)
        news["tags"] = "news,talk"
        music = st("MPB FM", 10)
        music["tags"] = "mpb,music"
        r = self.radio(by_country={"Brazil": [news, music]})
        self.assertEqual(r.try_handle("Play some Brazilian music")[1]["name"], "MPB FM")
        # a named station is never filtered
        r = self.radio(by_name={"jovem news": [news]})
        self.assertEqual(r.try_handle("Play the radio station Jovem News")[1]["name"], "Jovem News")

    def test_play_some_not_music_words(self):
        r = self.radio()
        for q in ["Turn on some lights", "Start some coffee", "Can you tell me some news"]:
            self.assertIsNone(r.try_handle(q), q)

    def test_nothing_found(self):
        text, act = self.radio().try_handle("Play some jazz")
        self.assertIsNone(act)
        self.assertIn("could not find", text)

    def test_directory_down(self):
        text, act = self.radio(fail=True).try_handle("Play some jazz")
        self.assertIsNone(act)
        self.assertIn("cannot reach", text)

    def test_not_radio(self):
        r = self.radio()
        for q in ["Stop the music", "Turn the music up", "What time is it?", "What do I have today?", "Can you tell me the news please?",
                  "Tell me a joke", "I like jazz", "Who played the music at the party?", "Start the meeting"]:
            self.assertIsNone(r.try_handle(q), q)


class StreamTests(unittest.TestCase):
    class FakeProc:
        def __init__(self, chunks):
            import io
            self.stdout = io.BytesIO(b"".join(chunks))
            self.killed = False

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    def test_stream_writes_and_stops_ffmpeg(self):
        proc = self.FakeProc([b"a" * 10000])
        got = []
        br.stream_pcm("http://s/x", got.append, chunk=4096, popen=lambda *a, **k: proc)
        self.assertEqual(b"".join(got), b"a" * 10000)
        self.assertTrue(proc.killed)

    def test_device_closes_connection(self):
        proc = self.FakeProc([b"a" * 10000])

        def write(_):
            raise BrokenPipeError()
        with self.assertRaises(BrokenPipeError):
            br.stream_pcm("http://s/x", write, popen=lambda *a, **k: proc)
        self.assertTrue(proc.killed)

    def test_only_http_addresses(self):
        for bad in ["file:///etc/passwd", "-i x", "", None]:
            with self.assertRaises(ValueError):
                br.stream_pcm(bad, lambda b: None)


DE_HOME = {"country_code": "DE", "lat": 51.58, "lon": 7.06, "city": "Recklinghausen"}


class LocationTests(unittest.TestCase):
    def test_haversine(self):
        self.assertAlmostEqual(br.haversine_km(51.58, 7.06, 48.14, 11.58), 501, delta=10)   # to Munich

    def test_proximity(self):
        near = {"countrycode": "DE", "geo_lat": 51.4, "geo_long": 7.1}
        far = {"countrycode": "CN", "geo_lat": 39.9, "geo_long": 116.4}
        self.assertEqual(br.proximity_tier(near, DE_HOME), 3)
        self.assertEqual(br.proximity_tier(far, DE_HOME), 0)
        self.assertEqual(br.proximity_tier({"countrycode": "DE"}, DE_HOME), 3)     # no position: country decides
        self.assertEqual(br.proximity_tier({"countrycode": "BR"}, DE_HOME), 0)
        self.assertEqual(br.proximity_tier({"countrycode": "IT", "geo_lat": 41.9, "geo_long": 12.5}, DE_HOME), 2)
        self.assertEqual(br.proximity_tier(near, None), 0)

    def test_pick_prefers_near(self):
        a = dict(st("Big World Classics", 900), countrycode="BR")
        b = dict(st("Klassik Radio", 100), countrycode="DE")
        self.assertEqual(br.pick_station([a, b], music=True, home=DE_HOME)["name"], "Klassik Radio")
        self.assertEqual(br.pick_station([a, b], music=True)["name"], "Big World Classics")
        self.assertEqual(br.pick_station([a, b], music=False, home=DE_HOME)["name"], "Big World Classics")

    def test_detect_and_cache(self):
        import tempfile, os, json
        path = os.path.join(tempfile.mkdtemp(), "loc.json")
        calls = []

        def fetch(url):
            calls.append(url)
            if "ipwho" in url:
                raise OSError("down")
            return {"country_code": "de", "latitude": 51.6, "longitude": 7.1, "city": "Recklinghausen"}
        loc = br.detect_location(fetch, path, now=1000)
        self.assertEqual((loc["country_code"], loc["city"]), ("DE", "Recklinghausen"))
        self.assertEqual(len(calls), 2)                       # first provider failed, second answered
        self.assertEqual(br.detect_location(fetch, path, now=2000)["country_code"], "DE")
        self.assertEqual(len(calls), 2)                       # from the cache
        self.assertEqual(br.detect_location(lambda u: {"success": False}, path, now=1000 + 40 * 86400), None)

    def test_search_adds_home_country_and_logs_distance(self):
        top = [dict(st("World Jazz", 900), countrycode="US", stationuuid="1")]
        local = [dict(st("Jazz Radio Sachsen", 50), countrycode="DE", stationuuid="2", geo_lat=51.4, geo_long=7.1)]

        def fetch(path):
            return local if "countrycode=DE" in path else top
        r = br.Radio(fetch_json=fetch, home=DE_HOME)
        text, action = r.try_handle("Play some jazz")
        self.assertEqual(text, "Playing jazz.")
        self.assertEqual(action["name"], "Jazz Radio Sachsen")
        self.assertIn("home DE", r.last_info)
        self.assertIn("km away", r.last_info)

    def test_unknown_location_is_harmless(self):
        r = br.Radio(fetch_json=FakeAPI(by_tag={"jazz": [st("Jazz FM")]}), locate=lambda: None)
        self.assertEqual(r.try_handle("Play some jazz")[0], "Playing jazz.")


if __name__ == "__main__":
    unittest.main()


class SeasonTests(unittest.TestCase):
    """2026-12-20: 'play some jazz' picked '0 N - Christmas on Radio' (nearest station with a jazz tag)."""
    def station(self, name, tags, km_cc="DE", clicks=10):
        return {"name": name, "tags": tags, "lastcheckok": 1, "url_resolved": "http://x/" + name, "codec": "MP3",
                "countrycode": km_cc, "clickcount": clicks, "votes": 1}

    def test_seasonal_station_goes_last(self):
        xmas = self.station("0 N - Christmas on Radio", "christmas,holiday,jazz,oldies", clicks=500)
        jazz = self.station("Jazz Radio", "jazz,smooth jazz", clicks=5)
        self.assertEqual(br.pick_station([xmas, jazz], music=True, wanted="jazz")["name"], "Jazz Radio")

    def test_seasonal_station_when_asked(self):
        xmas = self.station("0 N - Christmas on Radio", "christmas,holiday,jazz,oldies", clicks=500)
        jazz = self.station("Jazz Radio", "jazz,smooth jazz", clicks=5)
        self.assertEqual(br.pick_station([xmas, jazz], music=True, wanted="christmas jazz")["name"],
                         "0 N - Christmas on Radio")

    def test_only_seasonal_still_found(self):
        xmas = self.station("Weihnachtsradio", "weihnachten,jazz")
        self.assertEqual(br.pick_station([xmas], music=True, wanted="jazz")["name"], "Weihnachtsradio")


class PacerTests(unittest.TestCase):
    def make(self, pace=2.0):
        out, now = [], [0.0]
        p = br.Pacer(lambda d: out.append((now[0], len(d))), bytes_per_sec=32000, pace=pace, burst_ms=100,
                     piece=1024, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        return p, out, now

    def test_pieces_and_pace(self):
        p, out, now = self.make(pace=2.0)
        p(b"\0" * 64000)                       # 2 s of audio
        self.assertTrue(all(n <= 1024 for _, n in out))
        self.assertEqual(sum(n for _, n in out), 64000)
        # after the 3,200-byte burst the rest goes at 64 KB/s: about (64000 - 3200) / 64000 = 0.95 s
        self.assertAlmostEqual(now[0], (64000 - 3200 - 1024) / 64000.0, delta=0.05)

    def test_slow_source_not_burst_later(self):
        p, out, now = self.make(pace=3.0)
        p(b"\0" * 8192)
        now[0] += 10.0                         # the station stalls for 10 s
        t = now[0]
        p(b"\0" * 32000)                       # then 1 s of audio arrives
        self.assertGreater(now[0] - t, 0.2)    # still paced (no 10 s of credit), about 1/3 s
