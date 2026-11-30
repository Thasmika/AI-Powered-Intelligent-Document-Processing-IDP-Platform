"""
Driver POD agent — POD photos / documents sent by container drivers from
their mobile phone (static/driver-pod.html, link /driver?k=<key>).

Storage (separate "Driver POD" section, never mixed with the main POD folder):

    driver_pod_documents/
        Pending/YYYY/MM/DD/DRV-YYYYMMDD-NNNN/     <- new submissions
        Approved/YYYY/MM/DD/DRV-.../              <- approved (also saved as a normal POD)
        Declined/YYYY/MM/DD/DRV-.../              <- declined, NOT linked anywhere
            DRIVER_POD.pdf                        <- every page merged into one PDF
            01_<original>.jpg, 02_<original>.pdf  <- files as received
            Submission.json                       <- driver details, fields, decision

On approval the merged PDF goes through the normal pod_agent.pod_storage(),
so it lands in pod_documents/.../POD_<gate pass>/, shows on the POD Documents
page and is copied into the gate pass folder when that gate pass exists.
"""
import io
import os
import re
import hmac
import json
import shutil
import secrets
import tempfile
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF

from src.config import settings
from src.agents import pod_agent

CONTAINER = "driver-pod-documents"
SECTIONS = {"PENDING": "Pending", "APPROVED": "Approved", "DECLINED": "Declined"}
PDF_NAME = "DRIVER_POD.pdf"
META_NAME = "Submission.json"
_KEY_FILE = settings.DRIVER_POD_DIR / ".driver_link_key"
_LOCAL_TZ = timezone(timedelta(minutes=settings.REPORT_TZ_OFFSET_MINUTES))

# A4 page width in points; image pages are scaled to this width
_PAGE_W = 595.0
_IMG_MAX_PX = 2200

if not settings.AZURE_STORAGE_CONNECTION_STRING:
    for _s in SECTIONS.values():
        (settings.DRIVER_POD_DIR / _s).mkdir(parents=True, exist_ok=True)


