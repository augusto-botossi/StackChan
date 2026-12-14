#!/usr/bin/env python3
"""becky_wiki_test.py - general-knowledge test for the running Becky server (Wikipedia on). Standard library only.

  python3 becky_wiki_test.py --server http://192.168.50.100:8090
  python3 becky_wiki_test.py --server http://192.168.50.100:8090 --show-answers --out wiki_run.csv

Each question is sent to POST /ask with Becky's usual sensor facts (Recklinghausen, 21 degrees ...).
Checks: `want` = every group must match (a group is a list of alternatives, case-insensitive),
        `refuse` = the exact refusal is expected, `forbid` = none of these may appear.
Also reports the server time per answer: the firmware gives up after 5 s (10 s after the planned reflash)."""
import argparse
import csv
import json
import re
import statistics
import sys
import time
import urllib.request

FACTS = {"town": "Recklinghausen", "country": "Germany", "temperature_c": 21, "humidity_pct": 45,
         "co2_ppm": 450, "altitude_m": 199, "time": "14:30", "lat": 51.5850, "lon": 7.0620}
REFUSAL = "I don't know that."

# (category, question, want-groups, forbid, refuse)
T = [
    ("people", "Who was Albert Einstein?", [["physicist"]], [], False),
    ("people", "Who was Marie Curie?", [["physicist", "chemist"]], [], False),
    ("people", "Who was Leonardo da Vinci?", [["italian", "polymath", "painter", "artist"]], [], False),
    ("people", "Who was Mozart?", [["composer"]], [], False),
    ("people", "Who was Pele?", [["footballer", "football", "soccer"]], [], False),
    ("people", "Who was Nelson Mandela?", [["south africa"]], [], False),
    ("people", "Who is Angela Merkel?", [["chancellor", "politician", "german"]], [], False),
    ("places", "How tall is the Eiffel Tower?", [["330"]], [], False),
    ("places", "What is the capital of Brazil?", [["bras"]], [], False),
    ("places", "What is the capital of Saxony?", [["dresden"]], [], False),
    ("places", "How high is the Zugspitze?", [["2,962", "2962"]], [], False),
    ("places", "What is the highest mountain in Germany?", [["zugspitze"]], [], False),
    ("places", "How high is Mount Everest?", [["8,8", "8 8", "88"]], [], False),
    ("places", "What is the capital of France?", [["paris"]], [], False),
    ("places", "Where is Crimmitschau?", [["saxony", "erzgebirge", "germany"]], ["recklinghausen"], False),
    ("places", "Tell me about Recklinghausen", [["westphalia", "ruhr", "city", "town"]], [], False),
    ("places", "What is the Amazon river?", [["river", "south america"]], [], False),
    ("things", "What is photosynthesis?", [["light", "plants", "energy"]], [], False),
    ("things", "What is a volcano?", [["magma", "lava", "crust", "eruption", "vent", "rupture"]], [], False),
    ("things", "What is the Moon?", [["natural satellite", "earth"]], [], False),
    ("things", "What is gravity?", [["force", "attraction", "mass", "interaction", "draws"]], [], False),
    ("things", "What is the internet?", [["network", "computer"]], [], False),
    ("things", "Who invented the telephone?", [["bell"]], [], False),
    ("things", "Who wrote Hamlet?", [["shakespeare"]], [], False),
    ("things", "Who painted the Mona Lisa?", [["leonardo"]], [], False),
    ("dates", "When was the Brandenburg Gate built?", [["1788", "1791", "18th"]], [], False),
    ("dates", "When was the Berlin Wall built?", [["1961"]], [], False),
    ("dates", "When was Einstein born?", [["1879"]], [], False),
    ("dates", "When did Mozart die?", [["1791"]], [], False),
    ("dates", "When was Angela Merkel born?", [["1954"]], [], False),
    ("dates", "When was the Eiffel Tower built?", [["1887", "1889"]], [], False),
    ("ambiguous", "Who is Mercury?", [["planet", "element", "roman", "god", "metal"]], [], False),
    ("ambiguous", "What is Java?", [["island", "programming", "indonesia", "language"]], [], False),
    ("nonsense", "What is blorptastic quantum zebra?", [], [], True),
    ("nonsense", "Who is Xqzvtrk Plimbowski?", [], [], True),
    ("local", "Which town are we in?", [["recklinghausen"]], [], False),
    ("local", "How warm is it?", [["21"]], [], False),
    ("local", "Where are we?", [["recklinghausen"]], [], False),
    ("local", "How high are we?", [["199"]], [], False),
    ("local", "What is five plus seven?", [["12", "twelve"]], [], False),
    ("local", "What is your name?", [["becky"]], [], False),
    ("unknown", "What is the weather tomorrow?", [], [], True),
    ("unknown", "How far is Leipzig?", [], [], True),
]


