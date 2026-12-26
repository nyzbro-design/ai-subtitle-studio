@echo off
title Build Official Windows 11 EXE - AI Subtitle Studio
cd /d "%~dp0"

echo ===================================================
echo   AI Subtitle Studio - Official Windows 11 EXE Builder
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
    echo [1/4] Creating clean Python virtual environment...
    if exist ".venv" rmdir /s /q ".venv"
    python -m venv .venv
    if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
) else (
    echo [1/4] Using .venv...
)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python 3.10+ is required.
    pause
    exit /b 1
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

echo [2/4] Installing all libraries + PyInstaller + WebView2 UI...
"%VENV_PY%" -m pip install --no-cache-dir -r requirements.txt pyinstaller pywebview
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo [3/4] Building Official Windows 11 EXE with App Icon...
taskkill /F /IM "AI Subtitle Studio.exe" >nul 2>&1
if exist "build" rmdir /s /q "build"
if exist "dist\AI Subtitle Studio\data" (
    echo [Backup] Preserving API keys, settings, and projects into %LOCALAPPDATA%\AI Subtitle Studio\data...
    if not exist "%LOCALAPPDATA%\AI Subtitle Studio\data" mkdir "%LOCALAPPDATA%\AI Subtitle Studio\data"
    if exist "dist\AI Subtitle Studio\data\settings.json" if not exist "%LOCALAPPDATA%\AI Subtitle Studio\data\settings.json" copy /Y "dist\AI Subtitle Studio\data\settings.json" "%LOCALAPPDATA%\AI Subtitle Studio\data\settings.json" >nul
    if exist "dist\AI Subtitle Studio\data\studio.db" if not exist "%LOCALAPPDATA%\AI Subtitle Studio\data\studio.db" copy /Y "dist\AI Subtitle Studio\data\studio.db" "%LOCALAPPDATA%\AI Subtitle Studio\data\studio.db" >nul
    if exist "dist\AI Subtitle Studio\data\projects" xcopy /E /I /Y /D "dist\AI Subtitle Studio\data\projects" "%LOCALAPPDATA%\AI Subtitle Studio\data\projects" >nul
)
if exist "dist\AI Subtitle Studio" rmdir /s /q "dist\AI Subtitle Studio"

"%VENV_PY%" -m PyInstaller --noconfirm --onedir --windowed ^
  --name "AI Subtitle Studio" ^
  --icon "static\app_icon.ico" ^
  --add-data "static;static" ^
  --add-data "engine;engine" ^
  --collect-all "sherpa_onnx" ^
  --collect-all "faster_whisper" ^
  --collect-all "ctranslate2" ^
  --collect-all "imageio_ffmpeg" ^
  --collect-all "webview" ^
  --collect-all "edge_tts" ^
  --hidden-import "aiohttp" ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.lifespan.on" ^
  --hidden-import "engine" ^
  --hidden-import "av" ^
  --hidden-import "app" ^
  run_app.py

if errorlevel 1 (
    echo [ERROR] EXE Build failed!
    pause
    exit /b 1
)

echo [4/4] Creating Desktop and Start Menu Shortcuts for AI Subtitle Studio.exe...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$base = '%~dp0'.TrimEnd('\'); " ^
  "$exe = Join-Path $base 'dist\AI Subtitle Studio\AI Subtitle Studio.exe'; " ^
  "$workdir = Join-Path $base 'dist\AI Subtitle Studio'; " ^
  "$icon = Join-Path $base 'static\app_icon.ico'; " ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desk = [Environment]::GetFolderPath('Desktop'); " ^
  "$sc = $ws.CreateShortcut((Join-Path $desk 'AI Subtitle Studio.lnk')); " ^
  "$sc.TargetPath = $exe; $sc.WorkingDirectory = $workdir; $sc.IconLocation = $icon; " ^
  "$sc.Description = 'AI Subtitle Studio - Official Windows 11 App'; $sc.Save(); " ^
  "$sm = [Environment]::GetFolderPath('Programs'); " ^
  "$sc2 = $ws.CreateShortcut((Join-Path $sm 'AI Subtitle Studio.lnk')); " ^
  "$sc2.TargetPath = $exe; $sc2.WorkingDirectory = $workdir; $sc2.IconLocation = $icon; " ^
  "$sc2.Description = 'AI Subtitle Studio - Official Windows 11 App'; $sc2.Save()"

echo.
echo Build Complete! Launching AI Subtitle Studio.exe...
start "" "%~dp0dist\AI Subtitle Studio\AI Subtitle Studio.exe"
