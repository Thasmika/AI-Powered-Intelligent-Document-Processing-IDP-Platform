"""
Generates the 7 pre-configured warehouse Bat Server packages
(warehouse_setup_01_orugodawatta ... warehouse_setup_07_ekala)
from the single warehouse registry in src/warehouses.py.

Special Case:
    Orugodawatta Logistics Hub (Page 01) uses the Dual Bat Server concept
    with 2 watch folders (scanner_input_1 and scanner_input_2, or 2 custom paths).
    All other 6 warehouses remain standard single-folder setups.

Usage (from the project root):
    python scripts/generate_warehouse_packages.py

Re-run any time the watcher (scripts/warehouse_scanner_watcher.py) changes.
Existing config.txt files are NOT overwritten, so local WATCH_DIR edits survive.
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.warehouses import WAREHOUSES  # noqa: E402

SERVER_URL = "https://idp.efl3plofc.com"
WATCHER_SRC = ROOT / "scripts" / "warehouse_scanner_watcher.py"


def _watcher_version() -> str:
    for line in WATCHER_SRC.read_text(encoding="utf-8").splitlines():
        if line.startswith("WATCHER_VERSION"):
            return line.split("=", 1)[1].strip().strip('"\'')
    return "?"


WATCHER_VERSION = _watcher_version()

# Finds a real Python. `where python` alone is not enough: on many PCs it finds the
# Microsoft Store stub (WindowsApps\\python.exe), which is not Python at all.
# Prefers a Python that already has requests + watchdog, so no internet is needed.
FIND_PYTHON = r"""REM ---- Find a working Python (skips the fake Microsoft Store alias) ----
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
)"""


def crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def config_txt(w):
    if w["slug"] == "orugodawatta":
        return f"""# ==============================================================
#  EFL Global IDP - Warehouse Bat Server configuration
#  Page 01: Orugodawatta Logistics Hub  (WH-01-ORU)
#  [Dual Bat Server Mode - 2 Scanner Output Folders]
# ==============================================================

# Warehouse identity - DO NOT CHANGE (this decides which dashboard
# page the scanned documents appear on)
WAREHOUSE_NAME=Orugodawatta

# Cloud IDP server
SERVER_URL={SERVER_URL}

# Dual Scanner Output Folders to watch (Orugodawatta only):
# The system monitors both folders simultaneously. Scans are copied
# non-destructively so other software reading these folders won't be disrupted.
#
# Default dual folders inside this Bat Server package:
WATCH_DIR=scanner_input_1
WATCH_DIR=scanner_input_2

# If your Kodak scanner saves to specific external Windows paths on this PC
# (e.g. existing scanner output folders from another company's system),
# replace or update the WATCH_DIR lines with the full Windows paths:
# WATCH_DIR=C:\\KodakScans\\Folder1
# WATCH_DIR=C:\\KodakScans\\Folder2
"""
    return f"""# ==============================================================
#  EFL Global IDP - Warehouse Bat Server configuration
#  Page {w['page']:02d}: {w['display_name']}  ({w['terminal_id']})
# ==============================================================

# Warehouse identity - DO NOT CHANGE (this decides which dashboard
# page the scanned documents appear on)
WAREHOUSE_NAME={w['name']}

# Cloud IDP server
SERVER_URL={SERVER_URL}

# Scanner output folder(s) to watch.
# Leave all WATCH_DIR lines commented to use the "scanner_input" folder
# inside this package. To watch the folder another system already uses,
# remove the '#' and paste the full Windows path. Add one line per folder:
# WATCH_DIR=C:\\OtherSystem\\ScannerOutput
"""


def start_bat(w):
    is_oru = w["slug"] == "orugodawatta"
    extra_title = " [Dual Folder Mode]" if is_oru else ""
    extra_banner = " (Dual System - 2 Folders)" if is_oru else ""
    return f"""@echo off
setlocal
title EFL IDP - {w['name']} Bat Server ({w['terminal_id']}){extra_title}
cd /d "%~dp0"

