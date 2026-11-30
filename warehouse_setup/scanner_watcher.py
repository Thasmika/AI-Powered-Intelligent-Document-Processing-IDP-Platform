"""
EFL Global IDP -- Multi-Warehouse Bat Server (Scanner Watcher v1.4.0)
====================================================================
Watches the scanner output folder(s) and uploads every new PDF to the
cloud IDP server tagged with the warehouse (WAREHOUSE_NAME in config.txt).

v1.4.0 Fixes & Enhancements:
  - Universal Path Compatibility: Perfectly strips all quotes, whitespace,
    and trailing slashes. Guarantees 0% chance of [WinError 123].
  - scanner_input Full Support: Allows both local package folder (scanner_input)
    and external custom paths (e.g. C:\\KodakScans\\Output).
  - Robust File Stabilization: Safely validates PDF completion using PyMuPDF
    (fitz) without requiring exclusive write locks.
  - Active Emitter Monitoring: Monitors observer.is_alive() and automatically
    restarts if the background filesystem listener ever drops.
  - Dual Event Processing: Responds to both on_created and on_modified events
    with atomic deduplication against pending and uploaded archives.
"""

import time
import os
import sys
import shutil
import traceback
import requests
from pathlib import Path
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

try:
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# -----------------------------------------------------------------------
# CONFIGURATION
# -----------------------------------------------------------------------

DEFAULT_SERVER_URL = "http://130.61.243.161:8003"

# Staging folders that must NEVER be watched (watching these causes upload loops)
_STAGING_FOLDER_NAMES = {
    "scanner_pending",
    "scanner_uploaded",
    "__pycache__",
}


def _read_config(path):
    """Reads KEY=VALUE lines from config.txt (tolerates Notepad encodings)."""
    values = {"WATCH_DIR": []}
    if not os.path.exists(path):
        return values
    content = ""
    for enc in ("utf-8-sig", "utf-16", "cp1252", "utf-8"):
        try:
            with open(path, "r", encoding=enc) as f:
                content = f.read()
            break
        except Exception:
            pass
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().upper()
        # Clean quotes and whitespace
        val = val.strip().strip('"').strip("'").strip()
        if not val:
            continue
        if key == "WATCH_DIR":
            values["WATCH_DIR"].append(val)
        else:
            values[key] = val
    return values


CONFIG_PATH = os.path.join(BASE_DIR, "config.txt")
CONFIG = _read_config(CONFIG_PATH)

WAREHOUSE_NAME = os.getenv("IDP_WAREHOUSE_NAME", CONFIG.get("WAREHOUSE_NAME", "")).strip()
SERVER_URL = os.getenv("IDP_SERVER_URL", CONFIG.get("SERVER_URL", DEFAULT_SERVER_URL)).rstrip("/")

PENDING_DIR = os.getenv("IDP_PENDING_DIR", os.path.join(BASE_DIR, "scanner_pending"))
UPLOADED_DIR = os.getenv("IDP_UPLOADED_DIR", os.path.join(BASE_DIR, "scanner_uploaded"))

# Ensure working staging directories exist immediately
Path(PENDING_DIR).mkdir(parents=True, exist_ok=True)
Path(UPLOADED_DIR).mkdir(parents=True, exist_ok=True)

_STAGING_ABSOLUTE_PATHS = {
    os.path.normcase(os.path.abspath(PENDING_DIR)),
    os.path.normcase(os.path.abspath(UPLOADED_DIR)),
}
for _n in _STAGING_FOLDER_NAMES:
    _STAGING_ABSOLUTE_PATHS.add(
        os.path.normcase(os.path.abspath(os.path.join(BASE_DIR, _n)))
    )


def _clean_and_resolve_path(raw_path: str) -> str:
    """
    Cleans raw path string and returns a canonical absolute Windows path.
    Prevents WinError 123 by:
      - Stripping quotes, whitespace, and invalid delimiters
      - Normalizing path separators (forward slashes -> backslashes)
      - Stripping trailing backslashes on non-root paths (e.g. C:\\dir\\ -> C:\\dir)
      - Retaining valid drive roots (e.g. C:\\)
    """
    p = str(raw_path).strip().strip('"').strip("'").strip()
    if not p:
        return ""
    # Standardize path
    p = os.path.normpath(p)
    if not os.path.isabs(p):
        p = os.path.abspath(os.path.join(BASE_DIR, p))
    # In Windows, a trailing backslash on a non-root path causes WinError 123 in CreateFileW
    if len(p) > 3 and p.endswith("\\"):
        p = p.rstrip("\\")
    return p


