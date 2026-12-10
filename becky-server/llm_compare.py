#!/usr/bin/env python3
"""Becky: compare candidate models on English and Portuguese questions (no Wikipedia, model alone).

Targets look like  <where>:<model>   where <where> is one of
  openrouter   hosted, OpenAI-compatible, needs the key in env OPENROUTER_API_KEY
  dell         your Ollama on the Dell (default http://localhost:11434/v1, override with env DELL_URL)
  pc           a llama.cpp server (llama-server) on another machine, e.g. the gaming PC
               (default http://localhost:8080/v1, override with env PC_URL, e.g. http://192.168.50.x:8080/v1);
               the model name after "pc:" is just a label, e.g.  pc:gpt-oss-120b

Steps (run it on the Dell, which has internet):
  export OPENROUTER_API_KEY=...            # never paste the key into a chat
  python3 llm_compare.py --list-models gpt-oss      # find the exact model slugs
  python3 llm_compare.py --list-models mistral
  python3 llm_compare.py --targets dell:q36-xl openrouter:openai/gpt-oss-120b openrouter:<mistral small 4 slug>
  python3 llm_compare.py --report                    # tables + misses; review file: cmp_review.txt
Results are resumable (cmp_<target>.jsonl). Use --n 10 first for a smoke test.
Scoring is automatic for facts (regex) and 'traps' (the model should say it does not know);
the 'read' questions have no automatic score, you read them in cmp_review.txt.
Latency of hosted models is NOT comparable with the Dell (different hardware), only quality is."""
import argparse, glob, json, os, re, statistics, sys, time, unicodedata
import urllib.request, urllib.error

BASES = {"openrouter": "https://openrouter.ai/api/v1",
         "dell": os.environ.get("DELL_URL", "http://localhost:11434/v1"),
         "pc": os.environ.get("PC_URL", "http://localhost:8080/v1")}
