@echo off
rem usage: run_bridge2.bat [agent_port]  (default 2019)
set PORT=%1
if "%PORT%"=="" set PORT=2019
taskkill /f /im python.exe > nul 2>&1
ping -n 2 127.0.0.1 > nul
cd /d C:\sc-ai
C:\Python34\python.exe bridge.py --host 172.16.196.1 --port %PORT% > C:\bridge2.log 2>&1
