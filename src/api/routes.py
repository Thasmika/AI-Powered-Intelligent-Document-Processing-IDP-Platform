from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, WebSocket, WebSocketDisconnect, UploadFile, File, Query, Header
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime, timedelta, timezone
import threading
from src.agents.graph import app as workflow_app
from src.agents.intake_agent import get_new_scanned_pdfs, simulate_intake_process
import time
import asyncio
import json
import uuid

router = APIRouter()

# WebSocket Manager
class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception:
                pass

manager = ConnectionManager()

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

# Dual-Track authentication dependency (supports both Machine Service Tokens and Human JWT Tokens)
from src.auth.dependencies import verify_token, require_admin

class DocumentResponse(BaseModel):
    id: str
    container_no: str
    gate_pass_no: str
    status: str
    folder_path: Optional[str] = None
    error_message: Optional[str] = None
    source_folder: Optional[str] = None
    destination_location: Optional[str] = None
    # v1.1.0 additive fields (optional -> fully backward compatible)
    warehouse: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    pdf_count: Optional[int] = None
    # v1.3.0 OCR fields (GRN / Delivery Note page)
    doc_direction: Optional[str] = None   # OUT / IN
    doc_type: Optional[str] = None        # GDN / GRN
    doc_number: Optional[str] = None      # GDN0000012491 / GRN-34686
    doc_date: Optional[str] = None        # yyyy-mm-dd
    customer: Optional[str] = None
    vehicle_no: Optional[str] = None
    replace_count: Optional[int] = None
    last_replaced_at: Optional[str] = None
    doc_source: Optional[str] = None      # grn-dn-page / gate-pass
    po_numbers: Optional[List[str]] = None

class PaginatedDocumentResponse(BaseModel):
    total: int
    documents: List[DocumentResponse]

from src.config import settings
from src.database.session import SessionLocal, engine
from src.database.models import DocumentProcess
from src.warehouses import (
    WAREHOUSES, DEFAULT_WAREHOUSE, find_warehouse, normalize_warehouse,
    warehouse_slug, resolve_filter,
)
from sqlalchemy import func, or_, and_, case
import os
import re
from pathlib import Path


# ---------------------------------------------------------------------------
# v1.1.0 Multi-Warehouse helpers
# ---------------------------------------------------------------------------

# Status groups used by the warehouse dashboards (3D KPI cards + filters)
STATUS_VALIDATED  = ["VALID", "SUCCESS", "VERIFIED"]
STATUS_QUEUE      = ["PROCESSING", "PENDING", "QUEUED"]
STATUS_EXCEPTIONS = ["WARNING", "ERROR", "UNKNOWN", "MISMATCH"]
STATUS_GROUPS = {
    "SUCCESS": STATUS_VALIDATED, "VALID": STATUS_VALIDATED, "VERIFIED": STATUS_VALIDATED,
    "PENDING": STATUS_QUEUE, "PROCESSING": STATUS_QUEUE, "QUEUE": STATUS_QUEUE,
    "ERROR": STATUS_EXCEPTIONS, "EXCEPTIONS": STATUS_EXCEPTIONS, "EXCEPTION": STATUS_EXCEPTIONS,
}

# Portable "records with a folder first" ordering (works on SQLite/PostgreSQL/Oracle)
_HAS_NO_FOLDER = case((DocumentProcess.folder_path.is_(None), 1), else_=0)

_LOCAL_TZ = timezone(timedelta(minutes=settings.REPORT_TZ_OFFSET_MINUTES))
_IS_SQLITE = engine.dialect.name == "sqlite"


def _normalize_folder_path(folder_path: Optional[str]) -> Optional[str]:
    """
    Converts a stored folder_path into a path relative to EFL_DOCUMENTS_DIR.
    Older records stored absolute Windows paths such as
    'E:\\...\\data\\efl_documents\\721088'; joining those onto the base dir
    produced a non-existent path on the Linux server.
    """
    if not folder_path:
        return None
    fp = str(folder_path).replace("\\", "/").strip()
    low = fp.lower()
    marker = "efl_documents/"
    if marker in low:
        fp = fp[low.rindex(marker) + len(marker):]
    elif re.match(r"^[a-zA-Z]:/", fp) or fp.startswith("/"):
        fp = fp.rstrip("/").rsplit("/", 1)[-1]
    fp = fp.strip("/")
    if not fp or ".." in fp.split("/"):
        return None
    return fp


def _iso(dt) -> Optional[str]:
    """Serialise a DB datetime as ISO-8601 UTC (SQLite returns naive UTC)."""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _month_bounds(month: str):
    """
    "2026-10" -> (start_utc, end_utc) for that calendar month in the
    configured local timezone (default Asia/Colombo, UTC+05:30).
    Portable across SQLite / PostgreSQL / Oracle (no strftime).
    """
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", (month or "").strip())
    if not m:
        raise HTTPException(status_code=400, detail="month must be in YYYY-MM format (e.g. 2026-10) or ALL")
    year, mon = int(m.group(1)), int(m.group(2))
    if not 1 <= mon <= 12:
        raise HTTPException(status_code=400, detail="month must be between 01 and 12")
    start_local = datetime(year, mon, 1, tzinfo=_LOCAL_TZ)
    end_local = datetime(year + (mon == 12), 1 if mon == 12 else mon + 1, 1, tzinfo=_LOCAL_TZ)
    start, end = start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)
    if _IS_SQLITE:  # SQLite stores naive UTC strings
        start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
    return start, end


def _range_bounds(date_from: Optional[str], date_to: Optional[str]):
    """'2026-11-01'..'2026-11-10' (local dates, inclusive) -> UTC [start, end)."""
    def parse(v, name):
        if not v:
            return None
        try:
            return datetime.strptime(v.strip(), "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail=f"{name} must be YYYY-MM-DD")
    d1, d2 = parse(date_from, "date_from"), parse(date_to, "date_to")
    if d1 and d2 and d1 > d2:
        d1, d2 = d2, d1
    def to_utc(d):
        u = d.replace(tzinfo=_LOCAL_TZ).astimezone(timezone.utc)
        return u.replace(tzinfo=None) if _IS_SQLITE else u
    start = to_utc(d1) if d1 else None
    end = to_utc(d2 + timedelta(days=1)) if d2 else None
    return start, end


def _current_month() -> str:
    return datetime.now(_LOCAL_TZ).strftime("%Y-%m")


def _previous_month(month: str) -> str:
    y, m = map(int, month.split("-"))
    return f"{y - 1}-12" if m == 1 else f"{y}-{m - 1:02d}"


def _apply_filters(query, warehouse: Optional[str] = None, month: Optional[str] = None,
                   status_filter: Optional[str] = None, q: Optional[str] = None,
                   has_folder: bool = False, search_by: Optional[str] = None,
                   date_from: Optional[str] = None, date_to: Optional[str] = None):
    """Shared SQLAlchemy filter builder for all warehouse-aware endpoints.
    v1.3.0: date_from / date_to (YYYY-MM-DD, local time, inclusive) filter the
    processed date and take priority over `month`."""
    wh = resolve_filter(warehouse)
    if wh:
        if wh == DEFAULT_WAREHOUSE:
            query = query.filter(or_(DocumentProcess.warehouse == wh, DocumentProcess.warehouse.is_(None)))
        else:
            query = query.filter(DocumentProcess.warehouse == wh)
    if date_from or date_to:
        start, end = _range_bounds(date_from, date_to)
        if start is not None:
            query = query.filter(DocumentProcess.created_at >= start)
        if end is not None:
            query = query.filter(DocumentProcess.created_at < end)
    elif month and month.upper() != "ALL":
        start, end = _month_bounds(month)
        query = query.filter(DocumentProcess.created_at >= start, DocumentProcess.created_at < end)
    if status_filter and status_filter.upper() != "ALL":
        group = STATUS_GROUPS.get(status_filter.upper(), [status_filter.upper()])
        query = query.filter(DocumentProcess.status.in_(group))
    sb = (search_by or "gatepass").strip().lower()
    if sb in ("grn", "gdn") and not (q and q.strip()):
        # v1.3.6: choosing "Search by GRN/GDN" alone lists only that document type
        # GRN = inbound (IN), GDN = outbound (OUT); older rows may only have the direction
        direction = "IN" if sb == "grn" else "OUT"
        query = query.filter(or_(
            func.upper(DocumentProcess.doc_type) == sb.upper(),
            and_(DocumentProcess.doc_type.is_(None), func.upper(DocumentProcess.doc_direction) == direction),
        ))
    if q and q.strip():
        if sb in ("grn", "gdn"):
            # v1.3.0: track a document by its GRN / GDN number (partial numbers work)
            raw = q.strip().upper().replace(" ", "")
            core = re.sub(r"^(GRN|GDN|CRN)[-_]?", "", raw).lstrip("0") or raw
            query = query.filter(
                DocumentProcess.doc_type == sb.upper(),
                DocumentProcess.doc_number.ilike(f"%{core}%"),
            )
        else:
            core = re.sub(r"(?i)^\s*(gp|gate\s*pass)\s*[-_#:]?\s*", "", q.strip()) or q.strip()
            term = f"%{core}%"
            query = query.filter(or_(
                DocumentProcess.gate_pass_no.ilike(term),
                DocumentProcess.container_no.ilike(term),
                DocumentProcess.id.ilike(term),
            ))
    if has_folder:
        query = query.filter(DocumentProcess.folder_path.isnot(None), DocumentProcess.folder_path != "")
    return query


def _record_to_dict(r) -> dict:
    extracted = r.extracted_data or {}
    return {
        "id": r.id,
        "container_no": r.container_no or "Unknown",
        "gate_pass_no": r.gate_pass_no or "Unknown",
        "status": r.status or "UNKNOWN",
        "folder_path": r.folder_path,
        "error_message": r.error_message,
        "source_folder": extracted.get("source_folder"),
        "destination_location": extracted.get("destination_location", "Unknown"),
        "warehouse": r.warehouse or DEFAULT_WAREHOUSE,
        "created_at": _iso(r.created_at),
        "updated_at": _iso(r.updated_at),
        "doc_direction": r.doc_direction,
        "doc_type": r.doc_type,
        "doc_number": r.doc_number,
        "doc_date": r.doc_date,
        "customer": r.customer,
        "vehicle_no": r.vehicle_no,
        "replace_count": extracted.get("replace_count") or 0,
        "last_replaced_at": extracted.get("last_replaced_at"),
        "doc_source": extracted.get("doc_source"),
        "po_numbers": extracted.get("po_numbers") or [],
    }


def _count_pdfs(folder_path: Optional[str]) -> int:
    """Number of sequenced PDFs in a record's folder (0 if not on local disk)."""
    if not folder_path or folder_path.startswith("azure://"):
        return 0
    try:
        d = settings.EFL_DOCUMENTS_DIR / folder_path
        return len(list(d.glob("*.pdf"))) if d.is_dir() else 0
    except Exception:
        return 0


def _placeholder_id(pdf_stem: str, warehouse: Optional[str]) -> str:
    """
    Record ID used while a scan is queued / if it fails before a Gate Pass is
    known.  Prefixed by warehouse slug so two warehouses uploading the same
    Kodak file name (e.g. "2026-10-14.pdf") never overwrite each other.
    """
    slug = warehouse_slug(warehouse)
    return f"{slug}__{pdf_stem}" if slug else pdf_stem


# One lock per scanner file-stem: the splitter uses scanner_input/split_docs/{stem}/
# as its temp dir, so two warehouses processing an identically named PDF at the
# same moment are serialised instead of clobbering each other's temp files.
_stem_locks: dict = {}
_stem_locks_guard = threading.Lock()


def _lock_for_stem(stem: str) -> threading.Lock:
    with _stem_locks_guard:
        lock = _stem_locks.get(stem)
        if lock is None:
            lock = _stem_locks[stem] = threading.Lock()
        return lock


# ---------------------------------------------------------------------------
# Persistence helpers – read/write the SQLite database
# ---------------------------------------------------------------------------

OCR_FIELDS = ("doc_direction", "doc_type", "doc_number", "doc_date", "customer", "vehicle_no")


def _metadata_file(target_dir: Path) -> Optional[Path]:
    """{gate_pass}.json (v1.3.0) or legacy QR_Metadata.json."""
    for name in (f"{target_dir.name}.json", "QR_Metadata.json"):
        p = target_dir / name
        if p.exists():
            return p
    return None


def _read_metadata(target_dir: Path) -> dict:
    meta_path = _metadata_file(target_dir)
    if meta_path:
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}




