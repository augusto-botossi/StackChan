#!/bin/bash
# knobs2.sh - thread-count and governor test for ONE model (default: the Qwen3-30B).
#
# Run as root, in the background:
#     sudo -v
#     nohup sudo bash ~/knobs2.sh > ~/knobs2_out.txt 2>&1 &
# For another model, give its path:   sudo bash ~/knobs2.sh /path/to/model.gguf
#
# Five settings, three rounds. The ORDER ROTATES each round, so a setting is not
# always run right after the same neighbour (heat, cache state). The governor is
# put back to its original value afterwards.

cd /home/bottos/llama.cpp || exit 1
MODEL="${1:-/usr/share/ollama/.ollama/models/blobs/sha256-78b329e716e7e9775973d392cd132b1f1ff1c8287a992887caeb6fd6c56ba9cc}"
if [ ! -r "$MODEL" ]; then echo "cannot read model file: $MODEL"; exit 1; fi

GOVF=/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
ORIG=""
if [ -r "$GOVF" ]; then ORIG=$(cat "$GOVF"); fi
echo "model: $MODEL"
echo "CPU governor at start: ${ORIG:-not available}"

setgov () {
  for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    echo "$1" > "$g"
  done
}
if [ -n "$ORIG" ]; then trap 'setgov "$ORIG"' EXIT; fi

run () {
  local label="$1" gov="$2" threads="$3"
  if [ -n "$gov" ]; then setgov "$gov"; fi
  local out tg
  out=$(./build/bin/llama-bench -m "$MODEL" -p 128 -n 64 -r 2 -t "$threads" < /dev/null 2>&1)
  tg=$(echo "$out" | grep tg64 | awk -F'|' '{print $(NF-1)}' | awk '{print $1}')
  if [ -n "$gov" ]; then setgov "$ORIG"; fi
  if [ -z "$tg" ]; then
    echo "  $label : no result"
    echo "$out" | grep -i -E "error|invalid" | head -2
    tg=0
  else
    echo "  $label : $tg"
  fi
  echo "$label|$tg" >> /tmp/knobs2.txt
  sleep 20
}

rm -f /tmp/knobs2.txt
echo "preloading the model file into memory..."
cat "$MODEL" > /dev/null

N=5
if [ -z "$ORIG" ]; then N=3; fi
for r in 1 2 3; do
  echo "round $r"
  for i in $(seq 0 $((N-1))); do
    idx=$(( (i + r - 1) % N ))
    case $idx in
      0) run "4 threads" "" 4 ;;
      1) run "5 threads" "" 5 ;;
      2) run "6 threads" "" 6 ;;
      3) run "4 threads + governor performance" performance 4 ;;
      4) run "5 threads + governor performance" performance 5 ;;
    esac
  done
done

echo "=== averages (tokens per second, generation)"
awk -F'|' '$2+0 > 0 { n[$1]++; s[$1]+=$2; if (!($1 in mn) || $2 < mn[$1]) mn[$1]=$2; if ($2 > mx[$1]) mx[$1]=$2 }
  END { for (k in n) printf "%-36s mean %.2f  min %.2f  max %.2f  (n=%d)\n", k, s[k]/n[k], mn[k], mx[k], n[k] }' /tmp/knobs2.txt | sort
echo "=== finished"
