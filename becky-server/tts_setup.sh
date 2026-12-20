#!/usr/bin/env bash
# Becky voice test (2026-12-15): installs Brazilian-Portuguese TTS candidates on the tower, each in its own venv under
# ~/tts, CPU only (the GPU stays with Gemma). Nothing of the live Becky is touched.
#   bash ~/becky/tts/tts_setup.sh            (all)      bash ~/becky/tts/tts_setup.sh kitsune   (one)
# Each engine runs in its own "bash -e": it stops at its first error and prints FAILED; the others continue.
# (v1 used "( set -e ... ) || echo FAILED", where bash ignores set -e, so it printed OK after errors.)
export T=$HOME/tts TORCH="torch --index-url https://download.pytorch.org/whl/cpu"
mkdir -p $T/out $T/ref
step() {            # step <name> <commands>
  if [ -n "$ONLY" ] && [ "$ONLY" != "$1" ]; then return; fi
  echo "=== $1"
  if bash -ec "$2"; then echo "$1: OK"; else echo "$1: FAILED (see the lines above)"; fi
}
ONLY=$1

step rapido '
  mkdir -p $T/rapido && cd $T/rapido
  [ -d rapido-tts ] || git clone -q https://github.com/anurag12-webster/rapido-tts
  [ -d venv ] || python3 -m venv venv
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q $TORCH
  venv/bin/pip install -q -r rapido-tts/requirements.txt soundfile
  venv/bin/python -c "import torch, soundfile; print(\"torch\", torch.__version__)"'

step kitsune '
  command -v espeak-ng >/dev/null || sudo apt-get install -y espeak-ng
  mkdir -p $T/kitsune && cd $T/kitsune
  [ -d Kitsune-TTS ] || git clone -q https://github.com/Heitorkk2/Kitsune-TTS.git
  [ -d venv ] || python3 -m venv venv
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q $TORCH
  (cd Kitsune-TTS && ../venv/bin/pip install -q -e ".[torch,onnx]" huggingface_hub scipy soundfile)
  venv/bin/hf download Heitorkk2/Kitsune-TTS-V1 latest_model_fp16.pth model_config.json --local-dir model
  ls model/latest_model_fp16.pth'

step sopro '
  mkdir -p $T/sopro && cd $T/sopro
  [ -d venv ] || python3 -m venv venv
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q $TORCH
  venv/bin/pip install -q -U sopro soundfile
  # sopro pulls torchaudio (and maybe torch) from PyPI = CUDA builds; put back the matching CPU-only pair
  venv/bin/pip install -q --force-reinstall --no-deps torch torchaudio --index-url https://download.pytorch.org/whl/cpu
  venv/bin/python -c "import torch, torchaudio, sopro; print(\"sopro imported, torch\", torch.__version__, \"torchaudio\", torchaudio.__version__)"'

# tiny-broca v2 removed 2026-12-15: 'brenorb/tiny-broca-v2' not found on Hugging Face (deleted or renamed).

# ---- English candidates (2026-12-20): bash ~/becky/tts/tts_setup.sh kokoro | piper | pocket ----
step kokoro '
  # Kokoro via kokoro-onnx (no torch) in a Python 3.12 venv made by uv: kokoro and kokoro-onnx do not support the
  # newer Python on the tower (pip: kokoro needs <3.13, kokoro-onnx <3.14).
  command -v espeak-ng >/dev/null || sudo apt-get install -y espeak-ng
  mkdir -p $T/kokoro && cd $T/kokoro
  [ -x uvboot/bin/uv ] || { python3 -m venv uvboot && uvboot/bin/pip install -q uv; }
  [ -d venv ] || uvboot/bin/uv venv -q -p 3.12 venv
  uvboot/bin/uv pip install -q --python venv/bin/python kokoro-onnx soundfile numpy scipy
  R=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
  [ -f kokoro-v1.0.onnx ] || wget -q $R/kokoro-v1.0.onnx
  [ -f voices-v1.0.bin ] || wget -q $R/voices-v1.0.bin
  ls -la kokoro-v1.0.onnx voices-v1.0.bin
  venv/bin/python -c "import kokoro_onnx, sys; print(\"kokoro_onnx imported, python\", sys.version.split()[0])"'

step piper '
  mkdir -p $T/piper/voices && cd $T/piper
  [ -d venv ] || python3 -m venv venv
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q piper-tts soundfile
  cd voices
  for v in en_US-hfc_female-medium en_US-amy-medium en_US-lessac-medium en_GB-jenny_dioco-medium en_GB-alba-medium; do
    [ -f $v.onnx ] || ../venv/bin/python -m piper.download_voices $v || echo "  (voice $v not found, skipped)"
  done
  ls *.onnx'

step pocket '
  # Python 3.12 venv made by uv (like kokoro): under the tower Python 3.14 the newest tokenizers package broke
  # pocket_tts ("Tokenizer object has no attribute get_vocab_size"); tokenizers is also held below 1.0.
  mkdir -p $T/pocket && cd $T/pocket
  [ -x $T/kokoro/uvboot/bin/uv ] || { python3 -m venv $T/kokoro/uvboot && $T/kokoro/uvboot/bin/pip install -q uv; }
  UV=$T/kokoro/uvboot/bin/uv
  [ -d venv ] || $UV venv -q -p 3.12 venv
  $UV pip install -q --python venv/bin/python torch --index-url https://download.pytorch.org/whl/cpu
  $UV pip install -q --python venv/bin/python pocket-tts soundfile scipy "tokenizers<1"
  $UV pip install -q --python venv/bin/python --reinstall --no-deps torch --index-url https://download.pytorch.org/whl/cpu
  venv/bin/python -c "import sys, torch, tokenizers, pocket_tts; print(\"pocket_tts imported, python\", sys.version.split()[0], \"torch\", torch.__version__, \"tokenizers\", tokenizers.__version__)"
  # Reference for the Emilia clone: 15 s of the Kitsune emilia test file (Portuguese speech)
  if [ -f $T/out/kitsune_emilia_all.wav ] && [ ! -f $T/ref/emilia.wav ]; then
    ffmpeg -loglevel error -y -i $T/out/kitsune_emilia_all.wav -t 15 -ac 1 $T/ref/emilia.wav && echo "ref/emilia.wav made"
  fi'
