#!/usr/bin/env python3
"""becky_radio.py - internet-radio voice commands for the Becky server (no model involved).

    "Play some jazz"                 -> {"type": "radio_play", "url": ..., "name": ...}
    "Play the radio station Deutschlandfunk"

The music plays until the user touches the screen or the head of the device (the firmware closes the
stream); there are no voice commands for stop or volume while music plays, the voice assistant is off then.
The firmware pulls raw audio from GET /radio/stream (see stream_pcm).

Stations come from the free Radio Browser directory (https://www.radio-browser.info), which lists the
open streams stations publish themselves. Nothing is recorded or decrypted; the device just plays the
station's own stream.

Radio.try_handle(question) returns (spoken_text, action_dict) or None when the question is not a radio
command. The HTTP lookup is injected (fetch_json) so the tests run offline.
"""
import json
import math
import os
import re
import unicodedata
import time
import urllib.parse
import urllib.request

API_HOSTS = ["https://de1.api.radio-browser.info", "https://all.api.radio-browser.info"]
USER_AGENT = "BeckyStackChan/0.1 (personal voice assistant)"
DEFAULT_GAIN = 1.2   # chosen by ear on the CoreS3 (1.8 and 1.4 were too loud); the limiter in the ffmpeg filter keeps loud music from clipping

PLAY_RE = re.compile(r"\b(play|put on|turn on|start|listen to|i want to hear|i would like to hear|i'd like to hear)\b", re.I)
# "play some <anything>" is a radio request even when <anything> is not a known genre ("play some lofi").
# Only play / put on / listen to / want to hear: "turn on some lights" must not start a station.
OPEN_RE = re.compile(r"\b(play|put on|listen to|i want to hear|i would like to hear|i'd like to hear)\s+(me\s+)?some\s+\S", re.I)
MUSICISH_RE = re.compile(r"\b(music|radio|station|songs?|jazz|rock|pop|classical|news radio|blues|reggae|country|metal|"
                         r"dance|electronic|techno|house|hip hop|rap|folk|soul|funk|lounge|chill|ambient|oldies|"
                         r"latin|samba|bossa nova|opera|schlager)\b", re.I)

# words that do not help the station search
_FILLER = re.compile(r"\b(please|can you|could you|would you|will you|play|put on|turn on|start|listen to|"
                     r"i want to hear|i would like to hear|i'd like to hear|some|a|an|the|on|for me|me|"
                     r"radio station|radio|station|music|songs?|kind of|type of|something|by|from|to)\b", re.I)

GENRES = ["jazz", "rock", "pop", "classical", "blues", "reggae", "country", "metal", "dance", "electronic",
          "techno", "house", "hip hop", "rap", "folk", "soul", "funk", "lounge", "chill", "ambient", "oldies",
          "latin", "samba", "bossa nova", "opera", "schlager", "news", "talk"]

DEFAULT_QUERY = "pop"

# Forgiving play commands (2026-12-20). The ears mishear a spoken "play" / "toque" now and then: "Please some jazz.",
# "plays some rock", "Talky jazz.", "Talkie, Jess.", "tock music of films", "Dock and bossa nova". A misheard verb at the
# start counts as "play" only when a music word comes within the next three words, and never before stop / pause etc.
_MISHEARD_RE = re.compile(r"^(?:please|plays|played|blade|plate|talky|talkie|talki|toki|toke|tock|tok|dock|talk(?!\s+(?:radio|show)\b))"
                          r"[\s,]+(?:(?:and|e)\s+)?", re.I)
_PT_MUSIC_RE = re.compile(r"\b(?:m[úu]sicas?|can[çc][õo]es|can[çc][ãa]o|r[áa]dio|mpb|sertanejo|forr[óo]|pagode)\b", re.I)
_NOT_PLAY_RE = re.compile(r"^(?:stop|pause|turn|switch|lower|raise|change|next|skip|volume|louder|quieter|softer)\b", re.I)