echo.
echo ============================================================
echo   EFL Global IDP - Warehouse Bat Server v{WATCHER_VERSION}
echo   Page {w['page']:02d}: {w['display_name']}{extra_banner}
echo   Terminal ID: {w['terminal_id']}
echo   Mode: 24/7 Auto-Restart - DO NOT CLOSE THIS WINDOW
echo ============================================================
echo.

{FIND_PYTHON}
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
"""


def diagnose_bat(w):
    return f"""@echo off
setlocal
title EFL IDP - {w['name']} Diagnose ({w['terminal_id']})
cd /d "%~dp0"
set "OUT=%~dp0diagnose_report.txt"
echo Running checks... results also saved to diagnose_report.txt
(
echo ===== EFL IDP {w['name']} diagnose  %DATE% %TIME% =====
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
  dir /b "%%D\\*.pdf" 2>&1
)
echo scanner_pending:
dir /b scanner_pending\\*.pdf 2>&1
echo scanner_failed:
dir /b scanner_failed\\*.pdf 2>&1
echo.
echo --- Server ping ---
powershell -NoProfile -Command "$u=(Get-Content config.txt | Where-Object {{ $_ -match '^\\s*SERVER_URL\\s*=' }} | Select-Object -First 1); if ($u) {{ $u=($u -split '=',2)[1].Trim().TrimEnd('/') }} else {{ $u='{SERVER_URL}' }}; Write-Output $u; try {{ (Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 ($u + '/api/v1/ping')).Content }} catch {{ Write-Output ('PING FAILED: ' + $_.Exception.Message) }}"
for %%P in ("py -3" "python") do %%~P -c "import requests;r=requests.get('{SERVER_URL}/api/v1/ping',timeout=15);print('python requests:',r.status_code,r.text)" 2>&1
echo.
echo --- Last 40 log lines ---
if exist scanner_log.txt (powershell -NoProfile -Command "Get-Content -Tail 40 scanner_log.txt") else (echo no scanner_log.txt yet)
) > "%OUT%" 2>&1
type "%OUT%"
echo.
echo Send diagnose_report.txt to the IDP team if the problem is not obvious.
pause
"""


def install_bat(w):
    is_oru = w["slug"] == "orugodawatta"
    dual_note = " (Dual Folder Mode)" if is_oru else ""
    mkdir_lines = """if not exist "scanner_input_1" mkdir scanner_input_1
if not exist "scanner_input_2" mkdir scanner_input_2
if not exist "scanner_input" mkdir scanner_input
if not exist "scanner_pending" mkdir scanner_pending
if not exist "scanner_uploaded" mkdir scanner_uploaded
if not exist "scanner_failed" mkdir scanner_failed""" if is_oru else """if not exist "scanner_input" mkdir scanner_input
if not exist "scanner_pending" mkdir scanner_pending
if not exist "scanner_uploaded" mkdir scanner_uploaded
if not exist "scanner_failed" mkdir scanner_failed"""

    next_instructions = """echo DUAL FOLDER SETUP:
echo   1) scanner_input_1
echo   2) scanner_input_2
echo.
echo If the Kodak scanner saves to existing folders on this PC,
echo open config.txt and set the full WATCH_DIR= paths for both folders.
echo Then double-click START_SCANNER.bat to start monitoring.
echo.
echo OPTIONAL AUTO-START:
echo   To have this Bat Server start automatically whenever this PC boots,
echo   double-click: ENABLE_AUTO_START.bat""" if is_oru else """echo NEXT: Point the Kodak scanner at the "scanner_input" folder
echo       (or set WATCH_DIR= in config.txt), then double-click
echo       "START_SCANNER.bat" to start monitoring.
echo.
echo OPTIONAL AUTO-START:
echo   To have this Bat Server start automatically whenever this PC boots,
echo   double-click: ENABLE_AUTO_START.bat"""

    return f"""@echo off
