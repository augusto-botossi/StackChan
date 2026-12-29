#!/usr/bin/env bash
# update11.sh (sudo): a complete question about something else no longer gets the forecast because of a weather word in it
# ("Qual é a altura do pico da neblina?"), and "E a previsão de neve?" keeps the days you asked about. Two changed files.
# Restarts the server if it is running.
#   sudo bash update11.sh undo   puts everything back (do this before update10.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update11}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update11-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update11-to.sha256 ) || stop "the files have changed since the update"
  cp -p "$B/becky_server.py" "$B/becky_weather.py" "$D/"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update11-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update11-from.sha256 ) || stop "the files in $D are not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_weather.py" "$B/"
  install -m 664 "$T/becky_server.py" "$T/becky_weather.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_server.py" "$D/becky_weather.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
