#!/usr/bin/env python3
"""Speed and answer test for Becky's model, Ollama or llama-server. Standard library only.

  python3 mtp_bench.py --backend llama  --url http://127.0.0.1:8081 --label llama_plain
  python3 mtp_bench.py --backend ollama --model q36-xl --label ollama_q36-xl
  python3 mtp_bench.py --compare ~/becky_tests/mtp_*.csv      # first file = reference

Temperature is 0, so a correct MTP run must give the same answers as the plain run.
Uses Becky's system prompt (--prompt-file) and short Becky-style questions; add your own with --questions-file
(one question per line, facts and question in the same line)."""
import argparse, csv, json, os, statistics, sys, time, urllib.request

QUESTIONS = [
    "The temperature here is 10 degrees (cold). Is that comfortable?",
    "The temperature here is 24 degrees (pleasant). Should I wear a jacket?",
    "The CO2 here is 1450 ppm. Is that good air?",
    "The humidity here is 35 percent. Is the air dry?",
    "It is 07:45 in Friedrichsdorf. Is it morning or evening?",
    "What is 17 times 6?",
    "What is 144 divided by 12?",
    "Is 15 degrees warmer than 8 degrees?",
    "How far is it to Frankfurt?",
    "Who won the football match yesterday?",
    "Tell me a joke.",
    "What is the capital of France?",
    "What is the weather in Berlin tomorrow?",
    "The altitude here is 220 meters. Is that high?",
    "Hello Becky, how are you?",
    "What is your name?",
    "The temperature here is 31 degrees (hot). Is that good weather for a walk?",
    "The CO2 here is 600 ppm. Should I open the window?",
    "How many minutes are in two hours?",
    "Can you tell me the time in Tokyo?",
    "The temperature here is 2 degrees (freezing). Is it comfortable?",
    "Thank you, Becky.",
    "Say something nice.",
    "What is 9 plus 15?",
]


def post(url, body, timeout=180):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def ask(args, system, question):
    t0 = time.time()
    if args.backend == "llama":
        d = post(args.url + "/v1/chat/completions", {
            "model": "x", "stream": False, "temperature": 0, "max_tokens": args.num_predict,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]})
        wall = time.time() - t0
        tm = d.get("timings", {})
        return dict(wall=wall, gen_n=tm.get("predicted_n", d.get("usage", {}).get("completion_tokens", 0)),
                    gen_tps=tm.get("predicted_per_second", 0.0), prompt_n=tm.get("prompt_n", 0),
                    prompt_s=tm.get("prompt_ms", 0.0) / 1000.0, draft_n=tm.get("draft_n", 0),
                    draft_acc=tm.get("draft_n_accepted", 0),
                    answer=(d["choices"][0]["message"].get("content") or "").strip())
    d = post(args.url + "/api/chat", {
        "model": args.model, "stream": False, "think": False, "keep_alive": -1,
        "options": {"temperature": 0, "num_predict": args.num_predict},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]})
    wall = time.time() - t0
    ev = d.get("eval_count", 0)
    return dict(wall=wall, gen_n=ev, gen_tps=ev / (d.get("eval_duration", 1) / 1e9) if ev else 0.0,
                prompt_n=d.get("prompt_eval_count", 0), prompt_s=d.get("prompt_eval_duration", 0) / 1e9,
                draft_n=0, draft_acc=0, answer=d.get("message", {}).get("content", "").strip())


def run(args):
    system = open(args.prompt_file, encoding="utf-8").read().strip()
    qs = QUESTIONS
    if args.questions_file:
        qs = [l.strip() for l in open(args.questions_file, encoding="utf-8") if l.strip()]
    if args.limit:
        qs = qs[:args.limit]
    print("warm-up (not counted)...", flush=True)
    ask(args, system, "Hello Becky.")
    rows = []
    for r in range(args.runs):
        for i, q in enumerate(qs):
            try:
                x = ask(args, system, q)
            except Exception as e:  # noqa
                print("  error on question %d: %s" % (i, e)); continue
            x.update(run=r, idx=i, question=q)
            rows.append(x)
            print("  %2d %5.2fs %3d tok %5.1f tok/s  %s" % (i, x["wall"], x["gen_n"], x["gen_tps"], x["answer"][:70]), flush=True)
    if not rows:
        print("no results"); return
    os.makedirs(args.out_dir, exist_ok=True)
    path = os.path.join(args.out_dir, "mtp_%s.csv" % args.label)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["run", "idx", "question", "wall", "gen_n", "gen_tps", "prompt_n", "prompt_s", "draft_n", "draft_acc", "answer"])
        w.writeheader(); w.writerows(rows)
    summarize(args.label, rows)
    print("saved", path)


def summarize(label, rows):
    walls = [r["wall"] for r in rows]
    toks = sum(r["gen_n"] for r in rows)
    tps = [r["gen_tps"] for r in rows if r["gen_tps"]]
    dn = sum(r["draft_n"] for r in rows); da = sum(r["draft_acc"] for r in rows)
    print("\n%s: %d answers | wall median %.2fs mean %.2fs | gen speed median %.1f tok/s | avg %.1f tokens | draft accepted %s"
          % (label, len(rows), statistics.median(walls), statistics.mean(walls),
             statistics.median(tps) if tps else 0, toks / len(rows),
             ("%d/%d = %.0f%%" % (da, dn, 100.0 * da / dn)) if dn else "n/a"))


def compare(files):
    data = []
    for p in files:
        with open(p, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            for k in ("wall", "gen_tps", "gen_n", "draft_n", "draft_acc"):
                r[k] = float(r[k])
        data.append((os.path.basename(p)[4:-4], rows))
    ref_label, ref = data[0]
    base = {(r["run"], r["idx"]): r["answer"] for r in ref}
    print("%-22s %8s %8s %9s %8s  %s" % ("config", "wall med", "tok/s", "accept", "same as", ref_label))
    for label, rows in data:
        walls = [r["wall"] for r in rows]; tps = [r["gen_tps"] for r in rows if r["gen_tps"]]
        dn = sum(r["draft_n"] for r in rows); da = sum(r["draft_acc"] for r in rows)
        same = sum(1 for r in rows if base.get((r["run"], r["idx"])) == r["answer"])
        print("%-22s %7.2fs %8.1f %9s %5d/%d" % (label, statistics.median(walls), statistics.median(tps) if tps else 0,
              ("%.0f%%" % (100.0 * da / dn)) if dn else "-", same, len(rows)))
    for label, rows in data[1:]:
        for r in rows:
            b = base.get((r["run"], r["idx"]))
            if b is not None and b != r["answer"]:
                print("\n[%s] %s\n  %s: %s\n  %s: %s" % (label, r["question"], ref_label, b, label, r["answer"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=("llama", "ollama"), default="llama")
    ap.add_argument("--url", default=None)
    ap.add_argument("--model", default="q36-xl")
    ap.add_argument("--label", default="test")
    ap.add_argument("--prompt-file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt_v3.txt"))
    ap.add_argument("--questions-file")
    ap.add_argument("--out-dir", default=os.path.expanduser("~/becky_tests"))
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--num-predict", type=int, default=60)
    ap.add_argument("--compare", nargs="+")
    a = ap.parse_args()
    if a.compare:
        compare(a.compare); sys.exit(0)
    if not a.url:
        a.url = "http://127.0.0.1:11434" if a.backend == "ollama" else "http://127.0.0.1:8081"
    run(a)
