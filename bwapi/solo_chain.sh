#!/bin/bash
# Single-VM (solo) chain: host agent -> guest bridge -> StarCraft single player.
#   ./solo_chain.sh --instance 1 --mode agent -- --llm tmux --seconds 480
#
# 2026-12-06: every vmrun round trip costs ~4.6 s.  The old script made 9
# calls (~41 s overhead); now the ini edit + bridge + game all run inside
# ONE bat, so it is 4 file copies + 1 program run = 5 calls (~23 s).
set -u
cd "$(dirname "$0")"
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
GU=(-gu Administrator -gp 1)
INST=1
MODE=agent
INI_MODE=solo
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --instance) INST="$2"; shift 2 ;;
    --instance=*) INST="${1#*=}"; shift ;;
    --mode) MODE="$2"; shift 2 ;;
    --mode=*) MODE="${1#*=}"; shift ;;
    --ini-mode) INI_MODE="$2"; shift 2 ;;
    --) shift; ARGS+=("$@"); break ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
VMX="$HOME/sc-vm/SC-XP-$INST.vmx"
PORT=$((2018 + INST))
mkdir -p logs "logs/i$INST"

ts=$(date +%Y%m%d-%H%M%S)
if [ "$MODE" = "agent" ]; then
  log="logs/i$INST/agent_run_$ts.log"
  HOSTCMD=(python3 -u agent.py --instance "$INST" --port "$PORT")
  # 1v2 needs a defensive build order (pool -> lings first) and a higher
  # attack threshold: 6 lings cannot take on two computer bases.
  if [ "$INI_MODE" = "1v2" ]; then
    HOSTCMD+=(--build-order 1v2 --attack-min 25)
  fi
  if [ "$INI_MODE" = "terran1v2" ]; then
    HOSTCMD+=(--build-order terran_1v2 --attack-min 5 --race terran)
  fi
else
  log="logs/i$INST/gas_run_$ts.log"
  HOSTCMD=(python3 -u gas_test.py --instance "$INST" --port "$PORT" --seconds 420)
fi
echo "[solo] instance $INST port $PORT mode $MODE log $log"

# 1) host side listener first: the bridge connects within seconds of starting
nohup "${HOSTCMD[@]}" ${ARGS[@]+"${ARGS[@]}"} > "$log" 2>&1 &
echo "[solo] $MODE pid $! -> $log"
sleep 2

# 2) copy the 4 guest files (4 vmrun calls), then ONE bat that edits the
#    ini, starts the bridge and launches the game (1 vmrun call).
for f in edit_ini2.py bridge.py start_ai_clean.bat; do
  "$V" "${GU[@]}" copyFileFromHostToGuest "$VMX" "$PWD/$f" \
    "C:\\sc-ai\\$f" >/dev/null 2>&1
done

gbat="logs/i$INST/guest_chain.bat"
{
  printf '@echo off\r\ncd /d C:\\sc-ai\r\n'
  printf 'set INIMODE=%s\r\n' "$INI_MODE"
  printf 'ping -n 2 127.0.0.1 > nul\r\ntaskkill /f /im StarCraft.exe > nul 2>&1\r\nping -n 2 127.0.0.1 > nul\r\n'
  printf 'C:\\Python34\\python.exe edit_ini2.py %%INIMODE%% > C:\\ini_solo.txt 2>&1\r\n'
  printf 'ping -n 2 127.0.0.1 > nul\r\n'
  printf 'start "scbridge" /min C:\\Python34\\python.exe bridge.py --host 172.16.196.1 --port %s > C:\\sc-ai\\bridge2.log 2>&1\r\n' "$PORT"
  printf 'ping -n 3 127.0.0.1 > nul\r\ncall start_ai_clean.bat\r\n'
} > "$gbat"
"$V" "${GU[@]}" copyFileFromHostToGuest "$VMX" "$gbat" \
  "C:\\sc-ai\\guest_chain.bat" >/dev/null 2>&1
"$V" "${GU[@]}" runProgramInGuest "$VMX" -noWait \
  "C:\\Windows\\system32\\cmd.exe" "/c C:\\sc-ai\\guest_chain.bat"

# 3) NOTE: the title screen needs a click on "Single Player" (300,462)
#    before the tips dialog (196,262) appears; agent.py's wait_in_game
#    auto-presses Enter + clicks both coordinates now.
echo "[solo] chain started; agent auto-walks the title screen"
echo "$log"
