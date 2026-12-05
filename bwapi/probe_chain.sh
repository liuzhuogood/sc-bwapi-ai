#!/bin/bash
set -u
cd "$(dirname "$0")"
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
VMX="$HOME/sc-vm/SC-XP-1.vmx"
pkill -f probe_map.py 2>/dev/null || true
"$V" stop "$VMX" hard >/dev/null 2>&1
sleep 3
"$V" start "$VMX" nogui >/dev/null 2>&1
sleep 8
nohup python3 -u probe_map.py > logs/probe_map.log 2>&1 &
sleep 2
"$V" -gu Administrator -gp 1 copyFileFromHostToGuest "$VMX" "$PWD/bridge.py" "C:\\sc-ai\\bridge.py" >/dev/null 2>&1
"$V" -gu Administrator -gp 1 runProgramInGuest "$VMX" -noWait "C:\\Windows\\system32\\cmd.exe" "/c C:\\sc-ai\\run_bridge2.bat"
sleep 4
"$V" -gu Administrator -gp 1 runProgramInGuest "$VMX" -noWait "C:\\Windows\\system32\\cmd.exe" "/c C:\\sc-ai\\start_ai.bat"
( for i in $(seq 1 18); do sleep 10; python3 ../input.py click 300 462 >/dev/null 2>&1 || true; done ) &
