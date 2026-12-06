@echo off
rem prepare_sc.bat already killed StarCraft and waited for it to die;
rem no need to kill it again here (saves ~2 s per run).
ping -n 2 127.0.0.1 > nul
cd /d C:\sc-ai
C:\Python34\python.exe launch_sc.py C:\StarCraft\StarCraft.exe C:\StarCraft\bwapi-data\BWAPI.dll C:\StarCraft
