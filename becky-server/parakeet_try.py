#!/usr/bin/env python3
"""
parakeet_try.py - times NVIDIA Parakeet-TDT-0.6B-v3 (onnx-asr, CPU) on Becky's test clips (Phase 2 hearing,
2026-12-19), next to the Whisper results (small 1.5 s, medium 4.3 s, large-v3-turbo 12 s per clip on the tower).

  ~/asr/venv/bin/pip install -q "onnx-asr[cpu,hub]"
  cd ~/becky/runs/asr_tests && ~/asr/venv/bin/python ~/becky-test/parakeet_try.py *.wav
  ... --quant int8          (the int8 build: smaller, maybe faster)
Prints per clip: ms, audio s, the text, and the word error rate against expected.json (made by asr_check.py).
"""
import argparse
import json
import os
import re
import sys
import time
import wave


def words(t):
    return re.findall(r"\w+", (t or "").lower())


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / float(max(len(r), 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--quant", default=None, help="int8 for the quantized build")
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args()
    import onnxruntime as ort
    import onnx_asr
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = args.threads
    t = time.time()
    kw = {"quantization": args.quant} if args.quant else {}
    try:
        model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", sess_options=opts, **kw)
    except TypeError:
        model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", **kw)
    print("Parakeet v3 (%s) loaded in %.1f s" % (args.quant or "default", time.time() - t), flush=True)
    model.recognize(args.files[0])            # warm-up
    expected = {}
    e = os.path.join(os.path.dirname(os.path.abspath(args.files[0])), "expected.json")
    if os.path.exists(e):
        with open(e, encoding="utf-8") as f:
            expected = json.load(f)
    tot_ms, tot_w, n = 0, 0.0, 0
    for path in args.files:
        with wave.open(path) as w:
            secs = w.getnframes() / float(w.getframerate())
        t = time.time()
        text = model.recognize(path)
        text = getattr(text, "text", text)
        ms = int((time.time() - t) * 1000)
        name = os.path.basename(path)
        ref = expected.get(name)
        err = wer(ref, text) if ref else None
        if err is not None:
            tot_w += err
            n += 1
        tot_ms += ms
        print("%-12s %5d ms %4.1f s  %4s  %s" % (name, ms, secs, "%.0f%%" % (100 * err) if err is not None else "",
                                                text), flush=True)
    print("\nmean %d ms per clip; mean word error rate %.1f%% over %d clips"
          % (tot_ms // len(args.files), 100 * tot_w / max(n, 1), n))


if __name__ == "__main__":
    sys.exit(main())
