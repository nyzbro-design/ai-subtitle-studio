@echo off
title AI Subtitle Studio - Windows 11 Setup
cd /d "%~dp0"

echo ===================================================
echo   AI Subtitle Studio - Windows 11 App Installer
echo ===================================================
echo.

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pip --version >nul 2>&1
    if errorlevel 1 (
        echo [!] Repairing broken .venv pip...
        ".venv\Scripts\python.exe" -m ensurepip --upgrade >nul 2>&1
        ".venv\Scripts\python.exe" -m pip --version >nul 2>&1
        if errorlevel 1 (
            echo [!] Recreating clean .venv...
            rmdir /s /q ".venv"
        )
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating isolated Python virtual environment...
    if exist ".venv" rmdir /s /q ".venv"
    python -m venv .venv
    if not exist ".venv\Scripts\python.exe" (
        py -3 -m venv .venv
    )
) else (
    echo [1/4] Existing .venv found - keeping installed libraries!
)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Could not create .venv. Please install Python 3.10+ and try again.
    pause
    exit /b 1
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

"%VENV_PY%" -c "import uvicorn, fastapi, sherpa_onnx, faster_whisper, imageio_ffmpeg, psutil, requests, huggingface_hub, google.cloud.translate" 2>nul
if errorlevel 1 (
    echo [2/4] Installing missing AI Engine and Audio libraries into .venv...
        "%VENV_PY%" -m pip install --no-cache-dir -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Package installation failed. Check disk space or internet connection and try again.
        pause
        exit /b 1
    )
) else (
    echo [2/4] All AI and Audio libraries already installed - skipped!
)

echo [3/4] Verifying SenseVoice, Whisper, and FFmpeg...
"%VENV_PY%" -c "import sherpa_onnx, faster_whisper, imageio_ffmpeg; print('All AI Engines Ready!')"

echo [4/4] Updating Windows 11 Desktop and Start Menu Shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$base = '%~dp0'.TrimEnd('\'); " ^
  "$q = [char]34; " ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desk = [Environment]::GetFolderPath('Desktop'); " ^
  "$sc = $ws.CreateShortcut((Join-Path $desk 'AI Subtitle Studio.lnk')); " ^
  "$sc.TargetPath = 'wscript.exe'; " ^
  "$sc.Arguments = $q + (Join-Path $base 'Launch_AI_Subtitle_Studio.vbs') + $q; " ^
  "$sc.WorkingDirectory = $base; " ^
  "$sc.IconLocation = (Join-Path $base 'static\app_icon.ico'); " ^
  "$sc.Description = 'AI Subtitle Studio - Auto Caption and Auto Translation'; " ^
  "$sc.Save(); " ^
  "$sm = [Environment]::GetFolderPath('Programs'); " ^
  "$sc2 = $ws.CreateShortcut((Join-Path $sm 'AI Subtitle Studio.lnk')); " ^
  "$sc2.TargetPath = $sc.TargetPath; $sc2.Arguments = $sc.Arguments; $sc2.WorkingDirectory = $sc.WorkingDirectory; $sc2.IconLocation = $sc.IconLocation; $sc2.Description = $sc.Description; $sc2.Save()"

echo.
echo Update Complete! Launching AI Subtitle Studio...
start "" wscript.exe "%~dp0Launch_AI_Subtitle_Studio.vbs"
