#!/usr/bin/env python3
"""
speech_check.py - checks Becky's Portuguese voice end to end on the tower (Phase 2, speaking; 2026-12-17).

Asks Portuguese questions on /ask_text like the device does, then pulls GET /speech/stream at once and records when
each piece of audio arrives. For each answer it prints:
  answer ms      time to the text answer (as today)
  first audio    time from sending the question to the first speech bytes (lead silence excluded)
  audio s        length of the speech
  prebuffer      the smallest player buffer (ms of audio) that would play the answer without a gap, if playback
                 starts when the first real sound arrives (fixed 2026-12-17: the first version counted from the lead
                 silence, so it showed the first sentence's synthesis time); 0 = the voice is always ahead
and writes each answer as a 16 kHz WAV into --out, to listen to on the laptop.

  ~/wikivenv/bin/python ~/becky-test/speech_check.py --url http://127.0.0.1:8091 [--out ~/becky/runs/speech]
  scp "bottos@192.168.50.100:~/becky/runs/speech/*.wav" C:\\becky\\tts\\speech\\
"""
import argparse
import json
import os
import re
import time
import urllib.request
import wave

RATE = 16000
BPS = RATE * 2

QUESTIONS = [
    "Que horas são?",
    "Que dia é amanhã?",
    "Qual é a capital da Austrália?",
    "Quantos habitantes tem Friedrichsdorf?",           # a number with a thousands point
    "Qual é a altura do Pico da Neblina?",              # a decimal comma
    "Quanto é mil e quatrocentos mais trezentos e vinte?",
    "Quem foi Machado de Assis?",
    "O que tenho na agenda amanhã?",                    # several short sentences
    "Quais são as notícias?",                           # the longest answer
    "Quem é Joaquim Pereira Saltimbanco?",              # "Não sei."
]


# --switch (2026-12-17): the language switch, with English questions as the module's Whisper delivers them
SWITCH_QUESTIONS = [
    "Let's speak Portuguese.",
    "What time is it?",
    "What is the capital of Australia?",
    "How many people live in Friedrichsdorf?",
    "Who was Machado de Assis?",
    "What's on my calendar tomorrow?",
    "What are the news?",
    "Play some bossa nova.",
    "Who is Joaquim Pereira Saltimbanco?",
    "Let's speak English.",
    "What time is it?",
]


def ask_and_listen(base, question, timeout=60):
    t0 = time.time()
    req = urllib.request.Request(base + "/ask_text", data=json.dumps({"question": question}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        answer = r.read().decode("utf-8")
        spoken = r.headers.get("X-Becky-Speech")
        action = r.headers.get("X-Becky-Action")
    t_answer = time.time()
    row = {"question": question, "answer": answer, "answer_ms": int((t_answer - t0) * 1000),
           "speech": spoken, "action": action, "pcm": b"", "arrivals": []}
    if not spoken:
        return row
    with urllib.request.urlopen(base + "/speech/stream", timeout=timeout) as r:
        while True:
            data = r.read1(4096) if hasattr(r, "read1") else r.read(4096)
            if not data:
                break
            row["arrivals"].append((time.time() - t0, len(row["pcm"]), len(data)))
            row["pcm"] += data
    return row


def first_sound(pcm, threshold=300):
    """Byte offset of the first sample louder than threshold (skips the lead silence)."""
    for i in range(0, len(pcm) - 1, 2):
        v = int.from_bytes(pcm[i:i + 2], "little", signed=True)
        if abs(v) > threshold:
            return i
    return None


def needed_prebuffer_ms(arrivals, sound_at):
    """Playback starts when the first real sound arrives (the lead silence is sent at once and does not count);
    byte b is due at start + (b - sound_at)/BPS. The prebuffer must cover the worst lateness of any later piece."""
    later = [(t, off, n) for t, off, n in arrivals if off + n > sound_at]
    if not later:
        return 0
    start = later[0][0]
    worst = 0.0
    for t, offset, _n in later[1:]:
        worst = max(worst, t - (start + (offset - sound_at) / float(BPS)))
    return int(worst * 1000)


def main():
    ap = argparse.ArgumentParser(description="Becky's Portuguese voice: timing and WAVs")
    ap.add_argument("--url", default="http://127.0.0.1:8091")
    ap.add_argument("--out", default="~/becky/runs/speech")
    ap.add_argument("--only", type=int, default=0, help="ask only the first N questions")
    ap.add_argument("--switch", action="store_true",
                    help="test the language switch: 'Let's speak Portuguese.', English questions, 'Let's speak English.'")
    args = ap.parse_args()
    out = os.path.expanduser(args.out)
    os.makedirs(out, exist_ok=True)
    base_qs = SWITCH_QUESTIONS if args.switch else QUESTIONS
    qs = base_qs[:args.only] if args.only else base_qs
    print("%-3s %7s %8s %7s %9s  %s" % ("#", "answer", "1st aud", "audio", "prebuffer", "question -> answer"))
    worst = 0
    for i, q in enumerate(qs, 1):
        row = ask_and_listen(args.url.rstrip("/"), q)
        if not row["speech"]:
            print("%-3d %5d ms %8s %7s %9s  %s -> %s   (NO X-Becky-Speech header: module voice)"
                  % (i, row["answer_ms"], "-", "-", "-", q, row["answer"]))
            continue
        pcm = row["pcm"]
        snd = first_sound(pcm)
        t_first = None
        if snd is not None:
            t_first = next(t for t, off, n in row["arrivals"] if off + n > snd)
        pre = needed_prebuffer_ms(row["arrivals"], snd or 0)
        worst = max(worst, pre)
        name = ("sw%02d_%s.wav" if args.switch else "%02d_%s.wav") % (i, re.sub(r"[^a-z0-9]+", "_", q.lower())[:30].strip("_"))
        with wave.open(os.path.join(out, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        print("%-3d %5d ms %5s ms %5.1f s %6d ms  %s -> %s%s"
              % (i, row["answer_ms"], "%d" % (t_first * 1000) if t_first else "-", len(pcm) / float(BPS), pre, q,
                 row["answer"][:90], "  [action %s]" % row["action"] if row["action"] else ""))
    print("\nworst prebuffer needed: %d ms;  WAVs in %s" % (worst, out))


if __name__ == "__main__":
    main()
