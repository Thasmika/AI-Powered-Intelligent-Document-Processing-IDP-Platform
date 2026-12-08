@echo off
title EFL IDP - Disable Auto Start (Ekala Facility)
echo ============================================================
echo   EFL Global IDP - Disable Daily Auto-Start
echo   Warehouse: Ekala Facility (WH-07-EKA)
echo ============================================================
echo.

set "SHORTCUT_PATH=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\EFL_IDP_ekala.lnk"

if exist "%SHORTCUT_PATH%" (
    del "%SHORTCUT_PATH%"
    echo [SUCCESS] Auto-Start shortcut removed.
    echo START_SCANNER.bat will no longer open automatically on boot.
) else (
    echo Auto-Start was not enabled or shortcut was already removed.
)

echo.
pause
