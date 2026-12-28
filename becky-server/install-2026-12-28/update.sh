#!/usr/bin/env bash
# update.sh (sudo): 1. Becky notices when she repeats herself while thinking, asks for a missing question, knows StackChan;
# 2. her Portuguese voice becomes Canora (Beatriz), the switch that was prepared on 2026-12-25 but never made.
# Then it restarts the Portuguese voice and Becky (not the model). undo-update.sh puts everything back.
set -euo pipefail
R=${ROOT:-}                                   # ROOT=/some/folder: a dry run on copies
D=$R/home/bottos/becky; U=$R/etc/systemd/system/becky-tts.service.d
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update}
stop() { echo "STOP: $*"; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
[ ! -e "$B" ] || stop "$B exists: the update is in already (or run undo-update.sh first). Nothing changed."
( cd "$T" && sha256sum -c --quiet $I/update-to.sha256 ) || stop "a file in $T differs from the tested one. Nothing changed."
( cd "$D" && sha256sum -c --quiet $I/update-from.sha256 ) || stop "a file in $D is not the version this update is for. Nothing changed."
[ ! -e "$U" ] || stop "$U exists already. Nothing changed."
for f in model.onnx config.json g2p_pt.py voices/beatriz.bin; do [ -s /home/bottos/tts/canora/$f ] || stop "Canora is not complete ($f). Nothing changed."; done
mkdir "$B"
cp -p "$D/becky_server.py" "$D/becky_think.py" "$B/"
install -m 664 "$T/becky_server.py" "$T/becky_think.py" "$D/"
[ -n "$R" ] || chown bottos:bottos "$D/becky_server.py" "$D/becky_think.py" "$B"
mkdir -p "$U"
cat > "$U/canora.conf" <<'END'
[Unit]
Description=Becky Portuguese voice (Canora beatriz)
[Service]
ExecStart=
ExecStart=/home/bottos/tts/kokoro/venv/bin/python /home/bottos/becky/becky_tts.py --engine canora --port 8093
END
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl daemon-reload
systemctl restart becky-tts
for i in $(seq 60); do curl -sf -m 1 http://127.0.0.1:8093/health | grep -q beatriz && break; sleep 1; done   # Becky makes "Deixa eu pensar" when she starts
curl -sf -m 1 http://127.0.0.1:8093/health | grep -q beatriz && echo "OK: the Portuguese voice is Canora (Beatriz)" || echo "PROBLEM: the Portuguese voice did not start; see: journalctl -u becky-tts -n 20"
systemctl restart becky-server
echo "OK: updated and restarted. The old files are in $B"
