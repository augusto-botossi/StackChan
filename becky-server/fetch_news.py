#!/usr/bin/env python3
"""
fetch_news.py - prepare Becky's news file ahead of time. Standard library only.

  1. downloads an RSS feed (default: g1, https://g1.globo.com/rss/g1/)
  2. takes the first N headlines
  3. translates each to English with the local model through Ollama (Becky's voice
     is English; a Portuguese headline read by an English voice sounds wrong)
  4. writes them to news.txt, one per line, with a "# fetched ..." first line.
     A headline whose translation fails the safety check is LEFT OUT (the next one takes its
     place), because an English voice would mangle Portuguese. --keep-untranslated keeps them.

Run it from cron or a timer, NOT at question time, so asking for the news is instant:
    crontab -e      then add:     0 6-22 * * *  python3 ~/becky/fetch_news.py >> ~/becky/fetch_news.log 2>&1

Safety check on the translation: every number written with digits in a translated headline must
also appear in the original (so "26" can never become "25"). A translation may DROP a number or turn
"2a Guerra" into "World War II". If a translation adds or changes a number, or comes back empty,
the original headline is kept instead (and marked with "[pt]").

The first model call after the model was unloaded can take a minute (17 GB are read from disk),
so a warm-up call with a long timeout runs before the real translations.

Portuguese news for Becky (v0.4, 2026-12-17): BBC News Brasil, read as it is (no translation):
    python3 fetch_news.py --feed https://feeds.bbci.co.uk/portuguese/rss.xml --out ~/becky/news_pt.txt \
                          --no-translate --newest-first --max-item-age-h 36 --skip-sensitive
  --newest-first   sort the items by pubDate (the BBC Brasil feed is not in time order)
  --max-item-age-h leave out items older than this (0 = keep all)
  --skip-sensitive leave out items about rape, sexual abuse, suicide or self-harm (Portuguese and English words),
                   which a robot should not read out unasked

Usage:
    python3 fetch_news.py [--feed URL] [--count 5] [--out ~/becky/news.txt]
                          [--model qwen3:30b-a3b-instruct-2507-q4_K_M]
                          [--ollama http://127.0.0.1:11434] [--no-translate]
Other g1 feeds: https://g1.globo.com/rss/g1/mundo/  .../economia/  .../tecnologia/  .../politica/
"""
import argparse
import datetime
import email.utils
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

VERSION = "0.5"

DEFAULT_FEED = "https://g1.globo.com/rss/g1/"
DEFAULT_MODEL = "qwen3:30b-a3b-instruct-2507-q4_K_M"
TRANSLATE_PROMPT = ("Translate the user's news headline from Portuguese into English. "
                    "Answer with the translation only: one short plain sentence, no quotes, "
                    "no notes, no emoji. Do not add or change any number or name.")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def _pub_date(item):
    try:
        return email.utils.parsedate_to_datetime(item.findtext("pubDate") or "")
    except (TypeError, ValueError):
        return None


def parse_titles(xml_bytes, count, newest_first=False, max_age_h=0, now=None):
    """The first `count` titles in feed order; newest_first sorts them by pubDate (items without a date last);
    max_age_h > 0 leaves out items older than that (items without a date are kept)."""
    root = ET.fromstring(xml_bytes)
    items = []
    for item in root.iter("item"):
        node = item.find("title")
        if node is not None and node.text and node.text.strip():
            items.append((_pub_date(item), re.sub(r"\s+", " ", node.text).strip()))
    if max_age_h:
        now = now or datetime.datetime.now(datetime.timezone.utc)
        items = [(d, t) for d, t in items if d is None or (now - d).total_seconds() <= max_age_h * 3600]
    if newest_first:
        dated = sorted((x for x in items if x[0] is not None), key=lambda x: x[0], reverse=True)
        items = dated + [x for x in items if x[0] is None]
    return [t for _, t in items[:count]]


# Video / live-programme entries are not news ("Assista ao Gazeta Meio Dia", "Assista ao vivo o Vanguarda"): an
# English voice reading "Watch ..." is useless. Matched on the Portuguese title, before translation.
_MEDIA_RE = re.compile(r"^\s*(assista|veja (o|a|os|as) (v[ií]deo|programa|[ií]ntegra)|ao vivo|acompanhe ao vivo|"
                       r"ou[cç]a|v[ií]deos?\s*:|podcast|em [áa]udio\s*[|:]|em v[íi]deo\s*[|:]|[áa]udio\s*[|:]|"
                       r"watch\s*:|listen\s*:|in pictures\s*:|in video\s*:)", re.I)   # English (BBC) since v0.5

# --skip-sensitive: topics a robot in a family room should not read out unasked (Portuguese and English).
_SENSITIVE_RE = re.compile(r"\b(estupr\w*|abus\w* sexua\w*|pedofil\w*|suic[íi]d\w*|automutila\w*|"
                           r"rape|raped|rapist\w*|sexual(?:ly)? abus\w*|paedophil\w*|pedophil\w*|child abuse|"
                           r"suicid\w*|self-harm)\b", re.I)


def is_sensitive(title):
    return bool(_SENSITIVE_RE.search(title))


# An English voice cannot read these scripts. The model sometimes drifts into Chinese mid-translation.
_FOREIGN_SCRIPT = re.compile("[\u0400-\u052F\u0590-\u06FF\u0900-\u0DFF\u0E00-\u0EFF\u1100-\u11FF\u3000-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF\uFF00-\uFFEF]")


