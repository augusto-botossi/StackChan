#!/usr/bin/env python3
"""rag_probe.py - prototype of SharePoint-style retrieval for Becky's Wikipedia questions.

One general flow, no question-type rules:
  1. GATHER   candidate articles from several sources at once:
                - Becky's title route for the extracted topic (today's article),
                - the model's proposed answer article ("answer | title"),
                - title suggestions and the ZIM full-text (keyword) search, for the topic and the whole question.
  2. CHUNK    the opening paragraphs of each article into short passages (two sentences each, title in front),
              plus the first infobox lines as one passage.
  3. RANK     all passages by meaning against the question with an embedding model (Qwen3-Embedding-0.6B in a
              second llama-server with --embedding, on the CPU), keep the best 3.
  4. ANSWER   with Becky's normal prompt: "<question> From Wikipedia: <p1> From Wikipedia: <p2> ...".
              If that says "I don't know that", Becky's retry is imitated: the model alone with Becky's OPEN_PROMPT
              (only where Becky would retry: not populations, office holders or local questions).
Scored with becky_stress's checker and compared with a recorded Becky run (default run 10). Nothing in Becky changes.

  embedding server first (CPU, port 8083):
    ~/llama.cpp/build/bin/llama-server -m ~/gguf/qwen3-embed/<file>.gguf --embedding --pooling last \
        -ngl 0 -t 4 -c 8192 -ub 8192 --host 127.0.0.1 --port 8083
  then:
    cd ~/becky/runs && mkdir -p rag && cd rag
    ~/wikivenv/bin/python ~/becky/rag_probe.py                (known misses + the same 150 questions as model_first_probe)
"""
import argparse
import json
import math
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
from model_first_probe import (MISSES, KNOWLEDGE, PROPOSE, chat, parse_proposal)  # noqa: E402

ZIM = "/home/bottos/zim/wikipedia_en_all_nopic_2026-06.zim"
LLM = "http://127.0.0.1:8082"
EMB = "http://127.0.0.1:8083"
BASELINE = "/home/bottos/becky/runs/run10_gemma_google/stress_results.jsonl"
QUERY_INSTRUCT = "Instruct: Given a question, retrieve the Wikipedia passage that answers it\nQuery: "
SKIP = re.compile(r"(?:List_of|Lists_of|Portal:|Category:|Wikipedia:|Template:|Help:|File:|Outline_of|Index_of)")


