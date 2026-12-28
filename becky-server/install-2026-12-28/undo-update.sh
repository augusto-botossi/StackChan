#!/usr/bin/env bash
# undo-update.sh (sudo): puts back the two files and the old Portuguese voice, and restarts both services.
# KEEP_VOICE=1 keeps Canora and only puts the files back.
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; U=$R/etc/systemd/system/becky-tts.service.d
I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update}
stop() { echo "STOP: $*"; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update-from.sha256 ) || stop "no complete backup in $B. Nothing changed."
( cd "$D" && sha256sum -c --quiet $I/update-to.sha256 ) || stop "a file in $D has changed since the update. Nothing changed."
cp -p "$B/becky_server.py" "$B/becky_think.py" "$D/"
[ -n "${KEEP_VOICE:-}" ] || { rm -f "$U/canora.conf"; rmdir "$U" 2>/dev/null || true; }
mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl daemon-reload
systemctl restart becky-tts
for i in $(seq 60); do curl -sf -m 1 http://127.0.0.1:8093/health >/dev/null && break; sleep 1; done
systemctl restart becky-server
echo "OK: the version before the update is back and running."
