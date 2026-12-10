#!/usr/bin/env python3
"""becky_wiki.py v0.1 - offline Wikipedia lookup for Becky (Kiwix ZIM file, python-libzim).

Idea: for a general-knowledge question that no local handler took ("Who was Albert Einstein?",
"How tall is the Eiffel Tower?") find the article, take the first one or two sentences of its lead
and hand them to the model as a fact. The model then answers only from that passage.

  python3 becky_wiki.py --zim ~/zim/wikipedia_en_all_mini.zim --info
  python3 becky_wiki.py --zim ~/zim/wikipedia_en_all_mini.zim --probe
  python3 becky_wiki.py --zim ~/zim/wikipedia_en_all_mini.zim --ask "How tall is the Eiffel Tower?"

The ZIM reader is isolated in ZimBackend so the rest (question patterns, HTML cleaning, passage
choice) is tested without a ZIM file (test_becky_wiki.py)."""
import argparse
import re
import unicodedata
import sys
import time
from html.parser import HTMLParser

VERSION = "0.2"

# ----------------------------------------------------------------------------
# 1. Which questions go to Wikipedia, and what is the topic?
# ----------------------------------------------------------------------------
_DEICTIC = re.compile(r"\b(here|there|this|that|these|those|my|our|your|we|you|me|us|i|today|tomorrow|"
                      r"yesterday|now|tonight|outside|inside|around|nearby|near)\b")
_LOCAL_HEAD = re.compile(r"^(time|date|day|weather|temperature|humidity|forecast|name|meaning of life|"
                         r"joke|story|song|music|radio|news|calendar|meeting|appointment)\b")
_ARITHMETIC = re.compile(r"\d|\b(plus|minus|times|divided|multiplied|squared|equals?|percent)\b")

# (regex, focus word or None). The first group is the topic. Order matters.
_PATTERNS = [
    (re.compile(r"^when (?:was|were|is|did) (?:the )?(.+?) (born|built|founded|invented|discovered|created|"
                r"established|died|die|written|painted|completed|opened|started|ended)$"), 2),
    (re.compile(r"^who (invented|discovered|wrote|painted|founded|built|created|composed|directed) (?:the )?(.+)$"), "swap"),
    (re.compile(r"^how (tall|high|long|old|big|large|wide|deep|heavy) (?:is|are|was|were) (?:the )?(.+)$"), "swap"),
    (re.compile(r"^how many (people|persons|inhabitants|citizens|residents) (?:live|lives|are living) (?:in|on) (?:the )?(.+)$"),
     "population-of"),
    (re.compile(r"^how many ([a-z]+(?: [a-z]+)?) (?:are there|are|is there|exist) (?:in|on|at|within|across|of) (?:the )?(.+)$"),
     "many"),
    (re.compile(r"^how many ([a-z]+(?: [a-z]+)?) (?:does|do|did|has|have|had) (?:the )?(.+?)(?: have| had| contain| include)?$"),
     "many"),
    (re.compile(r"^(?:what is|what's|what was) the (capital|population|largest city|currency|official language|"
                r"area|height|length|highest point|president|prime minister|founder|author) of (?:the )?(.+)$"), "swap"),
    (re.compile(r"^(?:tell me|tell us) (?:something )?about (?:the )?(.+)$"), None),
    (re.compile(r"^what do you know about (?:the )?(.+)$"), None),
    (re.compile(r"^(?:explain|define|describe) (?:the )?(.+)$"), None),
    (re.compile(r"^who (?:is|was|were|are) (?:the |a |an )?(.+)$"), None),
    (re.compile(r"^what (?:is|are|was|were) (?:a |an |the )?(.+)$"), None),
    (re.compile(r"^where (?:is|are|was|were) (?:the )?(.+)$"), "where"),
]


# 'the highest mountain', 'longest river in Africa': an article with that generic title is about the idea, not the
# answer ('Tallest mountain' explains how mountains are measured), so the proposed title (Mount Everest) goes first.
_SUPERLATIVE = re.compile(r"^(?:the )?(?:highest|tallest|longest|largest|biggest|smallest|deepest|oldest|youngest|"
                          r"fastest|heaviest|widest|hottest|coldest|richest|busiest|most \w+)\b")


def superlative_focus(topic):
    """'largest country in the world' -> 'largest' (the key word the answer sentence carries), else None."""
    m = _SUPERLATIVE.match((topic or "").lower())
    return m.group(0).split()[-1] if m else None