def _db_upsert_document(doc_data: dict):
    """Insert or update a document record in the SQLite database."""
    db = SessionLocal()
    try:
        folder_path = doc_data.get("folder_path")
        existing = None

        # Look up by folder_path first (most stable unique key)
        if folder_path:
            existing = db.query(DocumentProcess).filter(
                DocumentProcess.folder_path == folder_path
            ).first()

        # Fallback: look up by id
        if existing is None:
            existing = db.query(DocumentProcess).filter(
                DocumentProcess.id == doc_data.get("id")
            ).first()

        # Build extracted_data preserving any existing values
        existing_extracted = (existing.extracted_data or {}) if existing else {}
        new_extracted = {**existing_extracted}
        if doc_data.get("source_folder"):
            new_extracted["source_folder"] = doc_data["source_folder"]
        if doc_data.get("destination_location"):
            new_extracted["destination_location"] = doc_data["destination_location"]
        if doc_data.get("warehouse_raw"):
            new_extracted["warehouse_raw"] = doc_data["warehouse_raw"]
        # v1.3.0: QR / OCR detail, validation notes and replace history
        for k in ("qr", "qr_status", "ocr_engine", "validation_notes", "gate_pass_source", "doc_source", "po_numbers"):
            if k in doc_data:
                if k == "po_numbers" and not doc_data[k] and new_extracted.get(k):
                    continue          # a weaker re-scan never blanks out PO numbers read earlier
                new_extracted[k] = doc_data[k]
        if doc_data.get("history") is not None:
            hist = doc_data["history"] or []
            new_extracted["history"] = hist
            replaced = [h for h in hist if h.get("action") == "replaced"]
            new_extracted["replace_count"] = len(replaced)
            new_extracted["last_replaced_at"] = replaced[-1].get("at") if replaced else None

        # v1.1.0: origin warehouse (only overwritten when explicitly provided)
        incoming_wh = doc_data.get("warehouse")

        if existing:
            existing.container_no = doc_data.get("container_no", existing.container_no)
            existing.gate_pass_no = doc_data.get("gate_pass_no", existing.gate_pass_no)
            existing.status = doc_data.get("status", existing.status)
            existing.folder_path = folder_path
            existing.error_message = doc_data.get("error_message")
            existing.extracted_data = new_extracted
            for k in OCR_FIELDS:
                # a re-scan never blanks out values read earlier
                if doc_data.get(k) is not None:
                    setattr(existing, k, doc_data[k])
            if incoming_wh:
                existing.warehouse = normalize_warehouse(incoming_wh)
            elif not existing.warehouse:
                existing.warehouse = DEFAULT_WAREHOUSE
        else:
            record = DocumentProcess(
                id=doc_data.get("id", "Unknown"),
                container_no=doc_data.get("container_no", "Unknown"),
                gate_pass_no=doc_data.get("gate_pass_no", "Unknown"),
                status=doc_data.get("status", "UNKNOWN"),
                folder_path=folder_path,
                error_message=doc_data.get("error_message"),
                extracted_data=new_extracted,
                warehouse=normalize_warehouse(incoming_wh),
                **{k: doc_data.get(k) for k in OCR_FIELDS},
            )
            db.add(record)

        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[DB] Error saving document: {e}")
    finally:
        db.close()


def _db_get_all_documents() -> List[dict]:
    """Return all document records from the SQLite database as dicts."""
    db = SessionLocal()
    try:
        records = db.query(DocumentProcess).order_by(DocumentProcess.created_at).all()
        # source_folder = the scanner-created PDF stem (e.g. "2026-08-17")
        return [_record_to_dict(r) for r in records]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Startup recovery: scan efl_documents on disk and seed the DB for any
# folders that are already there but not yet recorded (e.g. after a wipe).
# ---------------------------------------------------------------------------

def restore_documents_from_disk():
    """
    Walk the EFL_DOCUMENTS_DIR. For every sub-folder found, check if it
    already exists in the database; if not, create a record from the
    QR_Metadata.json (if present) or fall back to folder-name heuristics.
    """
    efl_dir = settings.EFL_DOCUMENTS_DIR
    if not efl_dir.exists():
        return

    db = SessionLocal()
    try:
        processed_folders = set()
        for pdf_file in efl_dir.rglob("*.pdf"):
            processed_folders.add(pdf_file.parent)

        for folder in processed_folders:
            folder_path_str = folder.relative_to(efl_dir).as_posix()

            # Skip if already in DB — but back-fill source_folder if it was never stored
            existing = db.query(DocumentProcess).filter(
                DocumentProcess.folder_path == folder_path_str
            ).first()
            if existing:
                existing_extracted = existing.extracted_data or {}
                if not existing_extracted.get("source_folder"):
                    # Derive from the record's own id (folder.name was used as id at creation time)
                    existing_extracted["source_folder"] = existing.id or folder.name
                    existing.extracted_data = existing_extracted
                continue

            # A record with this id may already exist but with a stale / legacy
            # folder_path (absolute Windows path, NULL, moved folder).  Repair it
            # instead of inserting a duplicate primary key — that IntegrityError
            # used to roll back the entire recovery batch.
            bare = re.sub(r"(?i)^gp[-_ ]?", "", folder.name)
            same_id = db.query(DocumentProcess).filter(DocumentProcess.id == folder.name).first()
            if not same_id and bare != folder.name:
                same_id = db.query(DocumentProcess).filter(
                    (DocumentProcess.id == bare) | (DocumentProcess.gate_pass_no == bare)
                ).order_by(_HAS_NO_FOLDER.desc()).first()
                if same_id:
                    cur_rel = _normalize_folder_path(same_id.folder_path)
                    if cur_rel and (efl_dir / cur_rel).is_dir():
                        same_id = None  # that record already has a valid folder of its own
            if same_id:
                cur_rel = _normalize_folder_path(same_id.folder_path)
                if not cur_rel or not (efl_dir / cur_rel).is_dir():
                    same_id.folder_path = folder_path_str
                    print(f"[DB] Repaired folder path for {same_id.id}: {folder_path_str}")
                    continue
                new_id = folder_path_str.replace("/", "_")
                if db.query(DocumentProcess).filter(DocumentProcess.id == new_id).first():
                    continue
            else:
                new_id = folder.name

            # Read {gate_pass}.json (v1.3.0) or legacy QR_Metadata.json
            gate_pass_no = folder.name  # folder name is gate pass number by convention
            meta = _read_metadata(folder)
            gate_pass_no = meta.get("gate_pass_no") or gate_pass_no
            container_no = meta.get("container_no") or "Unknown"

            # Determine status from files on disk
            pdf_files = list(folder.glob("*.pdf"))
            if meta.get("validation_status") in ("VALID", "WARNING"):
                recovered_status = meta["validation_status"]
            elif (folder / f"{folder.name}.pdf").exists() or any("GatePass" in f.name for f in pdf_files):
                recovered_status = "VALID"
            elif pdf_files:
                recovered_status = "WARNING"
            else:
                recovered_status = "UNKNOWN"

            record = DocumentProcess(
                id=new_id,
                container_no=container_no,
                gate_pass_no=gate_pass_no,
                status=recovered_status,
                folder_path=folder_path_str,
                error_message=None,
                # Expose the scanner's date-folder name so the dashboard ID column shows it
                extracted_data={"source_folder": folder.name, "history": meta.get("history") or []},
                **{k: meta.get(k) for k in OCR_FIELDS},
            )
            db.add(record)
            db.flush()
            print(f"[DB] Recovered document from disk: {folder.name}")

        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[DB] Error during disk recovery: {e}")
    finally:
        db.close()


