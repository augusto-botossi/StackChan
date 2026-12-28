#!/usr/bin/env python3
"""
becky_asr.py - Becky's ears on the tower (Phase 2, hearing; 2026-12-17).

The StackChan records the question with the CoreS3 microphones and sends it to becky_server.py (POST /ask_audio),
which asks this service for the words. faster-whisper on the CPU (the GPU is full with Gemma), first model
large-v3-turbo (English and Portuguese, finds the language itself). Language detection is limited to English and
Portuguese: if Whisper thinks it heard another language, the question is transcribed again as the likelier of the two.

  POST /transcribe[?lang=en|pt][&rate=24000]   body: raw mono 16-bit little-endian PCM (16 kHz unless rate= says
       otherwise; the StackChan's CoreS3 records at 24 kHz, resampled here with PyAV, which faster-whisper installs)
       -> {"text", "lang", "lang_prob", "ms", "audio_ms", "model", "no_speech"}
  GET  /health

Engines (2026-12-19, measured on the tower's CPU on 30 test clips): whisper large-v3-turbo about 12 s per clip
(Whisper always encodes a 30 s window; medium 4.3 s, small 1.5 s but weak); **parakeet** = NVIDIA Parakeet-TDT-0.6B-v3
through onnx-asr, int8: about 0.15 s per clip, English and Portuguese (25 European languages), no language label
(the brain server detects Portuguese from the text). Default for Becky: --engine parakeet --quant int8.
Parakeet picks its language itself among 25: a short question can come out in another script ("Play some jazz" ->
"Плей сам яз.", 2026-12-20). Such a clip is heard again by faster-whisper --fallback-model (default small, about
1.5 s, language limited to English and Portuguese); "" turns the fallback off.
  ~/asr/venv/bin/pip install -q "onnx-asr[cpu,hub]"

Run on the tower (venv from asr_setup.sh):
  ~/asr/venv/bin/python ~/becky/becky_asr.py                          (service on 127.0.0.1:8094)
  ~/asr/venv/bin/python ~/becky/becky_asr.py --engine parakeet --file question.wav   (mono WAVs, any rate, no service)
"""
import argparse
import json
import os
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RATE = 16000
LANGS = ("en", "pt")


