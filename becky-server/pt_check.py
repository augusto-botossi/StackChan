#!/usr/bin/env python3
"""Ask a running Becky Portuguese questions and print the answers (Phase 1 check, 2026-12-16).
  ~/wikivenv/bin/python ~/becky/pt_check.py --url http://127.0.0.1:8091
Writes pt_check_results.jsonl in the current folder. Step 2 questions (agenda, notícias, rádio) at the end."""
import argparse, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import becky_stress as bs   # noqa: E402

QUESTIONS = [
    # sensors (facts sent like the device does)
    "Que horas são?", "Como está o ar aqui dentro?", "Qual é a temperatura?", "Onde estamos?",
    # Wikipedia, Portuguese first
    "Qual é a capital da Austrália?", "Qual é a moeda do Japão?", "Quem foi Machado de Assis?", "Quem inventou a lâmpada?",
    "Qual é a altura do Pico da Neblina?", "Quando nasceu Albert Einstein?", "Quem foi William Shakespeare?",
    "O que é a fotossíntese?", "Onde fica o Monte Everest?", "Quem escreveu Dom Casmurro?", "Qual é a língua oficial do Brasil?",
    # office holders and populations (English infobox, Portuguese sentence)
    "Quem é o prefeito de Recklinghausen?", "Quem é a prefeita de Freiberg?", "Quem é o prefeito de Reichenbach?",
    "Quantas pessoas moram em Freiberg?", "Quantos habitantes tem Torgau?", "Quantos habitantes tem o Rio de Janeiro?",
    # open questions (the model alone)
    "Por que o céu é azul?", "Em que ano o Brasil ficou independente?", "Qual é o maior rio do mundo?",
    "Quantos estados tem o Brasil?", "Quanto é mil e quatrocentos mais trezentos e vinte?",
    # must refuse
    "Quem foi Marlene Voskuijlen?", "O que é o efeito Kessler-Morrow?",
    # step 2 (tasks and radio in Portuguese)
    "O que tenho na agenda amanhã?", "Quais são minhas reuniões hoje?", "Qual é o meu próximo compromisso?",
    "Que dia é hoje?", "Que dia é amanhã?", "Como está tudo?", "Quais são as notícias de hoje?",
    "Toca uma bossa nova, por favor.", "Toca música brasileira.", "Quero ouvir música clássica.",
    "Coloca a rádio Antena 1.", "O que são notícias falsas?",
]
FACTS = {"town": "Recklinghausen", "country": "Germany", "temperature_c": 21, "humidity_pct": 45, "co2_ppm": 600,
         "altitude_m": 199, "time": "14:30"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8091")
    ap.add_argument("--only-step2", action="store_true", help="ask only the step 2 questions (the last 12)")
    args = ap.parse_args()
    questions = QUESTIONS[-12:] if args.only_step2 else QUESTIONS
    with open("pt_check_results.jsonl", "w", encoding="utf-8") as f:
        for q in questions:
            req = bs.urllib.request.Request(args.url + "/ask", json.dumps({"question": q, "facts": FACTS}).encode(),
                                            {"Content-Type": "application/json"})
            t = bs.time.time()
            r = json.load(bs.urllib.request.urlopen(req, timeout=90))
            secs = bs.time.time() - t
            route = r.get("route") or r.get("skill") or ("wiki:%s(%s)" % (r["wiki"]["title"], r["wiki"].get("lang", "en"))
                                                        if r.get("wiki") else "-")
            print("%4.1fs [%s] %s -> %s" % (secs, route, q, r.get("answer")), flush=True)
            f.write(json.dumps({"q": q, "answer": r.get("answer"), "route": route, "secs": round(secs, 2),
                                "guard": r.get("guard"), "lang": r.get("lang")}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
