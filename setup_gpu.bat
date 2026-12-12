@echo off
cd /d "%~dp0"
echo Installing NVIDIA CUDA libraries for faster-whisper (about 1 GB)...
.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
echo.
.venv\Scripts\python.exe -c "import ctranslate2; n=ctranslate2.get_cuda_device_count(); print('CUDA devices seen:', n)"
echo If it shows 1 or more, transcription will use your GPU automatically.
pause