def extract_topic(question):
    """Return (topic, focus) for a general-knowledge question, or None when it is not one."""
    q = re.sub(r"[?!.,;]+", " ", question.lower().replace("’", "'"))
    q = re.sub(r"\s+", " ", q).strip()
    q = re.sub(r"^(?:hey |hi |hello |okay |ok |please |becky |can you tell me |could you tell me |do you know )+", "", q)
    for rx, kind in _PATTERNS:
        m = rx.match(q)
        if not m:
            continue
        if kind == "swap":
            focus, topic = m.group(1), m.group(2)
        elif kind == "population-of":
            focus, topic = "population", m.group(2)
        elif kind == "many":
            focus, topic = "many " + m.group(1), m.group(2)
        elif kind == "where":
            topic, focus = m.group(1), "located"
        elif isinstance(kind, int):
            topic, focus = m.group(1), m.group(kind)
        else:
            topic, focus = m.group(1), None
        topic = topic.strip()
        if not topic or len(topic) > 60 or len(topic.split()) > 6:
            return None
        if _DEICTIC.search(topic) or _LOCAL_HEAD.match(topic) or _ARITHMETIC.search(topic):
            return None
        return topic, focus
    return None


# ----------------------------------------------------------------------------
# 2. HTML lead -> clean text -> short passage
# ----------------------------------------------------------------------------
class _LeadParser(HTMLParser):
    """Collects the text of paragraphs, ignoring citations, tables, scripts and styles.
    Superscripts that are not citations (mc2, km2, 1st) stay as ^text; subscripts (H2O) stay as plain text."""
    _SKIP = {"style", "script", "table", "figure", "figcaption", "math"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paragraphs = []
        self.links = []            # first link of every list item (for disambiguation pages)
        self._skip = 0
        self._in_p = False
        self._buf = []
        self._sup = 0
        self._sup_buf = []
        self._li = False
        self._li_done = False
        # infobox tables only (class "infobox"; wikitables and other tables are ignored)
        self.infobox = []          # "Label: value." lines; bulleted sub-rows get their section: "Population - Total: 18,272."
        self._tdepth = 0           # depth of <table> nesting
        self._ib = None            # table depth of the infobox being read, or None
        self._row = None
        self._cell = None
        self._cell_buf = []
        self._cell_hide = 0
        self._cell_sup = 0         # <sup> inside a cell: [1] citations are dropped, km<sup>2</sup> is kept as ^2
        self._cell_sup_buf = []
        self._section = None

    _CELL_HIDE = {"style", "script", "figure", "math"}             # not part of a cell's text (styles ...)
    _BULLETS = ("\u2022", "\u00b7", "\u25aa", "\u2023", "\u25e6")

    def _ib_start(self, tag, attrs):
        if tag == "table":
            self._tdepth += 1
            if self._ib is None and "infobox" in (dict(attrs).get("class") or "").lower().split():
                self._ib, self._row, self._cell, self._section = self._tdepth, None, None, None
            return
        if self._ib is None or self._tdepth != self._ib:       # outside the infobox, or inside a table nested in it
            return
        if tag == "tr":
            if self._row:
                self._ib_row(self._row)
            self._row, self._cell = [], None
        elif tag in ("th", "td") and self._row is not None and self._cell is None:
            self._cell, self._cell_buf, self._cell_hide, self._cell_sup = tag, [], 0, 0
        elif self._cell is not None:
            if tag == "sup" and not self._cell_hide:
                self._cell_sup += 1
                if self._cell_sup == 1:
                    self._cell_sup_buf = []
            elif tag in self._CELL_HIDE:
                self._cell_hide += 1
            elif tag in ("br", "li", "div", "p"):
                self._cell_buf.append(" ")

    def _ib_end(self, tag):
        if tag == "table":
            if self._ib is not None and self._tdepth == self._ib:
                if self._row:
                    self._ib_row(self._row)
                self._ib, self._row, self._cell = None, None, None
            if self._tdepth:
                self._tdepth -= 1
            return
        if self._ib is None or self._tdepth != self._ib:
            return
        if self._cell is not None and tag == "sup" and self._cell_sup:
            self._cell_sup -= 1
            if self._cell_sup == 0:
                text = "".join(self._cell_sup_buf).strip()
                if text and not re.fullmatch(r"\[.*\]", text):
                    self._cell_buf.append("^" + text)
        elif self._cell is not None and tag in self._CELL_HIDE and self._cell_hide:
            self._cell_hide -= 1
        elif tag in ("th", "td") and self._cell == tag:
            self._row.append((tag, "".join(self._cell_buf)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._ib_row(self._row)
            self._row, self._cell = None, None

    def _ib_row(self, row):
        if len(row) == 1 and row[0][0] == "th":                 # section header: "Population (2024-12-31)"
            self._section = clean_text(row[0][1]).strip(" :-") or None
        elif len(row) == 2 and row[0][0] == "th" and row[1][0] == "td":
            raw_label = row[0][1]
            bulleted = raw_label.lstrip(" \xa0\u2009\u2002\u2003").startswith(self._BULLETS)
            label = clean_text(raw_label).strip(" :-")
            value = clean_text(row[1][1])
            if bulleted and self._section:
                label = "%s - %s" % (self._section, label)
            elif not bulleted:
                self._section = None                            # the next normal two-cell row ends the section
            if 2 <= len(label) <= 60 and 1 <= len(value) <= 100:
                self.infobox.append("%s: %s." % (label, value))

    def handle_starttag(self, tag, attrs):
        self._ib_start(tag, attrs)
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "sup" and not self._skip:
            self._sup += 1
            if self._sup == 1:
                self._sup_buf = []
        elif tag == "p" and not self._skip:
            self._in_p = True
            self._buf = []
        elif tag == "li" and not self._skip:
            self._li, self._li_done = True, False
        elif tag == "a" and self._li and not self._li_done and not self._skip:
            href = dict(attrs).get("href", "")
            if href and not href.startswith(("#", "http")):
                self.links.append(href)
                self._li_done = True

    def handle_endtag(self, tag):
        self._ib_end(tag)
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        elif tag == "sup" and self._sup:
            self._sup -= 1
            if self._sup == 0:
                text = "".join(self._sup_buf).strip()
                if text and not re.fullmatch(r"\[.*\]", text) and self._in_p and not self._skip:
                    self._buf.append("^" + text)
        elif tag == "p" and self._in_p:
            self._in_p = False
            text = "".join(self._buf).strip()
            if text:
                self.paragraphs.append(text)
        elif tag == "li":
            self._li = False

    def handle_data(self, data):
        if self._cell is not None and self._ib is not None and self._tdepth == self._ib and not self._cell_hide:
            (self._cell_sup_buf if self._cell_sup else self._cell_buf).append(data)
        if self._skip:
            return
        if self._sup:
            self._sup_buf.append(data)
        elif self._in_p:
            self._buf.append(data)


def _parse(html_text):
    p = _LeadParser()
    try:
        p.feed(html_text)
        p.close()
    except Exception:  # noqa
        pass
    return p


def html_paragraphs(html_text):
    return _parse(html_text).paragraphs


def html_links(html_text):
    """First link of each list item: the candidate articles of a disambiguation page."""
    return _parse(html_text).links


def clean_text(text):
    """Remove what the English voice reads badly: brackets, citations, non-Latin script."""
    t = re.sub(r"\[[^\]]{0,20}\]", "", text)                       # [1], [a], [citation needed]
    for _ in range(3):                                              # (nested) round brackets
        t = re.sub(r"\([^()]*\)", "", t)
    t = t.replace(" ", " ").replace("’", "'").replace("‘", "'")
    t = t.replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    t = re.sub(r"\^(st|nd|rd|th)\b", r"\1", t)                      # 1st, 2nd
    t = re.sub(r"\^2\b|" + chr(0xb2), " squared", t)
    t = re.sub(r"\^3\b|" + chr(0xb3), " cubed", t)
    t = re.sub(r"\^(-?\d+)", r" to the power of \1", t)
    t = re.sub(r"\^(\w+)", r"\1", t)
    for src, dst in ((chr(0xb0), " degrees "), (chr(0xd7), " times "), (chr(0xb1), " plus or minus "),
                     (chr(0x2248), " about "), (chr(0x2212), "-"), (chr(0xbd), " one half "), (chr(0xbc), " one quarter ")):
        t = t.replace(src, dst)
    t = re.sub(r"[^\x20-\x7EÀ-ɏ]", " ", t)               # keep ASCII and Latin letters
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    t = re.sub(r"^[,;:\s-]+", "", t)
    return t


_ABBREV = ("St", "Dr", "Mr", "Mrs", "Ms", "Mt", "Jr", "Sr", "Prof", "Gen", "Col", "Lt", "Sgt", "No", "vs", "etc",
           "Inc", "Ltd", "Co", "Fig", "Vol", "ca", "c", "approx", "U.S", "U.K", "a.m", "p.m")


def split_sentences(text):
    protected = text
    for a in _ABBREV:
        protected = re.sub(r"\b%s\." % re.escape(a), a.replace(".", "<D>") + "<D>", protected)
    protected = re.sub(r"\b([A-Z])\.", r"\1<D>", protected)         # initials: Albert E. Einstein
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", protected)
    return [p.replace("<D>", ".").strip() for p in parts if p.strip()]


_HATNOTE = re.compile(r"^(this (article|page) is about|for other uses|not to be confused|for (the|a|an) [^.]{0,80}, see\b|"
                      r"\"[^\"]{1,60}\" redirects here|\"[^\"]{1,60}\" and \"[^\"]{1,60}\" redirect here)", re.I)

# focus word -> words that mark the sentence with the answer; NUMERIC focus words also need a digit
_FOCUS_WORDS = {
    "largest": ("largest", "biggest"), "biggest": ("biggest", "largest"),
    "highest": ("highest", "tallest"), "tallest": ("tallest", "highest"),
    "tall": ("tall", "height", "metre", "meter", "feet", "high"), "high": ("high", "height", "elevation", "metre", "meter"),
    "long": ("long", "length", "kilomet", "mile", "metre"), "big": ("area", "square", "kilomet"),
    "large": ("area", "square", "kilomet"), "wide": ("wide", "width", "metre", "kilomet"),
    "deep": ("deep", "depth", "metre"), "heavy": ("weigh", "mass", "kilogram", "tonne"),
    "old": ("founded", "built", "established", "born", "year"), "population": ("population", "inhabitants", "people"),
    "area": ("area", "square", "kilomet"), "height": ("height", "tall", "metre", "meter"),
    "length": ("length", "long", "kilomet", "metre"), "highest point": ("highest", "peak", "summit"),
    "located": ("located", "situated", "lies", "north", "south", "east", "west"),
    "capital": ("capital",), "largest city": ("largest city", "largest urban"), "currency": ("currency",),
    "official language": ("language",), "president": ("president",), "prime minister": ("prime minister",),
    "founder": ("founded", "founder"), "author": ("author", "written", "wrote"),
    "invented": ("invent", "credited", "patent", "develop", "created by"),
    "discovered": ("discover", "credited", "first to", "found by"), "wrote": ("wrote", "written", "author"),
    "painted": ("paint", "artist"), "founded": ("found", "establish"),
    "built": ("built", "construct", "complet", "erect", "opened"), "created": ("created", "invented", "developed"),
    "composed": ("composed", "composer"), "directed": ("directed", "director"),
    "born": ("born",), "died": ("died", "death"), "die": ("died", "death"), "completed": ("complet", "finish"),
    "opened": ("opened",), "started": ("started", "began"), "ended": ("ended", "ceased"),
    "established": ("established", "founded"), "discovered ": ("discover",),
}
_NEEDS_DIGIT = {"die", "tall", "high", "long", "big", "large", "wide", "deep", "heavy", "old", "population", "area", "height",
                "length", "built", "born", "died", "founded", "completed", "opened", "started", "ended", "established"}


_DATE = (r"(?:\d{1,2}\s+[A-Z][a-z]+\s+\d{3,4}|[A-Z][a-z]+\s+\d{1,2},\s+\d{3,4}|\d{3,4}(?:\s*(?:BC|AD|BCE|CE))?)")


def life_dates(raw_par):
    """'Albert Einstein (14 March 1879 - 18 April 1955) was ...' -> 'Born 14 March 1879, died 18 April 1955.'
    The dates sit in brackets, which clean_text removes, so they are read from the raw paragraph first."""
    for m in re.finditer(r"\(([^()]{0,160})\)", raw_par[:500]):
        inner = m.group(1).replace(chr(0x2013), "-").replace(chr(0x2014), "-")
        dates = re.findall(_DATE, inner)
        if len(dates) >= 2 and "-" in inner:
            return "Born %s, died %s." % (dates[0].strip(), dates[1].strip())
        if dates and re.search(r"\bborn\b", inner, re.I):
            return "Born %s." % dates[0].strip()
    return ""


def lead_paragraphs(paragraphs, limit=10):
    """Cleaned lead paragraphs: no hatnotes ('For other uses, see ...'), nothing shorter than 40 characters."""
    out = []
    for par in paragraphs[:limit]:
        c = clean_text(par)
        if len(c) >= 40 and not _HATNOTE.match(c):
            out.append(c)
    return out


def _clip_around(text, anchors, max_chars, need_digit=False):
    """At most max_chars of text, cut on word boundaries, that keeps the focus word and its number
    (a plain cut from the start would drop a number at the end of a long sentence)."""
    if len(text) <= max_chars:
        return text
    low = text.lower()
    found = [low.find(a) for a in anchors if a and low.find(a) >= 0]
    lo = min(found) if found else 0
    hi = lo + 1
    if found:
        hi = lo + max(len(a) for a in anchors if a and low.find(a) == lo)
    if need_digit:
        m = re.search(r"\d[\d,.]*\d|\d", text[lo:]) or re.search(r"\d[\d,.]*\d|\d", text)
        if m:
            base = lo if re.search(r"\d", text[lo:]) else 0
            d_lo, d_hi = base + m.start(), base + m.end()
            if max(hi, d_hi) - min(lo, d_lo) <= max_chars:
                lo, hi = min(lo, d_lo), max(hi, d_hi)
            else:
                lo, hi = d_lo, d_hi                              # the number matters most
    start = max(0, lo - (max_chars - (hi - lo)) // 2)
    end = start + max_chars
    if end > len(text):
        end = len(text)
        start = max(0, end - max_chars)
    if start > 0:
        nxt = text.find(" ", start)
        if 0 <= nxt < lo:
            start = nxt + 1
        else:
            prv = text.rfind(" ", 0, start)
            start = prv + 1 if prv >= 0 else 0
    if end < len(text):
        prv = text.rfind(" ", start, end)
        if prv >= hi:
            end = prv
    out = text[start:end].strip(" ,;:")
    if end < len(text) and not out.endswith((".", "!", "?")):
        out += "."
    return out


def _fold_title(text):
    """Lower case, no accents, no (qualifier): 'Königsbrück im Erzgebirge' and 'koenigsbrueck im erzgebirge' compare equal."""
    t = (text or "").lower().replace("\u00df", "ss")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(r"\s*\([^)]*\)", "", t)
    t = re.sub(r"(?<=[aou])e", "", t)                      # koenigsbrueck -> konigsbruck (umlauts were folded above)
    return re.sub(r"\s+", " ", t).strip()


def title_matches_topic(topic, title):
    """Is the article the thing the question names? Used before the infobox is trusted: an article reached through a
    disambiguation page or a look-alike name ('Turkey' -> 'Mamluk Sultanate', 'Strehla' -> 'Strehlen-les-Bains',
    'Schkeuditz' -> 'Bad Schkeuditz') must not answer from its infobox. The title (without a ', Saxony' or
    '(qualifier)' tail) must equal the topic or continue it on a word boundary ('Lichtenstein am Erzgebirge' for
    'lichtenstein', 'Bad Schandau an der Roeder' for 'bad schandau')."""
    p = _fold_title(topic)
    t = _fold_title((title or "").split(",")[0])
    if not p or not t:
        return False
    return t == p or t.startswith(p + " ") or p.startswith(t + " ")


def make_passage(paragraphs, focus=None, max_chars=260, max_sentences=2, infobox=None):
    """First sentence of the lead; then the next sentence, or - if a focus word such as 'tall' or
    'capital' is given - the first later sentence of the lead (or a line of the infobox) that carries the
    answer (for numbers it must contain a digit). A focus that is nowhere gives '' (nothing is better than
    a passage that does not answer; the caller then falls back)."""
    paras = lead_paragraphs(paragraphs)
    if not paras:
        return ""
    base = paras[0] if len(paras[0]) >= 120 or len(paras) < 2 else paras[0] + " " + paras[1]
    sents = split_sentences(base)
    if not sents:
        return ""
    chosen = [sents[0]]
    focus_sentence = None
    words, need_digit = (), False
    if focus:
        words = _FOCUS_WORDS.get(focus.lower().strip(), (focus.lower().strip(),))
        need_digit = focus.lower().strip() in _NEEDS_DIGIT
        if focus.lower().startswith("many "):           # 'how many states ...': a sentence with a number and the noun
            noun = focus.lower().split()[-1]
            noun = noun[:-3] if noun.endswith("ies") else noun[:-1] if noun.endswith("s") else noun
            words = (noun,) if len(noun) > 2 else (noun + " ",)
            need_digit = True
        def hit(sent):
            low = sent.lower()
            return any(w in low for w in words) and (not need_digit or re.search(r"\d", sent))
        if not hit(sents[0]):
            for sent in split_sentences(" ".join(paras[:8])):
                if sent != sents[0] and hit(sent):
                    focus_sentence = sent
                    chosen.append(sent)
                    break
        else:
            focus_sentence = sents[0]
    if focus and focus.lower().strip() in ("born", "died", "die"):
        for raw in paragraphs[:3]:
            life = life_dates(raw)
            if life:
                chosen = [sents[0], life]
                focus_sentence = life
                break
    if focus and focus_sentence is None and infobox:
        for line in infobox[:40]:
            if hit(line):
                focus_sentence = line
                chosen.append(line)
                break
    if focus and focus_sentence is None:
        return ""
    if len(chosen) < max_sentences and len(sents) > 1 and sents[1] not in chosen:
        chosen.append(sents[1])
    chosen = chosen[:max_sentences]
    out = " ".join(chosen)
    if len(out) > max_chars:
        if focus_sentence and focus_sentence != chosen[0]:
            out = focus_sentence if len(focus_sentence) <= max_chars else _clip_around(focus_sentence, words, max_chars, need_digit)
        elif len(chosen[0]) <= max_chars:
            out = chosen[0]
        elif focus_sentence == chosen[0]:                         # the first sentence is the answer but too long
            out = _clip_around(chosen[0], words, max_chars, need_digit)
        else:
            out = chosen[0][:max_chars].rsplit(" ", 1)[0] + "."
    return out


def is_disambiguation(paragraphs):
    """A real disambiguation page says 'X may refer to' near the start (a hatnote that merely
    mentions a disambiguation page does not count)."""
    head = " ".join(paragraphs[:2]).lower()
    return bool(re.search(r"\b(may|can) (also )?refer to\b|\bmay mean\b|\bcommonly refers to\b", head))


# ----------------------------------------------------------------------------
# 3. ZIM access (python-libzim) - isolated so the tests can use a fake
# ----------------------------------------------------------------------------
class ZimBackend:
    def __init__(self, path):
        from libzim.reader import Archive
        from libzim.suggestion import SuggestionSearcher
        self.archive = Archive(path)
        self._searcher = SuggestionSearcher(self.archive)
        self._fulltext = None

    def info(self):
        a = self.archive
        out = {"entries": a.entry_count, "articles": getattr(a, "article_count", None),
               "has_title_index": getattr(a, "has_title_index", None),
               "has_fulltext_index": getattr(a, "has_fulltext_index", None)}
        for key in ("Title", "Description", "Language", "Date", "Name", "Flavour"):
            try:
                out[key] = bytes(a.get_metadata(key)).decode("utf-8", "replace")
            except Exception:  # noqa
                pass
        return out

    def _html_of(self, entry):
        for _ in range(5):
            if entry.is_redirect:
                entry = entry.get_redirect_entry()
            else:
                break
        item = entry.get_item()
        return entry.title, bytes(item.content).decode("utf-8", "replace")

    def exact(self, title):
        try:
            return self._html_of(self.archive.get_entry_by_title(title))
        except Exception:  # noqa
            return None

    def by_path(self, path):
        try:
            return self._html_of(self.archive.get_entry_by_path(path))
        except Exception:  # noqa
            return None

    last_error = None

    def suggest(self, query, n=5):
        try:
            res = self._searcher.suggest(query)
            getter = getattr(res, "getResults", None) or getattr(res, "get_results", None)
            if getter is None:        # unknown API: say which names exist, so it can be fixed from the message
                raise AttributeError("no results method; available: %s" % [m for m in dir(res) if not m.startswith("_")])
            out = []
            for item in getter(0, n):
                out.append(str(getattr(item, "path", None) or item))
            return out
        except Exception as e:  # noqa
            self.last_error = "%s: %s" % (type(e).__name__, e)
            return []


    def fulltext(self, query, n=6):
        """Paths of the best full-text matches (the Xapian index inside the ZIM), or []."""
        try:
            from libzim.search import Query, Searcher
            if self._fulltext is None:
                self._fulltext = Searcher(self.archive)
            search = self._fulltext.search(Query().set_query(query))
            getter = getattr(search, "getResults", None) or getattr(search, "get_results")
            return [str(p) for p in getter(0, n)]
        except Exception as e:  # noqa
            self.last_error = "%s: %s" % (type(e).__name__, e)
            return []


class Wiki:
    """proposer(question) -> a likely article title or None ('What is the highest mountain?' -> 'Mount Everest').
    When it is set and no article title matches the topic, the proposed title is looked up like any other.
    chooser(question, titles) -> index of the best title, or None. When it is set (and the proposer found
    nothing), the best full-text matches are offered to it. Both are optional and need a model."""

    def __init__(self, backend, max_chars=260, max_sentences=2, short_chars=None, chooser=None, fulltext_n=5,
                 proposer=None):
        self.proposer = proposer
        self.chooser = chooser
        self.fulltext_n = fulltext_n
        self.backend = backend
        self.max_chars = max_chars
        self.short_chars = short_chars  # cap for open "who is / tell me about" questions (fewer tokens = faster)
        self.max_sentences = max_sentences

    @staticmethod
    def _variants(topic):
        t = topic.strip()
        cap = " ".join(w.capitalize() if i == 0 or w not in ("of", "the", "and", "de", "von", "van", "in", "on") else w
                       for i, w in enumerate(t.split()))
        titled = t.title()
        seen, out = set(), []
        for v in (cap, titled, t, t.capitalize()):
            if v not in seen:
                seen.add(v)
                out.append(v)
        return out

    def _article(self, got, tried):
        """(title, paragraphs, infobox lines) when this page is a real article, else None."""
        if not got or got[0] in tried:
            return None
        tried.add(got[0])
        parsed = _parse(got[1])
        paras = parsed.paragraphs
        if not paras or is_disambiguation(paras):
            return None
        return got[0], paras, parsed.infobox

    def _find_fulltext(self, topic, question, tried, info):
        cands = []
        for path in self.backend.fulltext(topic, self.fulltext_n * 4):
            if re.match(r"(?:List_of|Lists_of|Portal:|Category:|Wikipedia:|Template:|Help:|File:|Outline_of|Index_of)", path):
                continue
            art = self._article(self.backend.by_path(path), tried)
            if art:
                cands.append(art)
            if len(cands) >= self.fulltext_n:
                break
        if not cands:
            return None
        titles = [c[0] for c in cands]
        try:
            idx = self.chooser(question, titles)
        except Exception:  # noqa  (model not reachable, timeout ...): no answer is better than a wrong one
            idx = None
        if info is not None:
            info["via"] = "fulltext"
            info["choices"] = titles
        if idx is None or not 0 <= idx < len(cands):
            return None
        return cands[idx]

    def _by_title(self, topic, tried):
        """Exact title (with capitalisation variants), disambiguation page, then title suggestions."""
        from urllib.parse import unquote
        disambiguation_html = None
        for v in self._variants(topic):
            got = self.backend.exact(v)
            art = self._article(got, tried)
            if art:
                return art
            if got and disambiguation_html is None and is_disambiguation(html_paragraphs(got[1])):
                disambiguation_html = got[1]
        if disambiguation_html:                       # 'Mercury' -> first listed meaning
            for href in html_links(disambiguation_html)[:3]:
                art = self._article(self.backend.by_path(unquote(href).split("#")[0]), tried)
                if art:
                    return art
        for path in self.backend.suggest(topic, 5):
            art = self._article(self.backend.by_path(path), tried)
            if art:
                return art
        return None

    def find(self, topic, question=None, info=None):
        """Return (title, paragraphs, infobox lines) of the best article for the topic, or None."""
        tried = set()
        asked = False

        def propose():
            nonlocal asked
            asked = True
            try:
                proposed = self.proposer(question or topic)
            except Exception:  # noqa  (model not reachable, timeout ...)
                proposed = None
            if isinstance(proposed, str):
                proposed = [proposed]
            proposed = [t for t in (proposed or []) if t]
            if info is not None:
                info["proposed"] = proposed
            for title in proposed:
                if title.lower() == topic.lower():
                    continue
                art = self._by_title(title, tried)
                if art and not re.match(r"(?:Lists?|Outline|Index) of ", art[0]):   # a list does not name the answer
                    if info is not None:
                        info["via"] = "proposed"
                    return art
            return None

        if self.proposer is not None and _SUPERLATIVE.match(topic.lower()):
            art = propose()
            if art:
                return art
        art = self._by_title(topic, tried)
        if art:
            return art
        if self.proposer is not None and not asked:
            art = propose()
            if art:
                return art
        if self.chooser is not None and hasattr(self.backend, "fulltext"):
            return self._find_fulltext(topic, question or topic, tried, info)
        return None

    def lookup(self, question):
        """-> dict(topic, title, passage, ms) or None (not a knowledge question / no article)."""
        t0 = time.time()
        ex = extract_topic(question)
        if not ex:
            return None
        topic, focus = ex
        if not focus:
            focus = superlative_focus(topic)
        info = {}
        found = self.find(topic, question, info)
        if not found:
            return None
        title, paras = found[0], found[1]
        infobox = found[2] if len(found) > 2 and title_matches_topic(topic, title) else None
        limit = self.max_chars
        if not focus and self.short_chars:
            limit = min(limit, self.short_chars)
        passage = make_passage(paras, focus, limit, self.max_sentences, infobox=infobox)
        if not passage:
            return None
        return {"topic": topic, "title": title, "passage": passage, "ms": int((time.time() - t0) * 1000),
                "via": info.get("via", "title"), "choices": info.get("choices"), "proposed": info.get("proposed")}

    def fact(self, question):
        """The fact sentence(s) for the model prompt, or '' when there is nothing."""
        r = self.lookup(question)
        return ("From Wikipedia: " + r["passage"]) if r else ""


# ----------------------------------------------------------------------------
# 4. Command line: --info, --probe, --ask
# ----------------------------------------------------------------------------
PROBE_QUESTIONS = [
    "Who was Albert Einstein?", "How tall is the Eiffel Tower?", "What is the capital of Saxony?",
    "What is photosynthesis?", "Where is Crimmitschau?", "When was the Brandenburg Gate built?",
    "Who invented the telephone?", "Tell me about Recklinghausen", "What is the capital of Brazil?",
    "Who is Mercury?", "What is the highest mountain in Germany?", "Who was Pele?",
    "What is blorptastic quantum zebra?", "What is the time in Tokyo?", "What is five plus seven?",
]


def main():
    ap = argparse.ArgumentParser(description="Becky offline Wikipedia lookup (v%s)" % VERSION)
    ap.add_argument("--zim", required=True, help="path of the Kiwix .zim file")
    ap.add_argument("--info", action="store_true", help="print what the ZIM file contains")
    ap.add_argument("--probe", action="store_true", help="run %d sample questions" % len(PROBE_QUESTIONS))
    ap.add_argument("--ask", action="append", help="a question (repeatable)")
    ap.add_argument("--raw", action="store_true", help="with --ask: also print the first paragraphs of the article")
    ap.add_argument("--debug", action="append", help="a topic: show every candidate article, its raw paragraphs and the verdict")
    args = ap.parse_args()
    t0 = time.time()
    be = ZimBackend(args.zim)
    wiki = Wiki(be)
    print("opened in %.1f s" % (time.time() - t0))
    if args.info:
        for k, v in be.info().items():
            print("  %s: %s" % (k, v))
    for topic in (args.debug or []):
        print("\nDEBUG topic: %r" % topic)
        for v in Wiki._variants(topic):
            got = be.exact(v)
            print("  exact(%r): %s" % (v, got[0] if got else None))
            if got:
                paras = html_paragraphs(got[1])
                print("    paragraphs: %d, disambiguation: %s" % (len(paras), is_disambiguation(paras)))
                for pp in paras[:3]:
                    print("    raw: %s" % pp[:260].replace("\n", " "))
                print("    cleaned lead: %s" % [c[:100] for c in lead_paragraphs(paras)[:3]])
        paths = be.suggest(topic, 5)
        print("  suggestions: %s%s" % (paths, ("   ERROR: " + be.last_error) if be.last_error else ""))
        for path in paths:
            got = be.by_path(path)
            if got:
                paras = html_paragraphs(got[1])
                print("    %s -> %r paragraphs=%d disambiguation=%s first=%s" % (
                    path, got[0], len(paras), is_disambiguation(paras), (paras[0][:100] if paras else None)))
            else:
                print("    %s -> not readable by path" % path)
    qs = list(args.ask or [])
    if args.probe:
        qs += PROBE_QUESTIONS
    for q in qs:
        ex = extract_topic(q)
        r = wiki.lookup(q)
        print("\nQ: %s\n  topic: %s" % (q, ex))
        if r:
            print("  article: %s  (%d ms)\n  passage: %s" % (r["title"], r["ms"], r["passage"]))
            if args.raw:
                f = wiki.find(r["topic"])
                for p in (f[1][:2] if f else []):
                    print("  raw: %s" % p[:300])
        else:
            print("  -> nothing (not a knowledge question, or no article)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
