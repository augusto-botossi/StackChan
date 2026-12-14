#!/usr/bin/env bash
# Run llama-server in the foreground on the LAN so the PowerShell tests (becky_test_hard/fresh.ps1) can use it.
# Usage: bash mtp_serve.sh plain | mtp1 | mtp2      (Ctrl-C stops it)
# Stop becky-server and unload the Ollama model first (RAM): sudo systemctl stop becky-server ; ollama stop q36-xl
set -u
cfg=${1:-mtp1}
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
GGUF=${GGUF:-$(ls "$HOME"/gguf/q36-mtp/*UD-Q4_K_XL*.gguf 2>/dev/null | head -1)}
PORT=${PORT:-8081}
CTX=${CTX:-4096}
THREADS=${THREADS:-$(lscpu -p=core | grep -v '^#' | sort -u | wc -l)}
case "$cfg" in
  plain) SPEC="" ;;
  mtp[1-9]) SPEC="--spec-type draft-mtp --spec-draft-n-max ${cfg#mtp}" ;;
  *) echo "usage: $0 plain|mtp1|mtp2"; exit 1 ;;
esac
if curl -s --max-time 3 http://127.0.0.1:11434/api/ps | grep -q '"name"'; then
  echo "Ollama still has a model loaded (ollama ps). Run: ollama stop q36-xl"; exit 1
fi
echo "llama-server $cfg on 0.0.0.0:$PORT (threads $THREADS, ctx $CTX). Ctrl-C to stop."
exec "$LLAMA_DIR/build/bin/llama-server" -m "$GGUF" --host 0.0.0.0 --port "$PORT" \
  -c "$CTX" -np 1 -t "$THREADS" --jinja \
  --chat-template-kwargs '{"enable_thinking":false}' $SPEC