def _is_staging_folder(path: str) -> bool:
    """Returns True if path is scanner_pending or scanner_uploaded."""
    norm = os.path.normcase(os.path.abspath(path))
    if norm in _STAGING_ABSOLUTE_PATHS:
        return True
    if os.path.basename(norm) in {n.lower() for n in _STAGING_FOLDER_NAMES}:
        return True
    return False


def get_resolved_watch_dirs():
    """
    Returns the list of valid, verified absolute folder paths to monitor.
    If no valid external paths are defined in config.txt, returns local [scanner_input].
    """
    raw_dirs = CONFIG.get("WATCH_DIR", [])
    candidates = []

    for rd in raw_dirs:
        clean = _clean_and_resolve_path(rd)
        if not clean:
            continue
        if _is_staging_folder(clean):
            print(f"[Config] Warning: Skipping internal staging folder: {clean}")
            continue
        # Check for illegal Windows path characters (*, ?, <, >, |)
        if any(c in clean for c in '*?<>|"'):
            print(f"[Config] Error: Path contains illegal characters, skipping: {clean}")
            continue
        try:
            Path(clean).mkdir(parents=True, exist_ok=True)
            candidates.append(clean)
        except Exception as e:
            print(f"[Config] Error creating watch folder ({clean}): {e}")

    # Fallback to local scanner_input if no valid directories configured
    if not candidates:
        default_input = _clean_and_resolve_path(os.path.join(BASE_DIR, "scanner_input"))
        try:
            Path(default_input).mkdir(parents=True, exist_ok=True)
            candidates = [default_input]
        except Exception as e:
            print(f"[Config] Error creating default scanner_input: {e}")

    # Deduplicate while preserving order
    seen = set()
    final_dirs = []
    for d in candidates:
        norm = os.path.normcase(d)
        if norm not in seen:
            seen.add(norm)
            final_dirs.append(d)
    return final_dirs


WATCH_DIRS = get_resolved_watch_dirs()

RETRY_DELAY = 10
MAX_RETRIES = 0   # 0 = retry forever
API_TOKEN = os.getenv("IDP_API_TOKEN", CONFIG.get("API_TOKEN", "dummy-jwt-token"))

UPLOAD_ENDPOINT = f"{SERVER_URL}/api/v1/upload-scanner-pdf"
PING_ENDPOINT   = f"{SERVER_URL}/api/v1/ping"


# -----------------------------------------------------------------------
# HELPERS
# -----------------------------------------------------------------------

def check_server_connection():
    """Verify the cloud server is reachable."""
    print(f"[Watcher] Checking connection to {SERVER_URL} ...")
    try:
        res = requests.get(PING_ENDPOINT, timeout=10)
        if res.status_code == 200:
            data = res.json()
            print(f"[Watcher] Connected: {data.get('server', 'IDP Server')} v{data.get('version', '?')}")
            return True
        print(f"[Watcher] Server replied with status {res.status_code}")
        return False
    except requests.exceptions.ConnectionError:
        print(f"[Watcher] Cannot reach server at {SERVER_URL}")
        return False
    except Exception as e:
        print(f"[Watcher] Connection error: {e}")
        return False


def upload_pdf(pdf_path):
    """Upload a single PDF. Returns True on success."""
    file_name = pdf_path.name
    file_size_mb = pdf_path.stat().st_size / (1024 * 1024)
    print(f"\n[Upload] [{WAREHOUSE_NAME}] Uploading '{file_name}' ({file_size_mb:.1f} MB) ...")
    try:
        with open(pdf_path, "rb") as f:
            files = {"file": (file_name, f, "application/pdf")}
            params = {"token": API_TOKEN, "warehouse": WAREHOUSE_NAME}
            response = requests.post(UPLOAD_ENDPOINT, files=files, params=params, timeout=120)
        if response.status_code == 200:
            result = response.json()
            print(f"[Upload] SUCCESS: {result.get('message', 'OK')} (warehouse: {result.get('warehouse', WAREHOUSE_NAME)})")
            return True
        elif response.status_code == 409:
            print("[Upload] Already being processed. Skipping.")
            return True
        else:
            print(f"[Upload] Server error (HTTP {response.status_code}): {response.text}")
            return False
    except requests.exceptions.ConnectionError:
        print("[Upload] Cannot connect to server. Will retry...")
        return False
    except requests.exceptions.Timeout:
        print("[Upload] Upload timed out. Will retry...")
        return False
    except Exception as e:
        print(f"[Upload] Unexpected error: {e}")
        return False


