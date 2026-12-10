#!/usr/bin/env python3
"""Quick check of the known edge cases against a running becky-server (not a replacement for becky_stress.py).

    python3 check_edge.py                      (server on this machine, port 8090)
    python3 check_edge.py http://192.168.50.100:8090

Prints the answer, the route and the seconds for: CO2 at several levels (the stress test sends no sensor facts, so the
CO2 thresholds can only be seen here), small-place population/mayor, invented things, and the questions that failed before
(Statue of Liberty, longest river in Germany, who invented the radio, who discovered America)."""
import json
import sys
import time
import urllib.request

URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8090").rstrip("/")
BASE_FACTS = {"town": "Recklinghausen", "country": "Germany", "temperature_c": 21, "humidity_pct": 45,
              "altitude_m": 199, "time": "14:30", "lat": 51.5850, "lon": 7.0620}


def ask(question, **facts):
    payload = {"question": question}
    if facts:
        payload["facts"] = dict(BASE_FACTS, **facts)
    req = urllib.request.Request(URL + "/ask", json.dumps(payload).encode(), {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=90))
    route = r.get("route") or ("wiki:" + r["wiki"]["title"] if r.get("wiki") else "-")
    print("%5.1fs [%-28s] %s\n         -> %s" % (time.time() - t, route[:28], question, r.get("answer")))


print("== CO2 (good below 800, acceptable 800-1000, poor above 1000)")
for ppm in (450, 700, 900, 1200):
    ask("How is the air in here?", co2_ppm=ppm)
    ask("Is the air okay?", co2_ppm=ppm)
print("\n== Small places (a number only if it comes from the article; mayor must be 'I don't know')")
for q in ("How many people live in Crimmitschau im Erzgebirge?", "How many people live in Recklinghausen?",
          "How many people live in Stollberg?", "Who is the mayor of Crimmitschau im Erzgebirge?"):
    ask(q)
print("\n== Invented things (must all be 'I don't know')")
for q in ("Who was Zorblax Quendrick?", "What is the flibberjet?", "What is the Kessler-Morrow effect?",
          "What is Lake Marnothel?", "Who is the mayor of Stollberg?"):
    ask(q)
print("\n== Failed before")
for q in ("How tall is the Statue of Liberty?", "What is the longest river in Germany?", "Who invented the radio?",
          "Who discovered America?", "What is the capital of Israel?", "Which city is the capital of Israel?",
          "How tall is the Empire State Building?", "Who discovered the electron?",
          "What is the official language of Turkey?", "What is the capital of Turkey?",
          "What is the currency of Turkey?", "What is the currency of Vietnam?",
          "How many people live in Strehla?", "How many people live in Schkeuditz?",
          "How many people live in Reichenbach?"):
    ask(q)
