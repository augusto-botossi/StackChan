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
import socket
import struct
import sys
import threading
import time
import urllib.request

SAMPLE_RATE = 16000          # what the device's player expects (the radio format)
BYTES_PER_SEC = SAMPLE_RATE * 2


# Socket send buffer for /speech/stream (bytes; Linux doubles it). It caps how much unacknowledged audio the tower keeps
# in flight to the device, so a Wi-Fi hiccup cannot pile up more packets than the device has buffers for.
SEND_BUFFER = 4096


def quick_resend(sock):
    """Try a lost packet again soon (2026-12-29). By itself the kernel doubles the wait after every try (0.3 s, 0.6, 1.2,
    2.5, 5 ...), so a short Wi-Fi outage became a gap of ten seconds and more in the middle of a sentence. For this ONE
    connection: the first six tries come evenly spaced, and later waits stay at a second. No system setting is touched.
    An older kernel without one of the options keeps its own way."""
    for option, value in ((getattr(socket, "TCP_THIN_LINEAR_TIMEOUTS", 16), 1), (44, 1000)):       # 44 = TCP_RTO_MAX_MS
        try:
            sock.setsockopt(socket.IPPROTO_TCP, option, value)
        except OSError:
            pass


def tcp_retransmits():
    """The kernel's total count of resent TCP segments (Linux /proc/net/snmp), or None. Read before and after a
    stream: a rise means packets to the device were lost (2026-12-17: 5-10 s stalls on the CoreS3)."""
    try:
        with open("/proc/net/snmp") as f:
            rows = [l.split() for l in f if l.startswith("Tcp:")]
        return int(rows[1][rows[0].index("RetransSegs")])
    except Exception:
        return None


class TcpWatch:
    """What the kernel saw on one connection while a piece waited for the network (2026-12-29: gaps of 10 and 20 s with a good
    signal and no Wi-Fi loss in the router's log). A thread reads TCP_INFO five times a second; it changes nothing.
      0 packets back   nothing came through from the robot at all: radio, or the robot's Wi-Fi stopped
      packets back, little accepted   the robot answers but loses most of what it gets: a bad channel, or no buffers free
      window 0         the robot's program did not read: its download code or its sound buffer"""
    STEP_S = 0.2
    # name: (offset, format) in struct tcp_info of linux/tcp.h; the kernel only ever adds fields at the end
    FIELDS = {"silent_ms": (56, "=I"), "rtt_us": (68, "=I"), "resends": (100, "=I"), "accepted": (120, "=Q"),
              "back": (140, "=I"), "window": (228, "=I")}

    def __init__(self, sock):
        self.sock, self.lock, self.since, self.samples, self.best = sock, threading.Lock(), None, [], None
        self.stop = threading.Event()
        self.first = self.read()
        self.thread = None
        if self.first is not None:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def read(self):
        try:
            raw = self.sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256)
            return {k: struct.unpack_from(f, raw, o)[0] for k, (o, f) in self.FIELDS.items()}
        except (OSError, struct.error, AttributeError, ValueError):
            return None                  # another system, an older kernel or a closed connection: no details

    def _run(self):
        while not self.stop.wait(self.STEP_S):
            with self.lock:
                if self.since is not None:
                    now = self.read()
                    if now:
                        self.samples.append(now)

    def begin(self):
        with self.lock:
            self.since, self.samples = time.time(), []

    def end(self):
        with self.lock:
            took, self.since = time.time() - self.since, None
            if len(self.samples) > 1 and took > (self.best[0] if self.best else 0.0):
                self.best = (took, self.samples)
            self.samples = []

    def close(self):
        """Stops the thread. Returns the text for the log line, or ""."""
        self.stop.set()
        if self.thread is None:
            return ""
        self.thread.join(2.0)
        last = self.read()
        text = ", resends on this connection: %d" % (last["resends"] - self.first["resends"]) if last else ""
        if self.best and self.best[0] >= 1.0:
            a, b = self.best[1][0], self.best[1][-1]
            text += ("; in the longest wait: %d resends, %d packets back from the robot, %d bytes accepted, its window %d to %d "
                     "bytes, longest silence %.1f s" % (
                         b["resends"] - a["resends"], b["back"] - a["back"], b["accepted"] - a["accepted"],
                         min(s["window"] for s in self.best[1]), max(s["window"] for s in self.best[1]),
                         max(s["silent_ms"] for s in self.best[1]) / 1000.0))
        return text