def fix_misheard(question):
    """'Talky jazz.' -> 'play jazz'; 'Please some jazz.' -> 'play some jazz'; anything else comes back unchanged."""
    s = re.sub(r"^[\s\"'¿¡]+", "", question or "")
    m = _MISHEARD_RE.match(s)
    if not m:
        return question
    rest = re.sub(r"[.!?]+$", "", s[m.end():]).strip()
    rest = re.sub(r"^(?:jess|jes|jas|jaz)\b", "jazz", rest, flags=re.I)
    if not rest or _NOT_PLAY_RE.match(rest):
        return question
    if m.group(0).lower().startswith("please") and not re.match(r"(?:me\s+)?some\s+", rest, re.I):
        return question                   # "please" alone is polite, not a misheard verb: needs "please some X"
    head = " ".join(re.sub(r"^(?:me\s+)?some\s+", "", rest, flags=re.I).split()[:3])
    if not (MUSICISH_RE.search(head) or _PT_MUSIC_RE.search(head)):
        return question
    return "play " + rest


def looks_like_play(question):
    """True when try_handle would start a station for this text (after fix_misheard); no network."""
    q = fix_misheard(question or "")
    return bool(PLAY_RE.search(q) and (MUSICISH_RE.search(q) or OPEN_RE.search(q)))


# "play some Brazilian music" -> stations of that country (Radio Browser country names)
COUNTRIES = {"brazilian": "Brazil", "brazil": "Brazil", "german": "Germany", "germany": "Germany",
             "portuguese": "Portugal", "portugal": "Portugal", "french": "France", "france": "France",
             "italian": "Italy", "italy": "Italy", "spanish": "Spain", "spain": "Spain",
             "british": "The United Kingdom Of Great Britain And Northern Ireland", "american": "The United States Of America",
             "japanese": "Japan", "japan": "Japan", "mexican": "Mexico", "mexico": "Mexico",
             "argentinian": "Argentina", "argentine": "Argentina", "swiss": "Switzerland", "austrian": "Austria",
             "dutch": "The Netherlands", "irish": "Ireland", "polish": "Poland", "greek": "Greece", "turkish": "Turkey"}


def drop_repeats(text):
    """Names often say the same thing twice: 'PIANO JAZZ LOUNGE Jazz Piano Lounge' -> 'PIANO JAZZ LOUNGE',
    'Music For Sleep Sleep Relax' -> 'Music For Sleep Relax'. Drops a word equal to the one before it, then the
    longest ending of 2+ words that only repeats words said before (any order, any case)."""
    words = []
    for w in (text or "").split():
        if not words or w.lower() != words[-1].lower():
            words.append(w)
    low = [w.lower() for w in words]
    for cut in range(1, len(words) - 1):          # the earliest cut = the longest repeated ending
        if len(words) - cut >= 2 and all(w in low[:cut] for w in low[cut:]):
            words = words[:cut]
            break
    return " ".join(words)


def quiet_caps(text):
    """'PIANO JAZZ LOUNGE' -> 'Piano Jazz Lounge' (a voice may spell shouted words); short ones (FM, BBC) stay."""
    if sum(1 for w in text.split() if len(w) >= 4 and w.isupper()) >= 2:
        text = " ".join(w.capitalize() if len(w) >= 4 and w.isupper() else w for w in text.split())
    return text


# ' - ', ' | ', ' || ', ' – ', ' — ' between the parts of a directory name
NAME_SEP_RE = re.compile(r"\s+(?:[-\u2013\u2014]|\|+)\s+|\s*\|\|\s*")


def name_parts(name):
    """The parts of a station name worth saying: a code in front ('0R - ...') and a list of tags at the end
    ('... || Jazz, Piano, Lounge, Smooth, ...', 2+ commas) are left out."""
    parts = [p.strip() for p in NAME_SEP_RE.split(name or "") if p.strip()]
    if len(parts) > 1 and len(re.findall(r"[^\W\d_]", parts[0])) < 2:
        parts = parts[1:]                                              # '0R - PIANO JAZZ LOUNGE' -> 'PIANO ...'
    kept = [p for p in parts if p.count(",") < 2]
    return kept or parts[:1]


