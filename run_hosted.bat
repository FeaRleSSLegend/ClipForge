@echo off
rem Try ClipForge the way it runs on a server: accounts + limited guests.
rem The first account you create becomes the admin and sees your existing projects.
cd /d "%~dp0"
set CLIPFORGE_MODE=hosted
set CLIPFORGE_SECURE_COOKIES=0
set CLIPFORGE_TRUST_PROXY=0
start "" http://127.0.0.1:8765
call .venv\Scripts\python.exe server.py --no-browser
pause
