#!/usr/bin/env bash
# check.sh (no sudo): is Becky answering, how fast, and with which engine? Changes nothing (the questions appear in Becky's log).
F=0
ok()  { echo "OK       $*"; }
bad() { echo "PROBLEM  $*"; F=1; }
U=${URL:-http://127.0.0.1:8090}; W=1       # after a restart: wait until the server answers AND the model is loaded (3 minutes at most)
for i in $(seq ${TRIES:-180}); do
  H=$(curl -sf -m 2 "$U/health") && [ "$(jq -r .warming <<<"$H")" = false ] && { W=0; break; }
  [ "$i" = 3 ] && echo "         waiting until she is awake ..."
  sleep 1
done
if [ $W = 1 ] && [ -n "$H" ]; then
  echo "She is still waking up. This is not an error and nothing has to be undone: run this check again in a few minutes."; exit 2
fi
for u in becky-llm becky-server; do
  if systemctl is-active -q $u; then ok "$u is running"; else bad "$u is not running"; fi
done
if grep -q '^ExecStart=.*polystrata' /etc/systemd/system/becky-llm.service; then echo "         engine: PolyStrata"; else echo "         engine: llama-server"; fi
if grep -q -- "--think-hard on" /etc/systemd/system/becky-server.service; then echo "         thinks on hard questions: yes (the last two below take some seconds)"; HARD=1; else echo "         thinks on hard questions: no"; HARD=0; fi
echo "         Portuguese voice: $(curl -s -m 3 http://127.0.0.1:8093/health | jq -r .speaker | sed 's/^bf_isabella$/Isabella, the same as in English (bf_isabella)/; s/^beatriz$/Canora (beatriz)/; s/^emilia$/the oldest one (emilia)/')"
echo "         English voice: $(curl -s -m 3 http://127.0.0.1:8095/health | jq -r .speaker | sed 's/^bf_isabella$/Isabella (bf_isabella)/')"
if ss -Hltn "sport = :8082" | grep -q '127.0.0.1:8082'; then ok "the model can be reached only from the tower"; else bad "nothing listens on 127.0.0.1:8082"; fi
while IFS='|' read -r q want; do
  r=$(jq -n --arg q "$q" '{question:$q}' | curl -s -m 300 -w '\n%{time_total}' -H 'Content-Type: application/json' -d @- "$U/ask")
  a=$(head -n 1 <<<"$r" | jq -r '.answer // .error // "no answer"' 2>/dev/null)
  if grep -qiE "$want" <<<"$a"; then ok "$(tail -n 1 <<<"$r") s  $q -> $a"; else bad "$(tail -n 1 <<<"$r") s  $q -> $a"; fi
done < <(cat <<'END'
What is the capital of Australia?|canberra
Who wrote Moby-Dick?|melville
What is the largest planet in the solar system?|jupiter
Qual é a capital da Austrália?|camberra|canberra
END
[ $HARD = 1 ] && grep -q "def stuck_at" /home/bottos/becky/becky_think.py && cat <<'END'
Who invented Stack Chan?|ishikawa
Think carefully.|what is the question
END
[ $HARD = 1 ] && cat <<'END'
My train leaves at 14:35 and the ride takes 2 hours and 50 minutes. When do I arrive?|17:25|5:25
O filme começa às 20:45 e dura 1 hora e 50 minutos. A que horas termina?|22:35|22h35|10:35
END
)
echo "         graphics memory: $(nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader)"
echo "         RAM available: $(free -g | awk 'NR==2{print $7}') GB"
echo "         automatic restarts: model $(systemctl show becky-llm -p NRestarts --value), server $(systemctl show becky-server -p NRestarts --value)"
if [ $F = 0 ]; then echo "All good."; else echo "Something is wrong. Undo nothing yet: run it once more, and if it stays, show Claude this output."; fi
exit $F
