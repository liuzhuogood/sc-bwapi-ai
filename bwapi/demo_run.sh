#!/bin/bash
# One-shot demo run for one instance: clean VM -> agent + bridge + game ->
# wait for RUNNING -> record the guest screen for --rec seconds.
#   ./demo_run.sh --instance 2 --rec 40 --seconds 120 --llm rules
#   ./demo_run.sh --instance 1 --rec 230 --seconds 265 --interval 4 --llm http
set -u
cd "$(dirname "$0")"
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
INST=1
REC=230
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --instance) INST="$2"; shift 2 ;;
    --instance=*) INST="${1#*=}"; shift ;;
    --rec) REC="$2"; shift 2 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
VMX="$HOME/sc-vm/SC-XP-$INST.vmx"
mkdir -p logs "logs/i$INST" videos

pkill -f "agent.py --instance $INST" 2>/dev/null || true
if "$V" list | grep -q "SC-XP-$INST.vmx"; then
  "$V" stop "$VMX" hard >/dev/null 2>&1
  sleep 3
fi
"$V" start "$VMX" nogui >/dev/null 2>&1
sleep 8

chain_log="logs/i$INST/chain_last.log"
./run_chain.sh --instance "$INST" ${ARGS[@]+"${ARGS[@]}"} > "$chain_log" 2>&1
sleep 4
# A minimized/unfocused StarCraft never advances its intro/menu. Click the
# taskbar entry (or an inert console-panel spot once fullscreen) until the
# agent reports RUNNING.
( for i in $(seq 1 18); do
    sleep 10
    python3 ../input.py --instance "$INST" click 300 462 >/dev/null 2>&1 || true
  done ) &
clicker=$!
log=$(grep -o 'logs/i[0-9]*/agent_run_[0-9-]*\.log' "$chain_log" | tail -1)
[ -n "$log" ] || log=$(ls -t logs/i$INST/agent_run_*.log 2>/dev/null | head -1)
for i in $(seq 1 180); do
  grep -q "\[game\] RUNNING" "$log" 2>/dev/null && break
  grep -q "\[fatal\]" "$log" 2>/dev/null && break
  sleep 2
done
kill $clicker 2>/dev/null || true
if ! grep -q "\[game\] RUNNING" "$log" 2>/dev/null; then
  echo "[demo] instance $INST never reached RUNNING: $log" > "logs/i$INST/demo_last.txt"
  exit 1
fi
out="videos/demo_i${INST}_$(date +%Y%m%d-%H%M%S).mp4"
echo "$out" > "logs/i$INST/demo_last_path.txt"
./record.py --instance "$INST" --out "$out" --seconds "$REC" > "logs/i$INST/record_last.log" 2>&1
echo "[demo] instance $INST recorded $out ($(ffprobe -v error -show_entries format=duration -of csv=p=0 "$out" 2>/dev/null)s)" > "logs/i$INST/demo_last.txt"
