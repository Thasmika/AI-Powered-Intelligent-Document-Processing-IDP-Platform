@echo off
setlocal
title EFL IDP - Orugodawatta Diagnose (WH-01-ORU)
cd /d "%~dp0"
set "OUT=%~dp0diagnose_report.txt"
echo Running checks... results also saved to diagnose_report.txt
(
echo ===== EFL IDP Orugodawatta diagnose  %DATE% %TIME% =====
echo.
echo --- Python candidates ---
for %%P in ("py -3" "python" "python3") do (
  echo [%%~P]
  %%~P --version 2>&1
  %%~P -c "import requests, watchdog; print('requests+watchdog OK')" 2>&1
)
echo.
echo --- Is a watcher already running? ---
tasklist /v /fi "imagename eq python.exe" 2>&1
tasklist /v /fi "imagename eq py.exe" 2>&1
echo.
echo --- config.txt ---
type config.txt
echo.
echo --- PDFs waiting ---
for /d %%D in (scanner_input*) do (
  echo %%D:
  dir /b "%%D\*.pdf" 2>&1
)
echo scanner_pending:
dir /b scanner_pending\*.pdf 2>&1
echo scanner_failed:
dir /b scanner_failed\*.pdf 2>&1
echo.
echo --- Server ping ---
powershell -NoProfile -Command "$u=(Get-Content config.txt | Where-Object { $_ -match '^\s*SERVER_URL\s*=' } | Select-Object -First 1); if ($u) { $u=($u -split '=',2)[1].Trim().TrimEnd('/') } else { $u='https://idp.efl3plofc.com' }; Write-Output $u; try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 ($u + '/api/v1/ping')).Content } catch { Write-Output ('PING FAILED: ' + $_.Exception.Message) }"
for %%P in ("py -3" "python") do %%~P -c "import requests;r=requests.get('https://idp.efl3plofc.com/api/v1/ping',timeout=15);print('python requests:',r.status_code,r.text)" 2>&1
echo.
echo --- Last 40 log lines ---
if exist scanner_log.txt (powershell -NoProfile -Command "Get-Content -Tail 40 scanner_log.txt") else (echo no scanner_log.txt yet)
) > "%OUT%" 2>&1
type "%OUT%"
echo.
echo Send diagnose_report.txt to the IDP team if the problem is not obvious.
pause
