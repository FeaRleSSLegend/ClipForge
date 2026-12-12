@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title ClipForge setup
echo.
echo  ==== ClipForge setup ====
echo.

rem ---- 1. Python (prefer 3.12 / 3.11, which have the widest wheel support) ----
set PY=
for %%V in (3.12 3.11 3.10 3.13) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo [x] Python not found. Installing Python 3.12 with winget...
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  set "PY=py -3.12"
)
echo  Using: !PY!

rem ---- 2. virtual environment + packages ----
if not exist ".venv\Scripts\python.exe" (
  echo  Creating virtual environment...
  !PY! -m venv .venv || goto :fail
)
set VPY=.venv\Scripts\python.exe
"%VPY%" -m pip install --upgrade pip wheel >nul
echo  Installing packages (first time takes a few minutes)...
"%VPY%" -m pip install -r requirements.txt || goto :fail
echo  Installing MediaPipe (better face + laughter detection; optional)...
"%VPY%" -m pip install mediapipe >nul 2>&1 && (echo    MediaPipe OK) || (echo    MediaPipe not available for this Python - using built-in detectors instead)

rem ---- 3. ffmpeg (with libass for captions) ----
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo  Installing ffmpeg...
  winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
  if errorlevel 1 (
    where scoop >nul 2>&1 && scoop install ffmpeg
  )
)

rem ---- 4. JavaScript runtime for YouTube downloads (yt-dlp needs one) ----
where deno >nul 2>&1
if errorlevel 1 (
  where node >nul 2>&1
  if errorlevel 1 (
    echo  Installing Deno ^(needed by yt-dlp for YouTube^)...
    winget install -e --id DenoLand.Deno --accept-source-agreements --accept-package-agreements
  )
)

echo.
echo  Checking everything...
"%VPY%" -c "import sys; sys.path.insert(0,'.'); from engine.util import ffmpeg_bin, run; f=ffmpeg_bin(); o=run([f,'-hide_banner','-filters'],check=False).stdout.decode(); print('  ffmpeg:', f); print('  captions (libass):', 'OK' if ' subtitles ' in o else 'MISSING - install a full ffmpeg build')"
"%VPY%" -c "import faster_whisper, yt_dlp, cv2; print('  whisper / yt-dlp / opencv: OK')"
where nvidia-smi >nul 2>&1 && echo  NVIDIA GPU found. Run setup_gpu.bat for ~10x faster transcription.
echo.
echo  Setup done. Start ClipForge with run.bat
echo  (If ffmpeg was just installed, close this window and open a new one first.)
echo.
pause
exit /b 0

:fail
echo.
echo  [x] Setup failed. Scroll up for the error.
pause
exit /b 1
