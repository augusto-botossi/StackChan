#!/usr/bin/env bash
# Prepares Canora "beatriz" as Becky's Portuguese voice on the tower (2026-12-25). No sudo, no service is restarted:
# Becky keeps speaking with Emilia until you switch the service (commands printed at the end).
#   bash ~/canora_setup.sh
set -euo pipefail
B=$HOME/becky; H=$HOME/tts/canora; PY=$HOME/tts/kokoro/venv/bin/python; PORT=8097
command -v espeak-ng >/dev/null || { echo "STOP: espeak-ng is missing (sudo apt-get install -y espeak-ng)"; exit 1; }
command -v patch >/dev/null || { echo "STOP: patch is missing (sudo apt-get install -y patch)"; exit 1; }
"$PY" -c "import onnxruntime, scipy, numpy" || { echo "STOP: the Kokoro venv is incomplete"; exit 1; }

echo "== 1/3 model files (about 326 MB, fixed version, checksums verified)"
mkdir -p "$H/voices"
R=https://huggingface.co/empiriolabsai/canora-portuguese/resolve/31b9c7c904c196c84c530df7d3211e64dc8cd4b4
get() {   # get <remote> <local> <sha256>
  if [ -f "$H/$2" ] && echo "$3  $H/$2" | sha256sum -c --status; then echo "  $2 already there"; return; fi
  curl -fL --retry 3 -sS -o "$H/$2.part" "$R/$1"
  echo "$3  $H/$2.part" | sha256sum -c --status || { echo "STOP: checksum of $2 is wrong"; exit 1; }
  mv "$H/$2.part" "$H/$2"; echo "  $2 ok"
}
get g2p_pt.py g2p_pt.py bd9988877cd638589e689cb5ae92d4b86fb529e6f34ebfc588f1e94b6f68d117
get config.json config.json e4da95d48ae0f937adeda8dd99a804941913327e6d7607a7a15de11abb69a120
get voices/beatriz.bin voices/beatriz.bin 2de1d337b1c2083ce6f2968f25899b87e2f3befd7c13046d47b4b1fd23c6e783
get onnx/model.onnx model.onnx b0c55f6b4125b551159bc13b6d27a31750f670392dacf0c7e829b1a7b304d1c7

echo "== 2/3 becky_tts.py gets the canora engine"
P=$(mktemp); trap 'rm -f "$P"; [ -z "${S:-}" ] || kill "$S" 2>/dev/null || true' EXIT
cat > "$P" <<'PATCH_END'
diff --git a/becky-server/becky_tts.py b/becky-server/becky_tts.py
index 9da021a..4b8b865 100644
--- a/becky-server/becky_tts.py
+++ b/becky-server/becky_tts.py
@@ -2,9 +2,11 @@
 """
 becky_tts.py - Becky's own voice as a small local service (Phase 2, speaking; Portuguese 2026-12-17, English 2026-12-20).
 
-Two engines, one service each:
-  --engine kitsune (default): Kitsune-TTS, voice "emilia", Portuguese (the user's choice on 2026-12-15: closest to the
-      cheerful factory voice). Runs in the Kitsune venv, port 8093.
+Three engines, one service each:
+  --engine canora: Canora Portuguese (a Kokoro-82M fine-tune), voice "beatriz", Brazilian Portuguese (the user's choice
+      on 2026-12-25). Runs in the Kokoro venv (ONNX Runtime + scipy, needs the espeak-ng program), port 8093.
+  --engine kitsune (default): Kitsune-TTS, voice "emilia", Portuguese (the choice from 2026-12-15 until 2026-12-25, kept
+      for going back). Runs in the Kitsune venv, port 8093.
   --engine kokoro: Kokoro-82M through kokoro-onnx, voice "bf_isabella", British English (the user's choice on
       2026-12-20). Runs in ~/tts/kokoro/venv (Python 3.12, kokoro-onnx + scipy), port 8095.
 Keeps the model loaded and makes one sentence at a time for becky_server.py (becky_speech.Speech).
@@ -13,12 +15,13 @@ Keeps the model loaded and makes one sentence at a time for becky_server.py (bec
                 headers X-Audio-Ms (length of the audio), X-Synth-Ms (time it took)
   GET  /health  ->  {"ok": true, "speaker": "emilia", ...}
 
-Kitsune makes 22,050 Hz audio, Kokoro 24,000 Hz; it is trimmed (leading/trailing silence), scaled by --gain with a
+Kitsune makes 22,050 Hz audio, Kokoro and Canora 24,000 Hz; it is trimmed (leading/trailing silence), scaled by --gain with a
 peak limit, and resampled to 16 kHz (the device's player format, same as /radio/stream).
 
 Run on the tower:
   ~/tts/kitsune/venv/bin/python ~/becky/becky_tts.py                 (service on 127.0.0.1:8093)
   ~/tts/kokoro/venv/bin/python ~/becky/becky_tts.py --engine kokoro --port 8095      (English, bf_isabella)
+  ~/tts/kokoro/venv/bin/python ~/becky/becky_tts.py --engine canora                  (Portuguese, beatriz, port 8093)
   ~/tts/kitsune/venv/bin/python ~/becky/becky_tts.py --say "Olá, eu sou a Becky." --out /tmp/olá.wav   (one file, no service)
 """
 import argparse
