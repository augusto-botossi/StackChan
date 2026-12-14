#!/usr/bin/env bash
# One-time setup on the Dell for the Qwen4-35B-A3B test: build llama.cpp (latest master, CPU) and
# download Unsloth's UD-Q4_K_XL GGUF (about 36 GB; the last shard is the engram table).
# Usage: bash qwen4_setup.sh        (asks for sudo once, for apt). Does not touch Ollama or becky-server.
set -eu
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
GGUF_DIR=${GGUF_DIR:-$HOME/gguf/qwen4}
QUANT=${QUANT:-UD-Q4_K_XL}
NEED_GB=${NEED_GB:-45}

free_gb=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
echo "== free disk: ${free_gb} GB (need about ${NEED_GB} GB)"
if [ "$free_gb" -lt "$NEED_GB" ]; then echo "Not enough free disk. Stop here and tell Claude." >&2; exit 1; fi

echo "== 1/3 packages"
sudo apt-get update -qq
sudo apt-get install -y build-essential cmake git curl python3-venv

echo "== 2/3 llama.cpp (latest master, CPU build; Qwen4 needs PR #33626 or newer)"
if [ -d "$LLAMA_DIR/.git" ]; then
  git -C "$LLAMA_DIR" fetch --depth 1 origin master && git -C "$LLAMA_DIR" reset --hard origin/master
else
  git clone --depth 1 https://github.com/ggml-org/llama.cpp "$LLAMA_DIR"
fi
git -C "$LLAMA_DIR" log -1 --format='llama.cpp %h %cd' --date=short
cmake -S "$LLAMA_DIR" -B "$LLAMA_DIR/build" -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON -DLLAMA_CURL=OFF -DBUILD_SHARED_LIBS=OFF
cmake --build "$LLAMA_DIR/build" --config Release -j "$(nproc)" --target llama-server llama-bench
help=$("$LLAMA_DIR/build/bin/llama-server" --help 2>&1 || true)
for flag in --lazy-mode --load-mode --reasoning --spec-type; do
  if echo "$help" | grep -q -- "$flag"; then echo "OK: llama-server knows $flag"; else echo "WARNING: llama-server does not list $flag" >&2; fi
done

echo "== 3/3 model download ($QUANT) into $GGUF_DIR"
mkdir -p "$GGUF_DIR"
[ -x "$HOME/hfvenv/bin/python" ] || python3 -m venv "$HOME/hfvenv"
"$HOME/hfvenv/bin/pip" install -q -U huggingface_hub
"$HOME/hfvenv/bin/python" - <<PY
from huggingface_hub import snapshot_download
snapshot_download(repo_id="unsloth/Qwen4-35B-A3B-GGUF", allow_patterns=["${QUANT}/*"], local_dir="$GGUF_DIR")
PY
ls -lh "$GGUF_DIR/$QUANT"
df -h "$HOME" | tail -1
echo "Setup done."