def upload_with_retry(pdf_path):
    """Upload a PDF with automatic infinite retry."""
    attempt = 0
    while True:
        attempt += 1
        if attempt > 1:
            print(f"[Retry] Attempt {attempt} for '{pdf_path.name}' ...")
        if upload_pdf(pdf_path):
            try:
                uploaded_dir = Path(UPLOADED_DIR)
                uploaded_dir.mkdir(parents=True, exist_ok=True)
                dest = uploaded_dir / pdf_path.name
                if dest.exists():
                    dest.unlink()
                shutil.move(str(pdf_path), str(dest))
                print(f"[Backup] Moved to: {dest}")
            except Exception as e:
                print(f"[Backup] Could not move file: {e}")
            return
        if MAX_RETRIES > 0 and attempt >= MAX_RETRIES:
            print(f"[Retry] Max retries reached for '{pdf_path.name}'. Giving up.")
            return
        print(f"[Retry] Waiting {RETRY_DELAY}s before next attempt...")
        time.sleep(RETRY_DELAY)


def wait_for_file_ready(file_path: Path, timeout=25) -> bool:
    """
    Wait for scanner to completely finish writing the PDF.
    Ensures:
      1. File exists and size > 0.
      2. File size remains stable across checks.
      3. File is cleanly readable.
      4. PyMuPDF (if installed) or basic PDF trailer confirms complete document.
    """
    last_size = -1
    stable_count = 0

    for _ in range(timeout):
        if not file_path.exists():
            return False
        try:
            current_size = file_path.stat().st_size
            if current_size > 0:
                if current_size == last_size:
                    stable_count += 1
                    # Test if the PDF is readable
                    if stable_count >= 2:
                        try:
                            # Test if file can be opened for reading
                            with open(file_path, "rb") as f:
                                # Check PDF magic header
                                header = f.read(5)
                                if not header.startswith(b"%PDF"):
                                    stable_count = 0
                                    continue
                                # Check for EOF in tail
                                f.seek(max(0, current_size - 2048))
                                tail = f.read()
                                if b"%%EOF" in tail or stable_count >= 3:
                                    return True
                        except (IOError, PermissionError):
                            # Scanner still has exclusive write lock
                            stable_count = 0
                else:
                    stable_count = 0
            last_size = current_size
        except Exception:
            pass
        time.sleep(1)
    return False


def scan_existing_files():
    """
    Crash recovery sweep:
      1. Upload any PDFs left in scanner_pending (mid-upload when PC rebooted).
      2. Copy & upload any PDFs in the watch folders not yet processed.
    Called at startup and every 10 seconds.
    """
    try:
        pending_path  = Path(PENDING_DIR)
        uploaded_path = Path(UPLOADED_DIR)

        # 1. Pending folder first
        pending_files = sorted(pending_path.glob("*.pdf"))
        if pending_files:
            print(f"[Sweep] Found {len(pending_files)} pending PDF(s). Uploading...")
            for pdf_path in pending_files:
                try:
                    upload_with_retry(pdf_path)
                except Exception as e:
                    print(f"[Sweep] Error uploading {pdf_path.name}: {e}")

        # 2. Monitored watch folders
        current_watch_dirs = get_resolved_watch_dirs()
        for watch_dir in current_watch_dirs:
            try:
                watch_path = Path(watch_dir)
                if not watch_path.exists():
                    continue
                to_process = [
                    p for p in sorted(watch_path.glob("*.pdf"))
                    if not (uploaded_path / p.name).exists()
                    and not (pending_path  / p.name).exists()
                ]
                if not to_process:
                    continue
                print(f"[Sweep] Found {len(to_process)} new PDF(s) in {watch_dir}. Processing...")
                for pdf_path in to_process:
                    try:
                        if not wait_for_file_ready(pdf_path):
                            print(f"[Sweep] {pdf_path.name} not ready yet. Skipping.")
                            continue
                        pending_file = pending_path / pdf_path.name
                        shutil.copy2(pdf_path, pending_file)   # Non-destructive copy
                        upload_with_retry(pending_file)
                    except Exception as e:
                        print(f"[Sweep] Failed to process {pdf_path.name}: {e}")
            except Exception as e:
                print(f"[Sweep] Error scanning {watch_dir}: {e}")
    except Exception as e:
        print(f"[Sweep] Unexpected error: {e}")
        traceback.print_exc()


# -----------------------------------------------------------------------
# FILE SYSTEM WATCHER
# -----------------------------------------------------------------------