def cleanup_stale_processing_markers():
    """
    On startup, remove any {stem}.processing marker files that were left behind
    by a previous crash.  A PDF with a .processing marker but no .processed
    marker means the job never finished — clear the marker so it is retried.
    """
    scanner_dir = settings.SCANNER_INPUT_DIR
    if not scanner_dir.exists():
        return
    # v1.1.0: also check the per-warehouse intake sub-folders (scanner_input/{slug}/)
    dirs = [scanner_dir] + [scanner_dir / w["slug"] for w in WAREHOUSES if (scanner_dir / w["slug"]).is_dir()]
    for d in dirs:
        for item in d.iterdir():
            if not item.is_file() or item.suffix.lower() != ".processing":
                continue
            stem = item.stem  # e.g. "2026-08-17 (1)"
            processed_marker = d / f"{stem}.processed"
            if not processed_marker.exists():
                try:
                    item.unlink()
                    print(f"[Startup] Removed stale .processing marker: {item.name}")
                except Exception as e:
                    print(f"[Startup] Could not remove stale marker '{item.name}': {e}")


def mark_interrupted_queue_records():
    """
    v1.1.0: queue placeholder records still in PROCESSING at startup belong to
    jobs killed by a restart.  Flag them so supervisors can press Reprocess
    (the original PDF is still in scanner_input/{warehouse}/).
    """
    db = SessionLocal()
    try:
        stale = db.query(DocumentProcess).filter(DocumentProcess.status.in_(STATUS_QUEUE)).all()
        for r in stale:
            r.status = "ERROR"
            r.error_message = "Processing was interrupted by a server restart. Use Reprocess to run it again."
        if stale:
            db.commit()
            print(f"[Startup] Flagged {len(stale)} interrupted queue record(s) for reprocessing")
    except Exception as e:
        db.rollback()
        print(f"[Startup] Could not flag interrupted queue records: {e}")
    finally:
        db.close()


# Run startup routines on import (= server startup)
cleanup_stale_processing_markers()
mark_interrupted_queue_records()
restore_documents_from_disk()


# ---------------------------------------------------------------------------
# Background processing
# ---------------------------------------------------------------------------

def _infer_warehouse_from_path(pdf_path: Path) -> Optional[str]:
    """scanner_input/{slug}/file.pdf  ->  canonical warehouse name (else None)."""
    try:
        parent = Path(pdf_path).resolve().parent
        if parent.parent == settings.SCANNER_INPUT_DIR.resolve():
            wh = find_warehouse(parent.name)
            if wh:
                return wh["name"]
    except Exception:
        pass
    return None


def _mark_queued(pdf_stem: str, warehouse: Optional[str]):
    """
    v1.1.0: writes a lightweight PROCESSING placeholder so the warehouse
    dashboards can show the live "AI Processing Queue" card.  The placeholder
    is replaced by the real record when processing finishes, so the
    1 Container = 1 Folder = 1 Record rule is preserved.
    """
    _db_upsert_document({
        "id":            _placeholder_id(pdf_stem, warehouse),
        "container_no":  "Pending",
        "gate_pass_no":  "Pending",
        "status":        "PROCESSING",
        "folder_path":   None,
        "error_message": None,
        "source_folder": pdf_stem,
        "warehouse":     warehouse or DEFAULT_WAREHOUSE,
    })


def _remove_placeholder(placeholder_id: str, final_id: Optional[str]):
    if not placeholder_id or placeholder_id == final_id:
        return
    db = SessionLocal()
    try:
        rec = db.query(DocumentProcess).filter(DocumentProcess.id == placeholder_id).first()
        if rec:
            db.delete(rec)
            db.commit()
    except Exception as e:
        db.rollback()
        print(f"[DB] Could not remove queue placeholder '{placeholder_id}': {e}")
    finally:
        db.close()


def process_background_pdf(pdf_path: Path, warehouse: Optional[str] = None):
    """
    Background job: processes a single large scanner PDF through the full
    LangGraph workflow and persists the result to the SQLite database.

    Marker files live alongside the PDF in scanner_input/ (or, for tagged
    warehouse uploads, in scanner_input/{warehouse_slug}/):
        {stem}.processing  — written before starting
        {stem}.processed   — written on completion (success or error)

    v1.1.0: `warehouse` tags the resulting record with its origin warehouse.
    The AI pipeline itself is untouched.
    """
    pdf_path = Path(pdf_path)
    pdf_stem = pdf_path.stem   # e.g. "2026-08-17 (1)"
    scanner_dir = pdf_path.parent
    processing_marker = scanner_dir / f"{pdf_stem}.processing"
    processed_marker  = scanner_dir / f"{pdf_stem}.processed"

    warehouse = normalize_warehouse(warehouse or _infer_warehouse_from_path(pdf_path))
    placeholder_id = _placeholder_id(pdf_stem, warehouse)

    try:
        _mark_queued(pdf_stem, warehouse)

        state = simulate_intake_process(pdf_path)
        state["warehouse"] = warehouse
        with _lock_for_stem(pdf_stem):
            result_state = workflow_app.invoke(state)

        # POD (delivery notes only): saved in pod_documents by the POD agent —
        # no gate pass record is created, the queue placeholder is just removed.
        if result_state.get("doc_category") == "POD" and not result_state.get("error_message"):
            _remove_placeholder(placeholder_id, None)
            rec = result_state.get("pod_record") or {}
            print(f"[Background] OK: [{warehouse}] POD '{pdf_path.name}' -> "
                  f"{rec.get('folder_path')}/{rec.get('file_name')}")
            return
        if result_state.get("doc_category") == "POD":
            result_state = {**result_state, "error_message": f"POD: {result_state.get('error_message')}"}

        qr = result_state.get("qr_payload") or {}
        
        # Pull gate pass ID from state (Layer 1) first, fallback to qr_payload (legacy/Layer 2)
        primary_gate_pass = result_state.get("gate_pass_no")
        if not primary_gate_pass or primary_gate_pass == "UNKNOWN":
            primary_gate_pass = qr.get("gate_pass_no", "Unknown")
            
        ocr = result_state.get("ocr_payload") or {}
        doc_data = {
            "id":            primary_gate_pass if primary_gate_pass != "Unknown" else placeholder_id,
            "container_no":  qr.get("container_no") or "Unknown",
            "gate_pass_no":  primary_gate_pass,
            "status":        result_state.get("validation_status", "UNKNOWN"),
            "folder_path":   result_state.get("final_folder_path"),
            # Hard errors first, otherwise the validation warnings (shown in Exceptions)
            "error_message": result_state.get("error_message") or result_state.get("warning_message"),
            "source_folder": pdf_stem,   # original scanner PDF stem shown in dashboard
            "destination_location": qr.get("destination_location", "Unknown"),
            "warehouse":     warehouse,
            # v1.3.0 Layer 3 OCR fields
            **{k: ocr.get(k) for k in OCR_FIELDS},
            "qr": qr or None,
            "qr_status": result_state.get("qr_status"),
            "ocr_engine": ocr.get("ocr_engine"),
            "doc_source": ocr.get("doc_source"),
            "po_numbers": ocr.get("po_numbers") or [],
            "validation_notes": result_state.get("validation_notes") or [],
            "gate_pass_source": result_state.get("gate_pass_source"),
        }
        if result_state.get("history") is not None:
            doc_data["history"] = result_state.get("history")
        _db_upsert_document(doc_data)
        _remove_placeholder(placeholder_id, doc_data["id"])
        print(f"[Background] OK: [{warehouse}] Processed '{pdf_path.name}' -> folder: {doc_data['folder_path']}")

    except Exception as exc:
        doc_data = {
            "id":            placeholder_id,
            "container_no": "Unknown",
            "gate_pass_no": "Unknown",
            "status":       "ERROR",
            "folder_path":  None,
            "error_message": f"Workflow crashed: {exc}",
            "source_folder": pdf_stem,
            "warehouse":     warehouse,
        }
        _db_upsert_document(doc_data)
        print(f"[ERROR] [{warehouse}] Workflow crashed for '{pdf_path.name}': {exc}")

    finally:
        # Remove .processing marker
        if processing_marker.exists():
            try:
                processing_marker.unlink()
            except Exception as e:
                print(f"Warning: Could not remove .processing marker: {e}")

        # Write .processed marker as a safety net ONLY if the file wasn't deleted by folder_engine
        if pdf_path.exists() and not processed_marker.exists():
            try:
                processed_marker.write_text("processed")
                print(f"[Marker] Wrote .processed for: {pdf_path.name}")
            except Exception as e:
                print(f"Warning: Could not write .processed marker: {e}")


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

@router.post("/trigger-ingestion", dependencies=[Depends(verify_token)])
def trigger_ingestion(background_tasks: BackgroundTasks):
    """
    Detects new scanner PDF files in scanner_input/ and queues each one
    for processing through the full LangGraph workflow.

    The scanner drops ONE big PDF per container.  The workflow will:
      1. Split it into individual sub-documents.
      2. Extract the Gate Pass ID.
      3. Create a named folder: efl_documents/{gate_pass_no}/
      4. Save each document separately inside that folder.
    """
    new_pdfs = list(get_new_scanned_pdfs())

    for pdf_path in new_pdfs:
        stem = pdf_path.stem
        processing_marker = pdf_path.parent / f"{stem}.processing"
        try:
            processing_marker.touch()
        except Exception as e:
            print(f"Warning: Could not mark '{pdf_path.name}' as processing: {e}")

        background_tasks.add_task(process_background_pdf, pdf_path)

    return {
        "message": f"Started processing {len(new_pdfs)} scanner PDF(s).",
        "pdfs_queued": [p.name for p in new_pdfs],
    }


