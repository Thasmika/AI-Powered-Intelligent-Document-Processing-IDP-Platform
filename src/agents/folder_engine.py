import os
import re
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from src.config import settings
from src.agents.state import ProcessState

# Legacy file names written by versions before v1.3.0 — removed when a gate pass
# folder is re-filed so the folder ends up with exactly ONE PDF.
LEGACY_FILES = ("00_FULL_DOCUMENT.pdf", "QR_Metadata.json")


def _merge_pdfs_to_file(source_paths: list, dest_path) -> bool:
    """
    Merges a list of PDF file paths into a single PDF at dest_path.
    Gate Pass (first in list) is always the first pages in the merged PDF.
    Returns True on success, False on failure.
    """
    try:
        import fitz  # PyMuPDF
        merged = fitz.open()
        for path in source_paths:
            if path and os.path.exists(path):
                try:
                    src = fitz.open(str(path))
                    merged.insert_pdf(src)
                    src.close()
                except Exception as e:
                    print(f"[FolderEngine] Warning: could not merge '{path}': {e}")
        if len(merged) == 0:
            merged.close()
            return False
        merged.save(str(dest_path), garbage=3, deflate=True)
        merged.close()
        return True
    except Exception as e:
        print(f"[FolderEngine] Warning: PDF merge failed: {e}")
        return False


def _is_pod_file(name: str) -> bool:
    """POD_{gate_pass}.pdf — proof-of-delivery copy filed by the POD agent."""
    return name.upper().startswith("POD_") and name.lower().endswith(".pdf")


def _safe_name(gate_pass_no: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]", "_", str(gate_pass_no)).strip("_")
    return s or "UNKNOWN-GP"


def _find_existing_folder(gate_pass_no: str):
    """
    Relative folder path already used by this Gate Pass (any date), or None.
    Checks the database first, then the disk (YYYY/MM/DD/{gp} or legacy {gp}).
    """
    try:
        from src.database.session import SessionLocal
        from src.database.models import DocumentProcess
        db = SessionLocal()
        try:
            rec = db.query(DocumentProcess).filter(
                DocumentProcess.gate_pass_no == gate_pass_no,
                DocumentProcess.folder_path.isnot(None),
                DocumentProcess.folder_path != "",
            ).order_by(DocumentProcess.created_at.desc()).first()
            if rec and rec.folder_path:
                fp = str(rec.folder_path).replace("\\", "/")
                if fp.startswith("azure://efl-documents/"):
                    return fp[len("azure://efl-documents/"):]
                low = fp.lower()
                if "efl_documents/" in low:
                    fp = fp[low.rindex("efl_documents/") + len("efl_documents/"):]
                fp = fp.strip("/")
                if fp and ".." not in fp.split("/") and not re.match(r"^[a-zA-Z]:", fp):
                    if settings.AZURE_STORAGE_CONNECTION_STRING or (settings.EFL_DOCUMENTS_DIR / fp).is_dir():
                        return fp
        finally:
            db.close()
    except Exception as e:
        print(f"[FolderEngine] Note: DB lookup for existing folder failed: {e}")

    base = settings.EFL_DOCUMENTS_DIR
    for pattern in (f"*/*/*/{gate_pass_no}", gate_pass_no, f"GP-{gate_pass_no}"):
        for p in sorted(base.glob(pattern)):
            if p.is_dir():
                return p.relative_to(base).as_posix()
    return None


