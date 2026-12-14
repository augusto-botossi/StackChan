#!/usr/bin/env python3
"""gemma_speed.py - where does the time go for a model in Ollama, and does the prompt cache work?

For each model: (1) a short question, thinking off, 120 tokens -> generation and prompt speed;
(2) Becky's real Wikipedia prompt (system prompt + addendum, about 500 tokens) with three different
questions in a row -> how many prompt tokens are processed each time. If the second and third calls still
process about 500 tokens, the cache of the shared system prompt is not reused, and that is where most of
Becky's waiting time goes.

Run with becky-server stopped and nothing else loaded:
  sudo systemctl stop becky-server ; ollama stop q36-xl
  python3 gemma_speed.py                                 # gemma4:26b-a4b and gemma4:26b-a4b-it-qat (pull it first)
  python3 gemma_speed.py --models q36-xl gemma4:26b-a4b   # with q36-xl as the reference
"""
import argparse, json, sys, time, urllib.request
import becky_server as bs

URL = "http://127.0.0.1:11434"
PASSAGE = ("From Wikipedia: The Berlin Wall was a guarded concrete barrier that encircled West Berlin from 1961 to "
           "1989, separating it from East Berlin and the German Democratic Republic.")
QUESTIONS = ["When was the Berlin Wall built?", "What did the Berlin Wall separate?", "Until when did the Berlin Wall stand?"]


def post(path, body, timeout=600):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def chat(model, messages, num_predict):
    t = time.time()
    r = post("/api/chat", {"model": model, "stream": False, "think": False, "keep_alive": -1, "messages": messages,
                           "options": {"temperature": 0.0, "num_predict": num_predict}})
    wall = time.time() - t
    pc, pd = r.get("prompt_eval_count") or 0, (r.get("prompt_eval_duration") or 0) / 1e9
    ec, ed = r.get("eval_count") or 0, (r.get("eval_duration") or 0) / 1e9
    return {"wall": wall, "prompt_tok": pc, "prompt_s": pd, "prompt_rate": pc / pd if pd else 0,
            "gen_tok": ec, "gen_s": ed, "gen_rate": ec / ed if ed else 0,
            "answer": ((r.get("message") or {}).get("content") or "").strip().replace("\n", " ")[:90],
            "thinking": len((r.get("message") or {}).get("thinking") or "")}


def chat_server(server, messages, num_predict):
    """Same measurement through llama-server (/v1/chat/completions); its 'timings' show the tokens really processed."""
    body = {"model": "x", "stream": False, "temperature": 0.0, "max_tokens": num_predict, "messages": messages,
            "chat_template_kwargs": {"enable_thinking": False}}
    t = time.time()
    req = urllib.request.Request(server.rstrip("/") + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=600))
    wall = time.time() - t
    tm = r.get("timings") or {}
    pc, pd = tm.get("prompt_n") or 0, (tm.get("prompt_ms") or 0) / 1000
    ec, ed = tm.get("predicted_n") or 0, (tm.get("predicted_ms") or 0) / 1000
    msg = (r.get("choices") or [{}])[0].get("message") or {}
    return {"wall": wall, "prompt_tok": pc, "prompt_s": pd, "prompt_rate": pc / pd if pd else 0,
            "gen_tok": ec, "gen_s": ed, "gen_rate": ec / ed if ed else 0,
            "answer": (msg.get("content") or "").strip().replace("\n", " ")[:90],
            "thinking": len(msg.get("reasoning_content") or "")}


def unload(model):
    try:
        post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


def line(label, m):
    return ("  %-28s wall %5.1f s | prompt %4d tok in %5.1f s (%5.1f tok/s) | gen %3d tok in %5.1f s (%4.1f tok/s)%s | %s"
            % (label, m["wall"], m["prompt_tok"], m["prompt_s"], m["prompt_rate"], m["gen_tok"], m["gen_s"], m["gen_rate"],
               (" | THINKING %d chars" % m["thinking"]) if m["thinking"] else "", m["answer"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["gemma4:26b-a4b", "gemma4:26b-a4b-it-qat"])
    ap.add_argument("--server", help="measure a running llama-server instead of Ollama, e.g. http://127.0.0.1:8082")
    args = ap.parse_args()
    system = bs.SYSTEM_PROMPT + bs.WIKI_PROMPT_ADDENDUM
    if args.server:
        print("=== llama-server at %s (prompt tokens below are the ones really processed)" % args.server, flush=True)
        for i in range(2):
            print(line("short question, run %d" % (i + 1), chat_server(args.server, [{"role": "user", "content":
                  "What is the capital of France? Answer in one sentence."}], 120)), flush=True)
        for i, q in enumerate(QUESTIONS, 1):
            m = chat_server(args.server, [{"role": "system", "content": system},
                                          {"role": "user", "content": PASSAGE + "\n\nQuestion: " + q}], 45)
            print(line("Becky prompt, question %d" % i, m), flush=True)
        return
    out = []
    for model in args.models:
        print("=== %s" % model, flush=True)
        try:
            # unload every model Ollama still holds (keep_alive is unlimited on this Dell), or loading this one OOMs
            for m in json.load(urllib.request.urlopen(URL + "/api/ps", timeout=10)).get("models", []):
                print("  unloading %s first" % m.get("name"), flush=True)
                unload(m.get("name"))
            t = time.time()
            chat(model, [{"role": "user", "content": "Hi"}], 1)          # load the model (not timed below)
            print("  loaded in %.0f s" % (time.time() - t), flush=True)
            ps = json.load(urllib.request.urlopen(URL + "/api/ps", timeout=10))
            for m in ps.get("models", []):
                if m.get("name") == model or m.get("model") == model:
                    print("  size in RAM: %.1f GB" % (m.get("size", 0) / 1e9), flush=True)
            for i in range(2):
                m = chat(model, [{"role": "user", "content": "What is the capital of France? Answer in one sentence."}], 120)
                print(line("short question, run %d" % (i + 1), m), flush=True)
            for i, q in enumerate(QUESTIONS, 1):
                m = chat(model, [{"role": "system", "content": system},
                                 {"role": "user", "content": PASSAGE + "\n\nQuestion: " + q}], 45)
                print(line("Becky prompt, question %d" % i, m), flush=True)
                out.append((model, i, m))
        except Exception as e:
            print("  ERROR %s: %s" % (type(e).__name__, e), flush=True)
        unload(model)
    print("\nIf 'Becky prompt' questions 2 and 3 still show about as many prompt tokens as question 1, the shared "
          "system prompt is processed again for every question (no prompt cache).")


if __name__ == "__main__":
    main()
