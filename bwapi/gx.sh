#!/bin/bash
# gx.sh <1|2> <cmd...>  -- run cmd in guest via generated .bat, print output
set -u
INST="$1"; shift
V="/Applications/VMware Fusion.app/Contents/Public/vmrun"
VMX="$HOME/sc-vm/SC-XP-$INST.vmx"
A=(-gu Administrator -gp 1)
BAT=/tmp/gx_$INST.bat
OUT=/tmp/gx_$INST.txt
{
  printf "@echo off\r\n"
  printf "cd /d C:\\\r\n"
  printf "%s\r\n" "$*"
} > "$BAT"
"$V" "${A[@]}" deleteFileInGuest "$VMX" "C:\\gx.txt" >/dev/null 2>&1
"$V" "${A[@]}" copyFileFromHostToGuest "$VMX" "$BAT" "C:\\gx.bat" >/dev/null 2>&1
"$V" "${A[@]}" runProgramInGuest "$VMX" "C:\\WINDOWS\\system32\\cmd.exe" "/c C:\\gx.bat > C:\\gx.txt 2>&1" >/dev/null 2>&1
for i in $(seq 1 20); do
  rm -f "$OUT"
  if "$V" "${A[@]}" copyFileFromGuestToHost "$VMX" "C:\\gx.txt" "$OUT" >/dev/null 2>&1; then
    cat "$OUT"; exit 0
  fi
  sleep 1
done
echo "[gx] no output" >&2; exit 1
