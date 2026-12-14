#!/usr/bin/env bash
# becky_idle_off.sh - switch the tower off when Becky has not been used for a while.
# Run every 10 minutes by the becky-idle-off.timer (install: sudo bash ~/becky/install_idle_off.sh).
#
# "Used" means any of these, so the tower never switches off under you:
#   - Becky answered a question within the last IDLE_MIN minutes (her log file, or the log of a test Becky
#     under ~/becky/runs/, was written), or the tower booted less than IDLE_MIN minutes ago
#   - something is connected right now to SSH/scp (22), Becky (8090), a test Becky (8091) or the model (8082),
#     e.g. the radio is playing or a file is being copied
#   - someone is logged in (an open SSH session)
#   - the file ~/becky/.stay_on exists  (touch ~/becky/.stay_on to keep it on; rm it to allow off again)
#
# Test without switching off:  DRY=1 bash ~/becky/becky_idle_off.sh
# Log:                         journalctl -u becky-idle-off
set -u
IDLE_MIN=${IDLE_MIN:-120}
LOG=${LOG:-/home/bottos/becky/becky_server_log.jsonl}
STAY_ON=${STAY_ON:-/home/bottos/becky/.stay_on}
PORT=${PORT:-8090}
PORTS=${PORTS:-"22 $PORT 8091 8082"}
RUN_LOGS=${RUN_LOGS:-/home/bottos/becky/runs}
DRY=${DRY:-0}

now=$(date +%s)
up=$(cut -d. -f1 /proc/uptime)
last=$(( now - up ))                                  # boot time
for f in "$LOG" "$RUN_LOGS"/*/server_log.jsonl "$RUN_LOGS"/*/stress_results.jsonl; do
  [ -f "$f" ] || continue
  lm=$(stat -c %Y "$f")
  [ "$lm" -gt "$last" ] && last=$lm                   # last answer (live or test Becky), if after boot
done
idle=$(( (now - last) / 60 ))

reason=""
[ -e "$STAY_ON" ] && reason="$STAY_ON exists"
users=$(who | wc -l)
[ "$users" -gt 0 ] && reason="${reason:+$reason, }$users login(s)"
for p in $PORTS; do
  conns=$(ss -Htn state established "( sport = :$p )" 2>/dev/null | wc -l)
  [ "$conns" -gt 0 ] && reason="${reason:+$reason, }$conns connection(s) to port $p"
done

if [ -n "$reason" ]; then
  echo "idle ${idle} min; staying on ($reason)"
  exit 0
fi
if [ "$idle" -lt "$IDLE_MIN" ]; then
  echo "idle ${idle} of ${IDLE_MIN} min; staying on"
  exit 0
fi
echo "idle ${idle} min (limit ${IDLE_MIN}); switching off"
[ "$DRY" = "1" ] && { echo "(DRY=1: not switching off)"; exit 0; }
systemctl poweroff