@@ -130,6 +133,63 @@ class KokoroVoice:
         return to_pcm16(a, rate, self.gain), ms
 
 
+class CanoraVoice:
+    """Canora Portuguese (empiriolabsai/canora-portuguese, Apache 2.0) on ONNX Runtime: g2p_pt.py turns text into
+    phonemes (through espeak-ng), model.onnx turns phonemes and one row of the voice file into 24 kHz audio.
+    ONNX Runtime picks its own thread count."""
+
+    MAX_PHONEMES = 500                   # the voice file has 510 rows, one per phoneme count
+
+    def __init__(self, home, speaker="beatriz", gain=1.0):
+        import numpy as np
+        import onnxruntime as ort
+        t = time.time()
+        if home not in sys.path:
+            sys.path.insert(0, home)
+        from g2p_pt import PortugueseG2P
+        self.g2p = PortugueseG2P()
+        with open(os.path.join(home, "config.json"), encoding="utf-8") as f:
+            self.vocab = json.load(f)["vocab"]
+        path = os.path.join(home, "voices", speaker + ".bin")
+        if not os.path.isfile(path):
+            raise SystemExit("voice file %s not found" % path)
+        self.style = np.fromfile(path, dtype=np.float32).reshape(-1, 1, 256)
+        self.m = ort.InferenceSession(os.path.join(home, "model.onnx"), providers=["CPUExecutionProvider"])
+        self.speaker = speaker
+        self.gain = gain
+        self.rate = 24000
+        self.lock = threading.Lock()     # one sentence at a time
+        print("Canora loaded in %.1f s: voice %r" % (time.time() - t, speaker), flush=True)
+
+    def _pieces(self, text):
+        """Phoneme strings of at most MAX_PHONEMES (a longer text is halved between two words)."""
+        ps = self.g2p(text)[0]
+        words = text.split()
+        if len(ps) <= self.MAX_PHONEMES or len(words) < 2:
+            return [ps[:self.MAX_PHONEMES]] if ps else []
+        mid = len(words) // 2
+        return self._pieces(" ".join(words[:mid])) + self._pieces(" ".join(words[mid:]))
+
+    def synth(self, text, speaker=None):
+        """-> (pcm16 bytes at 16 kHz, synth ms). One voice per service: 'speaker' is ignored."""
+        import numpy as np
+        text = prepare(text)
+        if not text:
+            return b"", 0
+        with self.lock:
+            t = time.time()
+            audio = []
+            for ps in self._pieces(text):
+                ids = [0] + [self.vocab[p] for p in ps if p in self.vocab] + [0]
+                audio.append(self.m.run(None, {"input_ids": np.array([ids], dtype=np.int64),
+                                               "style": self.style[len(ps) - 1],
+                                               "speed": np.ones(1, dtype=np.float32)})[0].reshape(-1))
+            ms = int((time.time() - t) * 1000)
+        if not audio:
+            return b"", ms
+        return to_pcm16(np.concatenate(audio), self.rate, self.gain), ms
+
+
 def make_handler(voice):
     class Handler(BaseHTTPRequestHandler):
         server_version = "BeckyTTS/0.1"
@@ -189,14 +249,15 @@ def write_wav(path, pcm):
 
 
 def main():
-    ap = argparse.ArgumentParser(description="Becky's own voice (Kitsune-TTS Portuguese / Kokoro English) as a local service")
-    ap.add_argument("--engine", choices=("kitsune", "kokoro"), default="kitsune",
-                    help="kitsune = Portuguese (default), kokoro = English")
+    ap = argparse.ArgumentParser(description="Becky's own voice (Canora or Kitsune-TTS Portuguese / Kokoro English) as a local service")
+    ap.add_argument("--engine", choices=("kitsune", "kokoro", "canora"), default="kitsune",
+                    help="kitsune = Portuguese (default), canora = Portuguese (Beatriz), kokoro = English")
     ap.add_argument("--host", default="127.0.0.1")
     ap.add_argument("--port", type=int, default=8093)
