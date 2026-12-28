#!/usr/bin/env bash
# rollback.sh (sudo): puts back exactly what install.sh replaced, and starts Becky with it. ~/polystrata stays, unused.
set -euo pipefail
R=${ROOT:-}; H=$R/home/bottos; I=/home/bottos/src/gemma-think-limit/install; S=$R/etc/systemd/system; B=${BACKUP:-$I/backup}
[ -n "$R" ] || [ "$(id -u)" = 0 ] || { echo "STOP: run it with: sudo bash $0"; exit 1; }
for f in becky-llm.service becky-server.service becky_server.py becky_speech.py; do [ -f "$B/$f" ] || { echo "STOP: $B/$f is missing. Nothing changed."; exit 1; }; done
[ -n "$R" ] || systemctl stop becky-server becky-llm
install -m 644 "$B/becky-llm.service" "$B/becky-server.service" $S/
cp -p "$B/becky_server.py" "$B/becky_speech.py" $H/becky/
rm -f $H/becky/becky_think.py
mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
[ -n "$R" ] && { echo "dry run done"; exit 0; }
systemctl daemon-reload
systemctl start becky-llm becky-server
echo "OK: Becky is back on llama-server, without thinking. Check with: bash $I/check.sh"
