#!/usr/bin/env bash
# update18.sh (sudo): an answer is never cut in the middle of a sentence or a number ("... em 12 de outubro de 149").
# Two changed files: becky_server.py, becky_wiki.py. Only on top of update17. Restarts the server if it is running.
#   sudo bash update18.sh undo   puts everything back to update17 (do this before update17.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky
I=/home/bottos/src/answer-cut; T=$I/tower; B=${BACKUP:-$I/backup-update18}; F="becky_server.py becky_wiki.py"
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
put() {  # put FOLDER: replaces each live file in one step, never half written
  for f in $F; do
    install -m 664 "$1/$f" "$D/.$f.new"
    [ -n "$R" ] || chown bottos:bottos "$D/.$f.new"
  done
  for f in $F; do mv "$D/.$f.new" "$D/$f"; done
}
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update18-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update18-to.sha256 ) || stop "the files have changed since the update"
  put "$B"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
elif [ -n "${1:-}" ]; then
  stop "unknown word '$1'"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update18-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update18-from.sha256 ) || stop "update17 is not installed exactly in $D"
  mkdir "$B"; for f in $F; do cp -p "$D/$f" "$B/"; done
  put "$T"
  ( cd "$D" && sha256sum -c --quiet $I/update18-to.sha256 ) || { echo "PROBLEM: $D is not the new version; undo with: sudo bash $0 undo"; exit 1; }
  [ -n "$R" ] || chown -R bottos:bottos "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
