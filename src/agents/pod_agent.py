"""
POD (Proof of Delivery) agent.

A warehouse officer scans signed Delivery Notes through the same scanner /
.bat watcher as normal gate pass sets.  The Document Type Router (splitting
stage) sends a scan here when it has NO gate pass page and its first page is
a Delivery Note.

Saved data (only these 4 header fields): GDN NUMBER, GATE PASS NO, DATE, CUSTOMER.

Storage:
    pod_documents/YYYY/MM/DD/POD_{gate_pass}/
        01_POD.pdf, 02_POD.pdf ...      <- one file per POD scan (never overwritten)
        POD_Metadata.json               <- the 4 fields of every file in the folder

    efl_documents/.../{gate_pass}/
        {gate_pass}.pdf                 <- main PDF 1 (gate pass set, untouched)
        POD_{gate_pass}.pdf             <- main PDF 2: copy of the POD (if that folder exists)

The gate pass number on a delivery note may not exist in the system — the POD
is saved anyway.  When that gate pass is processed later, folder_engine calls
attach_pending_pods() so the POD copy still lands in its folder.
"""
import os
import re
import json
import uuid
import shutil
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Dict, List, Tuple

import fitz  # PyMuPDF

from src.config import settings
from src.agents.state import ProcessState
from src.agents import ocr_agent as ocr

POD_FIELDS = ("gdn_number", "gate_pass_no", "pod_date", "customer")
# ocr_agent field name -> POD field name
_OCR_TO_POD = {"doc_number": "gdn_number", "gate_pass_no": "gate_pass_no",
               "doc_date": "pod_date", "customer": "customer"}
POD_META = "POD_Metadata.json"
POD_CONTAINER = "pod-documents"
EFL_CONTAINER = "efl-documents"

_LOCAL_TZ = timezone(timedelta(minutes=settings.REPORT_TZ_OFFSET_MINUTES))


# ---------------------------------------------------------------------------
# Reading the delivery note (also used by the router to decide "is this a POD?")
# ---------------------------------------------------------------------------

def _looks_like_gate_pass(text: str) -> bool:
    """Gate pass page text (OCR / text layer).  A delivery note only prints
    'GATE PASS NO :' as a field label, so that alone never counts."""
    c = ocr._compact(text)
    if "INGATESECURITY" in c or "GATEPASSFORGENERALITEMS" in c:
        return True
    # "GATE PASS" used as a title (not the "GATE PASS NO" field of a delivery note)
    stripped = c.replace("GATEPASSNO", "").replace("GATEPASSNUMBER", "")
    return "GATEPASS" in stripped and "DELIVERYNOTE" not in c


def _page_words(page, use_azure: bool) -> Tuple[Optional[list], Optional[str]]:
    text = page.get_text("text")
    if len(text.strip()) > 25:
        return ocr._words_from_text_layer(page), "text-layer"
    if use_azure:
        words = ocr._words_from_azure(page)
        if words:
            return words, "azure"
    words = ocr._words_from_local_ocr(page, top_fraction=0.4)
    if words is not None:
        return words, "local-ocr"
    return None, None


def read_delivery_note(doc) -> Dict:
    """
    Reads the delivery-note header of an opened PDF.

    is_delivery_note is True only when the FIRST non-blank page is a Delivery
    Note and no page read looks like a gate pass.  Later pages are read only
    to fill header fields the first page did not give (same header repeats on
    every page).
    """
    result: Dict = {f: None for f in POD_FIELDS}
    result.update({"is_delivery_note": False, "ocr_engine": None, "pages_read": 0, "reason": None})
    use_azure = ocr._azure_configured()
    budget = max(1, int(settings.POD_OCR_MAX_PAGES))
    first = True

    for page in doc:
        if result["pages_read"] >= budget:
            break
        try:
            if ocr._looks_blank(page):
                continue
        except Exception:
            pass
        words, engine = _page_words(page, use_azure)
        result["pages_read"] += 1
        if words is None:
            result["reason"] = "no OCR engine available for an image-only scan"
            result["ocr_engine"] = "none"
            break
        text = " ".join(w[0] for w in words)
        if _looks_like_gate_pass(text):
            result["is_delivery_note"] = False
            result["reason"] = "gate pass text found"
            break
        kind = ocr._page_kind(text)
        if first:
            first = False
            if kind != "GDN":
                result["reason"] = f"first page is not a delivery note (kind={kind})"
                break
            result["is_delivery_note"] = True
            result["ocr_engine"] = engine
        if kind != "GDN":
            continue
        fields = ocr._parse_page(words, "GDN")
        for src, dst in _OCR_TO_POD.items():
            if not result[dst] and fields.get(src):
                result[dst] = fields[src]
        if all(result[f] for f in POD_FIELDS):
            break
    return result


