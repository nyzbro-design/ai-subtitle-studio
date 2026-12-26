@echo off
title Build Single Customer Installer (Setup.exe) - AI Subtitle Studio
cd /d "%~dp0"

set "APP_VERSION=1.0.0"
for /f "tokens=2 delims==" %%A in ('findstr /B /C:"APP_VERSION" engine\config.py') do (
    set "RAW_V=%%A"
)
if defined RAW_V (
    set "APP_VERSION=%RAW_V: =%"
    set "APP_VERSION=%APP_VERSION:"=%"
)

echo ===========================================================
echo   AI Subtitle Studio v%APP_VERSION% - Customer Setup.exe Builder
echo ===========================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating Python virtual environment...
    python -m venv .venv
    if not exist ".venv\Scripts\python.exe" py -3 -m venv .venv
) else (
    echo [1/4] Using existing .venv...
)

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python 3.10+ is required.
    pause
    exit /b 1
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

echo [2/4] Installing dependencies + PyInstaller + WebView2...
"%VENV_PY%" -m pip install --no-cache-dir -r requirements.txt pyinstaller pywebview
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo [3/4] Compiling protected binary app (no raw .py exposed)...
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

set "OUT_DIST=dist_build_%RANDOM%"
"%VENV_PY%" -m PyInstaller --noconfirm --onedir --windowed --distpath "%OUT_DIST%" ^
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
    echo [ERROR] PyInstaller build failed!
    pause
    exit /b 1
)

echo [4/4] Packaging ONE installer file (Release\AI Subtitle Studio.exe)...
set "ISCC="
if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC for /f "delims=" %%I in ('where iscc.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"

if not defined ISCC (
    echo.
    echo [!] Inno Setup 6/7 is not installed yet.
    echo     Install it once (free): https://jrsoftware.org/isdl.php
    echo     Then run Build_Installer_EXE.bat again!
    pause
    exit /b 1
)

if exist "Release" rmdir /s /q "Release"
mkdir "Release"
"%ISCC%" /DAppVersion=%APP_VERSION% /DDistDir="%OUT_DIST%" "Setup_AI_Subtitle_Studio.iss"
if errorlevel 1 (
    echo [ERROR] Inno Setup packaging failed!
    pause
    exit /b 1
)

echo ===========================================================
echo   DONE! Send ONLY this file to customers:
echo     Release\AI Subtitle Studio.exe
echo.
echo     Release\AI Subtitle Studio.exe
echo ===========================================================
start "" "Release"
pause
