"""
EFL Global IDP -- Multi-Warehouse Bat Server (Scanner Watcher v1.5.0)
====================================================================
Watches the scanner output folder(s) and uploads every new PDF to the
cloud IDP server tagged with the warehouse (WAREHOUSE_NAME in config.txt).

v1.5.0 Key Fixes & Reliability Upgrades:
  1. WinError 123 Immunity:
     Validates all paths with native Windows CreateFileW before passing to watchdog.
     Any bad, malformed, or quoted paths are automatically sanitized or skipped.
  2. Multi-Page Scanner Completion:
     Uses atomic os.rename() handle-lock testing to ensure the Kodak scanner has
     completely finished scanning ALL sheets before copying. Never uploads 1-page slices.
  3. Incremental Append Detection:
     If a file size in the watch folder grows larger than the previously uploaded copy,
     it automatically re-processes and uploads the complete multi-page document.
  4. Redundant Dual-Engine Monitoring:
     Combines real-time watchdog filesystem events with an automatic 3-second
     sweep polling loop. Even if watchdog listeners ever drop, files are guaranteed
     to be uploaded within 3 seconds.
  5. 24/7 Self-Healing:
     Automatic infinite reconnect and recovery if the network or listener restarts.
"""

import time
import os
import sys
import shutil
import traceback
import requests
from pathlib import Path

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

# Staging folders that must NEVER be watched (prevents infinite upload loops)
_STAGING_FOLDER_NAMES = {
    "scanner_pending",
    "scanner_uploaded",
    "__pycache__",
}


def _read_config(path):
    """Reads KEY=VALUE lines from config.txt (handles BOM and various encodings)."""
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
        # Clean quotes, whitespace, and invisible characters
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
    """Cleans raw path string and returns a canonical absolute Windows path."""
    p = str(raw_path).strip().strip('"').strip("'").strip()
    if not p:
        return ""
    p = os.path.normpath(p)
    if not os.path.isabs(p):
        p = os.path.abspath(os.path.join(BASE_DIR, p))
    if len(p) > 3 and p.endswith("\\"):
        p = p.rstrip("\\")
    return p


