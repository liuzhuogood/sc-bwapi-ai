@echo off
cd /d C:\sc-ai
C:\Python34\python.exe bridge.py --host 172.16.196.1 --port 2019 > C:\bridge.log 2>&1
