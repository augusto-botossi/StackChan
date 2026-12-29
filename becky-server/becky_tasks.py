#!/usr/bin/env python3
"""
becky_tasks.py - the "tasks" side of Becky. Standard library only.

These skills answer by CODE and a spoken template, not by the language model, so
they cannot invent anything: the model is never asked.

    time      "What time is it?"                -> "It is 2:30 PM."
    date      "What day is it?"                 -> "Today is Monday, November 16."
    calendar  "What do I have today / tomorrow" -> "You have 2 appointments today. At 9:30 AM, ..."
    next      "What is my next meeting?"        -> "Your next appointment is at ..."
    news      "What are the headlines?"         -> "Here are the top headlines. First: ..."
    status    "Tell me everything / our situation" -> clock, town, temperature, humidity, CO2, altitude

Data files (plain text, UTF-8):

  calendar.txt   one appointment per line:
                     2026-11-17 09:30 Team meeting      (a dated line: that day only)
                     9:30 Team meeting                  (an undated line: TODAY only, and only
                                                         if the file was written today)
                 Lines starting with # are comments. The undated form is what an Outlook
                 export for "today" produces. A stale file is never read out as today's.

  news.txt       one English headline per line, written by fetch_news.py.
                 Optional first line:  # fetched 2026-11-16 08:30

Privacy: calendar entries are YOUR data on YOUR machine. Check your organization's rules
before putting work appointments on a home computer; test with invented entries first.
"""
import os
import re
from datetime import datetime, timedelta

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
ORDINALS = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"]

# question patterns, tried in this order (case-insensitive)
_NON_LATIN_RE = re.compile("[\u0400-\u052F\u0590-\u06FF\u0900-\u0DFF\u0E00-\u0EFF\u1100-\u11FF\u3000-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF\uFF00-\uFFEF]")
NEXT_RE = re.compile(r"\b(next (meetings?|appointments?|events?|reading|meeting)|what'?s next)\b", re.I)
CAL_RE = re.compile(r"\b(calendar|schedule|appointments?|meetings?|agenda|what do (i|you) have|my day)\b", re.I)
NEWS_RE = re.compile(r"\b(news|headlines?)\b", re.I)
# "news" is only a request when it is phrased as one: a comment such as "some of those news are sad" or
# "every time I say the word news, you tell me the news" must go to the model, not read the headlines again
NEWS_CUE_RE = re.compile(r"\b(tell|give|read|show|what|any|latest|top|today'?s|hear|update|brief|play|check|headlines?)\b", re.I)
NEWS_META_RE = re.compile(r"\b(every time|the word|word news|those news|that news|this news|so sad|very sad)\b", re.I)


def is_news_request(q):
    if not NEWS_RE.search(q):
        return False
    words = re.findall(r"[\w']+", q)
    if len(words) <= 2:                       # "news", "the news", "headlines"
        return True
    if len(words) > 9 or NEWS_META_RE.search(q):
        return False
    return bool(NEWS_CUE_RE.search(q))
TIME_RE = re.compile(r"\b(what time|time is it|current time|what(?:'?s| is) the time|tell me the time|the time now)\b", re.I)
# "What time does the museum open?" and "What time is it in Tokyo?" are not for the clock on this machine (2026-12-29): what
# is left of the question without these words must be empty, or, after "what time is it", not be another place or an event
_TIME_FILL_RE = re.compile(r"\b(hey|hi|hello|ok|okay|and|so|but|well|um|uh|please|becky|stackchan|thanks?|thank you|now|right|just|exactly|exact|"
                           r"current(ly)?|today|at the moment|at this moment|here|again|(can|could|would|will) you|tell me|say|do you know|"
                           r"do you have|have you got|i want to know|i would like to know|i wonder|is|it's|what's|it|the|what|time|we have|do we have|for me|"
                           r"in (germany|here)|at home|give me|check|if|know|me|you|sorry|oh)\b", re.I)
_TIME_ELSE_RE = re.compile(r"\btime (is it|it is|it's)( now| right now| currently)?,? (in|at|for|when|on|going|supposed|best|over|there|that|until|to)\b"
                           r"(?! (here|home|germany|the moment|this moment|now)\b)", re.I)


def is_time_request(q):
    q = (q or "").replace("\u2019", "'")
    if not TIME_RE.search(q):
        return False
    if re.search(r"\btime (is it|it is)\b", q, re.I):
        return not _TIME_ELSE_RE.search(q)
    return not re.search(r"\w", _TIME_FILL_RE.sub(" ", q).replace("'", ""))


