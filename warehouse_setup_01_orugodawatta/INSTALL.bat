@echo off
cd /d "%~dp0"
echo ============================================================
echo   EFL Global IDP - Bat Server Setup (Dual Folder Mode)
echo   Warehouse: Orugodawatta Logistics Hub (WH-01-ORU)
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
echo Installing required packages...
%PY% -m pip install --user --upgrade requests watchdog
echo.
echo Creating scanner folders...
if not exist "scanner_input_1" mkdir scanner_input_1
if not exist "scanner_input_2" mkdir scanner_input_2
if not exist "scanner_input" mkdir scanner_input
if not exist "scanner_pending" mkdir scanner_pending
if not exist "scanner_uploaded" mkdir scanner_uploaded
if not exist "scanner_failed" mkdir scanner_failed
echo.
echo ============================================================
echo   Setup Complete!  Warehouse = Orugodawatta
echo ============================================================
echo.
echo DUAL FOLDER SETUP:
echo   1) scanner_input_1
echo   2) scanner_input_2
echo.
echo If the Kodak scanner saves to existing folders on this PC,
echo open config.txt and set the full WATCH_DIR= paths for both folders.
echo Then double-click START_SCANNER.bat to start monitoring.
echo.
echo OPTIONAL AUTO-START:
echo   To have this Bat Server start automatically whenever this PC boots,
echo   double-click: ENABLE_AUTO_START.bat
echo.
pause
