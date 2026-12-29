#!/usr/bin/env bash
# update4.sh (sudo): questions that start with "E" / "And" ("E qual é a capital da França?"). Two files; restarts Becky's server
# only. Works with or without update3.   sudo bash update4.sh undo   puts the old files back.
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update4}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update4-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update4-to.sha256 ) || stop "the files have changed since the update"
  cp -p "$B/becky_pt.py" "$B/becky_wiki.py" "$D/"; mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  ( cd "$T" && sha256sum -c --quiet $I/update4-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update4-from.sha256 ) || stop "the files in $D are not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_pt.py" "$D/becky_wiki.py" "$B/"
  install -m 664 "$T/becky_pt.py" "$T/becky_wiki.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_pt.py" "$D/becky_wiki.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl restart becky-server
echo "OK: done, and Becky's server is restarted."