def is_media_item(title):
    return bool(_MEDIA_RE.search(title))


def dup_key(text):
    """First 18 letters/digits, so 'Watch X - regional edition' and 'Watch X' count as the same headline."""
    return re.sub(r"[^a-z0-9]", "", text.lower())[:18]


def fetch_feed(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "becky-news/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def numbers(text):
    """Digit-numbers in a text, normalized so that decimal commas, decimal points and thousands
    separators compare equal: Portuguese '1,3' / '1.300' and English '1.3' / '1,300' both reduce to digits."""
    tokens = re.findall(r"\d(?:[\d.,]*\d)?", text)
    return sorted(re.sub(r"[.,]", "", t) for t in tokens)


def numbers_ok(translated, original):
    """True if every digit-number in the translation is also in the original headline."""
    return set(numbers(translated)) <= set(numbers(original))


def clean(text):
    text = _EMOJI.sub("", text or "")
    text = re.sub(r"[*#`_]+", "", text)
    text = text.strip().strip('"\u201c\u201d')
    return re.sub(r"\s+", " ", text)


def translate(title, model, ollama_url, timeout=60):
    body = {"model": model, "stream": False, "keep_alive": -1,
            "messages": [{"role": "system", "content": TRANSLATE_PROMPT},
                         {"role": "user", "content": title}],
            "options": {"temperature": 0.0, "num_predict": 80}}
    req = urllib.request.Request(ollama_url.rstrip("/") + "/api/chat",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.loads(r.read().decode("utf-8"))
    return clean((out.get("message") or {}).get("content", ""))


def checked_translation(title, model, ollama_url):
    """Translate one headline; return (text, ok). Falls back to the original on any doubt."""
    try:
        eng = translate(title, model, ollama_url)
    except Exception as exc:
        print("  not translated (%s: %s): %s" % (type(exc).__name__, exc, title[:60]), file=sys.stderr)
        return title + " [pt]", False
    reason = None
    if not eng:
        reason = "empty answer"
    elif not numbers_ok(eng, title):
        reason = "a number was added or changed: %s" % eng[:70]
    elif len(eng.split()) > 40:
        reason = "answer too long"
    elif _FOREIGN_SCRIPT.search(eng):
        reason = "the translation is not in English: %s" % eng[:70]
    if reason:
        print("  not translated (%s): %s" % (reason, title[:60]), file=sys.stderr)
        return title + " [pt]", False
    return eng, True


def main():
    ap = argparse.ArgumentParser(description="Fetch headlines for Becky")
    ap.add_argument("--feed", default=DEFAULT_FEED)
    ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--out", default="~/becky/news.txt")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--no-translate", action="store_true")
    ap.add_argument("--keep-videos", action="store_true", help="do not drop video / live-programme entries")
    ap.add_argument("--newest-first", action="store_true", help="sort the items by pubDate, newest first")
    ap.add_argument("--max-item-age-h", type=float, default=0, help="leave out items older than this (0 = keep all)")
    ap.add_argument("--skip-sensitive", action="store_true",
                    help="leave out items about rape, sexual abuse, suicide or self-harm")
    ap.add_argument("--keep-untranslated", action="store_true",
                    help="keep headlines the translation check refused (in Portuguese, marked [pt])")
    args = ap.parse_args()
    print("fetch_news.py v%s" % VERSION)

    try:
        titles = parse_titles(fetch_feed(args.feed), args.count * 4,    # extra ones replace refused / filtered ones
                              newest_first=args.newest_first, max_age_h=args.max_item_age_h)
    except Exception as exc:
        print("could not read the feed: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 1          # the old news.txt stays in place
    if not titles:
        print("the feed had no headlines; keeping the old file", file=sys.stderr)
        return 1

    if not args.no_translate:
        t0 = time.time()
        try:
            translate("Bom dia", args.model, args.ollama, timeout=240)   # loads the model if needed
            print("model ready after %.0f s" % (time.time() - t0))
        except Exception as exc:
            print("warm-up failed (%s: %s); continuing" % (type(exc).__name__, exc), file=sys.stderr)

    lines, skipped, seen = [], 0, set()
    for t in titles:
        if len(lines) >= args.count:
            break
        if not args.keep_videos and is_media_item(t):
            continue
        if args.skip_sensitive and is_sensitive(t):
            continue
        if dup_key(t) in seen:
            continue
        seen.add(dup_key(t))
        if args.no_translate:
            lines.append(t)
            continue
        eng, ok = checked_translation(t, args.model, args.ollama)
        if not (ok or args.keep_untranslated):
            skipped += 1      # an English voice should not read Portuguese: leave it out
            continue
        if dup_key(eng) in {dup_key(x) for x in lines}:
            continue          # two Portuguese titles that translate to the same headline
        lines.append(eng)
    if not lines:
        print("no headline could be translated; keeping the old file", file=sys.stderr)
        return 1

    out = os.path.expanduser(args.out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# fetched %s\n# source %s\n" % (time.strftime("%Y-%m-%d %H:%M"), args.feed))
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, out)  # the file is replaced in one step, never half-written
    print("wrote %d headlines to %s (%d left out because the translation was refused)" % (len(lines), out, skipped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