# also the usual speech-recognition slips: "What days today?", "the day of today", "what's today"
DATE_RE = re.compile(r"\b(what days? (is )?(it|today)|what days? to ?date|what day today|what date|today'?s date|which day|day is it|date is it|date today|"
                     r"what is today|what'?s today|day of (the )?(today|week|month)|day of today|"
                     r"(what is|what'?s|tell me) the date(?! of)( today| now)?\b|date of today|today is what)\b", re.I)
STATUS_RE = re.compile(r"\b(everything|situation|status|overview|surroundings|around me|what'?s going on)\b", re.I)
TOMORROW_RE = re.compile(r"\btomorrow\b", re.I)

EVENT_RE = re.compile(r"^(?:(\d{4}-\d{2}-\d{2})\s+)?(\d{1,2}):(\d{2})\s+(.+?)\s*$")


def spoken_time(dt, clock=12):
    """12-hour 'two thirty PM' style text is safest for an English voice; 24 gives '14:30'."""
    if clock == 24:
        return "%d:%02d" % (dt.hour, dt.minute)
    hour = dt.hour % 12 or 12
    return "%d:%02d %s" % (hour, dt.minute, "AM" if dt.hour < 12 else "PM")


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


class Tasks:
    def __init__(self, calendar_path=None, news_path=None, tz="Europe/Berlin", clock=12,
                 now_fn=None, news_count=5, news_max_age_h=12, max_events=6, labels=None, news_pt_path=None):
        self.calendar_path = os.path.expanduser(calendar_path) if calendar_path else None
        self.news_path = os.path.expanduser(news_path) if news_path else None
        # Portuguese headlines (BBC News Brasil, fetch_news.py --no-translate), read by becky_server.ask_pt
        self.news_pt_path = os.path.expanduser(news_pt_path) if news_pt_path else None
        self.tz = tz
        self.clock = clock
        self.now_fn = now_fn
        self.news_count = news_count
        self.news_max_age_h = news_max_age_h
        self.max_events = max_events
        # optional {"temperature": fn, "humidity": fn, "co2": fn}: number -> word ("comfortable")
        self.labels = labels or {}
        self._zone = None
        if now_fn is None:
            try:
                from zoneinfo import ZoneInfo
                self._zone = ZoneInfo(tz)
            except Exception:
                self._zone = None   # falls back to the machine's own local time

    # -- clock -----------------------------------------------------------------
    def now(self):
        if self.now_fn:
            return self.now_fn()
        return datetime.now(self._zone) if self._zone else datetime.now()

    # -- routing ---------------------------------------------------------------
    def try_answer(self, question, facts=None):
        """Return (skill_name, spoken_text) or None when no skill applies.
        `facts` is the dict the device sent (town, temperature_c, ...), used by the status skill."""
        q = question or ""
        if NEXT_RE.search(q):
            return "next", self.next_appointment()
        if CAL_RE.search(q):
            return "calendar", self.day_agenda(1 if TOMORROW_RE.search(q) else 0)
        if is_news_request(q):
            return "news", self.headlines()
        if is_time_request(q):
            return "time", "It is %s." % spoken_time(self.now(), self.clock)
        if DATE_RE.search(q):
            n = self.now()
            return "date", "Today is %s, %s %d." % (DAYS[n.weekday()], MONTHS[n.month - 1], n.day)
        if STATUS_RE.search(q):
            return "status", self.status(facts)
        return None

    # -- status: the answer to "tell me everything", built from the facts, never by the model --
    def status(self, facts):
        facts = facts or {}

        def num(x):
            f = float(x)
            return str(int(f)) if f == int(f) else ("%.1f" % f).rstrip("0").rstrip(".")

        def word(kind, value):
            fn = self.labels.get(kind)
            return (", " + fn(float(value))) if fn else ""

        # the clock is the SERVER's, never the device's
        parts = ["It is %s." % spoken_time(self.now(), self.clock)]
        if facts.get("town"):
            where = facts["town"] + (", " + facts["country"] if facts.get("country") else "")
            parts.append(("We are at home in %s." if facts.get("at_home") else "We are near %s.") % where)
        if facts.get("temperature_c") is not None:
            parts.append("The temperature is %s degrees%s." %
                         (num(facts["temperature_c"]), word("temperature", facts["temperature_c"])))
        if facts.get("humidity_pct") is not None:
            parts.append("The humidity is %s percent%s." %
                         (num(facts["humidity_pct"]), word("humidity", facts["humidity_pct"])))
        if facts.get("co2_ppm") is not None:
            parts.append("The CO2 level is %d ppm%s." %
                         (int(float(facts["co2_ppm"])), word("co2", facts["co2_ppm"])))
        if facts.get("altitude_m") is not None:
            parts.append("The altitude is %s meters." % num(facts["altitude_m"]))
        return " ".join(parts)

    # -- calendar ----------------------------------------------------------------
    def _read_calendar(self, day):
        """Return (events, status). events = [(hour, minute, title)] for that date.
        status: 'ok' | 'missing' | 'stale' (undated lines exist but the file is not from that day)."""
        path = self.calendar_path
        if not path or not os.path.exists(path):
            return [], "missing"
        now = self.now()
        mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=now.tzinfo)
        fresh_for_day = (mtime.date() == day)
        events, stale = [], False
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                m = EVENT_RE.match(line)
                if not m:
                    continue
                date_s, hh, mm, title = m.groups()
                hh, mm = int(hh), int(mm)
                if not (0 <= hh <= 23 and 0 <= mm <= 59):
                    continue
                if date_s:
                    if date_s == day.isoformat():
                        events.append((hh, mm, title))
                elif fresh_for_day:
                    events.append((hh, mm, title))
                else:
                    stale = True
        events.sort()
        if not events and stale:
            return [], "stale"
        return events, "ok"

    def _event_text(self, hh, mm, title):
        t = spoken_time(datetime(2000, 1, 1, hh, mm), self.clock)
        return "At %s, %s." % (t, title.rstrip(". "))

    def day_agenda(self, offset=0):
        day = self.now().date() + timedelta(days=offset)
        word = "today" if offset == 0 else "tomorrow"
        events, status = self._read_calendar(day)
        if status == "missing":
            return "I have no calendar file yet."
        if status == "stale":
            return "My calendar is out of date, so I cannot tell you about %s." % word
        if not events:
            return "You have no appointments %s." % word
        parts = ["You have %s %s." % (_plural(len(events), "appointment"), word)]
        for hh, mm, title in events[:self.max_events]:
            parts.append(self._event_text(hh, mm, title))
        if len(events) > self.max_events:
            parts.append("And %d more." % (len(events) - self.max_events))
        return " ".join(parts)

    def next_appointment(self):
        now = self.now()
        events, status = self._read_calendar(now.date())
        if status == "missing":
            return "I have no calendar file yet."
        if status == "stale":
            return "My calendar is out of date, so I cannot tell you."
        upcoming = [e for e in events if (e[0], e[1]) > (now.hour, now.minute)]
        if not upcoming:
            return "You have nothing more today."
        hh, mm, title = upcoming[0]
        t = spoken_time(datetime(2000, 1, 1, hh, mm), self.clock)
        return "Your next appointment is at %s, %s." % (t, title.rstrip(". "))

    # -- news ----------------------------------------------------------------------
    def headline_items(self, path=None):
        """(lines, credit, age_h) from the news file (or `path`, e.g. news_pt_path), or None when there is no news.
        Shared by the English headlines() and the Portuguese answer (becky_server.ask_pt)."""
        path = path or self.news_path
        if not path or not os.path.exists(path):
            return None
        lines, fetched, credit = [], None, ""
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("#"):
                    if re.match(r"#\s*source\s+\S*(bbc\.co\.uk|bbci\.co\.uk|bbc\.com)", line, re.I):
                        credit = " from BBC News"      # the BBC's terms ask for credit when its feeds are used
                    elif re.match(r"#\s*source\s+\S*dw\.com", line, re.I):
                        credit = " from DW"            # Deutsche Welle (2026-12-17: DW Brasil for Portuguese)
                    m = re.match(r"#\s*fetched\s+(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})", line)
                    if m:
                        d, hh, mm = m.groups()
                        fetched = datetime.strptime("%s %s:%s" % (d, hh, mm), "%Y-%m-%d %H:%M")
                    continue
                if _NON_LATIN_RE.search(line):
                    continue          # an English voice cannot read it (e.g. a translation that drifted into Chinese)
                lines.append(line)
        if not lines:
            return None
        now = self.now()
        if fetched is None:
            fetched = datetime.fromtimestamp(os.path.getmtime(path))
        age_h = (now.replace(tzinfo=None) - fetched).total_seconds() / 3600.0
        return lines, credit, age_h

    def headlines(self):
        items = self.headline_items()
        if items is None:
            return "I have no news yet."
        lines, credit, age_h = items
        parts = []
        if age_h > self.news_max_age_h:
            parts.append("My news is about %d hours old." % int(age_h))
        parts.append("Here are the top headlines%s." % credit)
        for i, title in enumerate(lines[:self.news_count]):
            words = title.rstrip(". ").split()
            title = " ".join(words[:25])
            end = "" if title.endswith(("?", "!")) else "."      # no "plan?." (2026-12-17)
            parts.append("%s: %s%s" % (ORDINALS[i] if i < len(ORDINALS) else "Next", title, end))
        return " ".join(parts)
