"""
External (partner) API — read-only Gate Pass lookup secured by an API key.

    GET /api/v1/external/gatepass/{gate_pass_no}            -> details + document links (JSON)
    GET /api/v1/external/gatepass/{gate_pass_no}/document   -> the full gate pass PDF

Authentication:  header  `X-API-Key: efl_live_...`   (or ?api_key=... for direct PDF links)

Admin key management (requires an admin login JWT):
    POST   /api/v1/auth/api-keys          {"name": "...", "warehouse": "ALL"}  -> returns the key ONCE
    GET    /api/v1/auth/api-keys
    DELETE /api/v1/auth/api-keys/{id}     (revoke)
"""
from typing import Optional, Dict, Any, List

from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import or_

from src.auth.api_keys import verify_api_key, generate_api_key
from src.auth.dependencies import require_admin
from src.database.session import SessionLocal
from src.database.models import DocumentProcess, ApiKey
from src.api.routes import (
    _gate_pass_candidates, _HAS_NO_FOLDER, _resolve_folder_dir, _read_metadata,
    _main_pdf_path, _attachment_headers, OCR_FIELDS, DEFAULT_WAREHOUSE,
    _apply_filters, _record_to_dict, _current_month, get_warehouses_summary,
)
from src.warehouses import WAREHOUSES, resolve_filter
from src.config import settings


def _public_url(request: Request, name: str, **params) -> str:
    """Absolute link for a route, on the public address (PUBLIC_BASE_URL) when it is set.

    Behind the HTTPS proxy the app may only see http://, so the configured
    public address is used to build links handed to other systems."""
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    if not base:
        return str(request.url_for(name, **params))
    return base + str(request.app.url_path_for(name, **params))

external_router = APIRouter(prefix="/external", tags=["External API (API key)"])
admin_router = APIRouter(prefix="/auth/api-keys", tags=["API Key Management"])


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------

def _find_gatepass(gate_pass_no: str, client: Dict[str, Any]) -> DocumentProcess:
    cands = _gate_pass_candidates(gate_pass_no)
    if not cands:
        raise HTTPException(status_code=400, detail="Gate pass number is required.")
    db = SessionLocal()
    try:
        query = db.query(DocumentProcess).filter(or_(DocumentProcess.gate_pass_no.in_(cands),
                                                     DocumentProcess.id.in_(cands)))
        if client.get("warehouse", "ALL") != "ALL":
            query = query.filter(DocumentProcess.warehouse == client["warehouse"])
        record = query.order_by(_HAS_NO_FOLDER, DocumentProcess.created_at.desc()).first()
    finally:
        db.close()
    if not record:
        raise HTTPException(status_code=404, detail=f"Gate Pass '{gate_pass_no}' not found.")
    return record


@external_router.get("/gatepass/{gate_pass_no}", name="external_gatepass_details")
def external_gatepass_details(gate_pass_no: str, request: Request,
                              client: Dict[str, Any] = Depends(verify_api_key)):
    """Gate Pass details + a link to the full PDF document."""
    record = _find_gatepass(gate_pass_no, client)
    target_dir = _resolve_folder_dir(record.gate_pass_no or record.id, record)
    has_pdf = bool(target_dir and _main_pdf_path(target_dir))
    gp = record.gate_pass_no or record.id

    return {
        "gate_pass_no": record.gate_pass_no,
        "container_no": record.container_no,
        "status": record.status,
        "warehouse": record.warehouse or DEFAULT_WAREHOUSE,
        **{k: getattr(record, k) for k in OCR_FIELDS},
        "po_numbers": (record.extracted_data or {}).get("po_numbers") or [],
        "metadata": _read_metadata(target_dir) if target_dir else {},
        "processed_at": record.created_at.isoformat() if record.created_at else None,
        "document": {
            "available": has_pdf,
            # Call with the same X-API-Key header
            "url": _public_url(request, "external_gatepass_document", gate_pass_no=gp) if has_pdf else None,
        },
    }


@external_router.get("/gatepass/{gate_pass_no}/document", name="external_gatepass_document")
def external_gatepass_document(gate_pass_no: str, download: bool = False,
                               client: Dict[str, Any] = Depends(verify_api_key)):
    """The full gate pass PDF (inline by default, ?download=true to force download)."""
    record = _find_gatepass(gate_pass_no, client)
    target_dir = _resolve_folder_dir(record.gate_pass_no or record.id, record)
    pdf = _main_pdf_path(target_dir) if target_dir else None
    if not pdf:
        raise HTTPException(status_code=404, detail="No PDF has been filed for this gate pass yet.")
    headers = _attachment_headers(f"{target_dir.name}.pdf")
    if not download:
        headers["Content-Disposition"] = headers["Content-Disposition"].replace("attachment", "inline", 1)
    return FileResponse(str(pdf), media_type="application/pdf", headers=headers)


# ---------------------------------------------------------------------------
# Monitoring: warehouses, per-warehouse summary, warehouse-wise gate pass search
# ---------------------------------------------------------------------------

