#!/usr/bin/env python3
"""
becky_hearing.py - the brain server's side of Becky's ears (Phase 2, hearing; 2026-12-17).

POST /ask_audio on becky_server.py receives the question as raw 16 kHz mono 16-bit PCM from the StackChan (recorded
with the CoreS3 microphones). Hearing.transcribe() asks the ASR service (becky_asr.py, 127.0.0.1:8094) for the words;
clean_heard() drops Whisper's well-known non-speech output; save_clip() keeps every recording as a WAV with a line in
clips/index.jsonl (what the tower heard, what the module's Whisper heard, the answer), so the recognition models can be
compared later on Becky's own microphone and the user's own questions.

Standard library only.
"""
import datetime
import json
import os
import re
import time
import urllib.request
import wave

RATE = 16000

# Whisper writes these for noise, music or silence (seen on the module: "[Music]", "(crying) (crying)",
# "[SIDE CONVERSATION]"); the Portuguese ones are the usual subtitle credits it learned from video.
_NON_SPEECH = re.compile(r"^[\s.,!?…-]*(?:[\[(][^\])]*[\])][\s.,!?…-]*)+$")
_CREDITS = re.compile(r"(?:legendas? (?:pela|por)|amara\.org|inscreva-se|obrigad[oa] por assistir|"
                      r"subtitles by|thanks? for watching|please subscribe)", re.I)


def foreign_script(text):
    """True if the text has letters outside the Latin script (English and Portuguese only use Latin letters, accents
    included). 2026-12-20: Parakeet v3 picks its language itself and wrote "Play some jazz" as "Плей сам яз."."""
    import unicodedata
    for ch in text or "":
        if ch.isalpha() and not unicodedata.name(ch, "").startswith("LATIN"):
            return True
    return False


def clean_heard(text):
    """The transcript, or "" if it is only noise tags, subtitle credits or punctuation."""
    t = (text or "").strip()
    if not t or _NON_SPEECH.match(t) or _CREDITS.search(t):
        return ""
    if not re.search(r"\w", t):
        return ""
    return t


class Hearing:
    def __init__(self, url="http://127.0.0.1:8094", timeout=20.0, clips_dir=None, health_ttl_s=10.0):
        self.url = (url or "").rstrip("/")
        self.timeout = timeout
        self.clips_dir = os.path.expanduser(clips_dir) if clips_dir else None
        self.health_ttl_s = health_ttl_s
        self._health = (0.0, False)

    def available(self):
        checked, ok = self._health
        if time.time() - checked < self.health_ttl_s:
            return ok
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=0.5) as r:
                ok = r.status == 200
        except Exception:
            ok = False
        self._health = (time.time(), ok)
        return ok

    def transcribe(self, pcm, lang=None, rate=RATE):
        """-> dict from becky_asr.py ({"text", "lang", "lang_prob", "ms", ...}); raises on network errors.
        rate: the PCM's sample rate (the StackChan sends 24 kHz; the ASR service resamples)."""
        params = []
        if lang:
            params.append("lang=" + lang)
        if rate != RATE:
            params.append("rate=%d" % rate)
        url = self.url + "/transcribe" + ("?" + "&".join(params) if params else "")
        req = urllib.request.Request(url, data=pcm, headers={"Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def save_clip(self, pcm, meta, rate=RATE):
        """Writes clips/<date>/<time>_<lang>.wav and a line in clips/index.jsonl. Returns the WAV path or None."""
        if not self.clips_dir:
            return None
        now = datetime.datetime.now()
        day = os.path.join(self.clips_dir, now.strftime("%Y-%m-%d"))
        os.makedirs(day, exist_ok=True)
        name = "%s_%s.wav" % (now.strftime("%H%M%S_%f")[:-3], meta.get("lang") or "xx")
        path = os.path.join(day, name)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        line = dict(meta, file=os.path.relpath(path, self.clips_dir), time=now.strftime("%Y-%m-%d %H:%M:%S"),
                    audio_ms=len(pcm) * 1000 // (rate * 2), rate=rate)
        with open(os.path.join(self.clips_dir, "index.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return path
