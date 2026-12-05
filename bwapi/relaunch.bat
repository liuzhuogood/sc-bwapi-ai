@echo off
taskkill /f /im python.exe > nul 2>&1
taskkill /f /im StarCraft.exe > nul 2>&1
taskkill /f /im Chaoslauncher.exe > nul 2>&1
ping -n 3 127.0.0.1 > nul
cd /d C:\sc-ai
C:\Python34\python.exe launch_sc.py C:\StarCraft\StarCraft.exe C:\StarCraft\bwapi-data\BWAPI.dll C:\StarCraft > C:\launch.log 2>&1
