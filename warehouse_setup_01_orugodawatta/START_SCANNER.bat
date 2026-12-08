@echo off
setlocal
title EFL IDP - Orugodawatta Bat Server (WH-01-ORU) [Dual Folder Mode]
cd /d "%~dp0"

echo.
echo ============================================================
echo   EFL Global IDP - Warehouse Bat Server v1.5.3
echo   Page 01: Orugodawatta Logistics Hub (Dual System - 2 Folders)
echo   Terminal ID: WH-01-ORU
echo   Mode: 24/7 Auto-Restart - DO NOT CLOSE THIS WINDOW
echo ============================================================
echo.

REM ---- Find a working Python (skips the fake Microsoft Store alias) ----
set "PY="
py -3 -c "import requests, watchdog" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import requests, watchdog" >nul 2>nul && set "PY=python"
if not defined PY python3 -c "import requests, watchdog" >nul 2>nul && set "PY=python3"
if not defined PY py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY python3 --version >nul 2>nul && set "PY=python3"
if not defined PY (
    echo [ERROR] Python is not installed or not found on PATH.
    echo         Install Python 3.10+ from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)
echo [Bat] Using Python:
%PY% --version

REM ---- Check / install dependencies (output is shown so errors are visible) ----
%PY% -c "import requests, watchdog" >nul 2>nul
if errorlevel 1 (
    echo [Bat] Installing required packages: requests, watchdog ...
    %PY% -m pip install --user requests watchdog
)
%PY% -c "import requests, watchdog" >nul 2>nul
if errorlevel 1 (
    echo.
    echo [ERROR] Could not install requests / watchdog.
    echo         Check the internet connection on this PC, then run INSTALL.bat.
    pause
    exit /b 1
)

if not exist "%~dp0scanner_watcher.py" (
    echo [ERROR] scanner_watcher.py is missing from %~dp0
    pause
    exit /b 1
)

:RESTART_LOOP
echo.
echo [Bat] Starting scanner_watcher.py ...
echo.
%PY% "%~dp0scanner_watcher.py"
set "RC=%ERRORLEVEL%"

REM Exit code 0 = clean Ctrl+C shutdown. Stop the loop.
if "%RC%"=="0" (
    echo.
    echo [Bat] Watcher stopped cleanly. Closing.
    goto :EOF
)

REM Non-zero exit = crash. Auto-restart after 5 seconds.
echo.
echo ============================================================
echo   [Bat] Watcher exited unexpectedly - code %RC%.
echo   Restarting in 5 seconds... Press Ctrl+C to cancel.
echo ============================================================
timeout /t 5 /nobreak >nul
goto RESTART_LOOP
