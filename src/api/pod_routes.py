"""
POD (Proof of Delivery) API — powers the dashboard "POD Documents" page.

    GET    /api/v1/pods                      list + search + filters (paginated)
    GET    /api/v1/pods/{id}                 one POD (4 delivery-note fields)
    GET    /api/v1/pods/{id}/pdf             view / download the POD PDF
    GET    /api/v1/gatepass/{gp}/pods        PODs received for a gate pass
    DELETE /api/v1/pods/{id}                 admin: remove a POD (file + gate pass copy + record)
"""
import re
import json
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Header, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_, func

from src.auth.dependencies import verify_token, require_admin
from src.config import settings
from src.database.session import SessionLocal
from src.database.models import PodDocument, DocumentProcess
from src.warehouses import DEFAULT_WAREHOUSE, resolve_filter
from src.agents import pod_agent

router = APIRouter()

_NO_GP = ("Unknown", "Pending", "UNKNOWN", "", None)


def _strip_gp(raw: str) -> str:
    return re.sub(r"(?i)^\s*(gp|gate\s*pass)\s*[-_#:]?\s*", "", raw or "").strip()


def _linked_gate_passes(db, gate_passes) -> set:
    """Gate pass numbers (from this page of PODs) that exist as filed gate pass records."""
    gps = {g for g in gate_passes if g}
    if not gps:
        return set()
    rows = db.query(DocumentProcess.gate_pass_no).filter(
        DocumentProcess.gate_pass_no.in_(gps),
        DocumentProcess.folder_path.isnot(None), DocumentProcess.folder_path != "",
    ).all()
    return {r[0] for r in rows}


def _pod_to_dict(r: PodDocument, linked: set) -> dict:
    return {
        "id": r.id,
        "gdn_number": r.gdn_number,
        "gate_pass_no": r.gate_pass_no,
        "pod_date": r.pod_date,
        "customer": r.customer,
        "warehouse": r.warehouse or DEFAULT_WAREHOUSE,
        "folder_name": (r.folder_path or "").rsplit("/", 1)[-1] or None,
        "folder_path": r.folder_path,
        "file_name": r.file_name,
        "gatepass_copy": r.gatepass_copy,
        "linked": bool(r.gate_pass_no and r.gate_pass_no in linked),
        "source_file": r.source_file,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _filtered(db, q, search_by, warehouse, month, date_from, date_to, linked):
    query = db.query(PodDocument)
    wh = resolve_filter(warehouse)
    if wh:
        if wh == DEFAULT_WAREHOUSE:
            query = query.filter(or_(PodDocument.warehouse == wh, PodDocument.warehouse.is_(None)))
        else:
            query = query.filter(PodDocument.warehouse == wh)
    # Dates filter the delivery-note DATE (yyyy-mm-dd strings compare correctly)
    if date_from or date_to:
        if date_from:
            query = query.filter(PodDocument.pod_date >= date_from)
        if date_to:
            query = query.filter(PodDocument.pod_date <= date_to)
    elif month and month.upper() != "ALL" and re.match(r"^\d{4}-\d{2}$", month):
        query = query.filter(PodDocument.pod_date.like(f"{month}-%"))
    if q and q.strip():
        sb = (search_by or "all").lower()
        raw = q.strip()
        if sb == "gatepass":
            query = query.filter(PodDocument.gate_pass_no.ilike(f"%{_strip_gp(raw) or raw}%"))
        elif sb == "gdn":
            core = re.sub(r"(?i)^GDN[-_]?", "", raw.replace(" ", "")).lstrip("0") or raw
            query = query.filter(PodDocument.gdn_number.ilike(f"%{core}%"))
        elif sb == "customer":
            query = query.filter(PodDocument.customer.ilike(f"%{raw}%"))
        else:
            core = _strip_gp(raw) or raw
            query = query.filter(or_(
                PodDocument.gate_pass_no.ilike(f"%{core}%"),
                PodDocument.gdn_number.ilike(f"%{raw}%"),
                PodDocument.customer.ilike(f"%{raw}%"),
            ))
    if linked in ("yes", "no"):
        filed = db.query(DocumentProcess.gate_pass_no).filter(
            DocumentProcess.folder_path.isnot(None), DocumentProcess.folder_path != "")
        cond = PodDocument.gate_pass_no.in_(filed)
        query = query.filter(cond if linked == "yes" else or_(~cond, PodDocument.gate_pass_no.is_(None)))
    return query


@router.get("/pods", dependencies=[Depends(verify_token)])
def list_pods(
    q: Optional[str] = None,
    search_by: Optional[str] = Query("all", description="all | gatepass | gdn | customer"),
    warehouse: Optional[str] = None,
    month: Optional[str] = Query(None, description="YYYY-MM of the delivery-note date, or ALL"),
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    linked: Optional[str] = Query(None, description="yes | no — gate pass exists in the system"),
    skip: int = 0,
    limit: int = Query(25, le=500),
):
    db = SessionLocal()
    try:
        query = _filtered(db, q, search_by, warehouse, month, date_from, date_to, linked)
        total = query.count()
        rows = query.order_by(PodDocument.created_at.desc()).offset(max(0, skip)).limit(limit).all()
        linked_set = _linked_gate_passes(db, [r.gate_pass_no for r in rows])
        return {"total": total, "pods": [_pod_to_dict(r, linked_set) for r in rows]}
    finally:
        db.close()


@router.get("/pods/stats", dependencies=[Depends(verify_token)])
def pod_stats(warehouse: Optional[str] = None, month: Optional[str] = None):
    db = SessionLocal()
    try:
        base = _filtered(db, None, None, warehouse, month, None, None, None)
        total = base.count()
        linked = _filtered(db, None, None, warehouse, month, None, None, "yes").count()
        return {"total": total, "linked": linked, "unlinked": total - linked}
    finally:
        db.close()


@router.get("/gatepass/{gate_pass_no}/pods", dependencies=[Depends(verify_token)])
def pods_for_gate_pass(gate_pass_no: str):
    gp = _strip_gp(gate_pass_no) or gate_pass_no
    db = SessionLocal()
    try:
        rows = db.query(PodDocument).filter(PodDocument.gate_pass_no == gp) \
            .order_by(PodDocument.created_at.asc()).all()
        linked_set = _linked_gate_passes(db, [gp])
        return {"gate_pass_no": gp, "pods": [_pod_to_dict(r, linked_set) for r in rows]}
    finally:
        db.close()


def _get_row(db, pod_id: str) -> PodDocument:
    row = db.query(PodDocument).filter(PodDocument.id == pod_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="POD not found.")
    return row


@router.get("/pods/{pod_id}", dependencies=[Depends(verify_token)])
def get_pod(pod_id: str):
    db = SessionLocal()
    try:
        row = _get_row(db, pod_id)
        return _pod_to_dict(row, _linked_gate_passes(db, [row.gate_pass_no]))
    finally:
        db.close()


def _pod_file_path(row: PodDocument) -> Optional[Path]:
    if not row.folder_path or not row.file_name:
        return None
    rel = Path(row.folder_path) / row.file_name
    if ".." in rel.parts:
        return None
    p = settings.POD_DOCUMENTS_DIR / rel
    try:
        p.resolve().relative_to(settings.POD_DOCUMENTS_DIR.resolve())
    except ValueError:
        return None
    return p


@router.get("/pods/{pod_id}/pdf")
def get_pod_pdf(pod_id: str, token: Optional[str] = None, download: bool = False,
                authorization: Optional[str] = Header(None)):
    """Serves the POD PDF (token as query param so iframes / links work)."""
    verify_token(token=token, authorization=authorization, db=None)
    db = SessionLocal()
    try:
        row = _get_row(db, pod_id)
    finally:
        db.close()

    folder_name = (row.folder_path or "").rsplit("/", 1)[-1] or "POD"
    out_name = f"{folder_name}.pdf" if (row.file_name or "").startswith("01_") else f"{folder_name}_{row.file_name}"
    ascii_name = out_name.encode("ascii", "ignore").decode().replace('"', "") or "POD.pdf"
    headers = {
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{ascii_name}"; '
                               f"filename*=UTF-8''{quote(out_name)}",
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }

    if settings.AZURE_STORAGE_CONNECTION_STRING:
        data = pod_agent._read_bytes(pod_agent.POD_CONTAINER, f"{row.folder_path}/{row.file_name}")
        if not data:
            raise HTTPException(status_code=404, detail="POD file not found.")
        return Response(content=data, media_type="application/pdf", headers=headers)

    path = _pod_file_path(row)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="POD file not found on disk.")
    return FileResponse(str(path), media_type="application/pdf", headers=headers)


