#!/bin/bash
set -u
cd ~/sc-vm/ai/bwapi
pkill -f "agent.py --instance" 2>/dev/null
sleep 1
./run_chain.sh --instance 1 --llm rules --seconds 300 --follow cycle --click "" > /tmp/c1.log 2>&1
sleep 12
./run_chain.sh --instance 2 --llm rules --seconds 300 --follow cycle --click "" > /tmp/c2.log 2>&1
t1=$(cat /tmp/agent_ts_i1); t2=$(cat /tmp/agent_ts_i2)
for i in $(seq 1 150); do
  if grep -q RUNNING "logs/i1/agent_run_$t1.log" 2>/dev/null && grep -q RUNNING "logs/i2/agent_run_$t2.log" 2>/dev/null; then break; fi
  sleep 2
done
echo "[test2] $t1 $t2 running"
./record.py --instance 1 --out videos/t2_i1.mp4 --seconds 200 > /tmp/r1.log 2>&1 &
./record.py --instance 2 --out videos/t2_i2.mp4 --seconds 200 > /tmp/r2.log 2>&1 &
wait
echo "[test2] recording done"