# ---------------------------------------------------------------------------
# Storage (local disk, or Azure Blob when AZURE_STORAGE_CONNECTION_STRING is set)
# ---------------------------------------------------------------------------

def _use_azure() -> bool:
    return bool(settings.AZURE_STORAGE_CONNECTION_STRING)


def _container(name: str):
    from azure.storage.blob import BlobServiceClient
    cc = BlobServiceClient.from_connection_string(settings.AZURE_STORAGE_CONNECTION_STRING).get_container_client(name)
    if not cc.exists():
        cc.create_container()
    return cc


def _local_root(container: str) -> Path:
    return settings.POD_DOCUMENTS_DIR if container == POD_CONTAINER else settings.EFL_DOCUMENTS_DIR


def _list_names(container: str, rel_dir: str) -> List[str]:
    if _use_azure():
        cc = _container(container)
        return [b.name.rsplit("/", 1)[-1] for b in cc.list_blobs(name_starts_with=f"{rel_dir}/")]
    d = _local_root(container) / rel_dir
    return sorted(f.name for f in d.iterdir() if f.is_file()) if d.is_dir() else []


def _read_bytes(container: str, rel_path: str) -> Optional[bytes]:
    try:
        if _use_azure():
            return _container(container).get_blob_client(rel_path).download_blob().readall()
        p = _local_root(container) / rel_path
        return p.read_bytes() if p.is_file() else None
    except Exception:
        return None


def _write_bytes(container: str, rel_path: str, data: bytes):
    if _use_azure():
        _container(container).get_blob_client(rel_path).upload_blob(data, overwrite=True)
        return
    p = _local_root(container) / rel_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def _read_json(container: str, rel_path: str) -> dict:
    raw = _read_bytes(container, rel_path)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(container: str, rel_path: str, data: dict):
    _write_bytes(container, rel_path, json.dumps(data, indent=4).encode("utf-8"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe(value) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value or "")).strip("_")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def pod_folder_name(fields: Dict) -> str:
    """POD_{gate pass}; POD_{GDN} if the gate pass could not be read."""
    if fields.get("gate_pass_no") and _safe(fields["gate_pass_no"]):
        return f"POD_{_safe(fields['gate_pass_no'])}"
    if fields.get("gdn_number") and _safe(fields["gdn_number"]):
        return f"POD_{_safe(fields['gdn_number'])}"
    return f"POD_UNKNOWN_{datetime.now(_LOCAL_TZ).strftime('%Y%m%d_%H%M%S')}"


def _date_path(fields: Dict) -> str:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", str(fields.get("pod_date") or ""))
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    return datetime.now(_LOCAL_TZ).strftime("%Y/%m/%d")


def _find_existing_pod_folder(folder_name: str) -> Optional[str]:
    """Relative path of an existing POD_{x} folder (any date), or None."""
    if folder_name.startswith("POD_UNKNOWN_"):
        return None
    try:
        from src.database.session import SessionLocal
        from src.database.models import PodDocument
        db = SessionLocal()
        try:
            rec = db.query(PodDocument).filter(PodDocument.folder_path.like(f"%/{folder_name}")) \
                .order_by(PodDocument.created_at.desc()).first()
            if rec and rec.folder_path:
                return rec.folder_path
        finally:
            db.close()
    except Exception as e:
        print(f"[POD] Note: DB lookup for existing POD folder failed: {e}")
    if not _use_azure():
        for p in sorted(settings.POD_DOCUMENTS_DIR.glob(f"*/*/*/{folder_name}")):
            if p.is_dir():
                return p.relative_to(settings.POD_DOCUMENTS_DIR).as_posix()
    return None