cd /d "%~dp0"
echo ============================================================
echo   EFL Global IDP - Bat Server Setup{dual_note}
echo   Warehouse: {w['display_name']} ({w['terminal_id']})
echo ============================================================
echo.
{FIND_PYTHON}
echo Installing required packages...
%PY% -m pip install --user --upgrade requests watchdog
echo.
echo Creating scanner folders...
{mkdir_lines}
echo.
echo ============================================================
echo   Setup Complete!  Warehouse = {w['name']}
echo ============================================================
echo.
{next_instructions}
echo.
pause
"""


def enable_auto_start_bat(w):
    return f"""@echo off
title EFL IDP - Enable Auto Start ({w['display_name']})
cd /d "%~dp0"
echo ============================================================
echo   EFL Global IDP - Setup Daily Auto-Start
echo   Warehouse: {w['display_name']} ({w['terminal_id']})
echo ============================================================
echo.

set "TARGET=%~dp0START_SCANNER.bat"
set "SHORTCUT_PATH=%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\EFL_IDP_{w['slug']}.lnk"
set "WORKING_DIR=%~dp0"

echo Creating Auto-Start shortcut in Windows Startup folder...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT_PATH%'); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%WORKING_DIR%'; $s.WindowStyle = 7; $s.Description = 'EFL IDP {w['display_name']} Bat Server'; $s.Save()"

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
"""


def disable_auto_start_bat(w):
    return f"""@echo off
title EFL IDP - Disable Auto Start ({w['display_name']})
echo ============================================================
echo   EFL Global IDP - Disable Daily Auto-Start
echo   Warehouse: {w['display_name']} ({w['terminal_id']})
echo ============================================================
echo.

set "SHORTCUT_PATH=%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\EFL_IDP_{w['slug']}.lnk"

if exist "%SHORTCUT_PATH%" (
    del "%SHORTCUT_PATH%"
    echo [SUCCESS] Auto-Start shortcut removed.
    echo START_SCANNER.bat will no longer open automatically on boot.
) else (
    echo Auto-Start was not enabled or shortcut was already removed.
)

echo.
pause
"""


def readme(w):
    is_oru = w["slug"] == "orugodawatta"
    dual_section = """## Dual Bat Server Concept (Orugodawatta Only)
At the Orugodawatta warehouse, the Kodak scanner saves to **two folders**. This Bat Server package uses the **Dual System Concept**:
* **Simultaneous Multi-Folder Monitoring:** Watches both scanner output folders concurrently.
* **Zero Deletion / Dual-System Safety:** When a new scan appears, the file is **copied** to `scanner_pending\\`. The original scan is left completely untouched in its source folder, ensuring another company's software running on the PC is never disrupted.
* **Cloud Sync with Warehouse Tagging:** Scans from both folders are uploaded to the IDP cloud and automatically tagged as `Orugodawatta`, appearing under **Page 01: Orugodawatta Logistics Hub**.
""" if is_oru else ""

    folders_table = "**Dual Folders** (e.g. `scanner_input_1` and `scanner_input_2`)" if is_oru else "`scanner_input\\`"
    connect_folders_text = """3. **Connect the 2 Folders:**
   * **If using local folders inside this package:** The system defaults to watching `scanner_input_1` and `scanner_input_2`.
   * **If the scanner outputs to external folders:** Open `config.txt` and set your two full Windows paths:
     ```ini
     WATCH_DIR=C:\\Your\\First\\Scanner\\Folder
     WATCH_DIR=C:\\Your\\Second\\Scanner\\Folder
     ```""" if is_oru else """3. Either point the Kodak scanner at `scanner_input\\`, **or** open `config.txt` and add a
   `WATCH_DIR=` line for the folder the scanner already writes to (one line per folder).
   Do **not** change `WAREHOUSE_NAME`."""

    return f"""# EFL Global IDP — Bat Server: {w['display_name']}

| | |
|---|---|
| Dashboard page | **Page {w['page']:02d} — {w['display_name']}** |
| Warehouse tag  | `WAREHOUSE_NAME={w['name']}` |
| Terminal ID    | `{w['terminal_id']}` |
| Server         | `{SERVER_URL}` |
| Monitored Folders | {folders_table} |

{dual_section}
## Install (once)
1. Copy this whole folder to the warehouse PC (e.g. `C:\\EFL_IDP\\{f"warehouse_setup_{w['page']:02d}_{w['slug']}"}`).
2. Double-click **INSTALL.bat** (installs `requests` + `watchdog`, creates the scanner folders).
{connect_folders_text}

