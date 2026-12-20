#!/usr/bin/env python3
"""Send saved StackChan clips again to /ask_audio, with the module's text they came with (2026-12-20).
  python3 replay_clips.py --last 3 --url http://127.0.0.1:8091
  python3 replay_clips.py --grep jazz            (clips whose heard or module text contains 'jazz', any case)
Prints what the tower heard and the answer. Reads ~/becky/clips/index.jsonl; does not write clips itself
(the server it talks to saves them again, in its own --clips folder)."""
import argparse
import json
import os
import urllib.parse
import urllib.request
import wave


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", default=os.path.expanduser("~/becky/clips"))
    ap.add_argument("--url", default="http://127.0.0.1:8091")
    ap.add_argument("--last", type=int, default=3)
    ap.add_argument("--grep", default="")
    args = ap.parse_args()
    rows = [json.loads(l) for l in open(os.path.join(args.clips, "index.jsonl"), encoding="utf-8") if l.strip()]
    if args.grep:
        g = args.grep.lower()
        rows = [r for r in rows if g in ((r.get("heard") or "") + " " + (r.get("module_text") or "")).lower()]
    for r in rows[-args.last:]:
        with wave.open(os.path.join(args.clips, r["file"]), "rb") as w:
            rate, pcm = w.getframerate(), w.readframes(w.getnframes())
        headers = {"Content-Type": "application/octet-stream", "X-Becky-Rate": str(rate),
                   "X-Becky-Facts": json.dumps(r.get("facts") or {})}
        if r.get("module_text"):
            headers["X-Becky-Module-Text"] = urllib.parse.quote(r["module_text"])
        req = urllib.request.Request(args.url + "/ask_audio", data=pcm, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8", "replace")
            heard = urllib.parse.unquote(resp.headers.get("X-Becky-Heard") or "")
        print("%s  module %r  then heard %r\n   -> %s" % (r["file"], r.get("module_text"), r.get("heard"), heard))
        print("   answer: %s" % body.strip()[:120])


if __name__ == "__main__":
    main()
