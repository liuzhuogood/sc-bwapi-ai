@echo off
taskkill /f /im StarCraft.exe > nul 2>&1
ping -n 2 127.0.0.1 > nul
cd /d C:\sc-ai
C:\Python34\python.exe launch_sc.py C:\StarCraft\StarCraft.exe C:\StarCraft\bwapi-data\BWAPI.dll C:\StarCraft
