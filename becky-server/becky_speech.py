#!/usr/bin/env python3
"""
becky_speech.py - Becky's own voice (Phase 2, speaking; Portuguese 2026-12-17, English 2026-12-20).

One TTS service per language: Portuguese = Kitsune "emilia" (127.0.0.1:8093), English = Kokoro "bf_isabella"
(127.0.0.1:8095), both becky_tts.py. start(text, lang) picks the service; the device sees no difference.

The brain server answers a Portuguese question on /ask_text as before (plain text, for the caption) and adds the
header "X-Becky-Speech: pt". At that moment Speech.start() begins synthesising the answer, sentence by sentence,
through the local TTS service (becky_tts.py, Kitsune-TTS voice "emilia", 127.0.0.1:8093). The device then opens
GET /speech/stream and receives raw 16 kHz mono 16-bit PCM (the same format as /radio/stream) while the later
sentences are still being made, so she starts speaking after the first sentence, not after the whole answer.

Only one answer is kept: a new start() cancels the previous one. A job that nobody streams is dropped after
max_age_s. Standard library only (the server's Python does not need torch); the TTS service runs in its own venv.
"""
import json
import queue
import re
import sys
import threading
import time
import urllib.request

SAMPLE_RATE = 16000          # what the device's player expects (the radio format)
BYTES_PER_SEC = SAMPLE_RATE * 2


# Socket send buffer for /speech/stream (bytes; Linux doubles it). It caps how much unacknowledged audio the tower keeps
# in flight to the device, so a Wi-Fi hiccup cannot pile up more packets than the device has buffers for.
SEND_BUFFER = 4096


def tcp_retransmits():
    """The kernel's total count of resent TCP segments (Linux /proc/net/snmp), or None. Read before and after a
    stream: a rise means packets to the device were lost (2026-12-17: 5-10 s stalls on the CoreS3)."""
    try:
        with open("/proc/net/snmp") as f:
            rows = [l.split() for l in f if l.startswith("Tcp:")]
        return int(rows[1][rows[0].index("RetransSegs")])
    except Exception:
        return None


