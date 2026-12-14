#!/usr/bin/env bash
# READ-ONLY: shows what uses disk space on the Dell. Deletes nothing.
# Usage: bash dell_disk_survey.sh > survey.txt 2>&1   (then paste survey.txt)
echo "== df"; df -h /
echo; echo "== Ollama models (ollama list) and what is loaded (ollama ps)"
ollama list 2>&1; ollama ps 2>&1
echo; echo "== Ollama store"; du -sh ~/.ollama 2>/dev/null; sudo -n du -sh /usr/share/ollama/.ollama 2>/dev/null || du -sh /usr/share/ollama 2>/dev/null
echo; echo "== Home folder, biggest first (depth 1)"; du -h --max-depth=1 ~ 2>/dev/null | sort -rh | head -20
echo; echo "== GGUF files"; ls -lhS ~/gguf ~/gguf/* 2>/dev/null | head -30
echo; echo "== tests, build and python envs"; du -sh ~/becky_tests ~/llama.cpp ~/hfvenv ~/.cache 2>/dev/null
echo; echo "== system: journal, apt cache, old logs, snaps"
journalctl --disk-usage 2>&1; du -sh /var/cache/apt /var/log /var/lib/snapd 2>/dev/null
echo; echo "== 25 biggest files over 500 MB under / (excluding /proc /sys /dev)"
find / -xdev -type f -size +500M -not -path "/proc/*" -printf '%s %p\n' 2>/dev/null | sort -rn | head -25 | awk '{printf "%.1f GB  %s\n",$1/1073741824,$2}'
