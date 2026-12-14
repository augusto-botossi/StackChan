#!/usr/bin/env bash
# Runs the speed/answer test on the Dell: llama-server plain vs MTP (n=1,2,3), same GGUF file.
# Usage: bash mtp_compare.sh                 (all four configs)
#        CONFIGS="plain mtp2" bash mtp_compare.sh
#        bash mtp_compare.sh ollama q36-xl   (baseline through Ollama; Becky's model must be loaded there)
# IMPORTANT: before the llama-server runs, stop becky-server and unload the Ollama model:
#   sudo systemctl stop becky-server ; ollama stop q36-xl
# (two 23 GB models do not fit in 30 GB RAM). Afterwards: sudo systemctl start becky-server
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
GGUF=${GGUF:-$(ls "$HOME"/gguf/q36-mtp/*UD-Q4_K_XL*.gguf 2>/dev/null | head -1)}
PORT=${PORT:-8081}
CTX=${CTX:-4096}
THREADS=${THREADS:-$(lscpu -p=core | grep -v '^#' | sort -u | wc -l)}   # physical cores
CONFIGS=${CONFIGS:-"plain mtp1 mtp2 mtp3"}
OUT=${OUT:-$HOME/becky_tests}
RUNS=${RUNS:-1}
mkdir -p "$OUT"
BENCH="python3 $HERE/mtp_bench.py --prompt-file $HERE/prompt_v3.txt --out-dir $OUT --runs $RUNS"

if [ "${1:-}" = "ollama" ]; then
  exec $BENCH --backend ollama --model "${2:-q36-xl}" --label "ollama_${2:-q36-xl}"
fi

[ -x "$LLAMA_DIR/build/bin/llama-server" ] || { echo "llama-server not built: run mtp_setup.sh first"; exit 1; }
[ -n "$GGUF" ] && [ -f "$GGUF" ] || { echo "GGUF not found (run mtp_setup.sh or set GGUF=...)"; exit 1; }
if curl -s --max-time 3 http://127.0.0.1:11434/api/ps | grep -q '"name"'; then
  echo "Ollama still has a model loaded (see: ollama ps). Run 'ollama stop <name>' first, else RAM runs out."; exit 1
fi
echo "GGUF=$GGUF threads=$THREADS ctx=$CTX configs: $CONFIGS"

SPID=""
cleanup() { [ -n "$SPID" ] && kill "$SPID" 2>/dev/null && wait "$SPID" 2>/dev/null; SPID=""; }
trap cleanup EXIT INT TERM

for cfg in $CONFIGS; do
  case "$cfg" in
    plain) SPEC="" ;;
    mtp[1-9]) SPEC="--spec-type draft-mtp --spec-draft-n-max ${cfg#mtp}" ;;
    *) echo "unknown config $cfg"; continue ;;
  esac
  echo; echo "=== $cfg ==="
  "$LLAMA_DIR/build/bin/llama-server" -m "$GGUF" --host 127.0.0.1 --port "$PORT" \
      -c "$CTX" -np 1 -t "$THREADS" --jinja \
      --chat-template-kwargs '{"enable_thinking":false}' $SPEC \
      > "$OUT/llama_server_$cfg.log" 2>&1 &
  SPID=$!
  ok=0
  for i in $(seq 1 180); do
    kill -0 "$SPID" 2>/dev/null || break
    if curl -s --max-time 2 "http://127.0.0.1:$PORT/health" | grep -q '"ok"'; then ok=1; break; fi
    sleep 2
  done
  if [ $ok -ne 1 ]; then echo "server for $cfg did not start; last log lines:"; tail -n 15 "$OUT/llama_server_$cfg.log"; cleanup; continue; fi
  $BENCH --backend llama --url "http://127.0.0.1:$PORT" --label "llama_$cfg"
  cleanup
  sleep 3
done

echo; echo "=== comparison ==="
python3 "$HERE/mtp_bench.py" --compare $(ls "$OUT"/mtp_llama_*.csv 2>/dev/null)
