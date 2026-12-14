#!/bin/bash
# knobs.sh - test a few llama.cpp settings on the plain Qwen3.6 Q4_K_M file.
#
# Run as root, in the background:
#     sudo -v
#     nohup sudo bash ~/knobs.sh > ~/knobs_out.txt 2>&1 &
# Then, when `tail -2 ~/knobs_out.txt` says "=== finished":
#     cat ~/knobs_out.txt
#
# Each setting is run 3 times, alternating with the others, so heat and the
# machine's own 10-20% drift affect all of them equally. The governor is set back
# to its original value afterwards.

cd /home/bottos/llama.cpp || exit 1
QPL=$(find /home/bottos/gguf -name "Qwen_Qwen3.6-35B-A3B-Q4_K_M*.gguf" | head -1)
if [ -z "$QPL" ]; then echo "plain Q4_K_M file not found under ~/gguf"; exit 1; fi

GOVF=/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
ORIG=""
if [ -r "$GOVF" ]; then ORIG=$(cat "$GOVF"); fi
echo "file: $QPL"
echo "CPU governor at start: ${ORIG:-not available}"

setgov () {
  for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    echo "$1" > "$g"
  done
}
if [ -n "$ORIG" ]; then trap 'setgov "$ORIG"' EXIT; fi

run () {
  local label="$1" gov="$2"
  shift 2
  if [ -n "$gov" ]; then setgov "$gov"; fi
  local out tg
  out=$(./build/bin/llama-bench -m "$QPL" -p 128 -n 64 -r 2 "$@" < /dev/null 2>&1)
  tg=$(echo "$out" | grep tg64 | awk -F'|' '{print $(NF-1)}' | awk '{print $1}')
  if [ -n "$gov" ]; then setgov "$ORIG"; fi
  if [ -z "$tg" ]; then
    echo "  $label : no result (option rejected?)"
    echo "$out" | grep -i -E "error|invalid" | head -2
    tg=0
  else
    echo "  $label : $tg"
  fi
  echo "$label|$tg" >> /tmp/knobs.txt
  sleep 20
}

rm -f /tmp/knobs.txt
echo "preloading the model file into memory..."
cat "$QPL" > /dev/null

for r in 1 2 3; do
  echo "round $r"
  run "A baseline, 4 threads" "" -t 4
  run "B 5 threads" "" -t 5
  run "C 4 threads, pinned" "" -t 4 --cpu-strict 1
  run "D 4 threads, poll 100" "" -t 4 --poll 100
  if [ -n "$ORIG" ]; then
    run "E governor performance" performance -t 4
  fi
done

echo "=== averages (tokens per second, generation)"
awk -F'|' '$2+0 > 0 { n[$1]++; s[$1]+=$2; if (!($1 in mn) || $2 < mn[$1]) mn[$1]=$2; if ($2 > mx[$1]) mx[$1]=$2 }
  END { for (k in n) printf "%-28s mean %.2f  min %.2f  max %.2f  (n=%d)\n", k, s[k]/n[k], mn[k], mx[k], n[k] }' /tmp/knobs.txt | sort
echo "=== finished"
