@echo off
rem Kill StarCraft and wait until the process is really gone, so the bridge
rem does not attach to a dying game instance from the shared-memory table.
taskkill /f /im StarCraft.exe > nul 2>&1
:wait
tasklist | find /i "StarCraft.exe" > nul
if not errorlevel 1 (
  ping -n 2 127.0.0.1 > nul
  goto wait
)
ping -n 3 127.0.0.1 > nul
