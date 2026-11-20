#!/bin/bash
# install_becky_service.sh - make the Becky server start at every boot (systemd).
# Run once on the Dell:   sudo bash ~/becky/install_becky_service.sh
# Stop a server you started by hand first (Ctrl+C), or the port will be busy.
set -e
U="${SUDO_USER:-$USER}"
H=$(getent passwd "$U" | cut -d: -f6)
D="$H/becky"
if [ ! -f "$D/becky_server.py" ]; then echo "not found: $D/becky_server.py"; exit 1; fi

cat > /etc/systemd/system/becky-server.service << UNIT
[Unit]
Description=Becky brain server
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Environment=PYTHONUNBUFFERED=1
User=$U
WorkingDirectory=$D
ExecStart=/usr/bin/python3 $D/becky_server.py --host 0.0.0.0 --port 8090 --news-count 3 --log $D/becky_server_log.jsonl
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable becky-server
systemctl restart becky-server      # also picks up a changed unit or changed server files
sleep 5
systemctl --no-pager --lines=6 status becky-server
echo
echo "Check:  curl http://localhost:8090/health"
echo "Log:    journalctl -u becky-server -f     (the start-up and warm-up lines appear within seconds)"