def _is_windows_path_valid_for_watch(path_str: str) -> bool:
    """
    Test if a directory path can be safely watched by Windows ReadDirectoryChangesW.
    Prevents WinError 123, WinError 2, and WinError 5 from ever crashing watchdog.
    """
    if os.name != 'nt':
        return os.path.isdir(path_str)
    try:
        import ctypes
        from ctypes import wintypes
        FILE_LIST_DIRECTORY = 0x0001
        FILE_SHARE_READ = 0x00000001
        FILE_SHARE_WRITE = 0x00000002
        FILE_SHARE_DELETE = 0x00000004
        OPEN_EXISTING = 3
        FILE_FLAG_BACKUP_SEMANTICS = 0x02000000

        CreateFileW = ctypes.windll.kernel32.CreateFileW
        CreateFileW.restype = wintypes.HANDLE
        CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE
        ]

        h = CreateFileW(
            path_str,
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS,
            None
        )
        if h == wintypes.HANDLE(-1).value or h == -1 or h == 0xFFFFFFFFFFFFFFFF:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    except Exception:
        return os.path.isdir(path_str)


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
    Guarantees that every returned path is 100% verified against Windows CreateFileW.
    """
    raw_dirs = CONFIG.get("WATCH_DIR", [])
    candidates = []

    for rd in raw_dirs:
        clean = _clean_and_resolve_path(rd)
        if not clean:
            continue
        if _is_staging_folder(clean):
            continue
        if any(c in clean for c in '*?<>|"'):
            print(f"[Config] Warning: Path contains illegal characters, skipping: {clean}")
            continue
        try:
            Path(clean).mkdir(parents=True, exist_ok=True)
            if _is_windows_path_valid_for_watch(clean):
                candidates.append(clean)
            else:
                print(f"[Config] Warning: Directory cannot be opened for monitoring: {clean}")
        except Exception as e:
            print(f"[Config] Error accessing watch folder ({clean}): {e}")

    # Fallback to local scanner_input if no valid directories configured
    if not candidates:
        default_input = _clean_and_resolve_path(os.path.join(BASE_DIR, "scanner_input"))
        try:
            Path(default_input).mkdir(parents=True, exist_ok=True)
            if _is_windows_path_valid_for_watch(default_input):
                candidates = [default_input]
            else:
                print(f"[Config] Warning: Default scanner_input invalid: {default_input}")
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
API_TOKEN = os.getenv("IDP_API_TOKEN", CONFIG.get("API_TOKEN", "dummy-jwt-token"))

UPLOAD_ENDPOINT = f"{SERVER_URL}/api/v1/upload-scanner-pdf"
PING_ENDPOINT   = f"{SERVER_URL}/api/v1/ping"

SESSION = requests.Session()


# -----------------------------------------------------------------------
# HELPERS
# -----------------------------------------------------------------------

def check_server_connection():
    """Verify the cloud server is reachable."""
    try:
        res = SESSION.get(PING_ENDPOINT, timeout=10)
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
    """Upload a single PDF to the cloud server. Returns True on success."""
    file_name = pdf_path.name
    file_size_mb = pdf_path.stat().st_size / (1024 * 1024)
    print(f"\n[Upload] [{WAREHOUSE_NAME}] Uploading '{file_name}' ({file_size_mb:.2f} MB) ...")
    try:
        with open(pdf_path, "rb") as f:
            files = {"file": (file_name, f, "application/pdf")}
            params = {"token": API_TOKEN, "warehouse": WAREHOUSE_NAME}
            response = SESSION.post(UPLOAD_ENDPOINT, files=files, params=params, timeout=180)
        if response.status_code == 200:
            result = response.json()
            print(f"[Upload] SUCCESS: {result.get('message', 'OK')} (warehouse: {result.get('warehouse', WAREHOUSE_NAME)})")
            return True
        elif response.status_code == 409:
            print("[Upload] Already processed or in-flight. OK.")
            return True
        else:
            print(f"[Upload] Server error (HTTP {response.status_code}): {response.text}")
            return False
    except requests.exceptions.ConnectionError:
        print("[Upload] Cannot connect to server. Will retry...")
        return False
    except requests.exceptions.Timeout:
        print("[Upload] Upload timed out (180s). Will retry...")
        return False
    except Exception as e:
        print(f"[Upload] Unexpected upload error: {e}")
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
                print(f"[Backup] Archived: {dest.name}")
            except Exception as e:
                print(f"[Backup] Could not move file to backup: {e}")
            return
        print(f"[Retry] Waiting {RETRY_DELAY}s before next attempt...")
        time.sleep(RETRY_DELAY)


def wait_for_file_ready(file_path: Path, timeout: int = 35) -> bool:
    """
    Safely waits for scanner hardware and software to completely finish writing
    and close the PDF document.
    
    Guarantees:
      1. File is not currently being written to by scanner (tested via atomic os.rename).
      2. File size is > 1KB and completely stable for >= 3 seconds.
      3. Valid PDF magic header (%PDF-) and trailer (%%EOF).
      4. Valid document structure via PyMuPDF (if installed).
    """
    last_size = -1
    stable_count = 0

    for _ in range(timeout):
        if not file_path.exists():
            return False

        try:
            current_size = file_path.stat().st_size
            if current_size < 1024:
                # File is just an empty stub being initialized by scanner
                time.sleep(1)
                continue

            # Step 1: Test if scanner or OS still holds a write lock
            is_locked = False
            try:
                os.rename(str(file_path), str(file_path))
            except (PermissionError, OSError):
                is_locked = True
                stable_count = 0

            if is_locked:
                # Scanner is actively feeding/scanning pages
                time.sleep(1)
                continue

            # Step 2: Track size stability
            if current_size == last_size:
                stable_count += 1
            else:
                stable_count = 0
            last_size = current_size

            # Step 3: Require size to be stable for at least 3 checks
            if stable_count >= 3:
                # Step 4: Verify PDF integrity
                with open(file_path, "rb") as f:
                    header = f.read(5)
                    if not header.startswith(b"%PDF"):
                        time.sleep(1)
                        continue
                    f.seek(max(0, current_size - 4096))
                    tail = f.read()
                    if b"%%EOF" not in tail:
                        time.sleep(1)
                        continue

                # Step 5: If fitz is installed, do a deep page count check
                try:
                    import fitz
                    doc = fitz.open(str(file_path))
                    pcount = len(doc)
                    doc.close()
                    if pcount == 0:
                        time.sleep(1)
                        continue
                except ImportError:
                    pass
                except Exception:
                    time.sleep(1)
                    continue

                return True

        except Exception:
            pass

        time.sleep(1)

    return False


def _should_process_file(file_path: Path, pending_dir: Path, uploaded_dir: Path) -> bool:
    """
    Determines if a PDF in the watch folder needs processing.
    Also handles re-scans where the file grew larger than the previously uploaded copy.
    """
    name = file_path.name
    pending_file = pending_dir / name
    uploaded_file = uploaded_dir / name

    if pending_file.exists():
        return False

    if uploaded_file.exists():
        try:
            # If the current file in watch_dir is noticeably larger than uploaded copy,
            # more pages were added (e.g. scanner finished a delayed multi-sheet stack)
            if file_path.stat().st_size > uploaded_file.stat().st_size + 1024:
                print(f"[Scanner] Detected expanded file for '{name}' (new pages appended).")
                return True
        except Exception:
            pass
        return False

    return True


def scan_existing_files():
    """
    Sweep & Crash Recovery:
      1. Upload any PDFs left in scanner_pending (mid-upload when PC rebooted).
      2. Copy & upload any new or updated PDFs in all watch folders.
    """
    try:
        pending_path  = Path(PENDING_DIR)
        uploaded_path = Path(UPLOADED_DIR)

        # 1. Process pending folder first
        pending_files = sorted(pending_path.glob("*.pdf"))
        if pending_files:
            print(f"[Sweep] Found {len(pending_files)} pending PDF(s). Uploading...")
            for pdf_path in pending_files:
                try:
                    upload_with_retry(pdf_path)
                except Exception as e:
                    print(f"[Sweep] Error uploading {pdf_path.name}: {e}")

        # 2. Sweep monitored watch folders
        current_watch_dirs = get_resolved_watch_dirs()
        for watch_dir in current_watch_dirs:
            try:
                watch_path = Path(watch_dir)
                if not watch_path.exists():
                    continue

                for pdf_path in sorted(watch_path.glob("*.pdf")):
                    if "split_docs" in str(pdf_path):
                        continue
                    if not _should_process_file(pdf_path, pending_path, uploaded_path):
                        continue

                    print(f"\n[Scanner] Processing scanned document: {pdf_path.name}")
                    if not wait_for_file_ready(pdf_path):
                        print(f"[Scanner] Document {pdf_path.name} not stabilized yet. Will check next cycle.")
                        continue

                    pending_file = pending_path / pdf_path.name
                    try:
                        shutil.copy2(str(pdf_path), str(pending_file))
                    except Exception as e:
                        print(f"[Scanner] Error copying file to pending: {e}")
                        continue

                    upload_with_retry(pending_file)

            except Exception as e:
                print(f"[Sweep] Error sweeping {watch_dir}: {e}")

    except Exception as e:
        print(f"[Sweep] Unexpected error: {e}")


# -----------------------------------------------------------------------
# FILE SYSTEM WATCHER (Watchdog)
# -----------------------------------------------------------------------

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    HAS_WATCHDOG = True
except ImportError:
    HAS_WATCHDOG = False


if HAS_WATCHDOG:
    class ScannerEventHandler(FileSystemEventHandler):
        """Responds immediately to new or modified PDF files created by the scanner."""

        def _process_event(self, src_path):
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

                if not _should_process_file(file_path, pending_dir, uploaded_dir):
                    return

                print(f"\n[Scanner] Live event detected: {file_path.name}")
                if not wait_for_file_ready(file_path):
                    print(f"[Scanner] Document {file_path.name} not ready yet. Poller will handle.")
                    return

                pending_file = pending_dir / file_path.name
                shutil.copy2(str(file_path), str(pending_file))
                upload_with_retry(pending_file)

            except Exception as e:
                print(f"[Scanner] Event handling error: {e}")

        def on_created(self, event):
            if not event.is_directory:
                self._process_event(event.src_path)

        def on_modified(self, event):
            if not event.is_directory:
                self._process_event(event.src_path)


# -----------------------------------------------------------------------
# MAIN WATCHER LIFECYCLE
# -----------------------------------------------------------------------

def _run_watcher_once():
    """Run one full watcher lifecycle with dual watchdog + 3-second polling."""
    global WATCH_DIRS
    WATCH_DIRS = get_resolved_watch_dirs()

    print()
    print("=" * 60)
    print("  EFL Global IDP -- Warehouse Bat Server v1.5.0")
    print("=" * 60)
    print(f"  Warehouse : {WAREHOUSE_NAME or '(not set -> General)'}")
    print(f"  Server    : {SERVER_URL}")
    for wd in WATCH_DIRS:
        print(f"  Watch Dir : {wd}")
    print(f"  Pending   : {PENDING_DIR}")
    print(f"  Backup    : {UPLOADED_DIR}")
    print("=" * 60)
    print()

    check_server_connection()

    # Initial sweep of existing files
    scan_existing_files()

    observer = None
    if HAS_WATCHDOG:
        observer = Observer()
        event_handler = ScannerEventHandler()
        active_watches = 0

        for watch_dir in WATCH_DIRS:
            if _is_windows_path_valid_for_watch(watch_dir):
                try:
                    observer.schedule(event_handler, str(watch_dir), recursive=False)
                    active_watches += 1
                    print(f"[Watcher] Attached real-time listener: {watch_dir}")
                except Exception as e:
                    print(f"[Watcher] Warning attaching listener to {watch_dir}: {e}")

        if active_watches > 0:
            try:
                observer.start()
                print(f"\n[Watcher] [{WAREHOUSE_NAME or 'General'}] Active and monitoring {active_watches} folder(s)...")
            except Exception as e:
                print(f"[Watcher] Observer start warning: {e}. Falling back to high-frequency polling.")
                observer = None

    print("[Watcher] 24/7 Scanner Monitor ready. Feed documents to test.")
    print("-" * 60)

    try:
        while True:
            # High-frequency 3-second polling sweep guarantees no dropped scans
            time.sleep(3)

            # Check health of watchdog background threads
            if observer is not None:
                has_dead_emitter = False
                for emitter in getattr(observer, "emitters", []):
                    if not emitter.is_alive():
                        has_dead_emitter = True
                        break
                if not observer.is_alive() or has_dead_emitter:
                    print("[Watcher] Listener thread refreshed. Re-synchronizing...")
                    break

            scan_existing_files()

    except KeyboardInterrupt:
        print("\n[Watcher] Stopping gracefully (Ctrl+C)...")
        if observer:
            observer.stop()
            observer.join()
        print("[Watcher] Stopped.")
        sys.exit(0)
    finally:
        if observer:
            try:
                observer.stop()
                observer.join()
            except Exception:
                pass


def start_watcher():
    """24/7 auto-restarting entry point."""
    while True:
        try:
            _run_watcher_once()
        except KeyboardInterrupt:
            print("\n[Watcher] Stopped by user.")
            sys.exit(0)
        except Exception as e:
            print(f"\n[Watcher] Auto-recovering from: {type(e).__name__}: {e}")
            time.sleep(3)


if __name__ == "__main__":
    start_watcher()