-    ap.add_argument("--home", default="", help="engine folder (default ~/tts/kitsune or ~/tts/kokoro, from tts_setup.sh)")
+    ap.add_argument("--home", default="", help="engine folder (default ~/tts/<engine>, from tts_setup.sh)")
     ap.add_argument("--speaker", default="", help="kitsune: emilia (default), frieren, violet, zerotwo, hiro; "
-                                                  "kokoro: bf_isabella (default), af_heart, af_bella, bf_emma, ...")
+                                                  "kokoro: bf_isabella (default), af_heart, af_bella, bf_emma, ...; "
+                                                  "canora: beatriz")
     ap.add_argument("--lang", default="", help="kokoro only: en-gb / en-us (default from the voice name)")
     ap.add_argument("--threads", type=int, default=4, help="CPU threads for torch (the voice test used 4)")
     ap.add_argument("--gain", type=float, default=1.0, help="volume factor before the peak limit")
@@ -204,10 +265,13 @@ def main():
     ap.add_argument("--out", default="becky_tts_say.wav", help="with --say: the WAV to write (16 kHz)")
     args = ap.parse_args()
 
-    home = os.path.expanduser(args.home or ("~/tts/kokoro" if args.engine == "kokoro" else "~/tts/kitsune"))
+    home = os.path.expanduser(args.home or "~/tts/" + args.engine)
     if args.engine == "kokoro":
         voice = KokoroVoice(home, args.speaker or "bf_isabella", args.gain, args.lang)
         pcm, ms = voice.synth("Hello.")  # warm-up (the first call is slower)
+    elif args.engine == "canora":
+        voice = CanoraVoice(home, args.speaker or "beatriz", args.gain)
+        pcm, ms = voice.synth("Olá.")    # warm-up (the first call is slower)
     else:
         voice = Voice(home, args.speaker or "emilia", args.threads, args.gain)
         pcm, ms = voice.synth("Olá.")    # warm-up (the first call is slower)
PATCH_END
if grep -q "class CanoraVoice" "$B/becky_tts.py"; then echo "  already done"
elif patch --dry-run -s -p2 -d "$B" < "$P" >/dev/null; then
  cp -p "$B/becky_tts.py" "$B/becky_tts.py.pre_canora"
  patch -s -p2 -d "$B" < "$P"; echo "  done (backup: ~/becky/becky_tts.py.pre_canora)"
else echo "STOP: ~/becky/becky_tts.py differs from the GitHub version; nothing in it was changed"; exit 1; fi

echo "== 3/3 speed: Canora (temporary, port $PORT) against today's Emilia (port 8093)"
"$PY" "$B/becky_tts.py" --engine canora --port $PORT 2>/dev/null & S=$!
"$PY" - $PORT <<'PY_END'
import json, sys, time, urllib.request
S = ["Olá, Becky!", "A capital da Austrália é Camberra.", "O Pico da Neblina é a montanha mais alta do Brasil.",
     "São três e quinze da tarde, e a temperatura lá fora é de vinte e um graus."]
def ask(port, text):
    q = urllib.request.Request("http://127.0.0.1:%s/synth" % port, json.dumps({"text": text}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=60) as r:
        r.read(); return int(r.headers["X-Synth-Ms"]), int(r.headers["X-Audio-Ms"])
for name, port in (("Canora", sys.argv[1]), ("Emilia", 8093)):
    for i in range(60 if name == "Canora" else 1):
        try: urllib.request.urlopen("http://127.0.0.1:%s/health" % port, timeout=2).read(); break
        except OSError: time.sleep(0.5)
    else:
        if name == "Canora": sys.exit("STOP: the Canora test service did not start")
        print("  Emilia: service not running, skipped"); continue
    r = [ask(port, s) for s in S]
    print("  %s: %s ms per sentence, %.1fx real time" % (name, " / ".join(str(m) for m, _ in r), sum(a for _, a in r) / max(1, sum(m for m, _ in r))))
PY_END
cat <<'END'
READY. Paste this output in the chat. To switch Becky to Canora:
  sudo mkdir -p /etc/systemd/system/becky-tts.service.d
  printf '[Unit]\nDescription=Becky Portuguese voice (Canora beatriz)\n[Service]\nExecStart=\nExecStart=%s/tts/kokoro/venv/bin/python %s/becky/becky_tts.py --engine canora --port 8093\n' "$HOME" "$HOME" | sudo tee /etc/systemd/system/becky-tts.service.d/canora.conf
  sudo systemctl daemon-reload && sudo systemctl restart becky-tts && sleep 8 && curl -s http://127.0.0.1:8093/health
END
