#!/usr/bin/env bash
# update15.sh (sudo): the tower part of firmware 1.6.2.13. After a Wi-Fi reconnect the robot gets the rest of the answer over its new
# connection, and the "[link]" line tells what began and what ended a gap. Older firmware works as before.
# Two changed files: becky_server.py and becky_speech.py. Only on top of update14. Restarts the server if it is running.
#   sudo bash update15.sh undo   puts everything back to update14 (do this before update14.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
I=/home/bottos/src/gap-fix; T=$I/tower; B=${BACKUP:-$I/backup-update15}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
put() {  # put FOLDER: replaces both live files, each in one step, never half written
  for f in becky_speech.py becky_server.py; do
    install -m 664 "$1/$f" "$D/.$f.new"
    [ -n "$R" ] || chown bottos:bottos "$D/.$f.new"
  done
  for f in becky_speech.py becky_server.py; do mv "$D/.$f.new" "$D/$f"; done
}
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update15-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update15-to.sha256 ) || stop "the files have changed since the update"
  put "$B"
  ( cd "$D" && sha256sum -c --quiet $I/update15-from.sha256 ) || { echo "PROBLEM: $D is not the update14 version"; exit 1; }
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
elif [ -n "${1:-}" ]; then
  stop "unknown word '$1'"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update15-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update15-from.sha256 ) || stop "update14 is not installed exactly in $D"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_speech.py" "$B/"
  put "$T"
  ( cd "$D" && sha256sum -c --quiet $I/update15-to.sha256 ) || { echo "PROBLEM: $D is not the new version; undo with: sudo bash $0 undo"; exit 1; }
  [ -n "$R" ] || chown -R bottos:bottos "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
