@echo off
rem Builds the ClipForge Windows app and installer.
rem   Needs: Python 3.11-3.13 (64-bit) and, for the installer, Inno Setup 6 (winget install JRSoftware.InnoSetup)
rem   Output: dist\ClipForge\ClipForge.exe  and  dist\ClipForge-Setup-<version>.exe
setlocal
cd /d "%~dp0"

echo [1/5] Build environment
if not exist ".build-venv\Scripts\python.exe" (
  py -3.12 -m venv .build-venv 2>nul || python -m venv .build-venv
)
set PY=.build-venv\Scripts\python.exe
%PY% -m pip install -q --upgrade pip wheel
%PY% -m pip install -q -r requirements.txt mediapipe pywebview pyinstaller
if errorlevel 1 goto :fail

echo [2/5] ffmpeg and deno (bundled so users install nothing else)
if not exist "packaging\bin" mkdir "packaging\bin"
if not exist "packaging\bin\ffmpeg.exe" (
  powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip -OutFile $env:TEMP\cf_ffmpeg.zip; Expand-Archive -Force $env:TEMP\cf_ffmpeg.zip $env:TEMP\cf_ffmpeg; Get-ChildItem $env:TEMP\cf_ffmpeg -Recurse -Include ffmpeg.exe,ffprobe.exe | Copy-Item -Destination packaging\bin"
)
if not exist "packaging\bin\deno.exe" (
  powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip -OutFile $env:TEMP\cf_deno.zip; Expand-Archive -Force $env:TEMP\cf_deno.zip packaging\bin"
)
if not exist "packaging\bin\ffmpeg.exe" goto :fail

echo [3/5] Freezing the app (takes a few minutes)
%PY% -m PyInstaller packaging\clipforge.spec --noconfirm --distpath dist --workpath build
if errorlevel 1 goto :fail
xcopy /E /I /Y "packaging\bin" "dist\ClipForge\bin" >nul

echo [4/5] Quick check
"dist\ClipForge\ClipForge.exe" --version >nul 2>&1

echo [5/5] Installer
for /f %%v in ('%PY% -c "import sys; sys.path.insert(0,'.'); from engine.appinfo import VERSION; print(VERSION)"') do set VER=%%v
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if exist %ISCC% (
  %ISCC% /Qp /DAppVersion=%VER% packaging\installer.iss
  if errorlevel 1 goto :fail
  echo.
  echo Done: dist\ClipForge-Setup-%VER%.exe
) else (
  echo Inno Setup not found, so no installer was made. The app itself is ready in dist\ClipForge\ClipForge.exe
  echo Install it with:  winget install JRSoftware.InnoSetup   then run this again.
)
goto :eof

:fail
echo.
echo Build failed. Scroll up for the first error.
exit /b 1
