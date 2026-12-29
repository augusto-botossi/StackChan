#!/usr/bin/env bash
# update10.sh (sudo): "A que horas abre o museu?" / "What time does the museum open?" no longer get the current time, and a hard
# question during start-up gets "I am still waking up". Also from the first voice trial of the forecast: "os outros dias da
# semana", the pause after "Sim.", and working notes that were part of an answer. Six changed files. Restarts the server if it is running.
#   sudo bash update10.sh undo   puts everything back (do this before update9.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update10}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update10-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update10-to.sha256 ) || stop "the files have changed since the update"
  cp -p "$B/becky_server.py" "$B/becky_pt.py" "$B/becky_tasks.py" "$B/becky_weather.py" "$B/becky_speech.py" "$B/becky_think.py" "$D/"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update10-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update10-from.sha256 ) || stop "the files in $D are not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_pt.py" "$D/becky_tasks.py" "$D/becky_weather.py" "$D/becky_speech.py" "$D/becky_think.py" "$B/"
  install -m 664 "$T/becky_server.py" "$T/becky_pt.py" "$T/becky_tasks.py" "$T/becky_weather.py" "$T/becky_speech.py" "$T/becky_think.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_server.py" "$D/becky_pt.py" "$D/becky_tasks.py" "$D/becky_weather.py" "$D/becky_speech.py" "$D/becky_think.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