@router.post("/upload-scanner-pdf", dependencies=[Depends(verify_token)])
async def upload_scanner_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    warehouse: Optional[str] = Query(None, description="Origin warehouse, e.g. 'Orugodawatta' (sent by the warehouse Bat Server)"),
):
    """
    Receives a PDF file upload from the warehouse scanner PC over HTTP.
    Saves it into the server's scanner_input/ directory and immediately
    triggers the AI processing pipeline in the background.

    This endpoint is the bridge between the physical warehouse scanner
    and the cloud-hosted AI system.

    v1.1.0 Multi-Warehouse:
      POST /api/v1/upload-scanner-pdf?warehouse=Orugodawatta
      * Tagged uploads are stored in scanner_input/{warehouse_slug}/ so
        identical Kodak file names from different warehouses never collide.
      * Untagged uploads (legacy Bat servers) behave exactly as before and
        are labelled "General".
    """
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are accepted.",
        )

    # Never allow path components in the uploaded file name
    safe_filename = Path(file.filename.replace("\\", "/")).name
    if not safe_filename or safe_filename.startswith("."):
        raise HTTPException(status_code=400, detail="Invalid file name.")

    wh_record = find_warehouse(warehouse)
    wh_name = wh_record["name"] if wh_record else DEFAULT_WAREHOUSE
    if warehouse and not wh_record:
        print(f"[Upload] WARNING: unknown warehouse tag '{warehouse}' — labelling as '{DEFAULT_WAREHOUSE}'")

    # Save the uploaded file to scanner_input/ (or scanner_input/{slug}/ for tagged uploads)
    scanner_dir = settings.SCANNER_INPUT_DIR / wh_record["slug"] if wh_record else settings.SCANNER_INPUT_DIR
    scanner_dir.mkdir(parents=True, exist_ok=True)

    dest_path = scanner_dir / safe_filename

    # If a file with the same name already exists and was processed, clean up
    stem = Path(safe_filename).stem
    processed_marker = scanner_dir / f"{stem}.processed"
    processing_marker = scanner_dir / f"{stem}.processing"

    if processing_marker.exists():
        raise HTTPException(
            status_code=409,
            detail=f"'{safe_filename}' is currently being processed. Please wait.",
        )

    # Remove old markers so the file is treated as brand new
    if processed_marker.exists():
        try:
            processed_marker.unlink()
        except Exception:
            pass

    try:
        contents = await file.read()
        with open(dest_path, "wb") as f:
            f.write(contents)
        print(f"[Upload] [{wh_name}] Saved '{safe_filename}' ({len(contents)} bytes) to {scanner_dir}")
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to save uploaded file: {e}",
        )

    # Mark as processing and queue the AI pipeline
    try:
        processing_marker.touch()
    except Exception as e:
        print(f"Warning: Could not mark '{safe_filename}' as processing: {e}")

    # Show it immediately in the warehouse "AI Processing Queue" card
    _mark_queued(stem, wh_name)
    if warehouse and not wh_record:
        _db_upsert_document({"id": _placeholder_id(stem, wh_name), "warehouse_raw": warehouse})

    background_tasks.add_task(process_background_pdf, dest_path, wh_name)

    return {
        "message": f"File '{safe_filename}' uploaded and queued for AI processing.",
        "filename": safe_filename,
        "size_bytes": len(contents),
        "warehouse": wh_name,
    }


@router.get("/ping")
def ping():
    """Simple connectivity check for the warehouse scanner script."""
    return {"status": "ok", "server": "EFL Global IDP", "version": settings.VERSION}


def _find_scanner_pdf(pdf_filename: str, warehouse: Optional[str] = None) -> Optional[Path]:
    """Locates a scanner PDF in scanner_input/ or its per-warehouse sub-folders."""
    name = Path(pdf_filename.replace("\\", "/")).name
    candidates = []
    wh = find_warehouse(warehouse)
    if wh:
        candidates.append(settings.SCANNER_INPUT_DIR / wh["slug"] / name)
    candidates.append(settings.SCANNER_INPUT_DIR / name)
    candidates += [settings.SCANNER_INPUT_DIR / w["slug"] / name for w in WAREHOUSES]
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    return None


@router.post("/scanner-pdfs/{pdf_filename}/reprocess", dependencies=[Depends(require_admin)])
def reprocess_pdf(pdf_filename: str, background_tasks: BackgroundTasks, warehouse: Optional[str] = None):
    """
    Manually forces a scanner PDF file to be re-processed, even if it was
    previously marked as .processed.  Useful for re-running a failed or
    updated scan.

    v1.1.0: optional ?warehouse= to target scanner_input/{warehouse}/.
    """
    if not pdf_filename.lower().endswith(".pdf"):
        pdf_filename = f"{pdf_filename}.pdf"
    pdf_path = _find_scanner_pdf(pdf_filename, warehouse)
    if not pdf_path:
        raise HTTPException(
            status_code=404,
            detail=f"Scanner PDF '{pdf_filename}' not found. It was probably processed successfully "
                   f"(originals are removed after filing) — ask the warehouse to re-scan if needed.",
        )

    stem = pdf_path.stem
    scanner_dir       = pdf_path.parent
    processing_marker = scanner_dir / f"{stem}.processing"
    processed_marker  = scanner_dir / f"{stem}.processed"

    if processing_marker.exists():
        raise HTTPException(
            status_code=409,
            detail=f"'{pdf_filename}' is currently being processed. Please wait."
        )

    # Remove the .processed marker so the file is treated as new
    if processed_marker.exists():
        try:
            processed_marker.unlink()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Could not remove .processed marker: {e}")

    try:
        processing_marker.touch()
    except Exception as e:
        print(f"Warning: Could not mark '{pdf_filename}' as processing: {e}")

    wh_name = normalize_warehouse(warehouse or _infer_warehouse_from_path(pdf_path))
    _mark_queued(stem, wh_name)
    background_tasks.add_task(process_background_pdf, pdf_path, wh_name)
    return {
        "message": f"'{pdf_filename}' re-queued for processing.",
        "warehouse": wh_name,
    }


@router.get("/documents", response_model=List[DocumentResponse], dependencies=[Depends(verify_token)])
def get_documents(
    warehouse: Optional[str] = None,
    month: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
):
    """
    Returns all processed documents for the Master Data Grid (from SQLite DB).

    v1.1.0: optional ?warehouse=Orugodawatta&month=2026-10&status=SUCCESS.
    With no parameters the response is identical to v1.0 (all records).
    """
    if not (warehouse or month or status_filter):
        return _db_get_all_documents()
    db = SessionLocal()
    try:
        query = _apply_filters(db.query(DocumentProcess), warehouse, month, status_filter)
        return [_record_to_dict(r) for r in query.order_by(DocumentProcess.created_at).all()]
    finally:
        db.close()


