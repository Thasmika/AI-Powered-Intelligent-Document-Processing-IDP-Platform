@echo off
title EFL IDP - Enable Auto Start (Orugodawatta Logistics Hub)
cd /d "%~dp0"
echo ============================================================
echo   EFL Global IDP - Setup Daily Auto-Start
echo   Warehouse: Orugodawatta Logistics Hub (WH-01-ORU)
echo ============================================================
echo.

set "TARGET=%~dp0START_SCANNER.bat"
set "SHORTCUT_PATH=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\EFL_IDP_orugodawatta.lnk"
set "WORKING_DIR=%~dp0"

echo Creating Auto-Start shortcut in Windows Startup folder...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT_PATH%'); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%WORKING_DIR%'; $s.WindowStyle = 7; $s.Description = 'EFL IDP Orugodawatta Logistics Hub Bat Server'; $s.Save()"

if exist "%SHORTCUT_PATH%" (
    echo.
    echo [SUCCESS] Auto-Start is now ENABLED!
    echo.
    echo Every time this PC turns on or logs in:
    echo  - START_SCANNER.bat will open automatically.
    echo  - It will run minimised in the taskbar so it won't disturb operators.
    echo.
    echo Shortcut location:
    echo   %SHORTCUT_PATH%
) else (
    echo.
    echo [ERROR] Failed to create shortcut in Startup folder.
    echo Please see README.md for manual steps.
)

echo.
pause
