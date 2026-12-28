#!/usr/bin/env bash
# install.sh (sudo): PolyStrata as Becky's model server, and thinking on hard questions. Starts and stops nothing.
# Everything it replaces is kept in backup/ next to this script; rollback.sh puts it back.
set -euo pipefail
R=${ROOT:-}                                   # ROOT=/some/folder: a dry run on copies
H=$R/home/bottos; I=/home/bottos/src/gemma-think-limit/install; T=/home/bottos/becky-test
S=$R/etc/systemd/system; B=${BACKUP:-$I/backup}
stop() { echo "STOP: $*"; exit 1; }
[ -n "$R" ] || [ "$(id -u)" = 0 ] || stop "run it with: sudo bash $0"
[ -f /home/bottos/polystrata/becky.json ] || [ -n "$R" ] || stop "run prepare.sh first. Nothing changed."
[ ! -e "$B" ] || stop "$B exists: it is installed already (or run rollback.sh first). Nothing changed."
( cd $I && sha256sum -c --quiet tested.sha256 ) || stop "a file differs from the tested one. Nothing changed."
for f in becky_server.py becky_speech.py; do cmp -s $H/becky/$f $T/$f.pre_think || stop "$H/becky/$f has changed since this was prepared. Nothing changed."; done
[ ! -e $H/becky/becky_think.py ] || stop "$H/becky/becky_think.py exists already. Nothing changed."
grep -q '^ExecStart=.*llama-server .*--port 8082' $S/becky-llm.service || stop "becky-llm.service is not the llama-server one. Nothing changed."
[ "$(grep -c '^ExecStart=.*becky_server.py' $S/becky-server.service)" = 1 ] && ! grep -q -- '--think-hard' $S/becky-server.service || stop "becky-server.service is not as expected. Nothing changed."
mkdir -p "$B"
cp -p $S/becky-llm.service $S/becky-server.service $H/becky/becky_server.py $H/becky/becky_speech.py "$B/"
for f in becky_server.py becky_speech.py becky_think.py; do install -m 664 $T/$f $H/becky/$f; done
[ -n "$R" ] || chown bottos:bottos $H/becky/becky_{server,speech,think}.py "$B"
install -m 644 $I/becky-llm.service $S/becky-llm.service
sed -i '/^ExecStart=.*becky_server.py/s/$/ --think-hard on/' $S/becky-server.service
[ -n "$R" ] || systemctl daemon-reload
echo "OK: installed. It takes effect when Becky is (re)started. The old files are in $B"