@router.get("/documents/paginated", response_model=PaginatedDocumentResponse, dependencies=[Depends(verify_token)])
def get_paginated_documents(
    skip: int = 0,
    limit: int = 50,
    warehouse: Optional[str] = None,
    month: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    q: Optional[str] = None,
    has_folder: bool = False,
    with_counts: bool = False,
    search_by: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    """
    Returns paginated processed documents for the dashboard grid to improve UI performance.

    v1.1.0 optional filters (all backward compatible):
      ?warehouse=Orugodawatta   (name or slug; ALL / omitted = every warehouse)
      ?month=2026-10            (ALL / omitted = every month)
      ?status=SUCCESS|PENDING|ERROR (or an exact status such as VALID / WARNING)
      ?q=721088                 (Gate Pass / Container / ID contains)
      ?has_folder=true          (only records whose folder exists — Folder Explorer)
      ?with_counts=true         (adds pdf_count per row — "Sequenced Files" column)
      ?search_by=gatepass|grn|gdn  (v1.3.0 — what ?q= is matched against)
    """
    skip = max(0, skip)
    limit = max(1, min(limit, 10000))
    db = SessionLocal()
    try:
        query = _apply_filters(db.query(DocumentProcess), warehouse, month, status_filter, q, has_folder, search_by,
                               date_from, date_to)
        total = query.count()
        records = query.order_by(DocumentProcess.created_at.desc()).offset(skip).limit(limit).all()
        docs = [_record_to_dict(r) for r in records]
        if with_counts:
            for d in docs:
                d["pdf_count"] = _count_pdfs(d.get("folder_path"))
        return {"total": total, "documents": docs}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# v1.1.0 Multi-Warehouse endpoints
# ---------------------------------------------------------------------------

@router.get("/warehouses")
def list_warehouses():
    """The 7 warehouse hubs (page number, slug, display name, terminal ID)."""
    return {"warehouses": WAREHOUSES, "default_warehouse": DEFAULT_WAREHOUSE, "current_month": _current_month()}


def _status_counts(db, warehouse: Optional[str], month: Optional[str],
                   date_from: Optional[str] = None, date_to: Optional[str] = None) -> dict:
    query = _apply_filters(db.query(DocumentProcess.status, func.count(DocumentProcess.id)), warehouse, month,
                           date_from=date_from, date_to=date_to)
    return {(st or "UNKNOWN").upper(): n for st, n in query.group_by(DocumentProcess.status).all()}


def _kpis_from_counts(counts: dict) -> dict:
    total = sum(counts.values())
    validated = sum(n for st, n in counts.items() if st in STATUS_VALIDATED)
    queue = sum(n for st, n in counts.items() if st in STATUS_QUEUE)
    exceptions = total - validated - queue
    completed = total - queue
    return {
        "total": total,
        "validated": validated,
        "queue": queue,
        "exceptions": exceptions,
        "success_rate": round(validated * 100.0 / completed, 1) if completed else 0.0,
        "by_status": counts,
    }


@router.get("/documents/stats", dependencies=[Depends(verify_token)])
def get_document_stats(warehouse: Optional[str] = None, month: Optional[str] = None,
                       date_from: Optional[str] = None, date_to: Optional[str] = None):
    """
    KPI numbers for the 4 summary cards on a warehouse page:
    total scans, validated gate passes, AI queue, exceptions (+ success rate
    and month-over-month change).  Defaults to the current month.
    v1.3.6: date_from / date_to (processed-date range) override the month.
    """
    month = month or _current_month()
    has_range = bool(date_from or date_to)
    db = SessionLocal()
    try:
        kpis = _kpis_from_counts(_status_counts(db, warehouse, month, date_from, date_to))
        if has_range:
            kpis["date_from"], kpis["date_to"] = date_from, date_to
        elif month.upper() != "ALL":
            prev = _previous_month(month)
            prev_total = sum(_status_counts(db, warehouse, prev).values())
            kpis["previous_month"] = prev
            kpis["previous_total"] = prev_total
            kpis["mom_change_pct"] = (
                round((kpis["total"] - prev_total) * 100.0 / prev_total, 1) if prev_total else None
            )
        last = _apply_filters(db.query(func.max(DocumentProcess.created_at)), warehouse, None).scalar()
        kpis["last_scan_at"] = _iso(last)
        kpis["warehouse"] = resolve_filter(warehouse) or "ALL"
        kpis["month"] = month
        return kpis
    finally:
        db.close()


@router.get("/warehouses/summary", dependencies=[Depends(verify_token)])
def get_warehouses_summary(month: Optional[str] = None):
    """Per-warehouse KPI roll-up for the Master Dashboard (one query)."""
    month = month or _current_month()
    db = SessionLocal()
    try:
        query = _apply_filters(
            db.query(DocumentProcess.warehouse, DocumentProcess.status, func.count(DocumentProcess.id)),
            None, month,
        ).group_by(DocumentProcess.warehouse, DocumentProcess.status)
        per_wh: dict = {}
        for wh, st, n in query.all():
            key = normalize_warehouse(wh) if wh else DEFAULT_WAREHOUSE
            if wh and not find_warehouse(wh) and wh != DEFAULT_WAREHOUSE:
                key = DEFAULT_WAREHOUSE
            bucket = per_wh.setdefault(key, {})
            st = (st or "UNKNOWN").upper()
            bucket[st] = bucket.get(st, 0) + n

        result = []
        for w in WAREHOUSES:
            result.append({**w, **_kpis_from_counts(per_wh.get(w["name"], {}))})
        general = _kpis_from_counts(per_wh.get(DEFAULT_WAREHOUSE, {}))
        overall: dict = {}
        for b in per_wh.values():
            for st, n in b.items():
                overall[st] = overall.get(st, 0) + n
        return {
            "month": month,
            "warehouses": result,
            "general": general,
            "overall": _kpis_from_counts(overall),
        }
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Deep-link endpoint — used by the company website Gate Pass viewer
# ---------------------------------------------------------------------------

@router.get("/gatepass/{gate_pass_no}")
def get_gatepass_details(gate_pass_no: str):
    """
    Deep-link API: looks up a single Gate Pass by its ID and returns full
    details including folder name, metadata, and document count.

    Used by the company website to power the gatepass-viewer.html page:
        http://<server>/gatepass-viewer.html?gp=GP-721088
    """
    db = SessionLocal()
    try:
        # Accept 721088, GP-721088, "Gate Pass 721088" ... (deep-links from the
        # dashboard use the GP- label while the DB stores the bare number).
        candidates = _gate_pass_candidates(gate_pass_no)
        record = None
        if candidates:
            record = db.query(DocumentProcess).filter(
                or_(DocumentProcess.gate_pass_no.in_(candidates), DocumentProcess.id.in_(candidates))
            ).order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()

        if not record:
            raise HTTPException(
                status_code=404,
                detail=f"Gate Pass '{gate_pass_no}' not found in the IDP system."
            )

        # Resolve the real folder on disk (handles legacy absolute Windows paths)
        target_dir = _resolve_folder_dir(record.gate_pass_no or record.id, record)
        folder_name = target_dir.name if target_dir else None
        metadata = _read_metadata(target_dir) if target_dir else {}
        pdf_count = len(list(target_dir.glob("*.pdf"))) if target_dir else 0

        return {
            "gate_pass_no": record.gate_pass_no,
            "container_no": record.container_no,
            "status": record.status,
            "folder_name": folder_name,
            # Key the /documents/{key}/files endpoints can always resolve
            "folder_key": record.id if target_dir else None,
            "folder_path": record.folder_path,
            "error_message": record.error_message,
            "pdf_count": pdf_count,
            "metadata": metadata,
            "created_at": record.created_at.isoformat() if record.created_at else None,
            # v1.1.0 additive (optional) field — existing consumers are unaffected
            "warehouse": record.warehouse or DEFAULT_WAREHOUSE,
            # v1.3.0 OCR fields
            **{k: getattr(record, k) for k in OCR_FIELDS},
        }
    finally:
        db.close()


@router.delete("/documents/{document_id}", dependencies=[Depends(require_admin)])
def delete_document(document_id: str):
    """
    Deletes a document record from the database and removes its associated folder from disk.
    """
    db = SessionLocal()
    import shutil
    try:
        record = db.query(DocumentProcess).filter(DocumentProcess.id == document_id).first()
        if not record:
            record = db.query(DocumentProcess).filter(DocumentProcess.gate_pass_no == document_id).first()
        
        if not record:
            raise HTTPException(status_code=404, detail="Document not found")

        if record.folder_path:
            full_path = settings.EFL_DOCUMENTS_DIR / record.folder_path
            if full_path.exists():
                try:
                    shutil.rmtree(full_path)
                    print(f"[Delete] Removed folder: {full_path}")
                except Exception as e:
                    print(f"[Delete] Warning: Could not delete folder {full_path}: {e}")
                
        db.delete(record)
        db.commit()
        return {"message": "Document deleted successfully"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.get("/documents/exceptions", response_model=List[DocumentResponse], dependencies=[Depends(verify_token)])
def get_exceptions(warehouse: Optional[str] = None, month: Optional[str] = None):
    """
    Returns documents that routed to Dead-Letter Queue (DLQ).
    v1.1.0: optional ?warehouse= and ?month= filters.
    """
    if not (warehouse or month):
        all_docs = _db_get_all_documents()
        return [doc for doc in all_docs if doc["status"] in ["WARNING", "ERROR"]]
    db = SessionLocal()
    try:
        query = _apply_filters(db.query(DocumentProcess), warehouse, month)
        query = query.filter(DocumentProcess.status.in_(["WARNING", "ERROR"]))
        return [_record_to_dict(r) for r in query.order_by(DocumentProcess.created_at).all()]
    finally:
        db.close()


def _lookup_record(db, key: str):
    """Finds a record by ID or Gate Pass number, preferring records that have a folder."""
    return db.query(DocumentProcess).filter(
        (DocumentProcess.id == key) | (DocumentProcess.gate_pass_no == key)
    ).order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()


def _resolve_folder_dir(folder_name: str, record=None) -> Optional[Path]:
    """
    Resolves the on-disk folder for a record / folder name.  Falls back to a
    deep search of efl_documents/ (and repairs the stored folder_path).
    """
    candidates = []
    rel = _normalize_folder_path(record.folder_path) if record else None
    if rel:
        candidates.append(settings.EFL_DOCUMENTS_DIR / rel)
    if folder_name and "/" not in folder_name and "\\" not in folder_name and ".." not in folder_name:
        candidates.append(settings.EFL_DOCUMENTS_DIR / folder_name)

    for target_dir in candidates:
        if target_dir.exists() and target_dir.is_dir():
            return target_dir

    search_names = {folder_name, f"GP-{folder_name}"}
    if record and record.gate_pass_no and record.gate_pass_no not in ("Unknown", "Pending", "UNKNOWN"):
        search_names.add(record.gate_pass_no)
        search_names.add(f"GP-{record.gate_pass_no}")
    if record and record.id:
        search_names.add(record.id)
    if rel:
        search_names.add(rel.rsplit("/", 1)[-1])
    search_names.discard("")

    found_dir = None
    for path in settings.EFL_DOCUMENTS_DIR.rglob("*"):
        if path.is_dir() and path.name in search_names:
            found_dir = path
            break

    if found_dir and record:
        db_update = SessionLocal()
        try:
            update_record = db_update.query(DocumentProcess).filter(DocumentProcess.id == record.id).first()
            if update_record:
                update_record.folder_path = str(found_dir.relative_to(settings.EFL_DOCUMENTS_DIR)).replace("\\", "/")
                db_update.commit()
        finally:
            db_update.close()
    return found_dir


def _is_pod_pdf(name: str) -> bool:
    return name.upper().startswith("POD_") and name.lower().endswith(".pdf")


def _sequenced_files(target_dir: Path) -> list:
    """PDFs in order: {gate_pass}.pdf (v1.3.0 single PDF) first, then legacy 01_GatePass.pdf ...,
    POD_{gp}.pdf (proof of delivery, second main PDF) last."""
    main = f"{target_dir.name}.pdf"
    pdfs = sorted(target_dir.glob("*.pdf"),
                  key=lambda f: (0 if f.name == main else 3 if _is_pod_pdf(f.name)
                                 else 1 if f.name.startswith("01_") else 2, f.name.lower()))
    return [{"name": f.name, "size": f.stat().st_size} for f in pdfs]


def _main_pdf_path(target_dir: Path) -> Optional[Path]:
    """The ONE full-package PDF of a folder: {gate_pass}.pdf, legacy 00_FULL_DOCUMENT.pdf,
    or (oldest records) the legacy files merged once into 00_FULL_DOCUMENT.pdf."""
    for name in (f"{target_dir.name}.pdf", "00_FULL_DOCUMENT.pdf"):
        p = target_dir / name
        if p.exists() and p.stat().st_size > 0:
            return p
    # POD_*.pdf (proof of delivery) is a separate main PDF — never merged into the gate pass package
    pdfs = sorted((f for f in target_dir.glob("*.pdf") if not _is_pod_pdf(f.name)),
                  key=lambda f: (0 if f.name.startswith("01_") else 1, f.name.lower()))
    if not pdfs:
        return None
    if len(pdfs) == 1:
        return pdfs[0]
    merged_path = target_dir / "00_FULL_DOCUMENT.pdf"
    try:
        import fitz
        merged = fitz.open()
        for p in pdfs:
            try:
                src = fitz.open(str(p))
                merged.insert_pdf(src)
                src.close()
            except Exception as e:
                print(f"[MergedPDF] Warning: could not include '{p.name}': {e}")
        if len(merged) == 0:
            merged.close()
            return pdfs[0]
        merged.save(str(merged_path))
        merged.close()
        return merged_path
    except Exception as e:
        print(f"[MergedPDF] Could not merge legacy PDFs: {e}")
        return pdfs[0]


@router.get("/documents/{folder_name}/files", dependencies=[Depends(verify_token)])
def list_folder_files(folder_name: str):
    """
    Lists all PDF files in a given processed folder.
    (v1.1.0: files are returned in sequence order; `warehouse` added.)
    """
    db = SessionLocal()
    try:
        record = _lookup_record(db, folder_name)
    finally:
        db.close()

    target_dir = _resolve_folder_dir(folder_name, record)
    if not target_dir:
        raise HTTPException(status_code=404, detail=f"Folder '{folder_name}' not found anywhere in efl_documents")

    return {
        "folder": folder_name,
        "files": _sequenced_files(target_dir),
        "metadata": _read_metadata(target_dir),
        "warehouse": (record.warehouse if record else None) or DEFAULT_WAREHOUSE,
    }


@router.get("/documents/{folder_name}/files/{file_name}")
def get_pdf_file(
    folder_name: str,
    file_name: str,
    token: Optional[str] = None,
    download: bool = False,
    authorization: Optional[str] = Header(None),
):
    """
    Serves the actual PDF file.
    - Default (download=false): serves inline so the browser renders it in an iframe/tab.
    - With ?download=true: forces file download with Content-Disposition: attachment.
    Token is passed as query param so iframe src and <a> tags can include it easily.

    v1.1.0 Single-PDF rule: only individual .pdf files can be served — never a
    folder or archive — and path traversal is rejected.
    """
    # Explicit keyword args: never let FastAPI marker defaults leak into the call
    # (calling verify_token(token) with a user JWT used to crash with HTTP 500).
    verify_token(token=token, authorization=authorization, db=None)

    if (not file_name.lower().endswith(".pdf")) or "/" in file_name or "\\" in file_name or ".." in file_name:
        raise HTTPException(status_code=400, detail="Only individual PDF documents can be viewed or downloaded.")

    db = SessionLocal()
    try:
        record = _lookup_record(db, folder_name)
    finally:
        db.close()

    target_dir = _resolve_folder_dir(folder_name, record)
    file_path = (target_dir / file_name) if target_dir else None
    if not file_path or not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    if file_path.resolve().parent != target_dir.resolve():
        raise HTTPException(status_code=400, detail="Invalid file path")

    # Stream the file (no 10 MB+ read into memory) and build a header-safe
    # Content-Disposition (non-ASCII names used to break latin-1 headers).
    from urllib.parse import quote
    disposition = "attachment" if download else "inline"
    ascii_name = file_name.encode("ascii", "ignore").decode() or "document.pdf"
    ascii_name = ascii_name.replace('"', "")
    headers = {
        "Content-Disposition": f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(file_name)}',
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(str(file_path), media_type="application/pdf", headers=headers)


# ---------------------------------------------------------------------------
# v1.2.0 Merged PDF endpoint — serves ALL docs as one combined PDF
# Gate Pass is always first; remaining docs follow in sequence order.
# Falls back to 00_FULL_DOCUMENT.pdf if already on disk (new records),
# or merges on-the-fly for older records that pre-date the fix.
# ---------------------------------------------------------------------------

@router.get("/documents/{folder_name}/merged-pdf")
def get_merged_pdf(
    folder_name: str,
    token: Optional[str] = None,
    download: bool = False,
    authorization: Optional[str] = Header(None),
):
    """
    Returns a single merged PDF containing every document in the folder.
    Gate Pass is always page 1 (sourced from 01_GatePass.pdf / 00_FULL_DOCUMENT.pdf).

    - If 00_FULL_DOCUMENT.pdf already exists (new records), it is served directly.
    - For older records, all sequenced PDFs are merged on-the-fly and cached as
      00_FULL_DOCUMENT.pdf for subsequent requests.
    """
    verify_token(token=token, authorization=authorization, db=None)

    db = SessionLocal()
    try:
        record = _lookup_record(db, folder_name)
    finally:
        db.close()

    target_dir = _resolve_folder_dir(folder_name, record)
    if not target_dir:
        raise HTTPException(status_code=404, detail=f"Folder '{folder_name}' not found.")

    merged_path = _main_pdf_path(target_dir)
    if not merged_path:
        raise HTTPException(status_code=404, detail="No PDF documents found in this folder.")

    from urllib.parse import quote
    disposition = "attachment" if download else "inline"
    safe_name = f"{target_dir.name}.pdf".encode("ascii", "ignore").decode() or "full_document.pdf"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{safe_name}"; filename*=UTF-8\'\'{quote(safe_name)}',
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(str(merged_path), media_type="application/pdf", headers=headers)


# ---------------------------------------------------------------------------
# v1.1.0 Folder Explorer — locate a container folder by Gate Pass ID
# ---------------------------------------------------------------------------

def _gate_pass_candidates(raw: str) -> list:
    raw = (raw or "").strip()
    core = re.sub(r"(?i)^\s*(gp|gate\s*pass)\s*[-_#:]?\s*", "", raw).strip()
    out = []
    for c in (raw, core, f"GP-{core}" if core else ""):
        if c and c not in out:
            out.append(c)
    return out


def _month_of(dt) -> Optional[str]:
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_LOCAL_TZ).strftime("%Y-%m")


@router.get("/explorer/locate", dependencies=[Depends(verify_token)])
def explorer_locate(gate_pass: str, warehouse: Optional[str] = None, month: Optional[str] = None,
                    search_by: Optional[str] = None):
    """
    Folder Explorer: type a Gate Pass ID (721088 or GP-721088) and get the
    container folder, its metadata and the sequenced document inventory.

    Gate Pass lookup is ALWAYS global (like the company deep-link).  When the
    Warehouse / Month boxes are set and the record lives outside that scope,
    `in_scope=false` is returned so the UI can offer to expand the search.
    """
    sb = (search_by or "gatepass").strip().lower()
    if sb in ("grn", "gdn"):
        # v1.3.0: locate the gate pass folder from a GRN / GDN number
        db = SessionLocal()
        try:
            record = _apply_filters(db.query(DocumentProcess), q=gate_pass, search_by=sb) \
                .order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()
        finally:
            db.close()
        if not record:
            raise HTTPException(status_code=404, detail=f"{sb.upper()} '{gate_pass}' was not found in any warehouse.")
        candidates = _gate_pass_candidates(record.gate_pass_no or record.id)
    else:
        candidates = _gate_pass_candidates(gate_pass)
        if not candidates:
            raise HTTPException(status_code=400, detail="Please enter a Gate Pass ID.")

        db = SessionLocal()
        try:
            record = db.query(DocumentProcess).filter(
                or_(DocumentProcess.gate_pass_no.in_(candidates), DocumentProcess.id.in_(candidates))
            ).order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()
        finally:
            db.close()

    # Resolve the folder: the record's stored path first, then deep-search by name
    target_dir = None
    keys = ([record.gate_pass_no] if record and record.gate_pass_no else []) + candidates
    for key in keys:
        target_dir = _resolve_folder_dir(key, record)
        if target_dir:
            break

    if not record and not target_dir:
        raise HTTPException(status_code=404, detail=f"Gate Pass '{gate_pass}' was not found in any warehouse.")

    rec = _record_to_dict(record) if record else None
    rec_wh = (rec or {}).get("warehouse", DEFAULT_WAREHOUSE)
    rec_month = _month_of(record.created_at) if record else None

    wanted_wh = resolve_filter(warehouse)
    wanted_month = month if (month and month.upper() != "ALL") else None
    reasons = []
    if wanted_wh and rec_wh != wanted_wh:
        reasons.append(f"it was scanned at {rec_wh}, not {wanted_wh}")
    if wanted_month and rec_month and rec_month != wanted_month:
        reasons.append(f"it was processed in {rec_month}, not {wanted_month}")

    files, metadata, folder_rel = [], {}, None
    if target_dir:
        files = _sequenced_files(target_dir)
        metadata = _read_metadata(target_dir)
        try:
            folder_rel = target_dir.relative_to(settings.EFL_DOCUMENTS_DIR).as_posix()
        except ValueError:
            folder_rel = str(target_dir)
        meta_file = _metadata_file(target_dir)
        if meta_file:
            files.append({"name": meta_file.name, "size": meta_file.stat().st_size, "type": "metadata"})

    pdfs = [f for f in files if f["name"].lower().endswith(".pdf")]
    folder_key = (record.id if record else None) or (target_dir.name if target_dir else candidates[0])

    # Main viewer PDF: {gate_pass}.pdf (v1.3.0), else legacy 00_FULL_DOCUMENT.pdf / 01_GatePass.pdf
    _pdf_names = [f["name"] for f in pdfs]
    main_pdf = None
    if target_dir and _pdf_names:
        for cand in (f"{target_dir.name}.pdf", "00_FULL_DOCUMENT.pdf"):
            if cand in _pdf_names:
                main_pdf = cand
                break
        main_pdf = main_pdf or _pdf_names[0]

    return {
        "query": gate_pass,
        "found": True,
        "folder_ready": bool(target_dir) and bool(pdfs),
        "folder_key": folder_key,
        "folder_name": target_dir.name if target_dir else None,
        "folder_path": folder_rel or (record.folder_path if record else None),
        "record": rec,
        "warehouse": rec_wh,
        "month": rec_month,
        "in_scope": not reasons,
        "scope_message": ("Found outside the selected filters: " + " and ".join(reasons)) if reasons else None,
        "metadata": metadata,
        "files": files,
        "main_pdf": main_pdf,
        # v1.2.0: clients can use this URL to always get the full merged PDF
        "merged_pdf": main_pdf if (main_pdf and (main_pdf == f"{target_dir.name}.pdf" or main_pdf == "00_FULL_DOCUMENT.pdf")) else ("00_FULL_DOCUMENT.pdf" if pdfs else None),
    }


# ---------------------------------------------------------------------------
# v1.3.0 Downloads per Gate Pass:  📥 PDF   📊 Excel   📦 Both (ZIP)
# ---------------------------------------------------------------------------

def _download_context(gate_pass_no: str, token: Optional[str], authorization: Optional[str], search_by: Optional[str] = None):
    """Auth + record + folder for the per-gate-pass download endpoints."""
    verify_token(token=token, authorization=authorization, db=None)
    db = SessionLocal()
    try:
        sb = (search_by or "gatepass").lower()
        if sb in ("grn", "gdn"):
            record = _apply_filters(db.query(DocumentProcess), q=gate_pass_no, search_by=sb) \
                .order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()
        else:
            cands = _gate_pass_candidates(gate_pass_no)
            record = db.query(DocumentProcess).filter(
                or_(DocumentProcess.gate_pass_no.in_(cands), DocumentProcess.id.in_(cands))
            ).order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first() if cands else None
    finally:
        db.close()
    if not record:
        raise HTTPException(status_code=404, detail=f"Gate Pass '{gate_pass_no}' not found.")
    target_dir = _resolve_folder_dir(record.gate_pass_no or record.id, record)
    gp = record.gate_pass_no if record.gate_pass_no not in (None, "", "Unknown", "Pending") else record.id
    safe_gp = re.sub(r"[^A-Za-z0-9_-]", "_", str(gp)) or "gatepass"
    return record, target_dir, safe_gp


def _excel_bytes(record) -> bytes:
    return _excel_bytes_many([record], sheet_title="Gate Pass")


EXPORT_HEADERS = ["Gate Pass ID", "Type", "Document", "GDN / GRN No", "Date", "Customer", "Vehicle No", "Warehouse", "Processed Date", "PO Numbers"]


def _export_row_values(record):
    doc_date = None
    if record.doc_date:
        try:
            doc_date = datetime.strptime(record.doc_date, "%Y-%m-%d")
        except ValueError:
            doc_date = record.doc_date
    processed = None
    if record.created_at:
        dt = record.created_at if record.created_at.tzinfo else record.created_at.replace(tzinfo=timezone.utc)
        processed = dt.astimezone(_LOCAL_TZ).replace(tzinfo=None)
    return [
        str(record.gate_pass_no or ""), record.doc_direction or "", record.doc_type or "",
        record.doc_number or "", doc_date, record.customer or "", record.vehicle_no or "",
        record.warehouse or DEFAULT_WAREHOUSE, processed,
        ", ".join((record.extracted_data or {}).get("po_numbers") or []),
    ]


def _excel_bytes_many(records, sheet_title: str = "Gate Passes") -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    except ImportError:
        raise HTTPException(status_code=500, detail="Excel export needs the 'openpyxl' package on the server (pip install openpyxl).")
    import io

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title[:31]
    headers = EXPORT_HEADERS
    widths = [14, 8, 11, 18, 13, 38, 13, 16, 19, 30]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1E3A8A")
    thin = Side(style="thin", color="CBD5E1")
    for i, cell in enumerate(ws[1], start=1):
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        ws.column_dimensions[cell.column_letter].width = widths[i - 1]

    for r_idx, record in enumerate(records, start=2):
        ws.append(_export_row_values(record))
        for i, cell in enumerate(ws[r_idx], start=1):
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            if i in (1, 4, 7):
                cell.number_format = "@"          # keep leading zeros (GDN0000012491)
        ws[f"E{r_idx}"].number_format = "DD-MMM-YYYY"
        ws[f"I{r_idx}"].number_format = "DD-MMM-YYYY HH:MM"
    ws.freeze_panes = "A2"
    if len(records) > 1:
        ws.auto_filter.ref = f"A1:J{len(records) + 1}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _attachment_headers(filename: str) -> dict:
    from urllib.parse import quote
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return {
        "Content-Disposition": f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename)}',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }


