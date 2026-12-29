#!/usr/bin/env bash
# update3.sh (sudo): follow-up questions ("Em que ano foi isso?", "Where was he born?"). One changed file and one new one;
# restarts Becky's server only.   sudo bash update3.sh undo   puts it back (do this before update2.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update3}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update3-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update3-to.sha256 ) || stop "the files have changed since the update"
  cp -p "$B/becky_server.py" "$D/"; rm "$D/becky_follow.py"; mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  [ ! -e "$D/becky_follow.py" ] || stop "$D/becky_follow.py exists already"
  ( cd "$T" && sha256sum -c --quiet $I/update3-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update3-from.sha256 ) || stop "the file in $D is not the version this update is for"
  mkdir "$B"; cp -p "$D/becky_server.py" "$B/"
  install -m 664 "$T/becky_follow.py" "$T/becky_server.py" "$D/"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_follow.py" "$D/becky_server.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl restart becky-server
echo "OK: done, and Becky's server is restarted."
