#!/bin/bash
# Two-VM 1v1 end to end: clean both VMs -> host/join ini -> two LLM agents ->
# two recorders -> hstack -> subtitles burned in (idea field = the model's own
# reasoning).
#
#   ./versus_run.sh --rec 300 --seconds 340 --llm http --llm-model deepseek/deepseek-flash
#
# Everything after "--" is forwarded to both agent.py runs.
set -u
cd "$(dirname "$0")"
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
GU=(-gu Administrator -gp 1)
REC=300
SECS=340
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --rec) REC="$2"; shift 2 ;;
    --rec=*) REC="${1#*=}"; shift ;;
    --seconds) SECS="$2"; shift 2 ;;
    --seconds=*) SECS="${1#*=}"; shift ;;
    --) shift; ARGS+=("$@"); break ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p logs/i1 logs/i2 videos
# rsync drops the +x bit: subtitles.py silently "Permission denied" once and the
# run still reported success because nobody checked the output file.
chmod +x agent.py bridge.py record.py subtitles.py shot.py ../input.py 2>/dev/null || true
echo "[versus] $TS rec=${REC}s agent=${SECS}s args=${ARGS[*]:-}"

# VMware Tools answers a few seconds after `start`, and runProgramInGuest fails
# silently before that - on 2026-12-04 that left i1 in SINGLE_PLAYER while i2
# waited in the LAN lobby for a game that was never created.
wait_guest() {
  local VMX="$1" n=0
  while [ $n -lt 60 ]; do
    if "$V" "${GU[@]}" listProcessesInGuest "$VMX" >/dev/null 2>&1; then
      return 0
    fi
    n=$((n + 1)); sleep 2
  done
  echo "[versus] guest $(basename "$VMX") never answered"; return 1
}

pkill -f "agent.py --instance" 2>/dev/null
pkill -f "record.py --instance" 2>/dev/null
sleep 1

# 1) clean boot both guests (a stale StarCraft poisons the shared-memory table)
for i in 1 2; do
  VMX="$HOME/sc-vm/SC-XP-$i.vmx"
  "$V" stop "$VMX" hard >/dev/null 2>&1
  sleep 2
  "$V" start "$VMX" nogui >/dev/null 2>&1
done
for i in 1 2; do
  wait_guest "$HOME/sc-vm/SC-XP-$i.vmx" || exit 1
done

# 2) guest ini: i1 creates ("host"), i2 joins ("join"); verify by reading back
for i in 1 2; do
  VMX="$HOME/sc-vm/SC-XP-$i.vmx"
  "$V" "${GU[@]}" copyFileFromHostToGuest "$VMX" "$PWD/edit_ini2.py" \
    "C:\\sc-ai\\edit_ini2.py" >/dev/null 2>&1
done
# NOTE: runProgramInGuest on python.exe directly fails with exit code 2 on this
# XP image (worked only through cmd.exe) - go through cmd and keep the output.
for i in 1 2; do
  mode_arg=host; [ "$i" = 2 ] && mode_arg=join
  "$V" "${GU[@]}" runProgramInGuest "$HOME/sc-vm/SC-XP-$i.vmx" \
    "C:\\Windows\\system32\\cmd.exe" \
    "/c C:\\Python34\\python.exe C:\\sc-ai\\edit_ini2.py $mode_arg > C:\\ini_edit.txt 2>&1"
done
for i in 1 2; do
  VMX="$HOME/sc-vm/SC-XP-$i.vmx"
  ini=/tmp/versus_ini_$i.ini
  "$V" "${GU[@]}" copyFileFromGuestToHost "$VMX" \
    "C:\\StarCraft\\bwapi-data\\bwapi.ini" "$ini" >/dev/null 2>&1
  mode=$(grep -m1 "^auto_menu" "$ini" | tr -d "\r" | cut -d= -f2 | tr -d " ")
  echo "[versus] i$i auto_menu=$mode"
  [ "$mode" = "LAN" ] || { echo "[versus] i$i ini not LAN, abort"; exit 1; }
done

# 3) agents + bridges + games (run_chain.sh pushes bridge.py and starts the game)
./run_chain.sh --instance 1 --click "" --seconds "$SECS" \
  ${ARGS[@]+"${ARGS[@]}"} > "logs/i1/chain_$TS.log" 2>&1
i1log=$(grep -o 'logs/i[0-9]*/agent_run_[0-9-]*\.log' "logs/i1/chain_$TS.log" | tail -1)
echo "[versus] i1 agent log: $i1log"
sleep 25
./run_chain.sh --instance 2 --click "" --seconds "$SECS" \
  ${ARGS[@]+"${ARGS[@]}"} > "logs/i2/chain_$TS.log" 2>&1
i2log=$(grep -o 'logs/i[0-9]*/agent_run_[0-9-]*\.log' "logs/i2/chain_$TS.log" | tail -1)
echo "[versus] i2 agent log: $i2log"

# 4) keep both windows focused while the intro/menu plays
( for n in $(seq 1 22); do
    sleep 10
    python3 ../input.py --instance 1 click 300 462 >/dev/null 2>&1 || true
    python3 ../input.py --instance 2 click 300 462 >/dev/null 2>&1 || true
  done ) >/dev/null 2>&1 &
clicker=$!

# 5) wait until BOTH sides report RUNNING
ok=0
for n in $(seq 1 120); do
  if grep -q "\[game\] RUNNING" "$i1log" 2>/dev/null && \
     grep -q "\[game\] RUNNING" "$i2log" 2>/dev/null; then ok=1; break; fi
  sleep 2
done
kill $clicker 2>/dev/null || true
if [ "$ok" != 1 ]; then
  echo "[versus] FAIL: not both in game (i1=$(grep -c RUNNING "$i1log" 2>/dev/null) i2=$(grep -c RUNNING "$i2log" 2>/dev/null))"
  exit 1
fi
sleep 3

# 6) record both sides at once
./record.py --instance 1 --out "videos/versus3_i1.mp4" --seconds "$REC" \
  > "logs/i1/record_$TS.log" 2>&1 &
r1=$!
./record.py --instance 2 --out "videos/versus3_i2.mp4" --seconds "$REC" \
  > "logs/i2/record_$TS.log" 2>&1 &
r2=$!
echo "[versus] recording ${REC}s ($r1/$r2)"
wait $r1; wait $r2

# 7) hstack + burn subtitles (idea = the LLM's own reasoning)
ffmpeg -y -i videos/versus3_i1.mp4 -i videos/versus3_i2.mp4 \
  -filter_complex "[0:v][1:v]hstack=inputs=2[v]" -map "[v]" \
  -c:v libx264 -preset veryfast -crf 22 -pix_fmt yuv420p \
  -movflags +faststart videos/versus3_raw.mp4 > "logs/versus3_ff_$TS.log" 2>&1
s1=$(ls -t logs/i1/strategy-*.log | head -1)
s2=$(ls -t logs/i2/strategy-*.log | head -1)
./subtitles.py --left "$s1" --right "$s2" \
  --left-meta videos/versus3_i1.stats.json \
  --right-meta videos/versus3_i2.stats.json \
  --video videos/versus3_raw.mp4 --out-video videos/versus3.mp4 \
  --font "Hiragino Sans" --fontsize 20 --alpha 99000000 --maxchars 34 \
  --fields idea > "logs/i1/subtitles_$TS.log" 2>&1
if [ ! -s videos/versus3.mp4 ]; then
  echo "[versus] FAIL: videos/versus3.mp4 missing (see logs/i*/subtitles_$TS.log)"
  exit 1
fi
echo "[versus] done: videos/versus3.mp4"
ls -la videos/versus3.mp4
