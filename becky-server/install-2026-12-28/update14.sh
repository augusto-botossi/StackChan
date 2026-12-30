#!/usr/bin/env bash
# update14.sh (sudo): writes down the robot's power, restarts and crashes (firmware 1.6.2.12 and newer) as "[power]" lines, and
# confirms restarts and crashes to the robot. Logs only; older firmware works as before. One changed file: becky_server.py.
# Only on top of update13, exactly as installed. Restarts the server if it is running.
#   sudo bash update14.sh undo   puts everything back to update13 (do this before update13.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
I=/home/bottos/src/battery-report; T=$I/tower; B=${BACKUP:-$I/backup-update14}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
put() {  # put FILE: replaces the live file in one step, never half written
  install -m 664 "$1" "$D/.becky_server.py.new"
  [ -n "$R" ] || chown bottos:bottos "$D/.becky_server.py.new"
  mv "$D/.becky_server.py.new" "$D/becky_server.py"
}
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update14-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update14-to.sha256 ) || stop "the files have changed since the update"
  put "$B/becky_server.py"
  ( cd "$D" && sha256sum -c --quiet $I/update14-from.sha256 ) || { echo "PROBLEM: $D is not the update13 version"; exit 1; }
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
elif [ -n "${1:-}" ]; then
  stop "unknown word '$1'"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update14-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update14-from.sha256 ) || stop "update13 is not installed exactly in $D"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_speech.py" "$B/"
  put "$T/becky_server.py"
  ( cd "$D" && sha256sum -c --quiet $I/update14-to.sha256 ) || { echo "PROBLEM: $D is not the new version; undo with: sudo bash $0 undo"; exit 1; }
  [ -n "$R" ] || chown -R bottos:bottos "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