class _Line:
    """The connection that an answer goes out on, and how much of the answer (its first pos bytes) went into it. After a Wi-Fi
    loss the robot has a new one: its old connection cannot live on, the robot gives up its address for a moment."""

    def __init__(self, write, sock=None, pos=0, resumed=False):
        self.write, self.sock, self.pos, self.resumed = write, sock, pos, resumed
        self.watch = TcpWatch(sock) if sock is not None else None

    def send(self, record, piece_bytes):
        """Everything of record that has not gone out yet; more than one piece only after a reconnect, then not in one burst."""
        while self.pos < len(record):
            piece = bytes(record[self.pos:self.pos + (piece_bytes if self.resumed and piece_bytes else len(record))])
            if self.watch:
                self.watch.begin()
            try:
                self.write(piece)
            finally:
                if self.watch:
                    self.watch.end()
            self.pos += len(piece)
            if self.pos < len(record):
                time.sleep(0.01)

    def close(self):
        """Ends a connection that has been replaced: a send that waits on it stops at once."""
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _silence(ms):
    return b"\x00\x00" * (SAMPLE_RATE * ms // 1000)


def split_chunks(text, max_chars=160, first_max=60, first_min=15):
    """Sentences to synthesise one at a time. A sentence longer than max_chars is cut once more at a comma near its
    middle (each request stays short). The FIRST piece decides when she starts talking, so a first sentence longer
    than first_max is cut at its earliest comma that leaves first_min characters on both sides ("Segundo a Wikipédia,"
    | "em junho de 2026, ..."); the 150 ms gap falls where the comma pause is anyway. Numbers like 98.765 or 2.995,3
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
    elif len(out) > 1 and len(out[0]) < first_min and len(out[1]) > first_max:
        # "Sim." is over before a long second sentence is made: up to a second of silence (2026-12-29). Its first part
        # is ready sooner.
        head = out[1]
        for m in re.finditer(r",\s", head):
            if m.end() >= first_min and len(head) - m.end() >= first_min:
                out[1:2] = [head[:m.end()].strip(), head[m.end():].strip()]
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
        self.lead = list(chunks)         # start_open(): the sentences said before the wait
        self.open = False                # start_open(): more text follows later (finish)
        self.more = queue.Queue()        # the later text, or None
        self.record = bytearray()        # all that was sent, for a robot that comes back after a Wi-Fi loss
        self.cond = threading.Condition()     # guards line and finished
        self.line = None                 # the _Line it goes out on
        self.finished = False            # stream() is over


class Speech:
    """url: the Portuguese TTS service (http://127.0.0.1:8093); urls: more languages, e.g. {"en": "http://127.0.0.1:8095"}.
    An empty url leaves that language out. synth: optional function text -> PCM bytes (tests; used for every language)."""

    def __init__(self, url="http://127.0.0.1:8093", synth=None, timeout=20.0, gap_ms=150, lead_ms=60,
                 max_age_s=60.0, health_ttl_s=10.0, log=None, pace=2.0, burst_ms=100, piece_bytes=1024, urls=None,
                 filler=None, filler_every_s=4.0, open_timeout_s=0):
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
        self.filler = filler             # a soft sound (PCM bytes) while an open answer is awaited, or None (silence)
        self.filler_every_s = filler_every_s
        self.open_timeout_s = open_timeout_s     # longest wait for finish(); 0 = as long as it takes
        self._ready_made = {}            # (text, lang) -> PCM of the phrases given to prepare()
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
    def prepare(self, phrases):
        """Makes the audio of fixed phrases [(text, lang), ...] in the background, once, so they start without delay. A
        voice service that is not up yet is tried again for five minutes; until then the phrase is made when needed."""
        def work():
            left = [p for p in phrases if self.has(p[1])]
            for _ in range(30):
                for p in list(left):
                    try:
                        self._ready_made[p] = self.synth(*(p[:1] if self._test_synth is not None else p))
                        left.remove(p)
                    except Exception:  # noqa - not up yet
                        pass
                if not left:
                    return
                time.sleep(10)
        threading.Thread(target=work, daemon=True).start()

    def start_open(self, text, lang="pt"):
        """Like start(), but the audio stays open after this text: finish(job, answer) adds the rest later. The device
        plays one stream: "Let me think about that." ... a soft sound now and then ... the answer."""
        return self.start(text, lang, open_=True)

    def finish(self, job, text):
        """The rest of an open job (None or empty: nothing more to say)."""
        job.more.put(text)

    def start(self, text, lang="pt", open_=False):
        """Begin making the audio for this answer in that language's voice; cancels the one before (whatever its
        language). Returns the job, or None if empty."""
        chunks = split_chunks(text)
        if not chunks:
            return None
        with self._lock:
            if self._job is not None:
                self._job.cancel.set()
            job = SpeechJob(self._next_id, text, chunks, lang)
            job.open = open_
            self._next_id += 1
            self._job = job
        threading.Thread(target=self._work, args=(job,), daemon=True).start()
        return job

    def _pieces(self, job):
        """The job's sentences; for an open job then the sentences of the text that finish() brings."""
        for chunk in job.chunks:
            yield chunk
        if not job.open:
            return
        t_end = time.time() + self.open_timeout_s
        while not job.cancel.is_set():
            try:
                text = job.more.get(timeout=0.2)
            except queue.Empty:
                if self.open_timeout_s and time.time() > t_end:
                    self.log("job %d: the rest of the answer never came" % job.id)
                    return
                continue
            rest = split_chunks(text)
            job.chunks = job.chunks + rest
            for chunk in rest:
                yield chunk
            return

    def _work(self, job):
        try:
            for chunk in self._pieces(job):
                if job.cancel.is_set():
                    break
                t = time.time()
                pcm = self._ready_made.get((chunk, job.lang))
                if pcm is None:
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

    # How long an answer waits for the robot after its connection broke. The old connection only breaks here once the robot is
    # back in the Wi-Fi, and then it asks at once; without a word from it this is a touch, which ends the answer.
    RESUME_WAIT_S = 5.0

    def resume(self, job_id, offset, write, sock=None, accepted=None):
        """The robot lost its connection in the middle of job job_id and has the first offset bytes: sends the rest over the new
        one. False if there is no such answer (any more). Returns when the answer is over. accepted() is called before the first byte."""
        with self._lock:
            job = self._job
        if job is None or job.id != job_id or not job.streamed or job.cancel.is_set():
            return False
        with job.cond:
            if job.line is None or not 0 <= offset <= len(job.record):
                return False
            if accepted:
                accepted()
            old, line = job.line, _Line(write, sock, offset, resumed=True)
            self.log("job %d: the robot is back on a new connection and goes on at %.1f s of the sound; %.1f KB go out again" % (
                job.id, offset / float(BYTES_PER_SEC), max(0, old.pos - offset) / 1024.0))
            finished = job.finished
            if not finished:
                job.line = line
                job.cond.notify_all()
        if finished:                     # all was sent before the loss, but not all arrived
            try:
                line.send(job.record, self.piece_bytes)
            except (OSError, ValueError):
                pass
            if line.watch:
                line.watch.close()
            return True
        old.close()
        with job.cond:                   # stream() does the sending
            job.cond.wait_for(lambda: job.finished or job.line is not line)
        return True

    @staticmethod
    def marker(kind):
        """14 inaudible samples that tell the StackChan where in the audio she thinks (speech_markers.h in the firmware):
        1 = "let me think" starts, 2 = she has said it, 3 = the answer starts. Written whole, on a sample boundary."""
        return struct.pack("<14h", 3, -1, 4, -1, 5, -9, 2, -6, 5, -3, 5, -8, kind, -kind)

    def stream(self, job, write, note="", sock=None, resumable=False):
        """Writes the job's PCM as each sentence becomes ready. Returns the number of audio bytes written.
        If the listener goes away (touch on the device), the rest of the job is cancelled.
        sock: the connection behind write, for the details of a stall in the log (TcpWatch).
        resumable: the robot can come back for the rest on a new connection (resume()), firmware 1.6.2.13."""
        t_open = time.time()
        stuck, notes = [0.0], []         # the longest time one piece had to wait for the network
        with job.cond:
            line = job.line = _Line(write, sock)

        def deliver():
            """Sends what has not gone out yet, over a new connection if the old one breaks and the robot comes back."""
            nonlocal line
            t = time.time()
            try:
                while True:
                    with job.cond:
                        if job.line is not line:
                            notes.append(line.watch.close() if line.watch else "")
                            line = job.line
                            clock[0], clock[1] = time.time(), out[0]     # no burst to make up for the gap
                    try:
                        line.send(job.record, self.piece_bytes)
                        return
                    except (OSError, ValueError):        # ValueError: its file is closed already
                        with job.cond:
                            back = resumable and job.cond.wait_for(
                                lambda: job.line is not line or job.cancel.is_set(), self.RESUME_WAIT_S)
                            if not back or job.line is line:
                                raise BrokenPipeError("the listener is gone")
            finally:
                stuck[0] = max(stuck[0], time.time() - t)

        def write(data):
            job.record += data
            deliver()
        clock = [t_open, 0]              # the pacing counts from here: a time, and the bytes written until then
        retrans0 = tcp_retransmits()
        sent = 0
        out = [0]                        # all bytes written, silence included (for the pacing)
        first = True
        parts = [0]                      # open job: sentences taken so far

        def mark(kind):
            data = self.marker(kind)
            write(data)
            out[0] += len(data)

        def paced(data):
            for i in range(0, len(data), self.piece_bytes or len(data) or 1):
                piece = data[i:i + (self.piece_bytes or len(data))]
                if self.pace > 0:
                    allowed = (time.time() - clock[0]) * BYTES_PER_SEC * self.pace + BYTES_PER_SEC * self.burst_ms / 1000.0
                    ahead = out[0] - clock[1] - allowed
                    if ahead > 0:
                        time.sleep(ahead / (BYTES_PER_SEC * self.pace))
                write(piece)
                out[0] += len(piece)

        def next_pcm():
            """The next sentence. While an open answer is still being worked out: silence at the speed it is played (so
            the device neither gives up nor piles up silence before the answer), with the soft sound now and then."""
            if not job.open:
                return job.q.get(timeout=self.timeout)
            t_wait, step, played, tone = time.time(), 0.1, 0.0, b""
            if parts[0] == len(job.lead):
                mark(2)
            next_tone = self.filler_every_s
            while True:
                try:
                    pcm = job.q.get(timeout=max(0.0, t_wait + played - time.time()) or 0.001)
                except queue.Empty:
                    if job.cancel.is_set():
                        return None
                    if self.filler and played >= next_tone:
                        tone, next_tone = self.filler, next_tone + self.filler_every_s
                    n = int(BYTES_PER_SEC * step)
                    piece, tone = tone[:n], tone[n:]
                    piece += b"\x00" * (n - len(piece))
                    write(piece)
                    out[0] += n
                    played += step
                    continue
                if parts[0] == len(job.lead) and pcm is not None:
                    mark(3)
                parts[0] += 1
                if played:               # start the pacing afresh: the wait must not turn into a burst (2026-12-17)
                    clock[0], clock[1] = time.time(), out[0]
                return pcm
        try:
            if job.open:
                mark(1)
            paced(_silence(self.lead_ms))
            while True:
                try:
                    pcm = next_pcm()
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
            while True:                  # a robot that came back just now still needs the rest
                deliver()
                with job.cond:
                    if job.line is line:
                        job.finished = True
                        break
        except (BrokenPipeError, ConnectionResetError, OSError):
            job.cancel.set()
            self.log("job %d: the device stopped listening" % job.id)
        finally:
            with job.cond:
                job.finished = True
                job.cond.notify_all()
        retrans1 = tcp_retransmits()
        note += "".join(notes) + (line.watch.close() if line.watch else "")
        self.log("job %d streamed: %.1f s of speech in %.1f s (stream opened %d ms after the answer, paced %.1fx, "
                 "TCP resends on the tower during it: %s, longest wait for the network %.1f s%s)"
                 % (job.id, sent / float(BYTES_PER_SEC), time.time() - t_open, int((t_open - job.t0) * 1000), self.pace,
                    (retrans1 - retrans0) if retrans0 is not None and retrans1 is not None else "?",
                    stuck[0], note))
        return sent