@router.get("/gatepass/{gate_pass_no}/download/pdf")
def download_gatepass_pdf(gate_pass_no: str, token: Optional[str] = None, search_by: Optional[str] = None,
                          authorization: Optional[str] = Header(None)):
    """📥 The ONE full-package PDF of a gate pass ({gate_pass}.pdf, Gate Pass page first)."""
    record, target_dir, gp = _download_context(gate_pass_no, token, authorization, search_by)
    pdf = _main_pdf_path(target_dir) if target_dir else None
    if not pdf:
        raise HTTPException(status_code=404, detail="No PDF has been filed for this gate pass yet.")
    return FileResponse(str(pdf), media_type="application/pdf", headers=_attachment_headers(f"{gp}.pdf"))


@router.get("/gatepass/{gate_pass_no}/download/excel")
def download_gatepass_excel(gate_pass_no: str, token: Optional[str] = None, search_by: Optional[str] = None,
                            authorization: Optional[str] = Header(None)):
    """📊 Excel sheet with the gate pass details (incl. the full GDN / GRN number)."""
    record, _, gp = _download_context(gate_pass_no, token, authorization, search_by)
    return Response(
        content=_excel_bytes(record),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=_attachment_headers(f"{gp}.xlsx"),
    )


@router.get("/gatepass/{gate_pass_no}/download/zip")
def download_gatepass_zip(gate_pass_no: str, token: Optional[str] = None, search_by: Optional[str] = None,
                          authorization: Optional[str] = Header(None)):
    """📦 Both files in one ZIP: {gp}.pdf + {gp}.xlsx (+ POD_{gp}.pdf when a POD was received)."""
    import io
    import zipfile
    record, target_dir, gp = _download_context(gate_pass_no, token, authorization, search_by)
    pdf = _main_pdf_path(target_dir) if target_dir else None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if pdf:
            zf.write(str(pdf), arcname=f"{gp}.pdf")
        if target_dir:
            for pod in sorted(target_dir.glob("*.pdf")):
                if _is_pod_pdf(pod.name):
                    zf.write(str(pod), arcname=pod.name)
        zf.writestr(f"{gp}.xlsx", _excel_bytes(record))
    return Response(content=buf.getvalue(), media_type="application/zip", headers=_attachment_headers(f"{gp}.zip"))