def embed(url, texts):
    body = {"input": texts}
    req = urllib.request.Request(url.rstrip("/") + "/v1/embeddings", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.load(r)["data"]
    return [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def gather(wiki, backend, llm, question, max_articles):
    """-> list of (title, paragraphs, infobox), sources dict title->how it was found."""
    arts, src = [], {}

    def add(art, how):
        if art and art[0] not in src and len(arts) < max_articles:
            arts.append(art)
            src[art[0]] = how

    ex = bw.extract_topic(question)
    topic = ex[0] if ex else None
    if topic:
        add(wiki._by_title(topic, set()), "title")
    try:
        ans, title = parse_proposal(chat(llm, [{"role": "user", "content": PROPOSE % question}], 32))
    except Exception:  # noqa
        ans, title = None, None
    for cand in dict.fromkeys(c for c in (title, ans) if c):
        add(wiki._by_title(cand, set()), "model")
    qtext = re.sub(r"[?!.]+$", "", question)
    paths = []
    if topic:
        paths += backend.suggest(topic, 3) + backend.fulltext(topic, 4)
    paths += backend.fulltext(qtext, 4)
    for p in paths:
        if SKIP.match(p.split("/")[-1]):
            continue
        got = backend.by_path(p)
        if got:
            parsed = bw._parse(got[1])
            if parsed.paragraphs and not bw.is_disambiguation(parsed.paragraphs):
                add((got[0], parsed.paragraphs, parsed.infobox), "search")
    return arts, src, (ans or "")


def chunks_of(art, per_article=4):
    title, paras, infobox = art[0], art[1], art[2] or []
    sents = []
    for p in bw.lead_paragraphs(paras, 3):
        sents += [bw.clean_text(s) for s in bw.split_sentences(p) if s.strip()]
    out = []
    for i in range(0, min(len(sents), per_article * 2), 2):
        out.append("%s: %s" % (title, " ".join(sents[i:i + 2])))
    if infobox:
        out.append("%s: %s" % (title, " ".join(bw.clean_text(x) for x in infobox[:12])))
    return out


def rag_answer(wiki, backend, args, question, system):
    t0 = time.time()
    arts, src, ans = gather(wiki, backend, args.llm, question, args.articles)
    chunks = [c for a in arts for c in chunks_of(a, args.per_article)]
    rec = {"articles": ["%s (%s)" % (a[0], src[a[0]]) for a in arts], "proposal": ans, "top": [], "answer": None,
           "retry": False}
    if chunks:
        vecs = embed(args.emb, [QUERY_INSTRUCT + question] + chunks)
        q, docs = vecs[0], vecs[1:]
        ranked = sorted(zip((cosine(q, d) for d in docs), chunks), reverse=True)[:args.top]
        rec["top"] = ["%.3f %s" % (s, c[:200]) for s, c in ranked]
        rec["retrieval_s"] = round(time.time() - t0, 2)
        facts = " ".join("From Wikipedia: %s" % c for _, c in ranked)
        rec["answer"] = chat(args.llm, [{"role": "system", "content": system},
                                        {"role": "user", "content": "%s %s" % (question, facts)}], 45)
    else:
        rec["retrieval_s"] = round(time.time() - t0, 2)
        rec["answer"] = "I don't know that."
    if "know that" in bs.norm(rec["answer"]) and bsrv.can_retry_open(question):
        rec["retry"] = True
        rec["answer"] = chat(args.llm, [{"role": "system", "content": bsrv.OPEN_PROMPT},
                                        {"role": "user", "content": question}], bsrv.RETRY_NUM_PREDICT)
    return rec, time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zim", default=ZIM)
    ap.add_argument("--llm", default=LLM)
    ap.add_argument("--emb", default=EMB, help="embedding llama-server (default %(default)s)")
    ap.add_argument("--baseline", default=BASELINE)
    ap.add_argument("--sample", type=int, default=150)
    ap.add_argument("--seed", type=int, default=11, help="same as model_first_probe for the same questions")
    ap.add_argument("--articles", type=int, default=8, help="max candidate articles per question")
    ap.add_argument("--per-article", type=int, default=4, help="max lead chunks per article")
    ap.add_argument("--top", type=int, default=3, help="passages given to the model")
    args = ap.parse_args()

    base = {}
    if os.path.exists(args.baseline):
        for line in open(args.baseline, encoding="utf-8"):
            r = json.loads(line)
            base[r["q"]] = r
    print("baseline: %d recorded answers" % len(base))
    qs = list(MISSES)
    if args.sample:
        pool = [x for x in bs.build(7, 1000) if x[0].split("+")[0] in KNOWLEDGE and x[1] in base
                and x[1] not in {m[1] for m in MISSES}]
        random.Random(args.seed).shuffle(pool)
        qs += pool[:args.sample]

    backend = bw.ZimBackend(args.zim)
    wiki = bw.Wiki(backend)
    system = bsrv.SYSTEM_PROMPT + bsrv.WIKI_PROMPT_ADDENDUM
    out = open("rag_results.jsonl", "w", encoding="utf-8")
    changes, rsecs, tsecs = [], [], []
    b_ok = n_ok = retries = 0
    for i, (cat, q, exp) in enumerate(qs, 1):
        b = base.get(q)
        b_ans = b["answer"] if b else "(no recorded answer)"
        b_st = bs.judge(exp, b_ans, b["route"] if b else "-") if b else "-"
        try:
            rec, s = rag_answer(wiki, backend, args, q, system)
        except Exception as e:  # noqa
            rec, s = {"answer": "ERROR %s: %s" % (type(e).__name__, e), "articles": [], "top": [], "retry": False,
                      "retrieval_s": 0}, 0
        n_st = bs.judge(exp, rec["answer"], "wiki:rag")
        b_ok += b_st == "OK"
        n_ok += n_st == "OK"
        retries += bool(rec.get("retry"))
        rsecs.append(rec.get("retrieval_s") or 0)
        tsecs.append(s)
        mark = "  " if b_st == n_st else ("++" if n_st == "OK" else ("--" if b_st == "OK" else "~~"))
        print("%s %3d/%d %-8s->%-8s %4.1fs %-11s %s" % (mark, i, len(qs), b_st, n_st, s, cat, q), flush=True)
        print("        new: %s%s" % (rec["answer"], "   (retry)" if rec.get("retry") else ""))
        if b_st != n_st:
            changes.append((mark, q, b_ans, rec))
        out.write(json.dumps({"cat": cat, "q": q, "exp": exp, "baseline": b_ans, "baseline_status": b_st,
                              "new_status": n_st, "secs": round(s, 2), **rec}, ensure_ascii=False) + "\n")
    out.close()
    rsecs.sort()
    tsecs.sort()
    print("\n=== %d questions" % len(qs))
    print("Becky (recorded) OK: %d   RAG prototype OK: %d   (retries used: %d)" % (b_ok, n_ok, retries))
    print("retrieval (gather + embed + rank): median %.2f s, max %.2f s;  whole answer: median %.2f s, max %.2f s"
          % (rsecs[len(rsecs) // 2], rsecs[-1], tsecs[len(tsecs) // 2], tsecs[-1]))
    with open("rag_review.txt", "w", encoding="utf-8") as f:
        for mark, q, ba, rec in changes:
            f.write("%s %s\n   before: %s\n   after:  %s%s\n   articles: %s\n" % (mark, q, ba, rec["answer"],
                    "   (retry)" if rec.get("retry") else "", ", ".join(rec.get("articles", []))))
            for t in rec.get("top", []):
                f.write("     top: %s\n" % t)
    print("changed answers: %d (details with the top passages in rag_review.txt)" % len(changes))
    for mark, q, ba, rec in changes:
        print("%s %s\n   before: %s\n   after:  %s" % (mark, q, ba, rec["answer"]))


if __name__ == "__main__":
    main()
