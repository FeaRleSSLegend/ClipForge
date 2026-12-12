@echo off
cd /d "%~dp0"
title ClipForge
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up...
  call setup.bat
)
rem keep the YouTube downloader fresh (YouTube changes often); skip quietly if offline
.venv\Scripts\python.exe -m pip install -q -U "yt-dlp[default]" >nul 2>&1
.venv\Scripts\python.exe server.py %*
pause
