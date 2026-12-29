#!/usr/bin/env bash
# update9.sh (sudo): the weather forecast. Two changed files (becky_server.py, becky_talk.py), one new one (becky_weather.py), one more option in
# becky-server.service (--weather) and a small private file with the rounded home position. Restarts the server if it is running.
#   sudo bash update9.sh undo   puts everything back (do this before update8.sh undo).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; S=$R/etc/systemd/system/becky-server.service; H=${LOC_HOME:-/home/bottos}
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update9}
OPT=' --weather /home/bottos/becky/weather.json'
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update9-from.sha256 && [ -s becky-server.service ] ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update9-to.sha256 ) || stop "the files have changed since the update"
  cmp -s <(sed "s|$OPT\$||" "$S") "$B/becky-server.service" || stop "$S has changed since the update"
  cp -p "$B/becky_server.py" "$B/becky_talk.py" "$D/"; cp -p "$B/becky-server.service" "$S"; rm "$D/becky_weather.py"; rm -f "$D/weather.json"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  [ ! -e "$D/becky_weather.py" ] || stop "$D/becky_weather.py exists already"
  ( cd "$T" && sha256sum -c --quiet $I/update9-to.sha256 ) || stop "the files in $T differ from the tested ones"
  ( cd "$D" && sha256sum -c --quiet $I/update9-from.sha256 ) || stop "the files in $D are not the version this update is for"
  [ "$(grep -c '^ExecStart=.*becky_server\.py .*[^\\]$' "$S")" = 1 ] && ! grep -q -e '--weather' "$S" || stop "$S does not look as expected"
  mkdir "$B"; cp -p "$D/becky_server.py" "$D/becky_talk.py" "$S" "$B/"
  install -m 664 "$T/becky_weather.py" "$T/becky_talk.py" "$T/becky_server.py" "$D/"
  sed -i "/^ExecStart=.*becky_server\.py /s|\$|$OPT|" "$S"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_weather.py" "$D/becky_talk.py" "$D/becky_server.py" "$B"
  # the home position: rounded, from the one the radio looked up earlier, if that is in the town of --home-place
  if [ ! -e "$D/weather.json" ]; then
    TOWN=$(sed -n 's/^ExecStart=.* --home-place \([^, ]*\),.*/\1/p' "$S")
    if [ -z "$TOWN" ] || ! HOME=$H python3 "$D/becky_weather.py" --file "$D/weather.json" --from-location "$TOWN"; then
      echo "Set the home position, with your own numbers (no restart needed):"
      echo "  python3 ~/becky/becky_weather.py --set LATITUDE LONGITUDE"
    fi
    [ -n "$R" ] || [ ! -e "$D/weather.json" ] || chown bottos:bottos "$D/weather.json"
  fi
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl daemon-reload
if systemctl is-active -q becky-server; then systemctl restart becky-server; echo "OK: done, and Becky's server is restarted."
else echo "OK: done. Becky's server is stopped and stays stopped; start her as usual."; fi
