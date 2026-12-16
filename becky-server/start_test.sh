#!/bin/bash
# start_test.sh - run a TEST Becky from ~/becky-test on port 8091, with the same options as the live service.
# The live service (port 8090, ~/becky) is not touched. Stop the test with: tmux kill-session -t beckytest
# Usage (on the tower):  bash ~/becky-test/start_test.sh
set -e
UNIT=/etc/systemd/system/becky-server.service
CMD=$(python3 - "$UNIT" <<'EOF'
import re, sys
text = open(sys.argv[1]).read().replace("\\\n", " ")
line = next(l for l in text.splitlines() if l.startswith("ExecStart="))[len("ExecStart="):]
line = re.sub(r"/becky/becky_server\.py", "/becky-test/becky_server.py", line)
line = re.sub(r"--port\s+\d+", "", line) + " --port 8091"
line = re.sub(r"--log\s+\S+", "", line) + " --log /home/bottos/becky-test/becky_server_log.jsonl"   # never the live log
print(re.sub(r"\s+", " ", line).strip())
EOF
)
echo "test command: $CMD"
tmux kill-session -t beckytest 2>/dev/null || true
cd ~/becky-test
touch ~/becky/.stay_on
tmux new-session -d -s beckytest "PYTHONUNBUFFERED=1 $CMD 2>&1 | tee ~/becky-test/test_server.out"
echo "started; waiting for the warm-up ..."
for i in $(seq 1 60); do
  grep -q "model loaded" ~/becky-test/test_server.out 2>/dev/null && break
  sleep 2
done
tail -5 ~/becky-test/test_server.out