def _silence(ms):
    return b"\x00\x00" * (SAMPLE_RATE * ms // 1000)


def split_chunks(text, max_chars=160, first_max=60, first_min=15):
    """Sentences to synthesise one at a time. A sentence longer than max_chars is cut once more at a comma near its
    middle (each request stays short). The FIRST piece decides when she starts talking, so a first sentence longer
    than first_max is cut at its earliest comma that leaves first_min characters on both sides ("Segundo a Wikipédia,"
    | "em junho de 2026, ..."); the 150 ms gap falls where the comma pause is anyway. Numbers like 97.956 or 2.995,3
    have no space after the point or comma, so they are never cut."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    # No cut after a few common abbreviations ("Dr. Smith", "St. Louis", "U.S. Army", "Sr. Silva", "etc."); an
    # abbreviation that really ends a sentence then stays joined to the next one, which only costs the 150 ms gap.
    protected = re.sub(r"\b(Mr|Mrs|Ms|Dr|St|Sr|Sra|Jr|Prof|vs|etc|U\.S|U\.K|e\.g|i\.e)\.(?=\s)", lambda m: m.group(0)[:-1] + "\u0000", text)
    parts = [p.strip().replace("\u0000", ".") for p in re.split(r"(?<=[.!?…])\s+", protected) if p.strip()]
    out = []
    for p in parts:
        while len(p) > max_chars:
            commas = [m.end() for m in re.finditer(r",\s", p)]
            if not commas:
                break
            mid = len(p) / 2.0
            cut = min(commas, key=lambda c: abs(c - mid))
            if cut < 20 or len(p) - cut < 20:
                break
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        out.append(p)
    if out and len(out[0]) > first_max:
        head = out[0]
        for m in re.finditer(r",\s", head):
            if m.end() >= first_min and len(head) - m.end() >= first_min:
                out[0:1] = [head[:m.end()].strip(), head[m.end():].strip()]
                break
    return out


class SpeechJob:
    def __init__(self, job_id, text, chunks, lang="pt"):
        self.id = job_id
        self.lang = lang
        self.text = text
        self.chunks = chunks
        self.t0 = time.time()
        self.q = queue.Queue()           # PCM bytes per chunk, then None
        self.cancel = threading.Event()
        self.streamed = False
        self.synth_ms = []               # time each chunk took to make
        self.audio_ms = 0
        self.first_ready_ms = None       # from start() to the first chunk being ready
        self.error = None


class Speech:
    """url: the Portuguese TTS service (http://127.0.0.1:8093); urls: more languages, e.g. {"en": "http://127.0.0.1:8095"}.
    An empty url leaves that language out. synth: optional function text -> PCM bytes (tests; used for every language)."""

    def __init__(self, url="http://127.0.0.1:8093", synth=None, timeout=20.0, gap_ms=150, lead_ms=60,
                 max_age_s=60.0, health_ttl_s=10.0, log=None, pace=2.0, burst_ms=100, piece_bytes=1024, urls=None):
        self.url = (url or "").rstrip("/")
        self.urls = {k: (v or "").rstrip("/") for k, v in dict({"pt": url}, **(urls or {})).items() if v}
        self._test_synth = synth
        self.synth = synth or self._http_synth
        self.timeout = timeout           # longest wait for one sentence
        self.gap_ms = gap_ms             # silence between sentences
        self.lead_ms = lead_ms           # silence before the first sentence (the codec switching on)
        self.max_age_s = max_age_s
        self.health_ttl_s = health_ttl_s
        # Pacing (2026-12-17): the CoreS3 has few Wi-Fi receive buffers; a whole sentence sent at LAN speed lost packets
        # and TCP's growing resend delays stalled her for 5-10 s. So the audio goes out in small pieces at 'pace' x real
        # time (like the radio), after a first burst_ms. 0 = no pacing. Second try (2026-12-17 evening): the first version
        # opened with 500 ms (16 KB, about 11 packets) at once, more than the CoreS3's 6+3 Wi-Fi receive buffers (in its
        # internal RAM, about 17 KB free while the player runs): short answers still stalled 10 s with 20 resends. Now
        # 100 ms and 1 KB pieces (under one packet); the server also shrinks the socket's send buffer (SEND_BUFFER).
        self.pace = pace
        self.burst_ms = burst_ms
        self.piece_bytes = piece_bytes
        self.log = log or (lambda m: print("[speech] %s" % m, file=sys.stderr))
        self._lock = threading.Lock()
        self._job = None
        self._next_id = 1
        self._health = {}                # lang -> (checked at, ok)

    # -- the TTS service ------------------------------------------------------------------------------------
    def _http_synth(self, text, lang="pt"):
        body = json.dumps({"text": text}).encode("utf-8")
        req = urllib.request.Request(self.urls[lang] + "/synth", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read()

    def has(self, lang):
        """True if a TTS service is configured for this language (with a test synth: Portuguese only, unless urls)."""
        return lang in self.urls

    def available(self, lang="pt"):
        """True if that language's TTS service answered /health recently (cached, so /ask_text is not slowed down)."""
        if not self.has(lang):
            return False
        checked, ok = self._health.get(lang, (0.0, False))
        if time.time() - checked < self.health_ttl_s:
            return ok
        if self._test_synth is not None:
            ok = True                    # a test synth function is always there
        else:
            try:
                with urllib.request.urlopen(self.urls[lang] + "/health", timeout=0.5) as r:
                    ok = r.status == 200
            except Exception:
                ok = False
            if not ok:
                self.log("TTS service for %s at %s not reachable - those answers go to the module's voice"
                         % (lang, self.urls[lang]))
        self._health[lang] = (time.time(), ok)
        return ok

    # -- jobs ----------------------------------------------------------------------------------------------
    def start(self, text, lang="pt"):
        """Begin making the audio for this answer in that language's voice; cancels the one before (whatever its
        language). Returns the job, or None if empty."""
        chunks = split_chunks(text)
        if not chunks:
            return None
        with self._lock:
            if self._job is not None:
                self._job.cancel.set()
            job = SpeechJob(self._next_id, text, chunks, lang)
            self._next_id += 1
            self._job = job
        threading.Thread(target=self._work, args=(job,), daemon=True).start()
        return job

    def _work(self, job):
        try:
            for chunk in job.chunks:
                if job.cancel.is_set():
                    break
                t = time.time()
                pcm = self._test_synth(chunk) if self._test_synth is not None else self._http_synth(chunk, job.lang)
                job.synth_ms.append(int((time.time() - t) * 1000))
                if len(pcm) % 2:
                    pcm = pcm[:-1]
                job.audio_ms += len(pcm) * 1000 // BYTES_PER_SEC
                if job.first_ready_ms is None:
                    job.first_ready_ms = int((time.time() - job.t0) * 1000)
                job.q.put(pcm)
        except Exception as exc:
            job.error = "%s: %s" % (type(exc).__name__, exc)
            self.log("job %d: synthesis failed after %d of %d sentences: %s"
                     % (job.id, len(job.synth_ms), len(job.chunks), job.error))
        finally:
            job.q.put(None)
        if not job.cancel.is_set() and job.synth_ms:
            total = sum(job.synth_ms)
            self.log("job %d (%s): %d sentences, %.1f s of audio made in %.1f s (%.1fx real time), first ready after %d ms"
                     % (job.id, job.lang, len(job.synth_ms), job.audio_ms / 1000.0, total / 1000.0,
                        job.audio_ms / max(total, 1), job.first_ready_ms or 0))

    def take(self):
        """The current job for one stream (each job is streamed once), or None."""
        with self._lock:
            job = self._job
            if job is None or job.streamed or job.cancel.is_set():
                return None
            if time.time() - job.t0 > self.max_age_s:
                job.cancel.set()
                self._job = None
                return None
            job.streamed = True
            return job

    def stream(self, job, write):
        """Writes the job's PCM as each sentence becomes ready. Returns the number of audio bytes written.
        If the listener goes away (touch on the device), the rest of the job is cancelled."""
        t_open = time.time()
        retrans0 = tcp_retransmits()
        sent = 0
        out = [0]                        # all bytes written, silence included (for the pacing)
        first = True

        def paced(data):
            for i in range(0, len(data), self.piece_bytes or len(data) or 1):
                piece = data[i:i + (self.piece_bytes or len(data))]
                if self.pace > 0:
                    allowed = (time.time() - t_open) * BYTES_PER_SEC * self.pace + BYTES_PER_SEC * self.burst_ms / 1000.0
                    ahead = out[0] - allowed
                    if ahead > 0:
                        time.sleep(ahead / (BYTES_PER_SEC * self.pace))
                write(piece)
                out[0] += len(piece)
        try:
            paced(_silence(self.lead_ms))
            while True:
                try:
                    pcm = job.q.get(timeout=self.timeout)
                except queue.Empty:
                    self.log("job %d: no audio for %.0f s - ending the stream" % (job.id, self.timeout))
                    break
                if pcm is None:
                    break
                if not first:
                    paced(_silence(self.gap_ms))
                paced(pcm)
                sent += len(pcm)
                first = False
        except (BrokenPipeError, ConnectionResetError, OSError):
            job.cancel.set()
            self.log("job %d: the device stopped listening" % job.id)
        retrans1 = tcp_retransmits()
        self.log("job %d streamed: %.1f s of speech in %.1f s (stream opened %d ms after the answer, paced %.1fx, "
                 "TCP resends on the tower during it: %s)"
                 % (job.id, sent / float(BYTES_PER_SEC), time.time() - t_open, int((t_open - job.t0) * 1000), self.pace,
                    (retrans1 - retrans0) if retrans0 is not None and retrans1 is not None else "?"))
        return sent
