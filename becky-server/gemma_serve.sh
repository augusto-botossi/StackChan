#!/usr/bin/env bash
# Serve Ollama's Gemma 4 QAT file with llama-server, with a full-size cache for the sliding-window layers
# (--swa-full) so Becky's shared system prompt can be reused between questions. Foreground; Ctrl-C stops it.
# First: sudo systemctl stop becky-server ; sudo systemctl restart ollama   (frees the RAM)
# Usage: bash gemma_serve.sh            (or SWA=off bash gemma_serve.sh to compare without --swa-full)
set -u
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
MODEL_TAG=${MODEL_TAG:-gemma4:26b-a4b-it-qat}
PORT=${PORT:-8082}
CTX=${CTX:-6144}
# 3 slots: Becky uses three different system prompts (Wikipedia, open questions, retry); each slot keeps its own
# cached prompt, so switching between them does not throw the cache away. 6144 / 3 = 2048 tokens per slot.
NP=${NP:-3}
THREADS=${THREADS:-$(lscpu -p=core | grep -v '^#' | sort -u | wc -l)}
BIN="$LLAMA_DIR/build/bin/llama-server"
[ -x "$BIN" ] || { echo "No llama-server at $BIN (it was built by qwen4_setup.sh)"; exit 1; }
# GGUF=/path/file.gguf uses that file instead of the Ollama tag (e.g. the Unsloth QAT GGUF).
GGUF=${GGUF:-$(ollama show --modelfile "$MODEL_TAG" 2>/dev/null | awk '/^FROM \//{print $2; exit}')}
[ -n "$GGUF" ] && [ -r "$GGUF" ] || { echo "Could not find or read the GGUF of $MODEL_TAG (got: '$GGUF'). Try with sudo, or tell Claude."; exit 1; }
echo "GGUF: $GGUF ($(du -h "$GGUF" | cut -f1))"
if "$BIN" --help 2>&1 | grep -q -- "--swa-full"; then echo "OK: llama-server knows --swa-full"; else echo "WARNING: this llama-server does not list --swa-full" >&2; fi
EXTRA=""
[ "${SWA:-on}" = "on" ] && EXTRA="--swa-full"
# GPU (Precision 5820, Quadro RTX 4000 8 GB): all layers on the GPU except the experts of the first NCMOE layers,
# which stay in RAM. 20 fits with -c 6144 -np 3 --swa-full (about 7.4 of 8 GB used after a 1583-token prompt, 2026-12-12); 18 did not, 19 untested.
# Without an NVIDIA GPU (the OptiPlex) this is skipped automatically. GPU=off forces CPU only.
NCMOE=${NCMOE:-20}
if [ "${GPU:-auto}" != "off" ] && nvidia-smi -L >/dev/null 2>&1; then
  EXTRA="$EXTRA -ngl 99 --n-cpu-moe $NCMOE -fa on"
fi
free -g | head -2
echo "llama-server $MODEL_TAG on 127.0.0.1:$PORT, threads $THREADS, ctx $CTX, slots $NP, flags: $EXTRA. Ctrl-C to stop."
# MORE="..." adds flags, e.g. a draft model for speculative decoding.
exec "$BIN" -m "$GGUF" --host 127.0.0.1 --port "$PORT" -c "$CTX" -np "$NP" -t "$THREADS" --jinja $EXTRA ${MORE:-}