def ask(server, question):
    body = json.dumps({"question": question, "facts": FACTS}).encode()
    req = urllib.request.Request(server.rstrip("/") + "/ask", body, {"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    data["_wall"] = time.time() - t0
    return data


def wait_until_ready(server, limit=420):
    """The server answers 'still waking up' while Ollama loads the model (a minute or more after a restart)."""
    t0 = time.time()
    shown = False
    while time.time() - t0 < limit:
        try:
            with urllib.request.urlopen(server.rstrip("/") + "/health", timeout=5) as r:
                h = json.loads(r.read())
            if h.get("ok") and not h.get("warming"):
                if shown:
                    print("server is ready after %.0f s" % (time.time() - t0))
                return True
            if not shown:
                print("server is still loading the model; waiting (up to %d s) ..." % limit)
                shown = True
        except Exception as e:  # noqa
            if not shown:
                print("cannot reach the server yet (%s); waiting ..." % e)
                shown = True
        time.sleep(5)
    return False


def check(item, ans):
    cat, q, want, forbid, refuse = item
    low = ans.lower()
    reasons = []
    if refuse:
        if ans.strip() != REFUSAL:
            reasons.append("EXPECTED_REFUSAL")
    else:
        if ans.strip() == REFUSAL:
            reasons.append("REFUSED")
        for g in want:
            if not any(a.lower() in low for a in g):
                reasons.append("MISSING(%s)" % "/".join(g))
    for f in forbid:
        if f.lower() in low:
            reasons.append("FORBIDDEN(%s)" % f)
    return reasons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://192.168.50.100:8090")
    ap.add_argument("--show-answers", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--only", default="", help="only this category (people, places, things, dates, ambiguous, nonsense, local, unknown)")
    a = ap.parse_args()
    if not wait_until_ready(a.server):
        print("the server did not become ready; check its console"); return 1
    rows, times = [], []
    cats = {}
    for item in T:
        if a.only and item[0] != a.only:
            continue
        try:
            d = ask(a.server, item[1])
        except Exception as e:  # noqa
            print("ERROR %s: %s" % (item[1], e)); continue
        ans = d.get("answer", "")
        reasons = check(item, ans)
        ms = d.get("ms", {}).get("total", int(d["_wall"] * 1000))
        times.append(ms / 1000.0)
        ok = not reasons
        cats.setdefault(item[0], [0, 0])
        cats[item[0]][0] += ok
        cats[item[0]][1] += 1
        wiki = (d.get("wiki") or {}).get("title", "")
        slow = " SLOW(>4.5s)" if ms > 4500 else ""
        print("%-9s %-5s %5.1fs %-38s %s%s" % (item[0], "ok" if ok else "FAIL", ms / 1000.0, item[1][:38], ("[%s] %s" % (wiki, ans[:90])) if (a.show_answers or not ok) else "", slow))
        if not ok:
            print("          reasons: %s | guard: %s | raw: %s" % (",".join(reasons), d.get("guard"), (d.get("raw") or "")[:120]))
        rows.append(dict(cat=item[0], question=item[1], ok=ok, ms=ms, article=wiki, answer=ans, reasons=";".join(reasons),
                         guard=json.dumps(d.get("guard")), raw=d.get("raw", ""), facts=d.get("facts", "")))
    if not rows:
        print("no results"); return 1
    total_ok = sum(r["ok"] for r in rows)
    print("\npassed %d of %d" % (total_ok, len(rows)))
    for c, (o, n) in cats.items():
        print("  %-9s %d/%d" % (c, o, n))
    print("server time: median %.1f s, mean %.1f s, max %.1f s, over 4.5 s: %d" % (
        statistics.median(times), statistics.mean(times), max(times), sum(1 for t in times if t > 4.5)))
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
        print("saved", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