## Run & Daily Operations
* **To start manually:** Double-click `START_SCANNER.bat` and leave the window open (minimise is fine).

## How to Setup Daily Auto-Start (Runs automatically every morning)

### Option 1: 1-Click Auto-Start (Recommended)
1. Double-click **`ENABLE_AUTO_START.bat`**.
2. That's it! Every time Windows starts up or a user logs in, `START_SCANNER.bat` will start automatically minimised in the background.
3. *(To remove later, simply double-click `DISABLE_AUTO_START.bat`)*.

### Option 2: Manual Windows Startup Folder
1. Press `Win + R` on your keyboard to open the Run box.
2. Type `shell:startup` and press **Enter**. (This opens your Windows Startup folder).
3. Right-click on `START_SCANNER.bat` in this folder, choose **Show more options** → **Create shortcut**.
4. Cut/Paste the shortcut into the **Startup** folder.
5. *(Optional)*: Right-click the shortcut in Startup → **Properties** → set **Run** to **Minimized** → click **OK**.

### Option 3: Windows Task Scheduler (For PCs that stay ON 24/7 or specific daily time)
If the PC is never restarted and you want the server to start at a set time every day (e.g., 07:00 AM):
1. Press `Win + R`, type `taskschd.msc`, and press **Enter**.
2. In the right panel, click **Create Basic Task...**
3. Name it: `EFL IDP {w['slug'].capitalize()} Bat Server`
4. Trigger: Select **Daily** and choose your desired start time (e.g., `07:00 AM`).
5. Action: Select **Start a program**.
6. Program/script: Browse to `START_SCANNER.bat`.
7. **Start in (optional):** Enter the folder path where the batch file is located (e.g. `C:\\EFL_IDP\\{f"warehouse_setup_{w['page']:02d}_{w['slug']}"}`). *(Crucial for Python to find config.txt)*.
8. Click **Finish**.
"""


def main():
    if not WATCHER_SRC.exists():
        sys.exit(f"Watcher source not found: {WATCHER_SRC}")
    for w in WAREHOUSES:
        pkg = ROOT / f"warehouse_setup_{w['page']:02d}_{w['slug']}"
        pkg.mkdir(exist_ok=True)
        shutil.copy2(WATCHER_SRC, pkg / "scanner_watcher.py")
        cfg = pkg / "config.txt"
        if not cfg.exists():
            cfg.write_bytes(crlf(config_txt(w)).encode("utf-8"))
        (pkg / "START_SCANNER.bat").write_bytes(crlf(start_bat(w)).encode("ascii"))
        (pkg / "INSTALL.bat").write_bytes(crlf(install_bat(w)).encode("ascii"))
        (pkg / "ENABLE_AUTO_START.bat").write_bytes(crlf(enable_auto_start_bat(w)).encode("ascii"))
        (pkg / "DISABLE_AUTO_START.bat").write_bytes(crlf(disable_auto_start_bat(w)).encode("ascii"))
        (pkg / "DIAGNOSE.bat").write_bytes(crlf(diagnose_bat(w)).encode("ascii"))
        (pkg / "README.md").write_bytes(crlf(readme(w)).encode("utf-8"))

        # Pre-create scanner directories inside the package
        if w["slug"] == "orugodawatta":
            subfolders = ["scanner_input_1", "scanner_input_2", "scanner_pending", "scanner_uploaded", "scanner_failed"]
        else:
            subfolders = ["scanner_input", "scanner_pending", "scanner_uploaded", "scanner_failed"]

        for sf in subfolders:
            sf_dir = pkg / sf
            sf_dir.mkdir(exist_ok=True)
            keep = sf_dir / ".gitkeep"
            if not keep.exists():
                keep.write_text("")

        print(f"[OK] {pkg.name}  (WAREHOUSE_NAME={w['name']}{' [Dual Folder]' if w['slug'] == 'orugodawatta' else ''})")


if __name__ == "__main__":
    main()

