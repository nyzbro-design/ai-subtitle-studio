@echo off
title AI Subtitle Studio
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pip --version >nul 2>&1
    if errorlevel 1 (
        ".venv\Scripts\python.exe" -m ensurepip --upgrade >nul 2>&1
        ".venv\Scripts\python.exe" -m pip --version >nul 2>&1
        if errorlevel 1 rmdir /s /q ".venv"
    )
)
if not exist ".venv\Scripts\python.exe" (
    echo Creating isolated Python virtual environment...
    if exist ".venv" rmdir /s /q ".venv"
    python -m venv .venv
    if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python 3.10+ is required.
    pause
    exit /b 1
)
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
"%VENV_PY%" -c "import uvicorn, fastapi, sherpa_onnx, faster_whisper, imageio_ffmpeg" 2>nul
if errorlevel 1 (
    echo Installing required AI and web libraries into .venv...
        "%VENV_PY%" -m pip install --no-cache-dir -r requirements.txt
)
"%VENV_PY%" run_app.py
if errorlevel 1 pause
