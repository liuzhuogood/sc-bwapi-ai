#!/bin/bash
# bench_all.sh - model sweep + backend A/B on the real decision prompt.
# Runs detached (the ssh session here dies on long runs); everything goes to the log.
set -u
cd "$(dirname "$0")"
ts=$(date +%Y%m%d-%H%M%S)
out="logs/bench_all_$ts.log"
exec >> "$out" 2>&1
echo "=== bench start $(date) ==="
echo
echo "### 1. model sweep (direct HTTP, real decision prompt, n=3)"
for m in group/free group/bin auto/deepseek-v4.1-flash cf/glm-5.3-flash deepseek/deepseek-flash; do
  echo "--- $m"
  python3 -u gw_probe.py --model "$m" --n 3 --prompt-file /tmp/real_prompt.txt \
    --sys-file /tmp/sys_prompt.txt || echo "  sweep $m errored rc=$?"
done
echo
echo "### 2. backend A/B (pi CLI vs keep-alive HTTP vs fresh-socket HTTP)"
python3 -u llm_ab.py --n 6
echo "=== bench end $(date) ==="