@router.delete("/pods/{pod_id}", dependencies=[Depends(require_admin)])
def delete_pod(pod_id: str):
    """Admin: deletes the POD file, its copy in the gate pass folder and the record."""
    db = SessionLocal()
    try:
        row = _get_row(db, pod_id)
        removed = []
        if not settings.AZURE_STORAGE_CONNECTION_STRING:
            path = _pod_file_path(row)
            if path and path.is_file():
                path.unlink()
                removed.append(f"{row.folder_path}/{row.file_name}")
            if row.gatepass_copy and ".." not in Path(row.gatepass_copy).parts:
                copy = settings.EFL_DOCUMENTS_DIR / row.gatepass_copy
                if copy.is_file() and copy.name.upper().startswith("POD_"):
                    copy.unlink()
                    removed.append(row.gatepass_copy)
                # Remove it from the gate pass folder's metadata ("POD received" badge)
                for meta_name in (f"{copy.parent.name}.json", "QR_Metadata.json"):
                    meta_path = copy.parent / meta_name
                    if meta_path.is_file():
                        try:
                            gmeta = json.loads(meta_path.read_text(encoding="utf-8"))
                            gmeta["pods"] = [p for p in gmeta.get("pods") or [] if p.get("file") != copy.name]
                            meta_path.write_text(json.dumps(gmeta, indent=4), encoding="utf-8")
                        except Exception as e:
                            print(f"[POD] Warning: could not update {meta_path.name}: {e}")
                        break
            # Drop the entry from POD_Metadata.json; remove the folder when empty
            folder = settings.POD_DOCUMENTS_DIR / (row.folder_path or "")
            meta = pod_agent._read_json(pod_agent.POD_CONTAINER, f"{row.folder_path}/{pod_agent.POD_META}")
            if meta:
                meta["files"] = [f for f in meta.get("files") or [] if f.get("file") != row.file_name]
                if meta["files"]:
                    pod_agent._write_json(pod_agent.POD_CONTAINER, f"{row.folder_path}/{pod_agent.POD_META}", meta)
                else:
                    (folder / pod_agent.POD_META).unlink(missing_ok=True)
            if folder.is_dir() and folder != settings.POD_DOCUMENTS_DIR and not any(folder.iterdir()):
                folder.rmdir()
        db.delete(row)
        db.commit()
        return {"deleted": pod_id, "files_removed": removed}
    finally:
        db.close()
