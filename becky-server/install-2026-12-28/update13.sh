#!/usr/bin/env bash
# update13.sh (sudo): writes down why the sound stopped (X-Becky-Link, firmware 1.6.2.11 and newer): losses of the Wi-Fi connection,
# the longest wait for data in the last answer, free memory, and what the kernel saw on the connection. Logs only; older firmware
# works as before. Two changed files: becky_server.py and becky_speech.py.
# Restarts the server if it is running.
#   sudo bash update13.sh undo   puts everything back (do this before update12.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update13}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update13-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update13-to.sha256 ) || stop "the files have changed since the update"
  cp -p "$B/becky_server.py" "$B/becky_speech.py" "$D/"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update13-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update13-from.sha256 ) || stop "the files in $D are not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_speech.py" "$B/"
  install -m 664 "$T/becky_server.py" "$T/becky_speech.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_server.py" "$D/becky_speech.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