# ---------------------------------------------------------------------------
# v1.3.0 List export (table title bar):  📥 PDF report   📊 Excel sheet
# Uses exactly the filters / search the user has on screen.
# ---------------------------------------------------------------------------

EXPORT_MAX_ROWS = 20000


def _export_records(warehouse, month, status_filter, q, search_by, date_from=None, date_to=None):
    db = SessionLocal()
    try:
        query = _apply_filters(db.query(DocumentProcess), warehouse, month, status_filter, q, False, search_by,
                               date_from, date_to)
        return query.order_by(DocumentProcess.created_at.desc()).limit(EXPORT_MAX_ROWS).all()
    finally:
        db.close()


def _export_title(warehouse, month, date_from=None, date_to=None) -> str:
    wh = resolve_filter(warehouse) or "All Warehouses"
    if date_from or date_to:
        period = f"{date_from or '...'} to {date_to or '...'}"
    else:
        period = "All Months" if not month or month.upper() == "ALL" else month
    return f"Gate Passes - {wh} - {period}"


def _export_filename(warehouse, month, ext, date_from=None, date_to=None) -> str:
    wh = (resolve_filter(warehouse) or "All").replace(" ", "_")
    if date_from or date_to:
        period = f"{date_from or 'start'}_to_{date_to or 'today'}"
    else:
        period = "All" if not month or month.upper() == "ALL" else month
    return f"GatePasses_{wh}_{period}.{ext}"


