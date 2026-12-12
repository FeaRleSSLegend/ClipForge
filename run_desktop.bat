@echo off
rem Open ClipForge in its own window (instead of the browser). Uses the same workspace as run.bat.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install -q pywebview >nul 2>&1
start "" .venv\Scripts\pythonw.exe desktop.py
