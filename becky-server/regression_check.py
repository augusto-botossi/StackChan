#!/usr/bin/env python3
"""regression_check.py - the 3-minute check before a full 1000-question run.

Asks a running Becky (POST /ask) the 7 known misses plus 150 knowledge questions from the 1000-question set
(the same seed as model_first_probe / rag_probe), scores them with becky_stress's checker and compares them with
a recorded run (default run 10). Prints changed answers and the time per answer.

  ~/wikivenv/bin/python ~/becky/regression_check.py --url http://127.0.0.1:8091
  ~/wikivenv/bin/python ~/becky/regression_check.py --url http://127.0.0.1:8091 --baseline <other stress_results.jsonl>
Writes regression_results.jsonl in the current folder.
"""
import argparse
import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import becky_stress as bs                                 # noqa: E402
from model_first_probe import MISSES, KNOWLEDGE, BASELINE  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8091")
    ap.add_argument("--baseline", default=BASELINE)
    ap.add_argument("--sample", type=int, default=150)
    ap.add_argument("--seed", type=int, default=11)
    args = ap.parse_args()

    base = {}
    for line in open(args.baseline, encoding="utf-8"):
        r = json.loads(line)
        base[r["q"]] = r
    qs = list(MISSES)
    pool = [x for x in bs.build(7, 1000) if x[0].split("+")[0] in KNOWLEDGE and x[1] in base
            and x[1] not in {m[1] for m in MISSES}]
    random.Random(args.seed).shuffle(pool)
    qs += pool[:args.sample]

    b_ok = n_ok = 0
    secs, changes = [], []
    with open("regression_results.jsonl", "w", encoding="utf-8") as out:
        for i, (cat, q, exp) in enumerate(qs, 1):
            b = base.get(q)
            b_st = bs.judge(exp, b["answer"], b["route"]) if b else "-"
            t0 = time.time()
            try:
                ans, route, s, guard = bs.ask(args.url, q)
            except Exception as e:  # noqa
                ans, route, s, guard = "%s: %s" % (type(e).__name__, e), "-", time.time() - t0, []
            st = bs.judge(exp, ans, route)
            secs.append(s)
            b_ok += b_st == "OK"
            n_ok += st == "OK"
            mark = "  " if b_st == st else ("++" if st == "OK" else ("--" if b_st == "OK" else "~~"))
            if mark != "  ":
                changes.append((mark, q, b["answer"] if b else "", ans, guard))
            print("%s %3d/%d %-8s->%-8s %4.1fs %s -> %s" % (mark, i, len(qs), b_st, st, s, q, ans), flush=True)
            out.write(json.dumps({"cat": cat, "q": q, "exp": exp, "answer": ans, "route": route, "secs": s,
                                  "guard": guard, "status": st, "baseline_status": b_st}, ensure_ascii=False) + "\n")
    secs.sort()
    print("\n=== %d questions: baseline OK %d, now OK %d; seconds median %.2f, p90 %.2f, max %.2f"
          % (len(qs), b_ok, n_ok, secs[len(secs) // 2], secs[int(len(secs) * 0.9) - 1], secs[-1]))
    for mark, q, ba, na, guard in changes:
        print("%s %s\n   before: %s\n   now:    %s   %s" % (mark, q, ba, na, [g for g in guard if g.startswith("cross")]))


if __name__ == "__main__":
    main()