class Ear:
    def __init__(self, model="large-v3-turbo", threads=8, beam=1, compute="int8"):
        from faster_whisper import WhisperModel
        t = time.time()
        self.m = WhisperModel(model, device="cpu", compute_type=compute, cpu_threads=threads)
        self.model = model
        self.beam = beam
        self.lock = threading.Lock()     # one question at a time
        print("Whisper %s loaded in %.1f s (%s, %d threads, beam %d)" % (model, time.time() - t, compute, threads, beam),
              flush=True)

    def _run(self, audio, lang):
        segments, info = self.m.transcribe(audio, language=lang, beam_size=self.beam, vad_filter=False,
                                           condition_on_previous_text=False, without_timestamps=True)
        segs = list(segments)
        text = " ".join(s.text.strip() for s in segs).strip()
        no_speech = max((s.no_speech_prob for s in segs), default=1.0)
        return text, info, no_speech

    def transcribe(self, pcm, lang=None, rate=RATE):
        if len(pcm) % 2:
            pcm = pcm[:-1]
        audio = to_16k(pcm, rate)
        with self.lock:
            t = time.time()
            text, info, no_speech = self._run(audio, lang)
            got, prob = (lang, 1.0) if lang else (info.language, float(info.language_probability))
            if not lang and got not in LANGS:
                probs = dict(info.all_language_probs or [])
                got = max(LANGS, key=lambda l: probs.get(l, 0.0))
                prob = float(probs.get(got, 0.0))
                print("[asr] heard language %r, using %r instead (p=%.2f)" % (info.language, got, prob), flush=True)
                text, info, no_speech = self._run(audio, got)
            ms = int((time.time() - t) * 1000)
        return {"text": text, "lang": got, "lang_prob": round(prob, 3), "ms": ms,
                "audio_ms": len(pcm) * 1000 // (rate * 2), "model": self.model, "no_speech": round(no_speech, 3)}


def to_16k(pcm, rate):
    """mono int16 bytes at 'rate' -> float32 numpy array at 16 kHz."""
    import numpy as np
    a = np.frombuffer(pcm, dtype="<i2")
    if rate == RATE or a.size == 0:
        return a.astype(np.float32) / 32768.0
    try:
        import av
        frame = av.AudioFrame.from_ndarray(a.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = rate
        res = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        frames = list(res.resample(frame)) + list(res.resample(None))
        out = np.concatenate([f.to_ndarray().reshape(-1) for f in frames]) if frames else np.zeros(0, np.int16)
        return out.astype(np.float32) / 32768.0
    except Exception as exc:                      # no PyAV: plain linear interpolation (fine for speech)
        print("[asr] PyAV resampling failed (%s), using linear interpolation" % exc, flush=True)
        n = int(round(a.size * RATE / float(rate)))
        x = np.linspace(0, a.size - 1, n)
        return np.interp(x, np.arange(a.size), a.astype(np.float32)) / 32768.0


def foreign_script(text):
    try:
        from becky_hearing import foreign_script as f   # stdlib only, next to this file
        return f(text)
    except ImportError:
        import unicodedata
        return any(ch.isalpha() and not unicodedata.name(ch, "").startswith("LATIN") for ch in text or "")


class TinyEar:
    """tinyasr (github.com/dkaraush/tinyasr, GPL-3.0; about 40 MB of models) through libtinyear.so (source:
    ~/src/tinyasr-test/ear). Same interface as Ear; English and Portuguese only. If the detected language gives no
    words the other one is tried; if that is empty too, last_resort (an Ear) listens."""

    def __init__(self, folder, threads=4, last_resort=None):
        import ctypes as C
        t = time.time()
        folder = os.path.expanduser(folder)
        self.lib = C.CDLL(os.path.join(folder, "libtinyear.so"))
        self.lib.tinyear_load.argtypes, self.lib.tinyear_load.restype = [C.c_char_p, C.c_size_t], C.c_void_p
        self.lib.tinyear_hear.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t, C.c_char_p]
        self.lib.tinyear_hear.restype = C.c_void_p
        self.lib.tinyear_free_text.argtypes, self.lib.tinyear_free_text.restype = [C.c_void_p], None
        self.string_at = C.string_at
        self.h = self.lib.tinyear_load(folder.encode(), threads)
        if not self.h:
            raise RuntimeError("tinyasr: cannot load the models in " + folder)
        self.model = "tinyasr"
        self.last_resort = last_resort
        self.lock = threading.Lock()
        print("tinyasr loaded in %.1f s, %d threads" % (time.time() - t, threads), flush=True)

    def transcribe(self, pcm, lang=None, rate=RATE):
        import numpy as np
        if len(pcm) % 2:
            pcm = pcm[:-1]
        audio = np.ascontiguousarray(to_16k(pcm, rate), dtype=np.float32)
        with self.lock:
            t = time.time()
            r = self.lib.tinyear_hear(self.h, audio.ctypes.data, audio.size, (lang or "").encode())
            if not r:
                raise RuntimeError("tinyasr failed")
            got, prob, text = self.string_at(r).decode("utf-8").split("\t", 2)
            self.lib.tinyear_free_text(r)
            ms = int((time.time() - t) * 1000)
        if not text.strip() and self.last_resort is not None:
            w = self.last_resort.transcribe(pcm, lang, rate)
            w["ms"] += ms
            w["model"] = "%s>%s" % (self.model, self.last_resort.model)
            return w
        return {"text": text.strip(), "lang": got, "lang_prob": float(prob), "ms": ms,
                "audio_ms": len(pcm) * 1000 // (rate * 2), "model": self.model, "no_speech": None}


class ParakeetEar:
    """NVIDIA Parakeet-TDT-0.6B-v3 through onnx-asr on the CPU. Same interface as Ear. fallback: an Ear (Whisper,
    English/Portuguese only) for clips Parakeet writes in another script."""

    def __init__(self, quant="int8", threads=4, fallback=None):
        self.fallback = fallback
        import onnx_asr
        t = time.time()
        kw = {"quantization": quant} if quant else {}
        try:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = threads
            self.m = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", sess_options=opts, **kw)
        except TypeError:
            self.m = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", **kw)
        self.model = "parakeet-tdt-0.6b-v3" + ("-" + quant if quant else "")
        self.lock = threading.Lock()
        print("Parakeet v3 (%s) loaded in %.1f s, %d threads" % (quant or "full", time.time() - t, threads), flush=True)

    def transcribe(self, pcm, lang=None, rate=RATE):
        if len(pcm) % 2:
            pcm = pcm[:-1]
        audio = to_16k(pcm, rate)
        with self.lock:
            t = time.time()
            res = self.m.recognize(audio, sample_rate=RATE)
            ms = int((time.time() - t) * 1000)
        text = (getattr(res, "text", res) or "").strip()
        if self.fallback is not None and foreign_script(text):
            r = self.fallback.transcribe(pcm, lang, rate)
            print("[asr] Parakeet wrote %r (another script) - %s heard %r (%s, %d ms)"
                  % (text, self.fallback.model, r["text"], r["lang"], r["ms"]), flush=True)
            r["ms"] += ms
            r["model"] = "%s>%s" % (self.model, r["model"])
            r["first_try"] = text
            return r
        return {"text": text, "lang": lang, "lang_prob": None, "ms": ms,
                "audio_ms": len(pcm) * 1000 // (rate * 2), "model": self.model, "no_speech": None}


def read_wav(path):
    """-> (16-bit mono PCM, sample rate). Any rate (the saved clips are 24 kHz); transcribe() resamples."""
    with wave.open(path, "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise SystemExit("%s: need mono 16-bit (asr_check.py converts other files with ffmpeg)" % path)
        return w.readframes(w.getnframes()), w.getframerate()


def make_handler(ear):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BeckyASR/0.1"

        def _send(self, code, obj):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                self._send(200, {"ok": True, "model": ear.model})
            else:
                self._send(404, {"error": "use POST /transcribe or GET /health"})

        def do_POST(self):
            path, _, query = self.path.partition("?")
            if path != "/transcribe":
                self._send(404, {"error": "use POST /transcribe"})
                return
            lang, rate = None, RATE
            for part in query.split("&"):
                k, _, v = part.partition("=")
                if k == "lang" and v in LANGS:
                    lang = v
                elif k == "rate" and v.isdigit() and 8000 <= int(v) <= 48000:
                    rate = int(v)
            n = int(self.headers.get("Content-Length", "0"))
            pcm = self.rfile.read(n) if n else b""
            if len(pcm) < rate // 5:            # under 0.1 s
                self._send(200, {"text": "", "lang": lang or "en", "lang_prob": 0.0, "ms": 0, "audio_ms": 0,
                                 "model": ear.model, "no_speech": 1.0})
                return
            try:
                r = ear.transcribe(pcm, lang, rate)
            except Exception as exc:
                print("[asr] failed: %s: %s" % (type(exc).__name__, exc), file=sys.stderr, flush=True)
                self._send(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
                return
            print("[asr] %d ms for %.1f s (%s, p=%s): %s" % (r["ms"], r["audio_ms"] / 1000.0, r["lang"], r["lang_prob"],
                                                            r["text"][:100]), file=sys.stderr, flush=True)
            self._send(200, r)

        def log_message(self, fmt, *args):
            pass

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Becky's ears (faster-whisper) as a local service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8094)
    ap.add_argument("--engine", choices=("whisper", "parakeet"), default="whisper",
                    help="whisper (faster-whisper, --model) or parakeet (Parakeet-TDT-0.6B-v3 via onnx-asr, --quant)")
    ap.add_argument("--quant", default="int8", help="with --engine parakeet: int8 (default) or '' for the full model")
    ap.add_argument("--fallback-model", default="small",
                    help="with --engine parakeet: faster-whisper model for clips Parakeet writes in another script "
                         "(default small; '' = no fallback)")
    ap.add_argument("--tinyasr", default="", metavar="DIR",
                    help="with --engine parakeet: tinyasr folder; it listens to those clips first, --fallback-model only "
                         "if it hears nothing ('' = off)")
    ap.add_argument("--model", default="large-v3-turbo",
                    help="faster-whisper model name or folder (large-v3-turbo, small, medium, ...)")
    ap.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--beam", type=int, default=1, help="beam size (1 = greedy, fastest)")
    ap.add_argument("--compute", default="int8", help="int8 (default), int8_float32, float32")
    ap.add_argument("--file", nargs="*", default=[], help="transcribe these 16 kHz mono WAVs and exit")
    ap.add_argument("--lang", choices=LANGS, default=None, help="with --file: force the language")
    args = ap.parse_args()

    if args.engine == "parakeet":
        fallback = Ear(args.fallback_model, args.threads, args.beam, args.compute) if args.fallback_model else None
        if args.tinyasr:
            fallback = TinyEar(args.tinyasr, args.threads, fallback)
        ear = ParakeetEar(args.quant or None, args.threads, fallback)
    else:
        ear = Ear(args.model, args.threads, args.beam, args.compute)
    ear.transcribe(b"\x00\x00" * RATE)    # warm-up (1 s of silence)
    if args.file:
        for f in args.file:
            pcm, rate = read_wav(f)
            r = ear.transcribe(pcm, args.lang, rate)
            print("%-40s %5d ms  %4.1f s  %s %s  %s" % (os.path.basename(f), r["ms"], r["audio_ms"] / 1000.0, r["lang"],
                                                       r["lang_prob"], r["text"]))
        return
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(ear))
    name = ("Parakeet v3 %s, fallback Whisper %s" % (args.quant or "full", args.fallback_model or "none")
            if args.engine == "parakeet" else "Whisper %s" % args.model)
    print("Becky ASR on http://%s:%d (%s)" % (args.host, args.port, name), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
