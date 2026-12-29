#!/usr/bin/env bash
# update5.sh (sudo): longer conversations. One changed file (becky_server.py), one new one (becky_talk.py) and one more option
# in becky-server.service (--talk-minutes 10). Restarts Becky's server if it is running; does not start it if it is stopped.
#   sudo bash update5.sh undo   puts everything back (do this before update4.sh undo or update3.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; S=$R/etc/systemd/system/becky-server.service
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update5}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update5-from.sha256 && [ -s becky-server.service ] ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update5-to.sha256 ) || stop "the files have changed since the update"
  cmp -s <(sed 's/ --talk-minutes 10$//' "$S") "$B/becky-server.service" || stop "$S has changed since the update"
  cp -p "$B/becky_server.py" "$D/"; cp -p "$B/becky-server.service" "$S"; rm "$D/becky_talk.py"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  [ ! -e "$D/becky_talk.py" ] || stop "$D/becky_talk.py exists already"
  ( cd "$T" && sha256sum -c --quiet $I/update5-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update5-from.sha256 ) || stop "the file in $D is not the version this update is for"
  [ "$(grep -c '^ExecStart=.*becky_server\.py .*[^\\]$' "$S")" = 1 ] && ! grep -q talk-minutes "$S" || stop "$S does not look as expected"
  mkdir "$B"; cp -p "$D/becky_server.py" "$S" "$B/"
  install -m 664 "$T/becky_talk.py" "$T/becky_server.py" "$D/"
  sed -i '/^ExecStart=.*becky_server\.py /s/$/ --talk-minutes 10/' "$S"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_talk.py" "$D/becky_server.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl daemon-reload
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
