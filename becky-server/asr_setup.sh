#!/bin/bash
# asr_setup.sh - Becky's ears on the tower (Phase 2, hearing; 2026-12-17): faster-whisper in its own venv (~/asr/venv),
# so the live server's Python is untouched. Downloads the first model (large-v3-turbo, about 1.6 GB) into the
# Hugging Face cache and times one warm transcription.
#   bash ~/becky-test/asr_setup.sh
set -e
echo "=== machine"
nproc; lscpu | grep -E "Model name|^CPU\(s\)|Thread|Core|Socket" || true
free -h | head -2; df -h ~ | tail -1
mkdir -p ~/asr
[ -d ~/asr/venv ] || python3 -m venv ~/asr/venv
~/asr/venv/bin/pip install -q --upgrade pip
~/asr/venv/bin/pip install -q faster-whisper
~/asr/venv/bin/python -c "import faster_whisper, ctranslate2; print('faster-whisper', faster_whisper.__version__, 'ctranslate2', ctranslate2.__version__)"
echo "=== model (the name 'large-v3-turbo' needs a recent faster-whisper; the folder name below is the fallback)"
~/asr/venv/bin/python - <<'EOF'
import time
from faster_whisper import WhisperModel
for name in ("large-v3-turbo", "deepdml/faster-whisper-large-v3-turbo-ct2"):
    try:
        t = time.time()
        m = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=8)
        print("loaded %r in %.1f s" % (name, time.time() - t))
        break
    except Exception as exc:
        print("could not load %r: %s: %s" % (name, type(exc).__name__, exc))
else:
    raise SystemExit("no model loaded")
import numpy as np
a = np.zeros(16000 * 3, dtype=np.float32)
for i in range(2):
    t = time.time()
    list(m.transcribe(a, beam_size=1, vad_filter=False, without_timestamps=True)[0])
    print("3 s of silence transcribed in %.2f s" % (time.time() - t))
print("MODEL=%s" % name)
EOF
echo "asr setup done"