def _build_metadata(state: ProcessState, gate_pass_no: str, history: list, previous: dict = None) -> dict:
    qr = state.get("qr_payload") or {}
    ocr = dict(state.get("ocr_payload") or {})
    # A re-scan never blanks out values read earlier
    for k in ("doc_direction", "doc_type", "doc_number", "doc_date", "customer", "vehicle_no", "po_numbers", "doc_source"):
        if not ocr.get(k) and (previous or {}).get(k):
            ocr[k] = previous[k]
    return {
        "gate_pass_no": gate_pass_no,
        "doc_direction": ocr.get("doc_direction"),      # OUT / IN
        "doc_type": ocr.get("doc_type"),                # GDN / GRN
        "doc_number": ocr.get("doc_number"),            # GDN0000012491 / GRN-34686
        "doc_date": ocr.get("doc_date"),                # yyyy-mm-dd
        "customer": ocr.get("customer"),
        "vehicle_no": ocr.get("vehicle_no"),
        "doc_source": ocr.get("doc_source"),            # grn-dn-page / gate-pass
        "po_numbers": ocr.get("po_numbers") or [],
        "container_no": qr.get("container_no"),
        "gate_pass_source": state.get("gate_pass_source"),
        "qr_status": state.get("qr_status"),
        "qr": qr or None,
        "ocr_engine": ocr.get("ocr_engine"),
        "validation_status": state.get("validation_status"),
        "validation_notes": state.get("validation_notes") or [],
        "history": history,
        # POD copies (POD_{gp}.pdf) filed in this folder — kept across re-scans
        "pods": (previous or {}).get("pods") or [],
    }