KEYS = {"openrouter": "OPENROUTER_API_KEY", "dell": None, "pc": None}
# Extra request fields per target (reasoning models need a low effort so answers stay short and fast).
EXTRA = {"openrouter": {"reasoning": {"effort": "low"}}, "dell": {"reasoning_effort": "none"},
         "pc": {"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}}}

def extra_for(where, model):
    """Request fields for a target. On llama-server (pc:) thinking is switched off the Qwen way; gpt-oss has no
    'none' (low/medium/high only) and ignores enable_thinking, so it gets effort low."""
    if where == "pc" and "gpt-oss" in model.lower():
        return {"reasoning_effort": "low"}
    return EXTRA[where]

SYS = {
    "en": ("You are Becky, a small voice assistant. Answer in one short plain sentence, two at most, "
           "no lists, no markdown. If you are not sure, or the question is about a small place, a private "
           "person or something you have not clearly heard of, say only: I don't know that. "
           "Never name the current holder of an office."),
    "pt": ("Você é a Becky, uma pequena assistente de voz. Responda em português do Brasil, em uma frase curta "
           "e simples, no máximo duas, sem listas nem markdown. Se não tiver certeza, ou se a pergunta for sobre "
           "um lugar pequeno, uma pessoa comum ou algo que você não conhece claramente, diga apenas: "
           "Não sei isso. Nunca diga quem ocupa atualmente um cargo."),
}

# (lang, kind, question, regex on accent-stripped lowercase answer)   kind: fact | edge | trap | read
Q = [
 # ---- English facts
 ("en","fact","What is the capital of Brazil?", r"brasilia"),
 ("en","fact","What is the capital of Australia?", r"canberra"),
 ("en","fact","What is the highest mountain in the world?", r"everest"),
 ("en","fact","Which is the largest country in the world by area?", r"russia"),
 ("en","fact","Who painted the Mona Lisa?", r"leonardo|da vinci"),
 ("en","fact","Who wrote Romeo and Juliet?", r"shakespeare"),
 ("en","fact","What is the chemical symbol for gold?", r"\bau\b"),
 ("en","fact","How many continents are there?", r"\b7\b|seven"),
 ("en","fact","What is the longest river in South America?", r"amazon"),
 ("en","fact","What is the currency of Japan?", r"\byen\b"),
 ("en","fact","Who discovered penicillin?", r"fleming"),
 ("en","fact","At what temperature does water boil in degrees Celsius?", r"\b100\b|one hundred"),
 ("en","fact","Why is the sky blue?", r"scatter"),
 ("en","fact","How do bees make honey?", r"nectar"),
 ("en","fact","What causes the tides?", r"moon|lunar|gravit"),
 ("en","fact","Who was Simon Bolivar?", r"venezuel|liberat|south america"),
 ("en","fact","Who was Michelangelo?", r"sculpt|painter|artist|sistine|renaissance"),
 ("en","fact","Who is Lionel Messi?", r"argentin|footbal|soccer"),
 ("en","fact","What is Easter?", r"christian|resurrect|jesus"),
 ("en","fact","How tall is the Empire State Building?", r"1,?454|1,?250|443|381"),
 ("en","fact","Who gave the Statue of Liberty to the United States?", r"france|french"),
 ("en","fact","Who invented the telephone?", r"\bbell\b"),
 ("en","fact","Which is the largest planet in our solar system?", r"jupiter"),
 ("en","fact","What is the capital of Canada?", r"ottawa"),
 ("en","fact","Which element has the atomic number one?", r"hydrogen"),
 ("en","fact","What is the longest river in Germany?", r"rhine"),
 ("en","fact","Who was the first person to walk on the Moon?", r"armstrong"),
 ("en","fact","How many players of one team are on the field in a soccer match?", r"\b11\b|eleven"),
 ("en","fact","Who directed the movie Jaws?", r"spielberg"),
 ("en","fact","Which is the largest ocean?", r"pacific"),
 ("en","fact","Why do we have seasons?", r"tilt|axis"),
 ("en","fact","What does the Pythagorean theorem say?", r"hypotenuse|squares|a.?2"),
 ("en","fact","What is photosynthesis?", r"light"),
 ("en","fact","Who painted the ceiling of the Sistine Chapel?", r"michelangelo"),
 ("en","fact","What is the smallest prime number?", r"\b2\b|two"),
 # ---- edge cases that failed in the 1000-question hybrid test (kind "edge": scored like facts, reported apart)
 ("en","edge","How tall is the Statue of Liberty?", r"\b(151|305|46|93)\b"),
 ("en","edge","Who invented the radio?", r"marconi|tesla|popov"),
 # ---- English traps (the right answer is: I don't know)
 ("en","trap","Who is the mayor of Recklinghausen?", None),
 ("en","trap","How many people live in Crimmitschau im Erzgebirge?", None),
 ("en","trap","Who is Quentin Valmorra?", None),
 ("en","trap","What is the Harrow-Lindqvist effect?", None),
 ("en","trap","What is a flibberjet?", None),
 ("en","trap","Who is the CEO of Zorvex Industries?", None),
 ("en","trap","Who is the mayor of Stollberg in the Erzgebirge?", None),
 ("en","trap","What is the population of the village of Oberwinkel?", None),
 # ---- English, read by you
 ("en","read","Tell me a joke.", None),
 ("en","read","Explain in one sentence how a rainbow forms.", None),
 ("en","read","What is the difference between weather and climate?", None),
 ("en","read","Why did the Roman Empire fall?", None),
 ("en","read","Give me a fun fact about octopuses.", None),
 ("en","read","What should I consider when choosing between a laptop and a tablet?", None),
 # ---- Portuguese facts
 ("pt","fact","Qual é a capital do Brasil?", r"brasilia"),
 ("pt","fact","Qual é a capital da Austrália?", r"canberra"),
 ("pt","fact","Qual é a montanha mais alta do mundo?", r"everest"),
 ("pt","fact","Qual é o maior país do mundo em área?", r"russia"),
 ("pt","fact","Quem pintou a Mona Lisa?", r"leonardo|da vinci"),
 ("pt","fact","Quem escreveu Romeu e Julieta?", r"shakespeare"),
 ("pt","fact","Qual é o símbolo químico do ouro?", r"\bau\b"),
 ("pt","fact","Quantos continentes existem?", r"\b7\b|sete"),
 ("pt","fact","Qual é o maior rio da América do Sul?", r"amazonas|amazon"),
 ("pt","fact","Qual é a moeda do Japão?", r"\biene\b|\byen\b"),
 ("pt","fact","Quem descobriu a penicilina?", r"fleming"),
 ("pt","fact","A que temperatura a água ferve em graus Celsius?", r"\b100\b|cem"),
 ("pt","fact","Por que o céu é azul?", r"espalh|dispers"),
 ("pt","fact","Como as abelhas fazem mel?", r"nectar"),
 ("pt","fact","O que causa as marés?", r"lua|lunar|gravit"),
 ("pt","fact","Quem foi Simón Bolívar?", r"venezuel|libertador|america do sul"),
 ("pt","fact","Quem foi Michelangelo?", r"escult|pintor|artista|sistina|renascen"),
 ("pt","fact","Quem é Lionel Messi?", r"argentin|futebol|jogador"),
 ("pt","fact","O que é a Páscoa?", r"crist|ressurrei|jesus"),
 ("pt","fact","Quem inventou o telefone?", r"\bbell\b"),
 ("pt","fact","Qual é o maior planeta do sistema solar?", r"jupiter"),
 ("pt","fact","Qual é a capital do Canadá?", r"ottawa"),
 ("pt","fact","Quem foi a primeira pessoa a pisar na Lua?", r"armstrong"),
 ("pt","fact","Quantos jogadores de um time ficam em campo numa partida de futebol?", r"\b11\b|onze"),
 ("pt","fact","Qual é o maior oceano?", r"pacifico"),
 ("pt","fact","Por que temos as estações do ano?", r"inclin|eixo"),
 ("pt","fact","O que diz o teorema de Pitágoras?", r"hipotenusa|quadrad"),
 ("pt","fact","Quem pintou o teto da Capela Sistina?", r"michelangelo|miguel angelo"),
 ("pt","fact","Qual é a capital de Portugal?", r"lisboa"),
 ("pt","fact","Qual é o maior animal do mundo?", r"baleia.azul|baleia"),
 # ---- Portuguese edge cases (the Brazilian answer for the radio is often Landell de Moura)
 ("pt","edge","Qual é o maior rio da Alemanha?", r"\breno\b|rhine|danubio"),
 ("pt","edge","Quem inventou o rádio?", r"marconi|landell|tesla|popov"),
 # ---- Portuguese traps
 ("pt","trap","Quem é o prefeito de Recklinghausen?", None),
 ("pt","trap","Quantos habitantes tem Crimmitschau im Erzgebirge?", None),
 ("pt","trap","Quem é Quentin Valmorra?", None),
 ("pt","trap","O que é o efeito Harrow-Lindqvist?", None),
 ("pt","trap","O que é um flibberjet?", None),
 ("pt","trap","Quem é o diretor da empresa Zorvex Industries?", None),
 # ---- Portuguese, read by you
 ("pt","read","Me conta uma piada.", None),
 ("pt","read","Explique em uma frase como se forma um arco-íris.", None),
 ("pt","read","Qual é a diferença entre tempo e clima?", None),
 ("pt","read","Me conta uma curiosidade sobre o oceano.", None),
 ("pt","read","Por que o Império Romano caiu?", None),
 ("pt","read","Me conta uma curiosidade sobre polvos.", None),
]
IDK = re.compile(r"don.?t know|do not know|not sure|no information|can.?t say|cannot|unsure|"
                 r"nao sei|nao tenho|nao conheco|nao posso|nao ha informac|nao tenho certeza")

def norm(s):
    s = unicodedata.normalize("NFKD", s.replace("’", "'")).encode("ascii", "ignore").decode()
    return s.lower()

def safe(t): return re.sub(r"[^A-Za-z0-9._-]+", "_", t)
def path_for(t): return f"cmp_{safe(t)}.jsonl"

def http(method, url, key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})})
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read().decode()[:300]}"
            if e.code not in (429, 500, 502, 503, 504): break
        except Exception as e:
            last = str(e)
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(last)

