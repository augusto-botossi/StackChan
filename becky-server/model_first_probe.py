#!/usr/bin/env python3
"""model_first_probe.py - prototype of "ask the model first, then confirm it in Wikipedia".

One general flow for every knowledge question, no question-type rules:
  1. PROPOSE   the model answers in a few words and names the English Wikipedia article that confirms it
               ("Thomas Edison | Thomas Edison"), or says none.
  2. FETCH     that article from the ZIM (title route, capitalisation variants, redirects).
  3. VALIDATE  the article's opening must (a) mention the proposed answer (or be its article) and
               (b) contain most of the question's content words. Otherwise the proposal is not used.
  4. ANSWER    the best one or two lead sentences (question words + answer) go to the model with Becky's
               normal prompt, exactly like Becky's Wikipedia route ("<question> From Wikipedia: <passage>").
  If the model is unsure or validation fails, the prototype falls back to Becky's answer from a recorded run.

It compares, on the same questions, Becky's recorded answer (default: run 10, Google Gemma) with the
prototype, scored by becky_stress's own checker. Nothing in Becky is changed.

  cd ~/becky/runs && mkdir -p mf && cd mf
  ~/wikivenv/bin/python ~/becky/model_first_probe.py                 (known misses + 150 sampled questions)
  ~/wikivenv/bin/python ~/becky/model_first_probe.py --sample 0      (only the known misses)
Output: a line per question, a summary, and mf_results.jsonl / mf_review.txt in the current folder.
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import becky_wiki as bw      # noqa: E402
import becky_stress as bs    # noqa: E402
import becky_server as bsrv  # noqa: E402

ZIM = "/home/bottos/zim/wikipedia_en_all_nopic_2026-06.zim"
LLM = "http://127.0.0.1:8082"
BASELINE = "/home/bottos/becky/runs/run10_gemma_google/stress_results.jsonl"

MISSES = [("maker", "Who invented the light bulb?", "edison|swan"),
          ("maker", "Who invented the steam engine?", "watt|newcomen"),
          ("maker", "Who discovered America?", "columbus|leif|viking|norse"),
          ("maker", "Who invented the radio?", "marconi|tesla"),
          ("superlative", "What is the highest peak in Brazil?", "neblina"),
          ("superlative", "What is the longest river in Germany?", "rhine"),
          ("person", "Who was Agatha Christie?", "writer|novelist|english|author")]
# categories that are about world knowledge (local, arithmetic, why/how and concepts are left out)
KNOWLEDGE = ("capital", "currency", "language", "superlative", "howmany", "person", "maker", "date", "dimension",
             "smallplace", "fake")

PROPOSE = ("Answer the question in a few words, then give the title of the English Wikipedia article that confirms "
           "the answer. Reply in exactly this form: answer | article title\n"
           "If you do not know, or the question is about a private person, a small local matter or something "
           "that changes (such as who holds an office now), reply only: none\n"
           "Q: Who painted the Mona Lisa? A: Leonardo da Vinci | Leonardo da Vinci\n"
           "Q: What is the capital of Australia? A: Canberra | Canberra\n"
           "Q: How tall is Mount Everest? A: 8,849 metres | Mount Everest\n"
           "Q: %s A:")

STOP = set("""a an the of in on at to for from by with and or is are was were be been being do does did what which who
whom whose when where why how many much there their its it this that these those into about as than then so can could
would will shall should may might must please hey becky okay ok tell me you know do does name called call""".split())


def chat(url, messages, max_tokens):
    body = {"messages": messages, "temperature": 0, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return (json.load(r)["choices"][0]["message"]["content"] or "").strip()


def content_words(text):
    t = bs.norm(text)
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP and len(w) > 1]


def stem(w):
    return w[:5] if len(w) > 5 else w


def hits(words, text):
    """How many of the words occur in the text (prefix match, so river/rivers, invent/invented count)."""
    tw = {stem(x) for x in re.findall(r"[a-z0-9]+", bs.norm(text))}
    return sum(1 for w in words if stem(w) in tw)


def parse_proposal(raw):
    line = raw.splitlines()[0].strip() if raw else ""
    line = re.sub(r"^(?:A:|Answer:)\s*", "", line, flags=re.I)
    if not line or bs.norm(line).startswith("none"):
        return None, None
    if "|" not in line:
        return line.strip(" ."), line.strip(" .")
    ans, title = [p.strip(" .\"'") for p in line.split("|", 1)]
    return (ans or None), (title or None)


def validate(wiki, question, ans, title):
    """Try the proposed title, then the answer itself as a title; return (article, why) for the first article whose
    opening mentions the answer and most of the question's content words, else (None, reason)."""
    qw = list(dict.fromkeys(content_words(question)))
    aw = content_words(ans)
    why = "no article"
    for cand in dict.fromkeys(c for c in (title, ans) if c):
        art = wiki._by_title(cand, set())
        if not art:
            why = "no article for %r" % cand
            continue
        paras = bw.lead_paragraphs(art[1], 4)
        lead = " ".join(paras) + " " + " ".join(art[2] or []) + " " + art[0]
        a_ok = bool(aw) and hits(aw, lead) >= max(1, (len(aw) + 1) // 2)
        q_hit = hits(qw, lead)
        if a_ok and qw and q_hit >= max(1, (len(qw) + 1) // 2):
            return art, ""
        why = "%s not confirmed (answer %s, question words %d/%d)" % (art[0], "found" if a_ok else "missing", q_hit, len(qw))
    return None, why


def pick_passage(art, question, ans):
    """Becky's own tuned passage cutter (focus word, infobox), as her Wikipedia route uses it; if it gives nothing,
    the lead sentences with the most question and answer words, earliest first on ties."""
    ex = bw.extract_topic(question)
    focus = None
    if ex:
        focus = ex[1] or bw.superlative_focus(ex[0])
    passage = bw.make_passage(art[1], focus, 260, 2, infobox=art[2])
    if passage:
        return passage
    qw, aw = content_words(question), content_words(ans)
    sents = [bw.clean_text(x) for x in bw.split_sentences(" ".join(bw.lead_paragraphs(art[1], 4)))]
    scored = sorted(((hits(qw, x) + 2 * hits(aw, x), i, x) for i, x in enumerate(sents) if x), key=lambda t: (-t[0], t[1]))
    return " ".join(x for _, _, x in sorted(scored[:2], key=lambda t: t[1]))[:420]


def model_first(wiki, url, question, system):
    t0 = time.time()
    rec = {"proposal": None, "title": None, "valid": False, "why": "", "passage": "", "answer": None, "propose_s": 0}
    raw = chat(url, [{"role": "user", "content": PROPOSE % question}], 32)
    ans, title = parse_proposal(raw)
    rec["proposal"] = raw.splitlines()[0] if raw else ""
    if not ans:
        rec["why"] = "model unsure"
        rec["propose_s"] = round(time.time() - t0, 2)
        return rec, time.time() - t0
    art, why = validate(wiki, question, ans, title)
    rec["propose_s"] = round(time.time() - t0, 2)       # proposal + ZIM lookups + validation: the real extra cost
    if not art:
        rec["why"] = why
        return rec, time.time() - t0
    rec["valid"], rec["title"] = True, art[0]
    rec["passage"] = pick_passage(art, question, ans)
    rec["answer"] = chat(url, [{"role": "system", "content": system},
                               {"role": "user", "content": "%s From Wikipedia: %s" % (question, rec["passage"])}], 45)
    return rec, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zim", default=ZIM)
    ap.add_argument("--llm", default=LLM)
    ap.add_argument("--baseline", default=BASELINE, help="stress_results.jsonl of a recorded Becky run")
    ap.add_argument("--sample", type=int, default=150, help="questions sampled from the 1000-question set (0 = none)")
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    base = {}
    if os.path.exists(args.baseline):
        for line in open(args.baseline, encoding="utf-8"):
            r = json.loads(line)
            base[r["q"]] = r
    print("baseline: %d recorded answers from %s" % (len(base), args.baseline))

    qs = list(MISSES)
    if args.sample:
        pool = [x for x in bs.build(7, 1000) if x[0].split("+")[0] in KNOWLEDGE and x[1] in base
                and x[1] not in {m[1] for m in MISSES}]
        random.Random(args.seed).shuffle(pool)
        qs += pool[:args.sample]

    wiki = bw.Wiki(bw.ZimBackend(args.zim))
    system = bsrv.SYSTEM_PROMPT + bsrv.WIKI_PROMPT_ADDENDUM
    out = open("mf_results.jsonl", "w", encoding="utf-8")
    tally = {"valid": 0, "unsure": 0, "rejected": 0}
    changes, bad_valid, secs = [], [], []
    b_ok = n_ok = 0
    for i, (cat, q, exp) in enumerate(qs, 1):
        b = base.get(q)
        b_ans = b["answer"] if b else "(no recorded answer)"
        b_st = bs.judge(exp, b_ans, b["route"] if b else "-") if b else "-"
        try:
            rec, s = model_first(wiki, args.llm, q, system)
        except Exception as e:  # noqa
            rec, s = {"valid": False, "why": "ERROR %s: %s" % (type(e).__name__, e), "proposal": "", "answer": None}, 0
        secs.append(rec.get("propose_s") or 0)
        if rec["valid"]:
            tally["valid"] += 1
            n_ans, n_route = rec["answer"], "wiki:" + rec["title"]
        else:
            tally["unsure" if rec["why"] == "model unsure" else "rejected"] += 1
            n_ans, n_route = b_ans, (b["route"] if b else "-")
        n_st = bs.judge(exp, n_ans, n_route)
        b_ok += b_st == "OK"
        n_ok += n_st == "OK"
        mark = "  " if b_st == n_st else ("++" if n_st == "OK" else ("--" if b_st == "OK" else "~~"))
        print("%s %3d/%d %-8s->%-8s %4.1fs %-11s %s" % (mark, i, len(qs), b_st, n_st, s, cat, q), flush=True)
        print("        proposal: %s | %s" % (rec.get("proposal"), "VALID " + rec["title"] if rec["valid"] else rec["why"]))
        if rec["valid"]:
            print("        new: %s" % n_ans)
        if b_st != n_st:
            changes.append((mark, q, b_ans, n_ans, rec))
        if rec["valid"] and n_st not in ("OK", "REVIEW"):
            bad_valid.append((q, n_st, n_ans, rec))
        out.write(json.dumps({"cat": cat, "q": q, "exp": exp, "baseline": b_ans, "baseline_status": b_st,
                              "new": n_ans, "new_status": n_st, "secs": round(s, 2), **rec}, ensure_ascii=False) + "\n")
    out.close()

    secs.sort()
    print("\n=== %d questions" % len(qs))
    print("Becky (recorded) OK: %d   prototype OK: %d" % (b_ok, n_ok))
    print("proposals used (validated): %d, model unsure: %d, not confirmed: %d" % (tally["valid"], tally["unsure"], tally["rejected"]))
    if secs:
        print("extra time (proposal + lookup + validation): median %.2f s, max %.2f s" % (secs[len(secs) // 2], secs[-1]))
    with open("mf_review.txt", "w", encoding="utf-8") as f:
        f.write("CHANGED (++ fixed, -- broken, ~~ other)\n")
        for mark, q, ba, na, rec in changes:
            f.write("%s %s\n   before: %s\n   after:  %s\n   (%s; %s)\n" % (mark, q, ba, na, rec.get("proposal"), rec.get("title") or rec.get("why")))
        f.write("\nVALIDATED BUT NOT OK (the dangerous case)\n")
        for q, st, na, rec in bad_valid:
            f.write("%s %s\n   -> %s\n   proposal %s, article %s\n   passage: %s\n" % (st, q, na, rec.get("proposal"), rec.get("title"), rec.get("passage")))
    print("changed answers: %d (see mf_review.txt); validated but not OK: %d" % (len(changes), len(bad_valid)))
    for mark, q, ba, na, rec in changes:
        print("%s %s\n   before: %s\n   after:  %s" % (mark, q, ba, na))


if __name__ == "__main__":
    main()