def _scoped_warehouse(requested: Optional[str], client: Dict[str, Any]) -> Optional[str]:
    """A key limited to one warehouse can only ever see that warehouse."""
    allowed = client.get("warehouse", "ALL")
    if allowed == "ALL":
        return requested
    if requested and requested.upper() != "ALL" and resolve_filter(requested) != resolve_filter(allowed):
        raise HTTPException(status_code=403, detail=f"This API key only has access to warehouse '{allowed}'.")
    return allowed


@external_router.get("/warehouses")
def external_warehouses(client: Dict[str, Any] = Depends(verify_api_key)):
    """All warehouses (name / slug / terminal ID) this key can see."""
    allowed = client.get("warehouse", "ALL")
    whs = WAREHOUSES if allowed == "ALL" else [w for w in WAREHOUSES if w["name"] == resolve_filter(allowed)]
    return {"warehouses": [{k: w[k] for k in ("name", "slug", "display_name", "terminal_id")} for w in whs],
            "current_month": _current_month()}


@external_router.get("/warehouses/summary")
def external_warehouses_summary(month: Optional[str] = None, client: Dict[str, Any] = Depends(verify_api_key)):
    """Per-warehouse totals for a month (YYYY-MM, default current month, or ALL)."""
    data = get_warehouses_summary(month=month)
    allowed = client.get("warehouse", "ALL")
    if allowed != "ALL":
        name = resolve_filter(allowed)
        data["warehouses"] = [w for w in data["warehouses"] if w["name"] == name]
        data.pop("overall", None)
        data.pop("general", None)
    return data


@external_router.get("/gatepasses")
def external_search_gatepasses(
    request: Request,
    warehouse: Optional[str] = Query(None, description="Warehouse name or slug, e.g. Kandana (omit / ALL = every warehouse)"),
    month: Optional[str] = Query(None, description="YYYY-MM or ALL (default: ALL)"),
    date_from: Optional[str] = Query(None, description="YYYY-MM-DD (processed date, overrides month)"),
    date_to: Optional[str] = Query(None, description="YYYY-MM-DD (inclusive)"),
    status: Optional[str] = Query(None, description="Status filter, e.g. COMPLETED (default: ALL)"),
    q: Optional[str] = Query(None, description="Search text: gate pass / container no, or GRN/GDN no with search_by"),
    search_by: Optional[str] = Query("gatepass", description="gatepass | grn | gdn"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    client: Dict[str, Any] = Depends(verify_api_key),
):
    """Warehouse-wise Gate Pass search (newest first, paginated)."""
    warehouse = _scoped_warehouse(warehouse, client)
    db = SessionLocal()
    try:
        query = _apply_filters(db.query(DocumentProcess), warehouse, month, status, q,
                               search_by=search_by, date_from=date_from, date_to=date_to)
        total = query.count()
        rows = query.order_by(DocumentProcess.created_at.desc()) \
                    .offset((page - 1) * page_size).limit(page_size).all()
    finally:
        db.close()

    items = []
    for r in rows:
        d = _record_to_dict(r)
        gp = r.gate_pass_no or r.id
        items.append({
            k: d[k] for k in ("gate_pass_no", "container_no", "status", "warehouse", "doc_direction",
                              "doc_type", "doc_number", "doc_date", "customer", "vehicle_no", "po_numbers")
        } | {
            "processed_at": d["created_at"],
            "details_url": _public_url(request, "external_gatepass_details", gate_pass_no=gp),
            "document_url": _public_url(request, "external_gatepass_document", gate_pass_no=gp)
                            if r.folder_path else None,
        })
    return {
        "warehouse": resolve_filter(warehouse) or "ALL",
        "total": total, "page": page, "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "items": items,
    }


# ---------------------------------------------------------------------------
# Admin: create / list / revoke keys
# ---------------------------------------------------------------------------

class CreateApiKeyRequest(BaseModel):
    name: str
    warehouse: Optional[str] = "ALL"


def _key_to_dict(k: ApiKey) -> dict:
    return {
        "id": k.id, "name": k.name, "key_prefix": k.key_prefix, "warehouse": k.warehouse,
        "is_active": bool(k.is_active), "created_by": k.created_by,
        "created_at": k.created_at.isoformat() if k.created_at else None,
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
    }


@admin_router.post("")
def create_api_key(payload: CreateApiKeyRequest, admin: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        record, raw_key = generate_api_key(db, payload.name, payload.warehouse or "ALL",
                                           created_by=admin.get("email"))
        return {**_key_to_dict(record), "api_key": raw_key,
                "note": "Copy this key now — it will not be shown again."}
    finally:
        db.close()


@admin_router.get("", dependencies=[Depends(require_admin)])
def list_api_keys() -> List[dict]:
    db = SessionLocal()
    try:
        return [_key_to_dict(k) for k in db.query(ApiKey).order_by(ApiKey.created_at.desc()).all()]
    finally:
        db.close()


@admin_router.delete("/{key_id}", dependencies=[Depends(require_admin)])
def revoke_api_key(key_id: str):
    db = SessionLocal()
    try:
        k = db.query(ApiKey).filter(ApiKey.id == key_id).first()
        if not k:
            raise HTTPException(status_code=404, detail="API key not found.")
        k.is_active = 0
        db.commit()
        return {"message": f"API key '{k.name}' revoked.", "id": k.id}
    finally:
        db.close()