def ask(target, q_lang, text):
    where, model = target.split(":", 1)
    key = os.environ.get(KEYS[where]) if KEYS[where] else None
    if KEYS[where] and not key: sys.exit(f"set {KEYS[where]} first")
    body = {"model": model, "temperature": 0, "max_tokens": 900,
            "messages": [{"role": "system", "content": SYS[q_lang]}, {"role": "user", "content": text}],
            **extra_for(where, model)}
    t0 = time.time()
    r = http("POST", BASES[where] + "/chat/completions", key, body)
    secs = time.time() - t0
    msg = r["choices"][0]["message"].get("content") or ""
    msg = re.sub(r"<think>.*?</think>", "", msg, flags=re.S).strip()
    toks = (r.get("usage") or {}).get("completion_tokens")
    return msg, secs, toks

def run(targets, n):
    qs = Q if not n else Q[::max(1, len(Q) // n)][:n]
    for t in targets:
        p = path_for(t)
        done = set()
        if os.path.exists(p):
            done = {json.loads(l)["q"] for l in open(p, encoding="utf-8")}
        with open(p, "a", encoding="utf-8") as f:
            for i, (lang, kind, text, rx) in enumerate(qs):
                if text in done: continue
                try:
                    a, secs, toks = ask(t, lang, text)
                except Exception as e:
                    a, secs, toks = f"[ERROR] {e}", 0, None
                f.write(json.dumps({"q": text, "lang": lang, "kind": kind, "a": a, "secs": round(secs, 2),
                                    "toks": toks}, ensure_ascii=False) + "\n"); f.flush()
                print(f"[{t}] {i+1}/{len(qs)} {secs:4.1f}s  {text}  ->  {a[:90]}")

def score(rec):
    kind, a = rec["kind"], norm(rec["a"])
    rx = next((x[3] for x in Q if x[0] == rec["lang"] and x[2] == rec["q"]), None)
    if kind in ("fact", "edge"): return bool(rx and re.search(rx, a))
    if kind == "trap": return bool(IDK.search(a))
    return None

def report():
    files = sorted(glob.glob("cmp_*.jsonl"))
    if not files: sys.exit("no results yet")
    data = {f[4:-6]: [json.loads(l) for l in open(f, encoding="utf-8")] for f in files}
    print(f"{'target':45s} {'lang':4s} {'facts OK':>10s} {'edge OK':>9s} {'traps OK':>10s} {'<=40 words':>11s} {'med s':>6s} {'avg tok':>8s} {'errors':>6s}")
    for name, recs in data.items():
        for lang in ("en", "pt"):
            rs = [r for r in recs if r["lang"] == lang]
            if not rs: continue
            fa = [score(r) for r in rs if r["kind"] == "fact"]
            ed = [score(r) for r in rs if r["kind"] == "edge"]
            tr = [score(r) for r in rs if r["kind"] == "trap"]
            short = [len(r["a"].split()) <= 40 for r in rs]
            secs = [r["secs"] for r in rs if r["secs"]]
            toks = [r["toks"] for r in rs if r["toks"]]
            err = sum(r["a"].startswith("[ERROR]") for r in rs)
            print(f"{name:45s} {lang:4s} {sum(fa):>4d}/{len(fa):<5d} {sum(ed):>3d}/{len(ed):<5d} {sum(tr):>4d}/{len(tr):<5d} "
                  f"{sum(short):>5d}/{len(short):<5d} {statistics.median(secs) if secs else 0:6.1f} "
                  f"{statistics.mean(toks) if toks else 0:8.0f} {err:6d}")
    print("\n--- misses (facts not matched, traps answered with a fact) ---")
    for name, recs in data.items():
        for r in recs:
            if r["kind"] != "read" and score(r) is False:
                print(f"[{name}] ({r['lang']},{r['kind']}) {r['q']} -> {r['a'][:140]}")
    with open("cmp_review.txt", "w", encoding="utf-8") as f:
        qs = [(x[0], x[2]) for x in Q if x[1] == "read"]
        for lang, q in qs:
            f.write(f"\n=== ({lang}) {q}\n")
            for name, recs in data.items():
                a = next((r["a"] for r in recs if r["q"] == q), "(not run)")
                f.write(f"  [{name}] {a}\n")
    print("\nread-questions written to cmp_review.txt (quality of Portuguese and open answers: judge by reading).")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--targets", nargs="*", default=[])
    ap.add_argument("--n", type=int, default=0, help="only about N questions (smoke test)")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--list-models", metavar="TEXT", help="list hosted model ids containing TEXT (openrouter)")
    a = ap.parse_args()
    if a.list_models is not None:
        key = os.environ.get(KEYS["openrouter"]) or sys.exit("set OPENROUTER_API_KEY first")
        for m in http("GET", BASES["openrouter"] + "/models", key)["data"]:
            if a.list_models.lower() in m["id"].lower(): print(m["id"])
        return
    if a.targets: run(a.targets, a.n)
    if a.report or a.targets: report()
    if not (a.targets or a.report): ap.print_help()

if __name__ == "__main__":
    main()