class DriverPodError(Exception):
    """A problem the driver / admin should see (bad file, wrong state...)."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# ---------------------------------------------------------------------------
# Driver link key
# ---------------------------------------------------------------------------

_key_lock = threading.Lock()


def link_key_from_env() -> bool:
    return bool(settings.DRIVER_LINK_KEY.strip())


def get_link_key() -> str:
    if link_key_from_env():
        return settings.DRIVER_LINK_KEY.strip()
    with _key_lock:
        try:
            key = _KEY_FILE.read_text(encoding="utf-8").strip()
            if key:
                return key
        except FileNotFoundError:
            pass
        key = secrets.token_urlsafe(16)
        _KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        _KEY_FILE.write_text(key, encoding="utf-8")
        return key


def regenerate_link_key() -> str:
    if link_key_from_env():
        raise DriverPodError("The driver link key is set by the DRIVER_LINK_KEY environment variable. "
                             "Change it there and restart the server.", 409)
    with _key_lock:
        key = secrets.token_urlsafe(16)
        _KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        _KEY_FILE.write_text(key, encoding="utf-8")
        return key


def check_link_key(k: Optional[str]) -> bool:
    if not k:
        return False
    return hmac.compare_digest(str(k).strip().encode(), get_link_key().encode())


# ---------------------------------------------------------------------------
# Simple per-IP rate limit (in memory)
# ---------------------------------------------------------------------------

_hits: Dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def rate_limited(ip: str) -> bool:
    limit = max(1, int(settings.DRIVER_UPLOADS_PER_HOUR))
    now = time.time()
    with _hits_lock:
        q = _hits[ip or "?"]
        while q and now - q[0] > 3600:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


# ---------------------------------------------------------------------------
# Storage: local disk, or Azure Blob when AZURE_STORAGE_CONNECTION_STRING is set
# ---------------------------------------------------------------------------

def _use_azure() -> bool:
    return pod_agent._use_azure()


def _safe_rel(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise DriverPodError("Invalid path.", 400)
    return p


def write_bytes(rel: str, data: bytes):
    if _use_azure():
        pod_agent._container(CONTAINER).get_blob_client(rel).upload_blob(data, overwrite=True)
        return
    p = settings.DRIVER_POD_DIR / _safe_rel(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def read_bytes(rel: str) -> Optional[bytes]:
    try:
        if _use_azure():
            return pod_agent._container(CONTAINER).get_blob_client(rel).download_blob().readall()
        p = settings.DRIVER_POD_DIR / _safe_rel(rel)
        return p.read_bytes() if p.is_file() else None
    except DriverPodError:
        raise
    except Exception:
        return None


def move_folder(src_rel: str, dst_rel: str):
    """Moves a submission folder between sections (Pending -> Approved / Declined)."""
    if src_rel == dst_rel:
        return
    if _use_azure():
        cc = pod_agent._container(CONTAINER)
        for b in list(cc.list_blobs(name_starts_with=f"{src_rel}/")):
            data = cc.get_blob_client(b.name).download_blob().readall()
            cc.get_blob_client(dst_rel + b.name[len(src_rel):]).upload_blob(data, overwrite=True)
            cc.delete_blob(b.name)
        return
    src = settings.DRIVER_POD_DIR / _safe_rel(src_rel)
    dst = settings.DRIVER_POD_DIR / _safe_rel(dst_rel)
    if not src.is_dir():
        raise DriverPodError(f"Submission folder not found: {src_rel}", 404)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    # tidy up empty date folders left behind (keep the section folders)
    parent = src.parent
    root = settings.DRIVER_POD_DIR.resolve()
    while parent.resolve().parent != root and parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()
        parent = parent.parent


def section_path(status: str, folder_path: str) -> str:
    """Same folder (date/DRV-...) under another section."""
    parts = folder_path.split("/", 1)
    return f"{SECTIONS[status]}/{parts[1] if len(parts) > 1 else parts[0]}"


# ---------------------------------------------------------------------------
# Files -> one merged PDF
# ---------------------------------------------------------------------------

def detect_kind(data: bytes) -> Optional[str]:
    head = data[:16]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftyphevc", b"ftypmif1", b"ftypmsf1"):
        return "heic"
    return None


def _normalize_image(data: bytes) -> bytes:
    """Upright (EXIF), RGB, max 2200 px, JPEG.  Falls back to the raw bytes."""
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((_IMG_MAX_PX, _IMG_MAX_PX))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85, optimize=True)
        return out.getvalue()
    except Exception:
        return data


def build_pdf(files: List[Tuple[str, bytes, str]]) -> Tuple[bytes, int]:
    """files = [(name, data, kind)] in page order -> (merged PDF bytes, page count)."""
    out = fitz.open()
    for name, data, kind in files:
        try:
            if kind == "pdf":
                src = fitz.open(stream=data, filetype="pdf")
                if src.needs_pass:
                    raise DriverPodError(f"'{name}' is password protected. Please upload it without a password.")
                out.insert_pdf(src)
                src.close()
            else:
                img_bytes = _normalize_image(data)
                img = fitz.open(stream=img_bytes, filetype=kind if kind != "jpg" else "jpeg")
                w, h = img[0].rect.width, img[0].rect.height
                img.close()
                if not w or not h:
                    raise ValueError("empty image")
                page = out.new_page(width=_PAGE_W, height=_PAGE_W * h / w)
                page.insert_image(page.rect, stream=img_bytes)
        except DriverPodError:
            raise
        except Exception as e:
            raise DriverPodError(f"Could not read '{name}'. Please take the photo again or upload another file. ({e})")
    if out.page_count == 0:
        raise DriverPodError("No pages found in the uploaded files.")
    count = out.page_count
    data = out.tobytes(garbage=3, deflate=True)
    out.close()
    return data, count


# ---------------------------------------------------------------------------
# Submission metadata
# ---------------------------------------------------------------------------

def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def to_dict(row) -> Dict:
    return {
        "id": row.id,
        "reference_no": row.reference_no,
        "status": row.status,
        "driver_name": row.driver_name,
        "driver_phone": row.driver_phone,
        "vehicle_no": row.vehicle_no,
        "gate_pass_no": row.gate_pass_no,
        "gdn_number": row.gdn_number,
        "pod_gate_pass_no": row.pod_gate_pass_no,
        "pod_date": row.pod_date,
        "customer": row.customer,
        "ocr_status": row.ocr_status,
        "warehouse": row.warehouse,
        "folder_path": row.folder_path,
        "page_count": row.page_count,
        "file_count": row.file_count,
        "files": row.files or [],
        "reviewed_by": row.reviewed_by,
        "reviewed_at": _iso(row.reviewed_at),
        "decline_reason": row.decline_reason,
        "pod_id": row.pod_id,
        "created_at": _iso(row.created_at),
    }


def write_meta(row):
    d = to_dict(row)
    d.pop("folder_path", None)
    d["updated_at"] = datetime.now(timezone.utc).isoformat()
    write_bytes(f"{row.folder_path}/{META_NAME}", json.dumps(d, indent=4).encode("utf-8"))


def _safe_name(name: str) -> str:
    base = os.path.basename(name or "file")
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:40] or "file"
    return f"{stem}{ext.lower()[:6]}"


def new_reference(db) -> str:
    from src.database.models import DriverPodSubmission
    day = datetime.now(_LOCAL_TZ).strftime("%Y%m%d")
    prefix = f"DRV-{day}-"
    last = db.query(DriverPodSubmission.reference_no) \
        .filter(DriverPodSubmission.reference_no.like(f"{prefix}%")) \
        .order_by(DriverPodSubmission.reference_no.desc()).first()
    n = 1
    if last and last[0]:
        m = re.search(r"-(\d+)$", last[0])
        n = int(m.group(1)) + 1 if m else 1
    return f"{prefix}{n:04d}"


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def create_submission(driver: Dict, files: List[Tuple[str, bytes]], client_ip: str = "") -> Dict:
    """Validates + stores a driver submission in Pending.  Returns its dict."""
    import uuid
    from sqlalchemy.exc import IntegrityError
    from src.database.session import SessionLocal
    from src.database.models import DriverPodSubmission

    checked: List[Tuple[str, bytes, str]] = []
    for name, data in files:
        kind = detect_kind(data)
        if kind == "heic":
            raise DriverPodError(f"'{name}' is a HEIC photo, which is not supported. "
                                 "Please use 'Capture Photos' or set the camera to JPG.")
        if kind is None:
            raise DriverPodError(f"'{name}' is not a supported file. Please send photos (JPG / PNG) or PDF documents.")
        checked.append((name, data, kind))

    pdf_bytes, pages = build_pdf(checked)

    db = SessionLocal()
    try:
        for attempt in range(5):
            row = DriverPodSubmission(
                id=uuid.uuid4().hex,
                reference_no=new_reference(db),
                status="PENDING",
                driver_name=driver["driver_name"],
                driver_phone=driver["driver_phone"],
                vehicle_no=driver.get("vehicle_no") or None,
                gate_pass_no=driver.get("gate_pass_no") or None,
                pod_gate_pass_no=driver.get("gate_pass_no") or None,
                ocr_status="PENDING",
                page_count=pages,
                file_count=len(checked),
                client_ip=(client_ip or "")[:64],
            )
            day = datetime.now(_LOCAL_TZ).strftime("%Y/%m/%d")
            row.folder_path = f"{SECTIONS['PENDING']}/{day}/{row.reference_no}"
            db.add(row)
            try:
                db.commit()
                break
            except IntegrityError:
                db.rollback()
        else:
            raise DriverPodError("Server busy, please try again.", 503)

        try:
            stored = []
            for i, (name, data, kind) in enumerate(checked, 1):
                fname = f"{i:02d}_{_safe_name(name)}"
                if not os.path.splitext(fname)[1]:
                    fname += f".{kind}"
                write_bytes(f"{row.folder_path}/{fname}", data)
                stored.append(fname)
            write_bytes(f"{row.folder_path}/{PDF_NAME}", pdf_bytes)
            row.files = stored
            db.commit()
            db.refresh(row)
            write_meta(row)
        except Exception:
            db.delete(row)
            db.commit()
            raise
        print(f"[DriverPOD] {row.reference_no}: {pages} page(s), {len(checked)} file(s) received")
        return to_dict(row)
    finally:
        db.close()


def run_ocr(submission_id: str):
    """Background: reads the 4 POD fields from the merged PDF (pre-fill for the admin)."""
    from src.database.session import SessionLocal
    from src.database.models import DriverPodSubmission
    db = SessionLocal()
    try:
        row = db.query(DriverPodSubmission).filter(DriverPodSubmission.id == submission_id).first()
        if not row:
            return
        try:
            data = read_bytes(f"{row.folder_path}/{PDF_NAME}")
            if not data:
                raise RuntimeError("merged PDF missing")
            doc = fitz.open(stream=data, filetype="pdf")
            try:
                res = pod_agent.read_delivery_note(doc)
            finally:
                doc.close()
            # re-read: the admin may have acted meanwhile
            db.refresh(row)
            if row.status == "PENDING":
                row.gdn_number = row.gdn_number or res.get("gdn_number")
                row.pod_gate_pass_no = res.get("gate_pass_no") or row.pod_gate_pass_no
                row.pod_date = row.pod_date or res.get("pod_date")
                row.customer = row.customer or res.get("customer")
            row.ocr_status = "DONE"
            print(f"[DriverPOD] OCR {row.reference_no}: GDN={res.get('gdn_number')} GP={res.get('gate_pass_no')} "
                  f"Date={res.get('pod_date')} Customer={res.get('customer')} ({res.get('reason') or res.get('ocr_engine')})")
        except Exception as e:
            row.ocr_status = "FAILED"
            print(f"[DriverPOD] OCR failed for {row.reference_no}: {e}")
        db.commit()
        try:
            write_meta(row)
        except Exception:
            pass
    finally:
        db.close()


_review_lock = threading.Lock()


def approve(submission_id: str, fields: Dict, warehouse: str, reviewer: str) -> Dict:
    """Saves the driver POD as a normal POD and moves the submission to Approved."""
    from src.database.session import SessionLocal
    from src.database.models import DriverPodSubmission
    with _review_lock:
        db = SessionLocal()
        try:
            row = db.query(DriverPodSubmission).filter(DriverPodSubmission.id == submission_id).first()
            if not row:
                raise DriverPodError("Driver POD not found.", 404)
            if row.status == "APPROVED":
                raise DriverPodError("This driver POD is already approved.", 409)

            data = read_bytes(f"{row.folder_path}/{PDF_NAME}")
            if not data:
                raise DriverPodError("The driver POD PDF is missing from storage.", 404)

            tmp_dir = tempfile.mkdtemp(prefix="driver_pod_")
            tmp_pdf = os.path.join(tmp_dir, f"DRIVER_{row.reference_no}.pdf")
            try:
                Path(tmp_pdf).write_bytes(data)
                payload = {
                    "gdn_number": fields.get("gdn_number") or None,
                    "gate_pass_no": fields.get("gate_pass_no") or None,
                    "pod_date": fields.get("pod_date") or None,
                    "customer": fields.get("customer") or None,
                    "ocr_engine": "driver-upload",
                }
                result = pod_agent.pod_storage({"source_pdf": tmp_pdf, "pod_payload": payload,
                                                "warehouse": warehouse})
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            if result.get("error_message"):
                raise DriverPodError(result["error_message"], 500)
            record = result.get("pod_record") or {}

            new_path = section_path("APPROVED", row.folder_path)
            move_folder(row.folder_path, new_path)
            row.folder_path = new_path
            row.status = "APPROVED"
            row.gdn_number = payload["gdn_number"]
            row.pod_gate_pass_no = payload["gate_pass_no"]
            row.pod_date = payload["pod_date"]
            row.customer = payload["customer"]
            row.warehouse = warehouse
            row.pod_id = record.get("id")
            row.reviewed_by = reviewer
            row.reviewed_at = datetime.now(timezone.utc)
            row.decline_reason = None
            db.commit()
            db.refresh(row)
            write_meta(row)
            print(f"[DriverPOD] {row.reference_no} APPROVED by {reviewer} -> POD {record.get('folder_path')}/"
                  f"{record.get('file_name')}")
            return {**to_dict(row), "pod_record": record}
        finally:
            db.close()


def decline(submission_id: str, reason: str, reviewer: str) -> Dict:
    """Moves the submission to Declined (never linked to the main POD folder)."""
    from src.database.session import SessionLocal
    from src.database.models import DriverPodSubmission
    with _review_lock:
        db = SessionLocal()
        try:
            row = db.query(DriverPodSubmission).filter(DriverPodSubmission.id == submission_id).first()
            if not row:
                raise DriverPodError("Driver POD not found.", 404)
            if row.status == "APPROVED":
                raise DriverPodError("This driver POD is already approved and saved as a POD. "
                                     "Delete it from the POD Documents page if it is wrong.", 409)
            if row.status == "DECLINED":
                raise DriverPodError("This driver POD is already declined.", 409)
            new_path = section_path("DECLINED", row.folder_path)
            move_folder(row.folder_path, new_path)
            row.folder_path = new_path
            row.status = "DECLINED"
            row.decline_reason = reason
            row.reviewed_by = reviewer
            row.reviewed_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(row)
            write_meta(row)
            print(f"[DriverPOD] {row.reference_no} DECLINED by {reviewer}: {reason}")
            return to_dict(row)
        finally:
            db.close()
