#!/usr/bin/env bash
# Checks which "thinking off" fields the Qwen4 llama-server accepts, and the speed of one answer.
# Run in a second window while qwen4_serve.sh is running. Usage: bash qwen4_check.sh
URL=${URL:-http://127.0.0.1:8080}
ask() {  # $1 = label, $2 = extra JSON fields
  local body
  body=$(printf '{"model":"qwen4","stream":false,"temperature":0,"max_tokens":45,%s"messages":[{"role":"system","content":"Answer in one short sentence."},{"role":"user","content":"What is the capital of Brazil?"}]}' "$2")
  echo "== $1"
  curl -s -w '\nHTTP %{http_code}, %{time_total} s\n' -H 'Content-Type: application/json' -d "$body" "$URL/v1/chat/completions" \
    | python3 -c 'import sys,json
raw=sys.stdin.read().rstrip("\n"); js,_,tail=raw.rpartition("\n")
try:
    d=json.loads(js); m=d["choices"][0]["message"]; t=d.get("timings",{})
    print("answer:", repr(m.get("content"))); print("thinking text:", len(m.get("reasoning_content") or ""), "chars")
    print("tokens:", d.get("usage"), "| gen tok/s:", round(t.get("predicted_per_second",0),1), "| prompt tok/s:", round(t.get("prompt_per_second",0),1))
except Exception as e:
    print("raw:", js[:300])
print(tail)'
}
ask "server default (--reasoning off)" ''
ask 'reasoning_effort "off"' '"reasoning_effort":"off",'
ask 'reasoning_effort "none"' '"reasoning_effort":"none",'
ask 'Becky default (none + enable_thinking false)' '"reasoning_effort":"none","chat_template_kwargs":{"enable_thinking":false},'
ask 'enable_thinking false only' '"chat_template_kwargs":{"enable_thinking":false},'
