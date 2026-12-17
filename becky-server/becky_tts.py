#!/usr/bin/env python3
"""
becky_tts.py - Becky's Portuguese voice as a small local service (Phase 2, speaking; 2026-12-17).

Kitsune-TTS, voice "emilia" (the user's choice on 2026-12-15: closest to the cheerful factory voice). Runs in the
Kitsune venv, keeps the model loaded and makes one sentence at a time for becky_server.py (becky_speech.Speech).

  POST /synth   {"text": "Olá!", "speaker": "emilia"}  ->  16 kHz mono 16-bit little-endian PCM
                headers X-Audio-Ms (length of the audio), X-Synth-Ms (time it took)
  GET  /health  ->  {"ok": true, "speaker": "emilia", ...}

Kitsune makes 22,050 Hz audio; it is trimmed (leading/trailing silence), scaled by --gain with a peak limit, and
resampled to 16 kHz (the device's player format, same as /radio/stream).

Run on the tower:
  ~/tts/kitsune/venv/bin/python ~/becky/becky_tts.py                 (service on 127.0.0.1:8093)
  ~/tts/kitsune/venv/bin/python ~/becky/becky_tts.py --say "Olá, eu sou a Becky." --out /tmp/olá.wav   (one file, no service)
"""
import argparse
import json
import math
import os
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUT_RATE = 16000


def trim_silence(a, rate, threshold=0.01, keep_ms=40):
    """Cuts quiet audio at both ends, keeping keep_ms (so the first syllable is not clipped)."""
    import numpy as np
    loud = np.flatnonzero(np.abs(a) > threshold)
    if loud.size == 0:
        return a[:0]
    keep = int(rate * keep_ms / 1000)
    return a[max(0, loud[0] - keep): min(len(a), loud[-1] + keep + 1)]


def to_pcm16(a, rate, gain=1.0, peak=0.95):
    """float audio at 'rate' -> 16 kHz int16 bytes."""
    import numpy as np
    from scipy.signal import resample_poly
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    a = trim_silence(a, rate)
    if a.size == 0:
        return b""
    if rate != OUT_RATE:
        g = math.gcd(int(rate), OUT_RATE)
        a = resample_poly(a, OUT_RATE // g, int(rate) // g).astype(np.float32)
    a = a * gain
    top = float(np.max(np.abs(a))) if a.size else 0.0
    if top > peak:
        a = a * (peak / top)
    return (np.clip(a, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


def prepare(text):
    """Small clean-ups before synthesis: quotation marks are not read, spaces collapsed."""
    for q in ('"', "“", "”", "«", "»"):
        text = text.replace(q, "")
    return " ".join(text.split())


class Voice:
    def __init__(self, home, speaker="emilia", threads=4, gain=1.0):
        import torch
        torch.set_num_threads(threads)
        sys.path.insert(0, os.path.join(home, "Kitsune-TTS"))
        from kitsune.api import KitsuneSynthesizer
        t = time.time()
        self.s = KitsuneSynthesizer(checkpoint=os.path.join(home, "model", "latest_model_fp16.pth"),
                                    device="cpu", fast_cpu=True)
        self.speaker = speaker
        self.gain = gain
        self.rate = int(self.s.sample_rate)
        self.lock = threading.Lock()     # one sentence at a time
        speakers = self.s.list_speakers()
        if speaker not in speakers:
            raise SystemExit("speaker %r not in %s" % (speaker, speakers))
        print("Kitsune loaded in %.1f s: %d Hz, speakers %s, using %r, %d threads"
              % (time.time() - t, self.rate, speakers, speaker, threads), flush=True)

    def synth(self, text, speaker=None):
        """-> (pcm16 bytes at 16 kHz, synth ms)"""
        text = prepare(text)
        if not text:
            return b"", 0
        with self.lock:
            t = time.time()
            a = self.s.synthesize(text, speaker=speaker or self.speaker)
            ms = int((time.time() - t) * 1000)
        return to_pcm16(a, self.rate, self.gain), ms


def make_handler(voice):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BeckyTTS/0.1"

        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                self._send(200, json.dumps({"ok": True, "speaker": voice.speaker, "rate_in": voice.rate,
                                            "rate_out": OUT_RATE, "gain": voice.gain}))
            else:
                self._send(404, json.dumps({"error": "use POST /synth or GET /health"}))

        def do_POST(self):
            if self.path.split("?")[0] != "/synth":
                self._send(404, json.dumps({"error": "use POST /synth"}))
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
                text = str(payload.get("text", ""))
            except Exception:
                self._send(400, json.dumps({"error": "body must be JSON with a text"}))
                return
            try:
                pcm, ms = voice.synth(text, payload.get("speaker"))
            except Exception as exc:
                print("[tts] failed on %r: %s: %s" % (text, type(exc).__name__, exc), file=sys.stderr, flush=True)
                self._send(500, json.dumps({"error": "%s: %s" % (type(exc).__name__, exc)}))
                return
            audio_ms = len(pcm) * 1000 // (OUT_RATE * 2)
            print("[tts] %d ms for %.1f s (%.1fx): %s" % (ms, audio_ms / 1000.0, audio_ms / max(ms, 1), text[:80]),
                  file=sys.stderr, flush=True)
            self._send(200, pcm, "application/octet-stream", {"X-Audio-Ms": str(audio_ms), "X-Synth-Ms": str(ms)})

        def log_message(self, fmt, *args):
            pass                         # the [tts] lines above are enough

    return Handler


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(OUT_RATE)
        w.writeframes(pcm)


def main():
    ap = argparse.ArgumentParser(description="Becky's Portuguese voice (Kitsune-TTS) as a local service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8093)
    ap.add_argument("--home", default="~/tts/kitsune", help="folder with Kitsune-TTS/ and model/ (tts_setup.sh)")
    ap.add_argument("--speaker", default="emilia", help="emilia (default), frieren, violet, zerotwo, hiro")
    ap.add_argument("--threads", type=int, default=4, help="CPU threads for torch (the voice test used 4)")
    ap.add_argument("--gain", type=float, default=1.0, help="volume factor before the peak limit")
    ap.add_argument("--say", default="", help="make one file and exit (no service)")
    ap.add_argument("--out", default="becky_tts_say.wav", help="with --say: the WAV to write (16 kHz)")
    args = ap.parse_args()

    voice = Voice(os.path.expanduser(args.home), args.speaker, args.threads, args.gain)
    pcm, ms = voice.synth("Olá.")        # warm-up (the first call is slower)
    print("warm-up: %d ms" % ms, flush=True)
    if args.say:
        pcm, ms = voice.synth(args.say)
        write_wav(args.out, pcm)
        secs = len(pcm) / (OUT_RATE * 2.0)
        print("%s: %.1f s of audio in %d ms (%.1fx real time)" % (args.out, secs, ms, secs * 1000 / max(ms, 1)))
        return
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(voice))
    print("Becky TTS on http://%s:%d (speaker %s)" % (args.host, args.port, args.speaker), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
