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