def clean_name(name, limit=40):
    """Station names are spoken by the English voice: keep Latin letters/digits only, drop a code in front
    ('0R - ...'), shouting and repeated words, cut long names."""
    parts = name_parts(name)
    name = " - ".join(parts) if parts else ""
    name = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))  # São -> Sao
    name = re.sub(r"[^A-Za-z0-9 .&'+-]", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" -.")
    name = quiet_caps(name)
    if len(name) > limit:
        name = name[:limit].rsplit(" ", 1)[0]
    return drop_repeats(name).strip(" -.") or "the station"


def describe_request(kind, text, question):
    """What Becky announces for a genre / country / open request: 'jazz', 'bossa nova', 'Brazilian music', 'music'."""
    if kind == "tag" and text == DEFAULT_QUERY and not re.search(r"\b%s\b" % DEFAULT_QUERY, question or "", re.I):
        return "music"                                   # "play some music", "turn on the radio"
    words = text.split()
    country = [w for w in words if w in COUNTRIES]
    if country:
        rest = [w for w in words if w not in country]
        return " ".join([country[0].capitalize()] + rest + ["music"])
    return text


def extract_query(question):
    """Return ('tag', genre) or ('name', text) for a play request."""
    q = question.lower()
    for g in sorted(GENRES, key=len, reverse=True):
        if re.search(r"\b%s\b" % re.escape(g), q):
            rest = re.sub(r"\b%s\b" % re.escape(g), " ", q)
            rest = re.sub(r"[^\w' ]", " ", _FILLER.sub(" ", rest))
            if not rest.strip():
                return "tag", g
            break
    text = re.sub(r"[^\w' ]", " ", _FILLER.sub(" ", q))
    text = re.sub(r"\s+", " ", text).strip()
    return ("name", text) if text else ("tag", DEFAULT_QUERY)