def _next_pod_file(names: List[str]) -> str:
    nums = [int(m.group(1)) for n in names if (m := re.match(r"^(\d+)_POD\.pdf$", n, re.I))]
    return f"{(max(nums) + 1) if nums else 1:02d}_POD.pdf"


# ---------------------------------------------------------------------------
# Copy into the gate pass folder (second main PDF)
# ---------------------------------------------------------------------------

def _gatepass_meta_name(names: List[str], folder_name: str) -> Optional[str]:
    for n in (f"{folder_name}.json", "QR_Metadata.json"):
        if n in names:
            return n
    return None


def copy_pod_into_gatepass_folder(gate_pass_no: str, pdf_bytes: bytes, entry: Dict) -> Optional[str]:
    """
    Saves the POD as POD_{gp}.pdf (POD_{gp}_2.pdf, ...) inside the existing
    gate pass folder and lists it in that folder's metadata JSON.
    Returns the relative path of the copy, or None if no gate pass folder exists.
    """
    from src.agents.folder_engine import _find_existing_folder, _safe_name
    gp = _safe_name(gate_pass_no)
    rel = _find_existing_folder(gp)
    if not rel:
        return None
    if not _use_azure() and not (settings.EFL_DOCUMENTS_DIR / rel).is_dir():
        return None

    names = _list_names(EFL_CONTAINER, rel)
    digest = _sha(pdf_bytes)
    base = f"POD_{gp}"
    existing = sorted(n for n in names if re.match(rf"^{re.escape(base)}(_\d+)?\.pdf$", n, re.I))
    for n in existing:                                  # same scan already copied
        if _sha(_read_bytes(EFL_CONTAINER, f"{rel}/{n}") or b"") == digest:
            return f"{rel}/{n}"
    name = f"{base}.pdf" if not existing else f"{base}_{len(existing) + 1}.pdf"
    while name in names:
        name = f"{base}_{uuid.uuid4().hex[:4]}.pdf"
    _write_bytes(EFL_CONTAINER, f"{rel}/{name}", pdf_bytes)

    folder_name = rel.rsplit("/", 1)[-1]
    meta_name = _gatepass_meta_name(names, folder_name)
    if meta_name:
        meta = _read_json(EFL_CONTAINER, f"{rel}/{meta_name}")
        pods = [p for p in (meta.get("pods") or []) if isinstance(p, dict) and p.get("file") != name]
        pods.append({**entry, "file": name})
        meta["pods"] = pods
        _write_json(EFL_CONTAINER, f"{rel}/{meta_name}", meta)
    print(f"[POD] Copied into gate pass folder: {rel}/{name}")
    return f"{rel}/{name}"


def attach_pending_pods(gate_pass_no: str):
    """
    Called by folder_engine after a gate pass folder is created / re-filed:
    any POD saved earlier for this gate pass is copied into the folder now.
    """
    if not gate_pass_no or gate_pass_no in ("UNKNOWN", "UNKNOWN-GP"):
        return
    try:
        from src.database.session import SessionLocal
        from src.database.models import PodDocument
        db = SessionLocal()
        try:
            rows = db.query(PodDocument).filter(PodDocument.gate_pass_no == gate_pass_no) \
                .order_by(PodDocument.created_at.asc()).all()
            for row in rows:
                if row.gatepass_copy and _read_bytes(EFL_CONTAINER, row.gatepass_copy) is not None:
                    continue
                data = _read_bytes(POD_CONTAINER, f"{row.folder_path}/{row.file_name}")
                if not data:
                    continue
                copy = copy_pod_into_gatepass_folder(gate_pass_no, data, _entry_from_row(row))
                if copy:
                    row.gatepass_copy = copy
            db.commit()
        finally:
            db.close()
    except Exception as e:
        print(f"[POD] Warning: could not attach pending PODs for {gate_pass_no}: {e}")


def _entry_from_row(row) -> Dict:
    return {
        "gdn_number": row.gdn_number, "gate_pass_no": row.gate_pass_no,
        "pod_date": row.pod_date, "customer": row.customer,
        "warehouse": row.warehouse, "pod_id": row.id,
        "received_at": row.created_at.isoformat() if row.created_at else _now_iso(),
    }


# ---------------------------------------------------------------------------
# LangGraph node
# ---------------------------------------------------------------------------

