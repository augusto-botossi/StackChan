#!/usr/bin/env bash
# One-time setup on the Dell: build llama.cpp (CPU) and download the Qwen3.6-35B-A3B MTP GGUF.
# Usage: bash mtp_setup.sh            (asks for sudo once, for apt)
# Needs about 25 GB free disk and a few minutes. Does not touch Ollama or becky-server.
set -eu
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
GGUF_DIR=${GGUF_DIR:-$HOME/gguf/q36-mtp}
QUANT=${QUANT:-UD-Q4_K_XL}

echo "== 1/3 packages"
sudo apt-get update -qq
sudo apt-get install -y build-essential cmake git curl python3-venv

echo "== 2/3 llama.cpp (latest master, CPU build)"
if [ -d "$LLAMA_DIR/.git" ]; then
  git -C "$LLAMA_DIR" pull --ff-only
else
  git clone --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_DIR"
fi
cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build" -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON -DLLAMA_CURL=OFF
cmake --build "$LLAMA_DIR/build" --config Release -j "$(nproc)" --target llama-server llama-bench
if "$LLAMA_DIR/build/bin/llama-server" --help 2>&1 | grep -q "draft-mtp"; then
  echo "OK: this llama-server knows --spec-type draft-mtp"
else
  echo "WARNING: this build does not list draft-mtp. MTP support is missing; check the llama.cpp PR #22673 status." >&2
fi

echo "== 3/3 model download ($QUANT, about 23 GB) into $GGUF_DIR"
mkdir -p "$GGUF_DIR"
[ -x "$HOME/hfvenv/bin/python" ] || python3 -m venv "$HOME/hfvenv"
"$HOME/hfvenv/bin/pip" install -q -U huggingface_hub
"$HOME/hfvenv/bin/python" - <<PY
from huggingface_hub import snapshot_download
snapshot_download(repo_id="unsloth/Qwen3.6-35B-A3B-MTP-GGUF",
                  allow_patterns=["*${QUANT}*"], local_dir="$GGUF_DIR")
PY
ls -lh "$GGUF_DIR"
echo "Setup done."
