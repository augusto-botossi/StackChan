#!/usr/bin/env python3
"""
asr_check.py - checks the tower's ears (Phase 2, hearing; 2026-12-17) from the tower itself.

  # synthetic test clips of the 30 phase-0 sentences: Portuguese from the Emilia voice service (8093), English from
  # espeak-ng (robotic, a pipeline check only; real tests come from Becky's microphone, saved in ~/becky/clips)
  ~/wikivenv/bin/python ~/becky-test/asr_check.py --make-tests ~/becky/runs/asr_tests

  # send files to POST /ask_audio (any format ffmpeg reads: WAV, phone .m4a, ...) and print what was heard
  ~/wikivenv/bin/python ~/becky-test/asr_check.py --url http://127.0.0.1:8091 ~/becky/runs/asr_tests/*.wav

  # only the ASR service, no answer
  ~/wikivenv/bin/python ~/becky-test/asr_check.py --direct http://127.0.0.1:8094 ~/becky/runs/asr_tests/*.wav
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

RATE = 16000

# The 30 sentences of becky-asr-phase0-2026-12-15.md (expected text, language)
SENTENCES = [
    ("What time is it?", "en"), ("How is the air in here?", "en"), ("Who is the mayor of Recklinghausen?", "en"),
    ("How many people live in Bad Schandau?", "en"), ("Who was Michelangelo?", "en"), ("Who was Maya Angelou?", "en"),
    ("How high is Pico da Neblina?", "en"), ("Play some bossa nova.", "en"), ("Play some rock, please.", "en"),
    ("What is the capital of Paraguay?", "en"), ("What is twenty-seven times fourteen?", "en"),
    ("When was Johann Wolfgang von Goethe born?", "en"), ("Who wrote One Hundred Years of Solitude?", "en"),
    ("What's on my calendar tomorrow?", "en"),
    ("Que horas são?", "pt"), ("Qual é a capital da Austrália?", "pt"), ("Quantos habitantes tem o Rio de Janeiro?", "pt"),
    ("Quem foi Machado de Assis?", "pt"), ("Toca uma bossa nova, por favor.", "pt"),
    ("Quanto é mil e quatrocentos mais trezentos e vinte?", "pt"), ("Em que ano o Brasil ficou independente?", "pt"),
    ("Qual é a altura do Pico da Neblina?", "pt"), ("Como está o ar aqui dentro?", "pt"),
    ("Quem foi William Shakespeare?", "pt"), ("Quem é o prefeito de Recklinghausen?", "pt"),
    ("Toca uma música do Queen.", "pt"), ("Quando nasceu Albert Einstein?", "pt"),
    ("Let's speak Portuguese.", "en"), ("Vamos falar inglês.", "pt"), ("Stop.", "en"),
]


def to_pcm(path):
    """Any audio file -> 16 kHz mono 16-bit PCM bytes (WAVs already in that format are read directly)."""
    try:
        with wave.open(path, "rb") as w:
            if w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2:
                return w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        pass
    return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ar", str(RATE), "-ac", "1", "-f", "s16le", "-"],
                          check=True, capture_output=True).stdout


def write_wav(path, pcm):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


def make_tests(out, tts_url):
    os.makedirs(out, exist_ok=True)
    for i, (text, lang) in enumerate(SENTENCES, 1):
        path = os.path.join(out, "%02d_%s.wav" % (i, lang))
        if lang == "pt":
            req = urllib.request.Request(tts_url.rstrip("/") + "/synth", data=json.dumps({"text": text}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                pcm = r.read()
        else:
            tmp = path + ".espeak.wav"
            subprocess.run(["espeak-ng", "-v", "en-us", "-s", "150", "-w", tmp, text], check=True)
            pcm = to_pcm(tmp)
            os.remove(tmp)
        silence = b"\x00\x00" * (RATE // 4)         # 250 ms before and after, like a real recording
        write_wav(path, silence + pcm + silence)
        print("%s  %s" % (path, text))
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8") as f:
        json.dump({"%02d_%s.wav" % (i, l): t for i, (t, l) in enumerate(SENTENCES, 1)}, f, ensure_ascii=False, indent=1)


def words(t):
    return re.findall(r"\w+", (t or "").lower())


def wer(ref, hyp):
    """Word error rate (edit distance over words / reference words)."""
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
    ap = argparse.ArgumentParser(description="Check the tower's ears")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--url", default="http://127.0.0.1:8091", help="becky_server with --asr-url (POST /ask_audio)")
    ap.add_argument("--direct", default="", help="the ASR service itself (POST /transcribe), e.g. http://127.0.0.1:8094")
    ap.add_argument("--make-tests", default="", metavar="DIR", help="write the 30 synthetic test clips into DIR and exit")
    ap.add_argument("--tts", default="http://127.0.0.1:8093", help="with --make-tests: the Emilia voice service")
    args = ap.parse_args()
    if args.make_tests:
        make_tests(os.path.expanduser(args.make_tests), args.tts)
        return
    expected = {}
    for f in args.files:
        e = os.path.join(os.path.dirname(f), "expected.json")
        if os.path.exists(e) and not expected:
            with open(e, encoding="utf-8") as fh:
                expected = json.load(fh)
    total_w, n_w = 0.0, 0
    for f in args.files:
        pcm = to_pcm(f)
        t0 = time.time()
        if args.direct:
            req = urllib.request.Request(args.direct.rstrip("/") + "/transcribe", data=pcm)
            with urllib.request.urlopen(req, timeout=60) as r:
                res = json.loads(r.read().decode("utf-8"))
            heard, lang, answer = res.get("text", ""), res.get("lang"), ""
            asr_ms = res.get("ms")
        else:
            req = urllib.request.Request(args.url.rstrip("/") + "/ask_audio", data=pcm)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    answer = r.read().decode("utf-8")
                    heard = urllib.parse.unquote(r.headers.get("X-Becky-Heard") or "")
                    lang = r.headers.get("X-Becky-Heard-Lang")
            except urllib.error.HTTPError as exc:
                heard, lang, answer = "", None, "HTTP %d" % exc.code
            asr_ms = None
        ms = int((time.time() - t0) * 1000)
        name = os.path.basename(f)
        ref = expected.get(name)
        w = ""
        if ref is not None:
            e = wer(ref, heard)
            total_w += e
            n_w += 1
            w = "%3.0f%%" % (e * 100)
        print("%-12s %4s %5.1f s %5d ms%s  %-4s %-45s %s" % (name, w, len(pcm) / (RATE * 2.0), ms,
                                                           (" (asr %d)" % asr_ms) if asr_ms is not None else "",
                                                           lang or "-", heard[:45], answer[:60]))
    if n_w:
        print("\nmean word error rate: %.1f%% over %d clips" % (100 * total_w / n_w, n_w))


if __name__ == "__main__":
    main()
