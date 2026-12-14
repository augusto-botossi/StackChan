#!/usr/bin/env bash
# mtp_gemma_try.sh - quick MTP (speculative decoding) check for Gemma QAT through Becky.
# For each draft length in NS (0 = no MTP, the baseline) it restarts llama-server on 8082, runs N Becky
# questions through a test Becky on 8091, and prints the GPU memory, the draft acceptance and the answer times.
# Usage:  bash ~/becky/mtp_gemma_try.sh                      (Q4_0 drafter, NS="0 1 2 3", N=100)
#         DRAFT=Q8_0 NCMOE=21 NS="0 2" bash ~/becky/mtp_gemma_try.sh
# Stop everything else first: tmux kill-server; pkill -f llama-server; pkill -f becky_server
set -u
N=${N:-100}
NS=${NS:-"0 1 2 3"}
DRAFT=${DRAFT:-Q4_0}
NCMOE=${NCMOE:-20}
NP=${NP:-3}
GDIR=/home/bottos/gguf/gemma4-qat-unsloth
MAIN=$GDIR/gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf
DFILE=$GDIR/MTP/mtp-gemma-4-26B-A4B-it-$DRAFT.gguf
OUT=/home/bottos/becky/runs/mtp_try
mkdir -p "$OUT"
[ -f "$MAIN" ] && [ -f "$DFILE" ] || { echo "missing $MAIN or $DFILE"; exit 1; }

# One test Becky on 8091 for all rounds (it only forwards to 8082).
if ! curl -s --max-time 2 http://127.0.0.1:8091/health >/dev/null; then
  tmux new -d -s beckymtp "/home/bottos/wikivenv/bin/python /home/bottos/becky/becky_server.py --host 127.0.0.1 --port 8091 --news-count 3 --log $OUT/server_log.jsonl --model gemma4-qat-unsloth --radio-gain 1.2 --zim /home/bottos/zim/wikipedia_en_all_nopic_2026-06.zim --backend openai --ollama http://127.0.0.1:8082 --think off 2>&1 | tee $OUT/becky.out"
fi

for n in $NS; do
  pkill -f llama-server; sleep 3
  if [ "$n" = "0" ]; then MORE=""; tag="nomtp"; else
    MORE="--model-draft $DFILE --spec-type draft-mtp -ngld 99 --spec-draft-n-max $n"; tag="mtp${n}_$DRAFT"; fi
  log=$OUT/llama_$tag.log
  tmux kill-session -t gemmamtp 2>/dev/null
  tmux new -d -s gemmamtp "GGUF=$MAIN NCMOE=$NCMOE NP=$NP MORE='$MORE' bash /home/bottos/becky/gemma_serve.sh > $log 2>&1"
  for i in $(seq 1 90); do grep -q "listening on" "$log" 2>/dev/null && break; tmux has-session -t gemmamtp 2>/dev/null || break; sleep 2; done
  if ! grep -q "listening on" "$log"; then
    echo "== $tag: llama-server did not start"; grep -m3 -i -E "error|failed|out of memory" "$log"; continue
  fi
  for i in $(seq 1 60); do curl -s --max-time 2 http://127.0.0.1:8091/health | grep -q '"warming": false' && break; sleep 2; done
  gpu=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader)
  d=$OUT/$tag; rm -rf "$d"; mkdir -p "$d"
  (cd "$d" && /home/bottos/wikivenv/bin/python /home/bottos/becky/becky_stress.py --n "$N" --url http://localhost:8091 > stress.log 2>&1
   /home/bottos/wikivenv/bin/python /home/bottos/becky/becky_stress.py --report > report.txt 2>&1)
  acc=$(grep -i -E "draft acceptance|accept" "$log" | tail -1)
  echo "== $tag  GPU $gpu"
  grep -E "^scored OK|^seconds" "$d/report.txt"
  [ -n "$acc" ] && echo "   last draft line: $acc"
done
pkill -f llama-server
echo "Results in $OUT (reports per round in $OUT/<round>/report.txt, llama logs in $OUT/llama_*.log)"
