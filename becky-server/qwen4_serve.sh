#!/usr/bin/env bash
# Run llama-server with Qwen4-35B-A3B in the foreground (Ctrl-C stops it). Thinking is off, no MTP
# (like Ollama q36-xl), the engram table is read from the SSD on demand.
# First free the RAM: sudo systemctl stop becky-server ; ollama stop q36-xl
# Usage: bash qwen4_serve.sh            (or: SPEC=mtp2 bash qwen4_serve.sh for the MTP variant)
set -u
LLAMA_DIR=${LLAMA_DIR:-$HOME/llama.cpp}
QUANT=${QUANT:-UD-Q4_K_XL}
GGUF=${GGUF:-$(ls "$HOME"/gguf/qwen4/"$QUANT"/*-00001-of-*.gguf 2>/dev/null | head -1)}
PORT=${PORT:-8080}
CTX=${CTX:-4096}
NP=${NP:-1}     # parallel slots; Becky's cross-check asks two at once and each prompt type keeps its own cache:
                # NP=3 CTX=6144 like Gemma (2048 per slot). More slots need more GPU memory: raise NCMOE then.
THREADS=${THREADS:-$(lscpu -p=core | grep -v '^#' | sort -u | wc -l)}
case "${SPEC:-plain}" in
  plain) SPECARGS="" ;;
  mtp[1-9]) SPECARGS="--spec-type draft-mtp --spec-draft-n-max ${SPEC#mtp}" ;;
  *) echo "SPEC must be plain or mtpN"; exit 1 ;;
esac
[ -n "$GGUF" ] || { echo "No GGUF found under ~/gguf/qwen4/$QUANT. Run qwen4_setup.sh first."; exit 1; }
# GPU (Precision 5820, Quadro RTX 4000 8 GB): all layers on the GPU except the experts of the first NCMOE layers
# and the engram table (-ot per_layer_token_embd=CPU), which stay in RAM. 32 fits with -c 4096 -np 1 (7.48 of 8 GB
# after a 1712-token prompt, 2026-12-12; 30 did not load). Skipped without an NVIDIA GPU; GPU=off forces CPU only.
GPUARGS=""
if [ "${GPU:-auto}" != "off" ] && nvidia-smi -L >/dev/null 2>&1; then
  GPUARGS="-ngl 99 --n-cpu-moe ${NCMOE:-32} -fa on"
fi
if curl -s --max-time 3 http://127.0.0.1:11434/api/ps | grep -q '"name"'; then
  echo "Ollama still has a model loaded. Run: sudo systemctl stop becky-server ; ollama stop q36-xl"; exit 1
fi
free -g | head -2
echo "llama-server Qwen4 ($QUANT, ${SPEC:-plain}) on 0.0.0.0:$PORT, threads $THREADS, ctx $CTX, slots $NP, GPU: ${GPUARGS:-off}. Ctrl-C to stop."
exec "$LLAMA_DIR/build/bin/llama-server" -m "$GGUF" --host 0.0.0.0 --port "$PORT" \
  -c "$CTX" -np "$NP" -t "$THREADS" --jinja --reasoning off \
  --load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU $GPUARGS $SPECARGS