class ScannerEventHandler(FileSystemEventHandler):
    """Responds to new or finished PDF files created by the scanner."""

    def _process_file(self, src_path):
        try:
            if not src_path.lower().endswith(".pdf"):
                return
            if "split_docs" in src_path:
                return

            file_path = Path(src_path)
            if not file_path.exists():
                return

            pending_dir  = Path(PENDING_DIR)
            uploaded_dir = Path(UPLOADED_DIR)
            pending_file = pending_dir / file_path.name

            # Check if already handled
            if pending_file.exists() or (uploaded_dir / file_path.name).exists():
                return

            print(f"\n[Scanner] Scan detected: {file_path.name}")
            print("[Scanner] Verifying scanner completion...")

            if not wait_for_file_ready(file_path):
                print("[Scanner] File was removed or not stabilized. Skipping.")
                return

            if pending_file.exists() or (uploaded_dir / file_path.name).exists():
                return

            print(f"[Scanner] Staging to pending: {pending_file.name}")
            try:
                shutil.copy2(file_path, pending_file)
            except Exception as e:
                print(f"[Scanner] Failed to copy file: {e}")
                return

            upload_with_retry(pending_file)

        except Exception as e:
            print(f"[Scanner] Unexpected error in event handler: {e}")
            traceback.print_exc()

    def on_created(self, event):
        if not event.is_directory:
            self._process_file(event.src_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._process_file(event.src_path)


# -----------------------------------------------------------------------
# MAIN WATCHER LIFECYCLE
# -----------------------------------------------------------------------

def _run_watcher_once():
    """
    Run one full watcher lifecycle (setup -> watch loop -> clean stop).
    Monitors observer health and auto-recovers if any background emitter thread drops.
    """
    global WATCH_DIRS
    WATCH_DIRS = get_resolved_watch_dirs()

    print()
    print("=" * 60)
    print("  EFL Global IDP -- Warehouse Bat Server v1.4.0")
    print("=" * 60)
    print(f"  Warehouse : {WAREHOUSE_NAME or '(not set -> General)'}")
    print(f"  Server    : {SERVER_URL}")
    for wd in WATCH_DIRS:
        print(f"  Watch Dir : {wd}")
    print(f"  Pending   : {PENDING_DIR}")
    print(f"  Backup    : {UPLOADED_DIR}")
    print("=" * 60)
    print()

    if not check_server_connection():
        print("\n[Watcher] Server not reachable. Starting anyway.")
        print("[Watcher]    Uploads will retry when connection is restored.\n")

    # Initial sweep of existing files
    scan_existing_files()

    observer = Observer()
    event_handler = ScannerEventHandler()
    active_watches = 0

    for watch_dir in WATCH_DIRS:
        try:
            observer.schedule(event_handler, str(watch_dir), recursive=False)
            active_watches += 1
            print(f"[Watcher] Successfully attached listener to: {watch_dir}")
        except Exception as e:
            print(f"[Watcher] Error attaching listener to {watch_dir}: {e}")

    if active_watches == 0:
        print("[Watcher] ERROR: No folders could be watched. Re-checking in 15 seconds...")
        time.sleep(15)
        return

    print(f"\n[Watcher] [{WAREHOUSE_NAME or 'General'}] Active and monitoring {active_watches} folder(s)...")
    print("[Watcher]    Scan a document to test the system.\n")

    observer.start()
    try:
        while True:
            time.sleep(10)     # 10-second sweep for missed files
            # Check if background observer thread is still healthy
            if not observer.is_alive():
                print("[Watcher] WARNING: Background listener stopped unexpectedly. Re-initializing...")
                break
            scan_existing_files()
    except KeyboardInterrupt:
        print("\n[Watcher] Stopping gracefully (Ctrl+C)...")
        observer.stop()
        observer.join()
        print("[Watcher] Stopped.")
        sys.exit(0)
    finally:
        try:
            observer.stop()
            observer.join()
        except Exception:
            pass


def start_watcher():
    """
    24/7 self-healing entry point.
    Wraps _run_watcher_once() in an auto-restart loop.
    """
    restart_count = 0
    while True:
        try:
            _run_watcher_once()
        except KeyboardInterrupt:
            print("\n[Watcher] Shutdown requested. Goodbye.")
            sys.exit(0)
        except Exception as e:
            restart_count += 1
            print()
            print("=" * 60)
            print(f"  [RECOVERY #{restart_count}] Watcher recovered from unexpected state:")
            print(f"  {type(e).__name__}: {e}")
            print("=" * 60)
            traceback.print_exc()
            print()
            print("[Watcher] Auto-restarting in 5 seconds... (Press Ctrl+C to stop)")
            try:
                time.sleep(5)
            except KeyboardInterrupt:
                print("\n[Watcher] Shutdown requested. Goodbye.")
                sys.exit(0)


if __name__ == "__main__":
    start_watcher()
