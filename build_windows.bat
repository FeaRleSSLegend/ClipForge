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
  echo     downloading ffmpeg from GitHub, about 200 MB...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol='Tls12'; $z=Join-Path $env:TEMP 'cf_ffmpeg.zip'; $d=Join-Path $env:TEMP 'cf_ffmpeg'; try { Invoke-WebRequest 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip' -OutFile $z -UseBasicParsing } catch { Write-Host '    GitHub download failed, trying gyan.dev'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $z -UseBasicParsing }; if (Test-Path $d) { Remove-Item -Recurse -Force $d }; Expand-Archive -Force $z $d; Get-ChildItem $d -Recurse -Include ffmpeg.exe,ffprobe.exe | Copy-Item -Destination 'packaging\bin'"
)
if not exist "packaging\bin\deno.exe" (
  powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip -OutFile $env:TEMP\cf_deno.zip; Expand-Archive -Force $env:TEMP\cf_deno.zip packaging\bin"
)
if not exist "packaging\bin\ffmpeg.exe" (
  echo     ffmpeg could not be downloaded. Download "ffmpeg-release-essentials.zip" from https://www.gyan.dev/ffmpeg/builds/
  echo     yourself, and put ffmpeg.exe and ffprobe.exe from its bin folder into packaging\bin, then run this again.
  goto :fail
)

echo [3/5] Freezing the app (takes a few minutes)
%PY% -m PyInstaller packaging\clipforge.spec --noconfirm --distpath dist --workpath build
if errorlevel 1 goto :fail
xcopy /E /I /Y "packaging\bin" "dist\ClipForge\bin" >nul

echo [4/5] Checking the C++ runtime that was packed (needs 14.40 or newer)
powershell -NoProfile -Command "$v=(Get-Item 'dist\ClipForge\_internal\msvcp140.dll').VersionInfo.FileVersion; Write-Host '    msvcp140.dll' $v; if ([version]($v -split ' ')[0] -lt [version]'14.40') { Write-Host '    TOO OLD: install the latest Microsoft Visual C++ Redistributable (winget install Microsoft.VCRedist.2015+.x64) and build again.' -ForegroundColor Red; exit 1 }"
if errorlevel 1 goto :fail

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
echo.
pause
goto :eof

:fail
echo.
echo Build failed. Scroll up for the first error.
pause
exit /b 1
