#!/usr/bin/env bash
# update2.sh (sudo): "Perfect. Think carefully." and "think very carefully" are understood too. One file; restarts Becky's server only.
# sudo bash update2.sh undo   puts the old file back (do this before undo-update.sh).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update2}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update2-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update2-to.sha256 ) || stop "becky_think.py has changed since the update"
  cp -p "$B/becky_think.py" "$D/"; mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update2-to.sha256 ) || stop "the file in $T differs from the tested one"
  ( cd "$D" && sha256sum -c --quiet $I/update2-from.sha256 ) || stop "the file in $D is not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_think.py" "$B/"; install -m 664 "$T/becky_think.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_think.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl restart becky-server
echo "OK: done, and Becky's server is restarted."
