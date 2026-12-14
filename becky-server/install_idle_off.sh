#!/bin/bash
# install_idle_off.sh - check every 10 minutes whether Becky is idle, and switch the tower off after IDLE_MIN.
# Run once on the tower:   sudo bash ~/becky/install_idle_off.sh            (default 120 minutes)
#                          sudo IDLE_MIN=90 bash ~/becky/install_idle_off.sh
# Turn it off again:       sudo systemctl disable --now becky-idle-off.timer
set -e
U="${SUDO_USER:-$USER}"
H=$(getent passwd "$U" | cut -d: -f6)
D="$H/becky"
IDLE_MIN=${IDLE_MIN:-120}
[ -f "$D/becky_idle_off.sh" ] || { echo "not found: $D/becky_idle_off.sh"; exit 1; }

cat > /etc/systemd/system/becky-idle-off.service << UNIT
[Unit]
Description=Switch the tower off when Becky is idle

[Service]
Type=oneshot
Environment=IDLE_MIN=$IDLE_MIN LOG=$D/becky_server_log.jsonl STAY_ON=$D/.stay_on PORT=8090
ExecStart=/bin/bash $D/becky_idle_off.sh
UNIT

cat > /etc/systemd/system/becky-idle-off.timer << UNIT
[Unit]
Description=Check every 10 minutes whether Becky is idle

[Timer]
OnBootSec=15min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now becky-idle-off.timer
systemctl list-timers --no-pager becky-idle-off.timer
echo
echo "Switches off after $IDLE_MIN idle minutes. Dry check now:  DRY=1 bash $D/becky_idle_off.sh"
echo "Keep it on for a while:  touch $D/.stay_on   (rm $D/.stay_on to allow switching off again)"
echo "Log:  journalctl -u becky-idle-off"