def http_fetch_json(path, timeout=6):
    last = None
    for host in API_HOSTS:
        try:
            req = urllib.request.Request(host + path, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:   # try the next mirror
            last = exc
    raise last


NOT_MUSIC_TAGS = {"news", "talk", "sport", "sports", "politics", "podcast", "talk radio", "news talk"}


# ---- where are we? (approximate, for choosing nearby stations) ----------------------------------------
LOCATION_CACHE = os.path.join(os.path.expanduser("~"), ".becky_location.json")
LOCATION_MAX_AGE_S = 30 * 86400      # the Dell does not move: look it up about once a month
GEO_PROVIDERS = ["https://ipwho.is/", "https://ipapi.co/json/"]   # free, no key; they see the Dell's public IP


def _parse_geo(d):
    """{'country_code','lat','lon','city'} from either provider's JSON, or None."""
    cc = (d.get("country_code") or d.get("countryCode") or "").upper()
    if len(cc) != 2:
        return None
    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    return {"country_code": cc, "lat": num(d.get("latitude")), "lon": num(d.get("longitude")),
            "city": d.get("city") or ""}


def _fetch_url_json(url, timeout=5):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def detect_location(fetch_url=None, cache_path=LOCATION_CACHE, now=None, log=None):
    """Approximate position of this machine from its public IP, cached in a file. None when unknown."""
    fetch_url = fetch_url or _fetch_url_json
    now = time.time() if now is None else now
    try:
        with open(cache_path) as f:
            cached = json.load(f)
        if now - cached.get("saved", 0) < LOCATION_MAX_AGE_S and cached.get("country_code"):
            return cached
    except (OSError, ValueError):
        pass
    for url in GEO_PROVIDERS:
        try:
            loc = _parse_geo(fetch_url(url))
        except Exception:
            loc = None
        if loc:
            loc["saved"], loc["source"] = now, url
            try:
                with open(cache_path, "w") as f:
                    json.dump(loc, f)
            except OSError:
                pass
            if log:
                log("location from %s: %s %s" % (url, loc["country_code"], loc["city"]))
            return loc
    if log:
        log("location unknown (no provider answered)")
    return None


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def distance_km(station, home):
    """Kilometres from home to the station's published position, or None when it has none."""
    try:
        lat, lon = float(station.get("geo_lat")), float(station.get("geo_long"))
    except (TypeError, ValueError):
        return None
    if (lat == 0 and lon == 0) or home.get("lat") is None or home.get("lon") is None:
        return None
    return haversine_km(home["lat"], home["lon"], lat, lon)


def proximity_tier(station, home):
    """3 = within ~500 km (or in the home country with no position given), 2 = ~1500 km, 1 = ~4000 km, 0 = far or unknown."""
    if not home:
        return 0
    same = (station.get("countrycode") or "").upper() == home.get("country_code")
    km = distance_km(station, home)
    if km is None:
        km = 300 if same else 5000
    tier = 3 if km <= 500 else 2 if km <= 1500 else 1 if km <= 4000 else 0
    return max(tier, 2) if same else tier


NOT_MUSIC_TAGS = {"news", "talk", "sport", "sports", "politics", "podcast", "talk radio", "news talk"}


def _latin_name(s):
    return len(re.findall(r"[A-Za-z]", s.get("name") or "")) >= 3


# Seasonal stations (2026-12-20: "play some jazz" picked "0 N - Christmas on Radio", tags christmas,holiday,jazz,...).
# They go to the end of the list unless the request itself asks for the season.
SEASONAL_TAGS = {"christmas", "xmas", "weihnachten", "weihnachtsmusik", "natal", "navidad", "noel", "holiday",
                 "holidays", "halloween", "easter", "ostern"}


def _seasonal(s):
    tags = {t.strip().lower() for t in (s.get("tags") or "").split(",")}
    return bool(SEASONAL_TAGS & tags) or bool(re.search(r"christmas|xmas|weihnacht|natal\b|halloween",
                                                         s.get("name") or "", re.I))


def pick_station(stations, music=False, home=None, wanted=""):
    """Best working station: checked OK, an audio codec the device side can transcode.
    music=True (genre / country requests): news, talk and sports stations are skipped when music stations exist.
    Order: a name the English voice can say, then not seasonal (unless 'wanted' names the season), then (genre
    requests, when home is known) nearest, then most clicked."""
    ok = [s for s in stations if s.get("lastcheckok") == 1 and (s.get("url_resolved") or s.get("url"))]
    if music:
        ok = [s for s in ok if not (NOT_MUSIC_TAGS & {t.strip().lower() for t in (s.get("tags") or "").split(",")})] or ok
    ok = [s for s in ok if (s.get("codec") or "").upper() in ("MP3", "AAC", "AAC+", "OGG", "")] or ok
    season_asked = bool(re.search(r"christmas|xmas|weihnacht|natal|navidad|holiday|halloween|easter|ostern",
                                  wanted or "", re.I))
    ok.sort(key=lambda s: (_latin_name(s), season_asked or not _seasonal(s), proximity_tier(s, home) if music else 0,
                           s.get("clickcount") or 0, s.get("votes") or 0), reverse=True)
    return ok[0] if ok else None


class Radio:
    def __init__(self, fetch_json=None, default_query=DEFAULT_QUERY, gain=DEFAULT_GAIN, home=None, locate=None, log=None):
        self.fetch_json = fetch_json or http_fetch_json
        self.home = home                 # {'country_code','lat','lon','city'} given by the user, else looked up on demand
        self._locate = locate or (lambda: detect_location(log=log))
        self._home_tried = None if home is None else 0   # time of the last lookup; a failed one is retried after 10 min
        self.default_query = default_query
        self.last_info = ""          # how the last station was found (written to the journal)
        self.playing = None          # name of the current station, or None
        self.playing_raw = None      # the directory's own name (accents kept; the Portuguese reply cleans it itself)
        self.current_url = None      # its stream address (only ever taken from the directory)
        self.gain = gain             # linear volume factor applied to the stream (server option --radio-gain)

    def home_location(self):
        if self.home is None and (self._home_tried is None or time.time() - self._home_tried > 600):
            self._home_tried = time.time()
            try:
                self.home = self._locate()
            except Exception:
                self.home = None
        return self.home

    def search(self, kind, text):
        base = "/json/stations/search?hidebroken=true&order=clickcount&reverse=true&limit=20&"
        if kind == "tag":
            query = urllib.parse.urlencode({"tag": text, "tagExact": "true"})
        elif kind == "taglike":      # the tag contains the text ("lofi" finds "lofi hip hop")
            query = urllib.parse.urlencode({"tag": text, "tagExact": "false"})
        elif kind == "country":      # text = (country name, optional genre words)
            country, rest = text
            params = {"country": country, "countryExact": "true"}
            if rest:
                params.update({"tag": rest, "tagExact": "false"})
            query = urllib.parse.urlencode(params)
        else:
            query = urllib.parse.urlencode({"name": text})
        stations = self.fetch_json(base + query)
        home = self.home_location() if kind in ("tag", "taglike") else None
        if home:
            # the worldwide top 20 of a genre rarely holds a local station: ask for the home country too
            try:
                local = self.fetch_json(base + query + "&" + urllib.parse.urlencode({"countrycode": home["country_code"]}))
            except Exception:
                local = []
            seen = {s.get("stationuuid") or s.get("url_resolved") for s in stations}
            stations = stations + [s for s in local if (s.get("stationuuid") or s.get("url_resolved")) not in seen]
        wanted = text if isinstance(text, str) else " ".join(x for x in text if x)
        return pick_station(stations, music=(kind != "name"), home=home, wanted=wanted)

    @staticmethod
    def attempts(kind, text, open_ended):
        """Lookups to try in order. 'play some X' (open_ended) is mostly a genre or place, so tags come before names."""
        tries = []
        words = text.split()
        for w in words:                                      # "Brazilian songs": stations from that country first
            if w in COUNTRIES:                               # (the tag "brazilian" alone also finds odd stations elsewhere)
                rest = " ".join(x for x in words if x != w)
                tries.append(("country", (COUNTRIES[w], rest or "music")))
                tries.append(("country", (COUNTRIES[w], "")))
                break
        tries.append((kind, text))
        if kind == "name":
            tries.append(("tag", text))                     # a name nobody knows: try it as a genre
        joined = text.replace(" ", "")
        if joined != text:
            tries.append(("tag", joined))                   # "bossa nova" -> "bossanova"
        if open_ended:
            if kind == "name":
                tries = [t for t in tries if t[0] == "country"] + [("tag", text)] + \
                        ([("tag", joined)] if joined != text else []) + [("name", text)]
            tries.append(("taglike", text))
        return tries

    def try_handle(self, question):
        q = fix_misheard(question or "")
        open_ended = bool(OPEN_RE.search(q))
        if PLAY_RE.search(q) and (MUSICISH_RE.search(q) or open_ended):
            kind, text = extract_query(q)
            station = None
            try:
                for k, t in self.attempts(kind, text, open_ended):
                    station = self.search(k, t)
                    if station is not None:
                        break
            except Exception:
                return "I cannot reach the radio directory right now.", None
            if station is None:
                return "I could not find a station for %s." % text, None
            name = clean_name(station.get("name"))
            if len(re.findall(r"[A-Za-z]", name)) < 3:      # e.g. a Chinese name that leaves only "50"
                name = ("%s radio" % text) if kind == "tag" else "the station"
            km = distance_km(station, self.home) if self.home else None
            self.last_info = "asked for %s %r -> %r, country %s, tags %s; home %s%s" % (
                kind, text, station.get("name"), station.get("country") or "?", (station.get("tags") or "")[:60],
                (self.home or {}).get("country_code") or "unknown", (", %d km away" % km) if km is not None else "")
            self.playing = name
            self.playing_raw = station.get("name") or ""
            self.current_url = station.get("url_resolved") or station.get("url")
            # Becky says what was asked for ("Playing jazz."); the station's name only when a station was asked for
            # by name (user's choice 2026-12-20: directory names are long, odd and unknown to him anyway)
            said = name if (kind == "name" and not open_ended) else describe_request(kind, text, q)
            return "Playing %s." % said, {"type": "radio_play", "name": name,
                                                           "stream": "/radio/stream"}
        return None


FFMPEG_CMD = ["ffmpeg", "-nostdin", "-loglevel", "warning", "-reconnect", "1", "-reconnect_streamed", "1",
              "-reconnect_delay_max", "5", "-i", "{url}", "-vn", "-af", "{filter}",
              "-f", "s16le", "-ar", "16000", "-ac", "1", "-"]   # 16 kHz: 32 KB/s, the CoreS3 upsamples to 24 kHz


def audio_filter(gain):
    return "volume=%.2f,alimiter=limit=0.95" % gain


class Pacer:
    """Paces a byte stream for the CoreS3 (2026-12-20, like becky_speech for the speech stream): after a short burst,
    writes 'piece' bytes at a time at 'pace' x real time. A whole lead-in sent at LAN speed overflowed the device's few
    Wi-Fi receive buffers; TCP's growing resend delays then stalled the radio for 5-25 s ("the device took 25.5 s to
    accept the audio"). Live audio arriving at real time is never held back (it is slower than the pace)."""

    def __init__(self, write, bytes_per_sec=32000, pace=3.0, burst_ms=100, piece=1024, clock=None, sleep=None):
        self.write = write
        self.rate = bytes_per_sec * pace
        self.burst = int(bytes_per_sec * burst_ms / 1000)
        self.piece = piece
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.t0 = None
        self.sent = 0

    def __call__(self, data):
        if self.t0 is None:
            self.t0 = self.clock()
        for i in range(0, len(data), self.piece):
            part = data[i:i + self.piece]
            if self.sent >= self.burst:
                due = self.t0 + (self.sent - self.burst) / self.rate
                wait = due - self.clock()
                if wait > 0:
                    self.sleep(wait)
                elif wait < 0:               # behind schedule (the station was slow): no credit, no catch-up burst
                    self.t0 += -wait
            self.write(part)
            self.sent += len(part)


def stream_pcm(url, write, chunk=8192, popen=None, gain=DEFAULT_GAIN, log=None, stall_s=2.0,
               lead_bytes=384 * 1024, lead_max_s=10.0):
    """Decode the station with ffmpeg and hand raw 16 kHz mono 16-bit PCM to write(bytes), the format
    the CoreS3 speaker plays. Returns when the station ends or write() raises (the device closed the
    connection); ffmpeg is always stopped. Only http/https addresses are accepted."""
    import subprocess
    if not re.match(r"^https?://", url or "", re.I):
        raise ValueError("not an http(s) stream address")
    cmd = [url if a == "{url}" else (audio_filter(gain) if a == "{filter}" else a) for a in FFMPEG_CMD]
    # ffmpeg's warnings (reconnects, dropped connections) go to our stderr, which the journal collects
    proc = (popen or subprocess.Popen)(cmd, stdout=subprocess.PIPE)
    import time
    try:
        # Lead-in: a live station delivers audio in real time, so the CoreS3 buffer never gets ahead of what
        # the station sent in its start-up burst (about 8 s). Collect up to lead_bytes (12 s) first, then
        # send it at once, so a station that stalls for 10 s or more does not drain the buffer.
        held, held_n, t_start = [], 0, time.time()
        while held_n < lead_bytes and time.time() - t_start < lead_max_s:
            data = proc.stdout.read(chunk)
            if not data:
                break
            held.append(data)
            held_n += len(data)
        if log and held_n:
            log("lead-in: %d KB ready after %.1f s" % (held_n // 1024, time.time() - t_start))
        for data in held:
            write(data)
        held = None
        while True:
            t0 = time.time()
            data = proc.stdout.read(chunk)       # waiting here = waiting for the radio station
            t1 = time.time()
            if not data:
                break
            write(data)                          # waiting here = waiting for the device (Wi-Fi, full buffer)
            t2 = time.time()
            if log and t1 - t0 >= stall_s:
                log("no audio from the station for %.1f s" % (t1 - t0))
            if log and t2 - t1 >= stall_s:
                log("the device took %.1f s to accept the audio" % (t2 - t1))
    finally:
        proc.kill()
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
