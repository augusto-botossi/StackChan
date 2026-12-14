#!/usr/bin/env python3
"""wiki_probe.py - why does Becky miss these Wikipedia questions?

For each question it shows, side by side:
  1. the topic Becky extracts and the article the normal title route finds (today's behaviour),
  2. the ZIM full-text (Xapian keyword) search for the topic and for the whole question,
  3. the article titles the model proposes (Becky's --wiki-propose idea, asked directly),
  4. what Becky's lookup would return with the proposer and/or the full-text chooser switched on.
Nothing is changed in Becky; it only reads the ZIM and asks the running llama-server.

  ~/wikivenv/bin/python ~/becky/wiki_probe.py                       (the known misses)
  ~/wikivenv/bin/python ~/becky/wiki_probe.py --ask "Who invented the telephone?"
"""
import argparse
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import becky_wiki as bw  # noqa: E402

ZIM = "/home/bottos/zim/wikipedia_en_all_nopic_2026-06.zim"
LLM = "http://127.0.0.1:8082"

MISSES = [
    "Who invented the light bulb?",
    "Who invented the steam engine?",
    "Who discovered America?",
    "Who invented the radio?",
    "What is the highest peak in Brazil?",
    "What is the highest mountain in Brazil?",
    "Which city is the capital of Israel?",
    "Who was Agatha Christie?",
    "What is the longest river in Germany?",
]

PROPOSE_PROMPT = ("Name the thing that answers the question, as the title of its English Wikipedia article: the answer "
                  "itself (a person, place, object or species), never a list or a general topic. If you are unsure, add "
                  "a second title after a semicolon. Reply with only the title(s), or none.\n"
                  "Q: What is the largest planet? A: Jupiter\n"
                  "Q: What is the longest river in Africa? A: Nile\n"
                  "Q: Who painted the Mona Lisa? A: Leonardo da Vinci\n"
                  "Q: %s A:")
CHOOSE_PROMPT = ("Question: %s\nWhich Wikipedia article contains the answer? Articles:\n%s\n"
                 "Reply with only the number of the best article, or 0 if none fits.")


def chat(url, text, max_tokens):
    body = {"messages": [{"role": "user", "content": text}], "temperature": 0, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["choices"][0]["message"]["content"] or ""


def make_proposer(url):
    def propose(question):
        raw = chat(url, PROPOSE_PROMPT % question, 24)
        titles = [t.strip().strip(".\"'") for t in re.split(r"[;\n|]", raw) if t.strip()]
        return [t for t in titles if t.lower() != "none"][:2]
    return propose


def make_chooser(url):
    def choose(question, titles):
        listing = "\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(titles))
        raw = chat(url, CHOOSE_PROMPT % (question, listing), 4)
        m = re.search(r"\d+", raw)
        n = int(m.group(0)) if m else 0
        return n - 1 if n >= 1 else None
    return choose


def titles_of(paths):
    return [p.split("/")[-1].replace("_", " ") for p in paths]


def show_lookup(label, wiki, q):
    try:
        r = wiki.lookup(q)
    except Exception as e:  # noqa
        print("   %-22s ERROR %s: %s" % (label, type(e).__name__, e))
        return
    if not r:
        print("   %-22s (nothing)" % label)
        return
    extra = ""
    if r.get("proposed"):
        extra += " proposed=%s" % r["proposed"]
    if r.get("choices"):
        extra += " choices=%s" % r["choices"]
    print("   %-22s [%s via %s]%s" % (label, r["title"], r.get("via"), extra))
    print("   %-22s %s" % ("", r["passage"][:220]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zim", default=ZIM)
    ap.add_argument("--llm", default=LLM, help="llama-server base URL (default %(default)s)")
    ap.add_argument("--ask", action="append", help="question(s) instead of the known misses")
    ap.add_argument("--n", type=int, default=8, help="full-text hits to list")
    args = ap.parse_args()

    backend = bw.ZimBackend(args.zim)
    print("ZIM:", {k: v for k, v in backend.info().items() if k in ("articles", "has_fulltext_index", "Date")})
    propose, choose = make_proposer(args.llm), make_chooser(args.llm)
    plain = bw.Wiki(backend)
    with_propose = bw.Wiki(backend, proposer=propose)
    with_fulltext = bw.Wiki(backend, chooser=choose)
    with_both = bw.Wiki(backend, proposer=propose, chooser=choose)

    for q in (args.ask or MISSES):
        print("\n=== %s" % q)
        ex = bw.extract_topic(q)
        print("   topic/focus            %s" % (ex,))
        if ex:
            topic = ex[0]
            art = plain._by_title(topic, set())
            print("   title route            %s" % (art[0] if art else "(no article)"))
            print("   full-text(topic)       %s" % titles_of(backend.fulltext(topic, args.n)))
        qtext = re.sub(r"[?!.]+$", "", q)
        print("   full-text(question)    %s" % titles_of(backend.fulltext(qtext, args.n)))
        try:
            print("   model proposes         %s" % propose(q))
        except Exception as e:  # noqa
            print("   model proposes         ERROR %s: %s" % (type(e).__name__, e))
        show_lookup("Becky today", plain, q)
        show_lookup("+ propose", with_propose, q)
        show_lookup("+ full-text chooser", with_fulltext, q)
        show_lookup("+ both", with_both, q)
        if backend.last_error:
            print("   (last ZIM error: %s)" % backend.last_error)
            backend.last_error = None


if __name__ == "__main__":
    main()