def _pdf_report_bytes(records, title: str) -> bytes:
    """Landscape A4 table report built with PyMuPDF (already installed)."""
    import fitz
    doc = fitz.open()
    W, H = fitz.paper_size("a4-l")
    margin = 28
    cols = [("Gate Pass", 62), ("Type", 34), ("Doc", 34), ("GDN / GRN No", 92), ("Date", 66),
            ("Customer", 208), ("Vehicle No", 66), ("Warehouse", 82), ("Processed", 92)]
    row_h, head_h = 17, 20
    generated = datetime.now(_LOCAL_TZ).strftime("%d %b %Y %H:%M")
    rows = []
    for r in records:
        v = _export_row_values(r)
        rows.append([
            v[0], v[1], v[2], v[3],
            v[4].strftime("%d %b %Y") if isinstance(v[4], datetime) else (v[4] or ""),
            v[5], v[6], v[7],
            v[8].strftime("%d %b %Y %H:%M") if isinstance(v[8], datetime) else "",
        ])
    per_page = int((H - margin * 2 - 60 - head_h) // row_h)
    pages = max(1, -(-len(rows) // per_page))
    for pi in range(pages):
        page = doc.new_page(width=W, height=H)
        y = margin
        page.insert_text((margin, y + 14), "EFL Global IDP - " + title, fontsize=13, fontname="helv", color=(0.07, 0.16, 0.42))
        page.insert_text((margin, y + 30), f"{len(rows)} record(s) | generated {generated} (Asia/Colombo) | page {pi + 1} of {pages}",
                         fontsize=8, fontname="helv", color=(0.4, 0.45, 0.55))
        y += 44
        x = margin
        page.draw_rect(fitz.Rect(margin, y, W - margin, y + head_h), color=None, fill=(0.12, 0.23, 0.54))
        for name, w in cols:
            page.insert_text((x + 4, y + 13.5), name, fontsize=8, fontname="hebo", color=(1, 1, 1))
            x += w
        y += head_h
        for ri, row in enumerate(rows[pi * per_page:(pi + 1) * per_page]):
            if ri % 2:
                page.draw_rect(fitz.Rect(margin, y, W - margin, y + row_h), color=None, fill=(0.96, 0.97, 0.99))
            x = margin
            for (name, w), val in zip(cols, row):
                txt = str(val or "-")
                max_chars = int(w / 4.3)
                if len(txt) > max_chars:
                    txt = txt[:max_chars - 2] + ".."
                page.insert_text((x + 4, y + 12), txt, fontsize=7.5, fontname="helv", color=(0.06, 0.09, 0.16))
                x += w
            y += row_h
        if not rows:
            page.insert_text((margin, y + 20), "No records match these filters.", fontsize=10, fontname="helv")
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


@router.get("/documents/export/excel")
def export_documents_excel(token: Optional[str] = None, warehouse: Optional[str] = None, month: Optional[str] = None,
                           status_filter: Optional[str] = Query(None, alias="status"), q: Optional[str] = None,
                           search_by: Optional[str] = None, date_from: Optional[str] = None,
                           date_to: Optional[str] = None, authorization: Optional[str] = Header(None)):
    """📊 The list currently on screen (same filters) as one Excel sheet."""
    verify_token(token=token, authorization=authorization, db=None)
    records = _export_records(warehouse, month, status_filter, q, search_by, date_from, date_to)
    return Response(content=_excel_bytes_many(records),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=_attachment_headers(_export_filename(warehouse, month, "xlsx", date_from, date_to)))


@router.get("/documents/export/pdf")
def export_documents_pdf(token: Optional[str] = None, warehouse: Optional[str] = None, month: Optional[str] = None,
                         status_filter: Optional[str] = Query(None, alias="status"), q: Optional[str] = None,
                         search_by: Optional[str] = None, date_from: Optional[str] = None,
                         date_to: Optional[str] = None, authorization: Optional[str] = Header(None)):
    """📥 The list currently on screen (same filters) as one PDF report."""
    verify_token(token=token, authorization=authorization, db=None)
    records = _export_records(warehouse, month, status_filter, q, search_by, date_from, date_to)
    return Response(content=_pdf_report_bytes(records, _export_title(warehouse, month, date_from, date_to)),
                    media_type="application/pdf",
                    headers=_attachment_headers(_export_filename(warehouse, month, "pdf", date_from, date_to)))


class ChatRequest(BaseModel):
    message: str
    report_context: Optional[str] = None

def generate_groq_completion_with_fallback(client, messages, temperature, max_tokens):
    from src.config import settings
    primary_model = settings.LLM_MODEL
    fallback_models = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "allam-2-7b"]
    
    try:
        return client.chat.completions.create(
            model=primary_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens
        )
    except Exception as e:
        error_msg = str(e).lower()
        if "does not exist" in error_msg or "not found" in error_msg:
            print(f"[LLM WARNING] Primary model '{primary_model}' failed. Trying fallbacks: {fallback_models}")
            for fallback in fallback_models:
                try:
                    return client.chat.completions.create(
                        model=fallback,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens
                    )
                except Exception:
                    continue
        raise e

# ---------------------------------------------------------------------------
# v1.1.0 Chat bot: "find gate pass 721088" -> locate folder & open it in the UI
# ---------------------------------------------------------------------------

_GP_EXPLICIT = re.compile(r"(?i)\b(?:gp|gate\s*-?\s*pass(?:\s*(?:id|no\.?|number|#))?)\s*[-_#:.]?\s*([A-Za-z0-9][A-Za-z0-9-]{2,})")
_GP_NUMBER = re.compile(r"\b(\d{5,10})\b")
_FIND_INTENT = re.compile(r"(?i)\b(find|open|show|locate|search|where|view|display|get|folder|pdf|document|docs?|look\s*up|check)\b")


def _extract_gate_pass_request(message: str) -> Optional[str]:
    """
    Detects a Gate Pass lookup request in a chat message, e.g.
      "find this gatepass id folder 721088", "open GP-721088", "721088".
    Returns the Gate Pass ID or None (-> normal AI answer).
    """
    msg = (message or "").strip()
    m = _GP_EXPLICIT.search(msg)
    if m and any(ch.isdigit() for ch in m.group(1)):
        return m.group(1).strip("-")
    m = _GP_NUMBER.search(msg)
    if m and (_FIND_INTENT.search(msg) or re.fullmatch(r"\s*#?\d{5,10}\s*", msg)):
        return m.group(1)
    return None


def _chat_gate_pass_lookup(gate_pass: str) -> dict:
    try:
        data = explorer_locate(gate_pass=gate_pass, warehouse=None, month=None)
    except HTTPException as e:
        if e.status_code == 404:
            return {
                "response": f"I searched all 7 warehouses but could not find Gate Pass {gate_pass}. "
                            f"Please check the number — if it was scanned just now, it may still be uploading from the warehouse Bat Server.",
                "action": {"type": "gatepass_not_found", "gate_pass": gate_pass},
            }
        raise

    rec = data.get("record") or {}
    gp = rec.get("gate_pass_no") if rec.get("gate_pass_no") not in (None, "Unknown", "Pending") else gate_pass
    wh = find_warehouse(data.get("warehouse"))
    wh_label = wh["display_name"] if wh else (data.get("warehouse") or DEFAULT_WAREHOUSE)
    month_label = ""
    if data.get("month"):
        y, m = map(int, data["month"].split("-"))
        month_label = datetime(y, m, 1).strftime("%B %Y")
    pdfs = [f for f in data.get("files", []) if f["name"].lower().endswith(".pdf")]

    if not data.get("folder_ready"):
        text = (f"I found Gate Pass {gp} ({wh_label}), but its folder is not ready yet — status "
                f"{rec.get('status', 'PENDING')}. {rec.get('error_message') or 'The AI pipeline is still processing it.'} "
                f"I'm opening it in the Folder Explorer so you can follow it.")
    else:
        text = (f"Found it! Gate Pass {gp} — container {rec.get('container_no') or data['metadata'].get('container_no', 'Unknown')}, "
                f"scanned at {wh_label}{(' in ' + month_label) if month_label else ''}, status {rec.get('status', 'UNKNOWN')}. "
                f"The folder has {len(pdfs)} sequenced PDF{'s' if len(pdfs) != 1 else ''}. "
                f"Opening the folder now with the main PDF ({data['main_pdf']}).")
    return {
        "response": text,
        "action": {
            "type": "open_folder",
            "gate_pass": gp,
            "folder_key": data.get("folder_key"),
            "warehouse": data.get("warehouse"),
            "month": data.get("month"),
            "main_pdf": data.get("main_pdf"),
            "folder_ready": data.get("folder_ready"),
        },
    }


@router.post("/chat", dependencies=[Depends(verify_token)])
def chat_with_bot(request: ChatRequest):
    from src.config import settings
    from groq import Groq

    # v1.1.0: Gate Pass folder lookups are answered directly from the IDP
    # database (fast, exact, and works even without an LLM key).
    gp_request = _extract_gate_pass_request(request.message)
    if gp_request:
        return _chat_gate_pass_lookup(gp_request)

    if not settings.GROQ_API_KEY:
        return {"response": "Groq API key is not configured. Please add it to your .env file."}

    client = Groq(api_key=settings.GROQ_API_KEY)

    processed_documents = _db_get_all_documents()

    # Prevent Groq TPM (Tokens Per Minute) limit errors by only sending the last 20 documents
    recent_documents = processed_documents[-20:] if len(processed_documents) > 20 else processed_documents

    system_prompt = (
        "You are an IDP AI Assistant for EFL Global. Your job is to help users understand the status of their documents and containers. "
        "You have access to the current state of processed documents in the system. Use this information to answer user queries accurately. "
        "Keep your answers concise, helpful, and professional.\n\n"
        "Current System State (Recent Processed Documents):\n"
        f"{json.dumps(recent_documents, indent=2)}"
    )

    if request.report_context:
        system_prompt += (
            "\n\nContext - The user has recently generated the following report. They might ask questions about it:\n"
            f"--- START REPORT ---\n{request.report_context}\n--- END REPORT ---\n"
        )

    try:
        completion = generate_groq_completion_with_fallback(
            client=client,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": request.message}
            ],
            temperature=0.3,
            max_tokens=500
        )
        return {"response": completion.choices[0].message.content}
    except Exception as e:
        return {"response": f"Sorry, I encountered an error communicating with the LLM: {str(e)}"}
class ReportRequest(BaseModel):
    prompt: str

@router.post("/report", dependencies=[Depends(verify_token)])
def generate_report(request: ReportRequest):
    from src.config import settings
    from groq import Groq

    if not settings.GROQ_API_KEY:
        return {"response": "Groq API key is not configured. Please add it to your .env file."}

    client = Groq(api_key=settings.GROQ_API_KEY)

    processed_documents = _db_get_all_documents()

    # Prevent Groq TPM (Tokens Per Minute) limit errors by only sending the last 20 documents
    recent_documents = processed_documents[-20:] if len(processed_documents) > 20 else processed_documents

    system_prompt = (
        "You are an expert Data Analyst and AI Reporting Assistant for EFL Global. "
        "Your task is to generate a comprehensive, visually appealing report based on the provided system data. "
        "The user will provide a specific request for the report. You must fulfill this request accurately. "
        "CRITICAL INSTRUCTIONS:\n"
        "1. You MUST format your entire response in strict Markdown.\n"
        "2. Use Markdown tables extensively to present data cleanly.\n"
        "3. Use headers (##, ###), bullet points, and bold text to structure the report beautifully.\n"
        "4. Do NOT include any JSON data in your output; present only the analytical, formatted report.\n"
        "5. Be concise yet detailed in your analysis. Summarize key metrics (e.g., total documents, exception counts) if applicable.\n\n"
        "Current System State (Recent Processed Documents):\n"
        f"{json.dumps(recent_documents, indent=2)}"
    )

    try:
        completion = generate_groq_completion_with_fallback(
            client=client,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Generate report: {request.prompt}"}
            ],
            temperature=0.4,
            max_tokens=2048
        )
        return {"response": completion.choices[0].message.content}
    except Exception as e:
        return {"response": f"Sorry, I encountered an error communicating with the LLM: {str(e)}"}
