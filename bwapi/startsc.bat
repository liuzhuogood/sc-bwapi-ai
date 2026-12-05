@echo off
taskkill /f /im python.exe > nul 2>&1
taskkill /f /im StarCraft.exe > nul 2>&1
ping -n 3 127.0.0.1 > nul
cd /d C:\StarCraft
start "" "C:\StarCraft\StarCraft.exe"
