#!/usr/bin/env bash
# update8.sh (sudo): Becky's Portuguese gets her English voice, Isabella (Kokoro bf_isabella). One changed file
# (becky_tts.py) and one new setting (becky-tts.service.d/isabella.conf). Canora stays installed.
# Restarts the Portuguese voice and then Becky's server, each only if it is running.
#   sudo bash update8.sh undo   goes back to Canora (beatriz).
set -euo pipefail
R=${ROOT:-}; D=$R/home/bottos/becky; S=$R/etc/systemd/system/becky-tts.service.d; C=$S/isabella.conf
T=/home/bottos/becky-test; I=/home/bottos/src/gemma-think-limit/install; B=${BACKUP:-$I/backup-update8}
stop() { echo "STOP: $*. Nothing changed."; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
if [ "${1:-}" = undo ]; then
  WANT=beatriz
  ( cd "$B" 2>/dev/null && sha256sum -c --quiet $I/update8-from.sha256 ) || stop "no complete backup in $B"
  ( cd "$D" && sha256sum -c --quiet $I/update8-to.sha256 ) || stop "the file has changed since the update"
  [ -e "$C" ] || stop "$C is missing"
  cp -p "$B/becky_tts.py" "$D/"; rm "$C"
  mv "$B" "$B.used-$(date +%Y%m%d-%H%M%S)"
else
  WANT=bf_isabella
  [ ! -e "$B" ] || stop "$B exists: the update is in already"
  [ ! -e "$C" ] || stop "$C exists already"
  [ -e "$S/canora.conf" ] || stop "$S/canora.conf is missing"
  ( cd "$T" && sha256sum -c --quiet $I/update8-to.sha256 ) || stop "the file in $T differs from the tested one"
  ( cd "$D" && sha256sum -c --quiet $I/update8-from.sha256 ) || stop "the file in $D is not the version this update is for"
  for f in kokoro/kokoro-v1.0.onnx kokoro/voices-v1.0.bin canora/g2p_pt.py; do [ -s /home/bottos/tts/$f ] || stop "/home/bottos/tts/$f is missing"; done
  mkdir "$B"; cp -p "$D/becky_tts.py" "$B/"
  install -m 664 "$T/becky_tts.py" "$D/"
  cat > "$C" <<'END'
[Unit]
Description=Becky Portuguese voice (Isabella, Kokoro bf_isabella)
[Service]
ExecStart=
ExecStart=/home/bottos/tts/kokoro/venv/bin/python /home/bottos/becky/becky_tts.py --engine kokoro --lang pt-br --port 8093
END
  chmod 644 "$C"
  [ -n "$R" ] || chown bottos:bottos "$D/becky_tts.py" "$B"
fi
[ -z "$R" ] || { echo "dry run done"; exit 0; }
systemctl daemon-reload
systemctl is-active -q becky-tts || { echo "OK: done. The Portuguese voice is stopped and stays stopped."; exit 0; }
systemctl restart becky-tts
for i in $(seq 40); do
  if curl -s -m 2 http://127.0.0.1:8093/health | grep -q "\"$WANT\""; then
    # her server keeps "Let me think about that" ready-made in the old voice, so it starts again too
    if systemctl is-active -q becky-server; then systemctl restart becky-server; fi
    echo "OK: done, and the Portuguese voice is now $WANT."; exit 0
  fi
  sleep 1
done
echo "PROBLEM: the new voice did not start in 40 seconds. See: journalctl -u becky-tts -n 20 --no-pager"
[ "$WANT" = beatriz ] || echo "To go back to Canora: sudo bash $0 undo"
exit 1
