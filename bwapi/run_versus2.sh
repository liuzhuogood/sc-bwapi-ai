#!/bin/bash
# 1v1 LAN, LLM-driven, camera follow=hero, record both views, then hstack+subs.
set -u
cd ~/sc-vm/ai/bwapi
pkill -f "agent.py --instance" 2>/dev/null
sleep 1
./run_chain.sh --instance 1 --llm auto --seconds 330 --follow hero --click "" > /tmp/v1.log 2>&1
sleep 12
./run_chain.sh --instance 2 --llm auto --seconds 330 --follow hero --click "" > /tmp/v2.log 2>&1
t1=$(cat /tmp/agent_ts_i1); t2=$(cat /tmp/agent_ts_i2)
for i in $(seq 1 150); do
  if grep -q RUNNING "logs/i1/agent_run_$t1.log" 2>/dev/null && grep -q RUNNING "logs/i2/agent_run_$t2.log" 2>/dev/null; then break; fi
  sleep 2
done
echo "[versus2] $t1 $t2 running"
./record.py --instance 1 --out videos/v2_i1.mp4 --seconds 300 > /tmp/vr1.log 2>&1 &
./record.py --instance 2 --out videos/v2_i2.mp4 --seconds 300 > /tmp/vr2.log 2>&1 &
wait
echo "[versus2] recording done"
ffmpeg -hide_banner -loglevel warning -y -i videos/v2_i1.mp4 -i videos/v2_i2.mp4 \
  -filter_complex "[0:v]scale=640:480,setsar=1[a];[1:v]scale=640:480,setsar=1[b];[a][b]hstack=inputs=2[v]" \
  -map "[v]" -c:v libx264 -preset veryfast -crf 22 -pix_fmt yuv420p -movflags +faststart videos/versus2_raw.mp4
echo "[versus2] hstack done"
python3 subtitles.py --left "logs/i1/strategy-$t1.log" --right "logs/i2/strategy-$t2.log" \
  --left-meta videos/v2_i1.stats.json --right-meta videos/v2_i2.stats.json \
  --video videos/versus2_raw.mp4 --out-video videos/versus2.mp4 --out videos/versus2.ass
echo "[versus2] subtitles done"