def folder_management(state: ProcessState) -> ProcessState:
    """
    Storage (v1.3.0): ONE folder and ONE PDF per Gate Pass.

        efl_documents/YYYY/MM/DD/{gate_pass}/
            {gate_pass}.pdf    <- every page; Gate Pass page first, then the rest in scan order
            {gate_pass}.json   <- extracted data (system use) incl. replace history

    Re-scan of the same Gate Pass: the existing folder is reused and the PDF is
    REPLACED (names never change); the replacement is recorded in the history.
    """
    if state.get("error_message"):
        print(f"[FolderEngine] Aborting due to error_message: {state.get('error_message')}")
        return state

    qr_payload = state.get("qr_payload") or {}
    gate_pass_no = state.get("gate_pass_no")
    if not gate_pass_no or gate_pass_no == "UNKNOWN":
        gate_pass_no = qr_payload.get("gate_pass_no", "UNKNOWN-GP")
    gate_pass_no = _safe_name(gate_pass_no)

    existing_rel = _find_existing_folder(gate_pass_no)
    relative_folder_path = existing_rel or f"{datetime.now().strftime('%Y/%m/%d')}/{gate_pass_no}"
    replaced = bool(existing_rel)

    # Gate Pass first, everything else in its original (scan) order
    classified_docs = list(state.get("classified_documents", []))
    classified_docs.sort(key=lambda d: 0 if d.get("type", "").lower() == "gate pass" else 1)
    source_paths = [d.get("path") for d in classified_docs if d.get("path")] or list(state.get("pdf_files") or [])

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    source_pdf = state.get("source_pdf")
    event = {
        "action": "replaced" if replaced else "created",
        "at": now_iso,
        "source_pdf": os.path.basename(source_pdf) if source_pdf else None,
    }

    pdf_name = f"{gate_pass_no}.pdf"
    json_name = f"{gate_pass_no}.json"
    conn_str = settings.AZURE_STORAGE_CONNECTION_STRING
    history = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_pdf = os.path.join(tmp_dir, pdf_name)
        if not _merge_pdfs_to_file(source_paths, tmp_pdf):
            return {**state, "error_message": "Could not build the gate pass PDF (no readable pages)."}

        if not conn_str:
            # ---------------------------------------------------------- LOCAL
            local_dir = settings.EFL_DOCUMENTS_DIR / relative_folder_path
            local_dir.mkdir(parents=True, exist_ok=True)

            old_json = local_dir / json_name
            previous = {}
            if old_json.exists():
                try:
                    previous = json.loads(old_json.read_text(encoding="utf-8"))
                except Exception:
                    previous = {}
            history = previous.get("history") or []
            if replaced and not history:
                history = [{"action": "created", "at": None, "note": "filed before v1.3.0"}]
            history.append(event)

            shutil.copyfile(tmp_pdf, local_dir / pdf_name)

            # Keep exactly ONE gate pass pdf: remove any other / legacy files in this folder
            # (POD_*.pdf = proof of delivery, the folder's second main PDF — always kept)
            for f in local_dir.iterdir():
                if f.is_file() and f.name not in (pdf_name, json_name) and not _is_pod_file(f.name) and (
                        f.suffix.lower() == ".pdf" or f.name in LEGACY_FILES):
                    try:
                        f.unlink()
                        print(f"[FolderEngine] Removed old file: {f.name}")
                    except Exception as e:
                        print(f"[FolderEngine] Warning: could not remove '{f.name}': {e}")

            meta = _build_metadata(state, gate_pass_no, history, previous)
            (local_dir / json_name).write_text(json.dumps(meta, indent=4), encoding="utf-8")
            final_folder_path = relative_folder_path
        else:
            # ---------------------------------------------------------- AZURE BLOB
            try:
                from azure.storage.blob import BlobServiceClient
                container_client = BlobServiceClient.from_connection_string(conn_str).get_container_client("efl-documents")
                if not container_client.exists():
                    container_client.create_container()

                json_blob = container_client.get_blob_client(f"{relative_folder_path}/{json_name}")
                try:
                    previous = json.loads(json_blob.download_blob().readall())
                except Exception:
                    previous = {}
                history = previous.get("history") or []
                if replaced and not history:
                    history = [{"action": "created", "at": None, "note": "filed before v1.3.0"}]
                history.append(event)

                with open(tmp_pdf, "rb") as f:
                    container_client.get_blob_client(f"{relative_folder_path}/{pdf_name}").upload_blob(f, overwrite=True)

                for blob in container_client.list_blobs(name_starts_with=f"{relative_folder_path}/"):
                    name = blob.name.rsplit("/", 1)[-1]
                    if name not in (pdf_name, json_name) and not _is_pod_file(name) and (
                            name.lower().endswith(".pdf") or name in LEGACY_FILES):
                        try:
                            container_client.delete_blob(blob.name)
                        except Exception as e:
                            print(f"[FolderEngine] Warning: could not remove blob '{blob.name}': {e}")

                meta = _build_metadata(state, gate_pass_no, history, previous)
                json_blob.upload_blob(json.dumps(meta, indent=4), overwrite=True)
                final_folder_path = f"azure://efl-documents/{relative_folder_path}"
            except Exception as e:
                return {**state, "error_message": f"Blob storage error: {str(e)}"}

    print(f"[FolderEngine] {'REPLACED' if replaced else 'Created'}: {relative_folder_path}/{pdf_name}")

    # A POD (delivery notes) for this gate pass may have been scanned BEFORE the
    # gate pass set -> copy it into the folder now as POD_{gp}.pdf
    try:
        from src.agents.pod_agent import attach_pending_pods
        attach_pending_pods(gate_pass_no)
    except Exception as e:
        print(f"[FolderEngine] Warning: POD attach failed: {e}")

    # ------------------------------------------------------------------
    # Clean up temp split directory
    # ------------------------------------------------------------------
    split_docs_dir = state.get("split_docs_dir")
    if split_docs_dir and os.path.isdir(split_docs_dir):
        try:
            shutil.rmtree(split_docs_dir)
            print(f"[FolderEngine] Cleaned up temp split dir: {split_docs_dir}")
        except Exception as e:
            print(f"[FolderEngine] Warning: could not remove temp dir '{split_docs_dir}': {e}")

    # ------------------------------------------------------------------
    # Delete the original scanner PDF to save storage space
    # ------------------------------------------------------------------
    if source_pdf and os.path.exists(source_pdf):
        try:
            os.remove(source_pdf)
            print(f"[FolderEngine] Deleted original scanner PDF: {source_pdf}")
        except Exception as e:
            print(f"[FolderEngine] Warning: could not delete original PDF '{source_pdf}': {e}")

    return {**state, "final_folder_path": final_folder_path, "replaced": replaced, "history": history}