def pod_storage(state: ProcessState) -> ProcessState:
    """Saves a POD scan: POD folder + DB row + copy into the gate pass folder."""
    if state.get("error_message"):
        return state
    source_pdf = state.get("source_pdf")
    if not source_pdf or not os.path.exists(source_pdf):
        return {**state, "error_message": "POD: source PDF missing."}

    payload = state.get("pod_payload") or {}
    fields = {f: payload.get(f) for f in POD_FIELDS}
    warehouse = state.get("warehouse") or "General"
    source_name = os.path.basename(source_pdf)

    try:
        pdf_bytes = Path(source_pdf).read_bytes()
        digest = _sha(pdf_bytes)

        folder_name = pod_folder_name(fields)
        rel_folder = _find_existing_pod_folder(folder_name) or f"{_date_path(fields)}/{folder_name}"
        names = _list_names(POD_CONTAINER, rel_folder)

        # Same scan uploaded twice -> keep the one copy we have
        file_name = None
        for n in names:
            if n.lower().endswith(".pdf") and _sha(_read_bytes(POD_CONTAINER, f"{rel_folder}/{n}") or b"") == digest:
                file_name = n
                print(f"[POD] Identical scan already saved as {rel_folder}/{n} — not duplicated")
                break
        duplicate = file_name is not None
        if not duplicate:
            file_name = _next_pod_file(names)
            _write_bytes(POD_CONTAINER, f"{rel_folder}/{file_name}", pdf_bytes)

        from src.database.session import SessionLocal
        from src.database.models import PodDocument
        db = SessionLocal()
        try:
            row = db.query(PodDocument).filter(PodDocument.folder_path == rel_folder,
                                               PodDocument.file_name == file_name).first()
            if row is None:
                row = PodDocument(id=uuid.uuid4().hex, folder_path=rel_folder, file_name=file_name)
                db.add(row)
            for f in POD_FIELDS:
                if fields.get(f) or not getattr(row, f):
                    setattr(row, f, fields.get(f) or getattr(row, f))
            row.warehouse = row.warehouse or warehouse
            row.source_file = row.source_file or source_name
            row.ocr_engine = payload.get("ocr_engine")
            db.commit()
            db.refresh(row)

            # POD_Metadata.json: the 4 fields of every file in this folder
            meta = _read_json(POD_CONTAINER, f"{rel_folder}/{POD_META}")
            files = [x for x in (meta.get("files") or []) if isinstance(x, dict) and x.get("file") != file_name]
            entry = _entry_from_row(row)
            files.append({**entry, "file": file_name, "source_file": row.source_file, "ocr_engine": row.ocr_engine})
            _write_json(POD_CONTAINER, f"{rel_folder}/{POD_META}",
                        {"folder": folder_name, "updated_at": _now_iso(), "files": files})

            # Second main PDF inside the gate pass folder (only if that folder exists)
            copy = None
            if fields.get("gate_pass_no"):
                copy = copy_pod_into_gatepass_folder(fields["gate_pass_no"], pdf_bytes, entry)
            if copy:
                row.gatepass_copy = copy
                db.commit()
            record = {"id": row.id, **{f: getattr(row, f) for f in POD_FIELDS},
                      "folder_path": rel_folder, "file_name": file_name,
                      "gatepass_copy": row.gatepass_copy, "duplicate": duplicate}
        finally:
            db.close()
    except Exception as e:
        return {**state, "error_message": f"POD storage failed: {e}"}

    print(f"[POD] Saved {rel_folder}/{file_name} | GDN={fields.get('gdn_number')} GP={fields.get('gate_pass_no')} "
          f"Date={fields.get('pod_date')} Customer={fields.get('customer')} | "
          f"{'linked to gate pass folder' if record.get('gatepass_copy') else 'gate pass folder not found (saved anyway)'}")

    # The original scanner PDF is now stored -> remove it (same as the gate pass flow)
    try:
        os.remove(source_pdf)
    except Exception as e:
        print(f"[POD] Warning: could not delete original PDF '{source_pdf}': {e}")

    return {**state, "pod_record": record,
            "final_folder_path": rel_folder if not _use_azure() else f"azure://{POD_CONTAINER}/{rel_folder}"}
