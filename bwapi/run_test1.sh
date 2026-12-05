#!/bin/bash
set -u
cd ~/sc-vm/ai/bwapi
ts=$(date +%Y%m%d-%H%M%S)
echo "$ts" > /tmp/test1.ts
./run_chain.sh --instance 1 --llm rules --seconds 400 --follow cycle --click "" > /tmp/c1.log 2>&1
sleep 12
./run_chain.sh --instance 2 --llm rules --seconds 400 --follow cycle --click "" > /tmp/c2.log 2>&1
# wait until both agents report the match running
for i in $(seq 1 180); do
  a=$(grep -l "RUNNING" logs/i1/agent_run_*.log 2>/dev/null | tail -1)
  b=$(grep -l "RUNNING" logs/i2/agent_run_*.log 2>/dev/null | tail -1)
  if [ -n "$a" ] && [ -n "$b" ]; then break; fi
  sleep 2
done
echo "[test1] match running, recording"
./record.py --instance 1 --out videos/t1_i1.mp4 --seconds 190 > /tmp/r1.log 2>&1 &
./record.py --instance 2 --out videos/t1_i2.mp4 --seconds 190 > /tmp/r2.log 2>&1 &
wait
echo "[test1] recording done"
