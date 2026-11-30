"""
Driver POD API.

Public: driver link only, protected by the link key. Drivers have no login.
    GET  /api/v1/driver/check?k=                 is the driver link valid?
    POST /api/v1/driver/pod-upload               driver sends photos / documents

Logged-in users (dashboard "Driver POD" page)
    GET  /api/v1/driver-pods                     list (status tab, search, paging)
    GET  /api/v1/driver-pods/stats               Pending / Approved / Declined counts
    GET  /api/v1/driver-pods/{id}                one submission
    GET  /api/v1/driver-pods/{id}/pdf            merged PDF (token as query param)

Admin only
    POST /api/v1/driver-pods/{id}/approve        save as a normal POD (main POD folder)
    POST /api/v1/driver-pods/{id}/decline        move to Declined (never linked)
    GET  /api/v1/driver-pods/link                the driver link key
    POST /api/v1/driver-pods/link/regenerate     new key (old link stops working)

The link key only opens /driver/check and /driver/pod-upload.  It is not a
login token: verify_token() never accepts it, so every other API answers 401.
"""
import re
from datetime import datetime
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_
from starlette.concurrency import run_in_threadpool

from src.auth.dependencies import get_current_user, require_admin, verify_token
from src.config import settings
from src.database.session import SessionLocal
from src.database.models import DriverPodSubmission
from src.warehouses import DEFAULT_WAREHOUSE, find_warehouse
from src.agents import driver_pod_agent as agent
from src.agents.driver_pod_agent import DriverPodError

router = APIRouter()

_BAD_LINK = "This upload link is not valid. Please ask the EFL office for the current driver link."


def _err(e: DriverPodError):
    raise HTTPException(status_code=e.status_code, detail=str(e))


def _clean(v: Optional[str], max_len: int) -> str:
    return re.sub(r"\s+", " ", (v or "")).strip()[:max_len]


# ---------------------------------------------------------------------------
# Public (driver link)
# ---------------------------------------------------------------------------

@router.get("/driver/check")
def driver_check(k: str = ""):
    if not agent.check_link_key(k):
        raise HTTPException(status_code=403, detail=_BAD_LINK)
    return {"ok": True, "max_files": settings.DRIVER_MAX_FILES, "max_file_mb": settings.DRIVER_MAX_FILE_MB}


@router.post("/driver/pod-upload")
async def driver_pod_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    k: str = Form(""),
    driver_name: str = Form(""),
    driver_phone: str = Form(""),
    vehicle_no: str = Form(""),
    gate_pass_no: str = Form(""),
    files: List[UploadFile] = File(...),
):
    if not agent.check_link_key(k):
        raise HTTPException(status_code=403, detail=_BAD_LINK)
    ip = request.client.host if request.client else ""
    if agent.rate_limited(ip):
        raise HTTPException(status_code=429, detail="Too many uploads from this phone. Please wait a while and try again.")

    # Drivers only send the POD: no details are asked on the page.  The 4 POD
    # fields are read from the document (OCR) and checked by the admin.
    name = _clean(driver_name, 120)
    phone = re.sub(r"[^\d+]", "", driver_phone or "")[:30]
    gp = re.sub(r"(?i)^\s*(gp|gate\s*pass)\s*[-_#:]?\s*", "", _clean(gate_pass_no, 30))
    if not re.fullmatch(r"[A-Za-z0-9-]{0,30}", gp):
        gp = ""

    files = [f for f in (files or []) if f is not None and f.filename is not None]
    if not files:
        raise HTTPException(status_code=400, detail="Please add at least one photo or document.")
    if len(files) > settings.DRIVER_MAX_FILES:
        raise HTTPException(status_code=400, detail=f"Too many files. You can send up to {settings.DRIVER_MAX_FILES} at a time.")

    max_bytes = settings.DRIVER_MAX_FILE_MB * 1024 * 1024
    received = []
    for f in files:
        data = await f.read(max_bytes + 1)
        await f.close()
        if len(data) > max_bytes:
            raise HTTPException(status_code=413, detail=f"'{f.filename}' is too large (max {settings.DRIVER_MAX_FILE_MB} MB).")
        if not data:
            raise HTTPException(status_code=400, detail=f"'{f.filename}' is empty.")
        received.append((f.filename or "file", data))

    driver = {"driver_name": name, "driver_phone": phone,
              "vehicle_no": _clean(vehicle_no, 40).upper(), "gate_pass_no": gp}
    try:
        sub = await run_in_threadpool(agent.create_submission, driver, received, ip)
    except DriverPodError as e:
        _err(e)
    background_tasks.add_task(agent.run_ocr, sub["id"])
    # The driver only gets the confirmation, never any document data
    return {"ok": True, "reference_no": sub["reference_no"], "pages": sub["page_count"],
            "files": sub["file_count"], "received_at": sub["created_at"]}


# ---------------------------------------------------------------------------
# Dashboard (logged-in users)
# ---------------------------------------------------------------------------

def _get_row(db, sub_id: str) -> DriverPodSubmission:
    row = db.query(DriverPodSubmission).filter(DriverPodSubmission.id == sub_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Driver POD not found.")
    return row


@router.get("/driver-pods", dependencies=[Depends(get_current_user)])
def list_driver_pods(
    status: Optional[str] = Query("PENDING", description="PENDING | APPROVED | DECLINED | ALL"),
    q: Optional[str] = None,
    skip: int = 0,
    limit: int = Query(25, le=200),
):
    db = SessionLocal()
    try:
        query = db.query(DriverPodSubmission)
        st = (status or "PENDING").upper()
        if st in agent.SECTIONS:
            query = query.filter(DriverPodSubmission.status == st)
        if q and q.strip():
            raw = f"%{q.strip()}%"
            query = query.filter(or_(
                DriverPodSubmission.reference_no.ilike(raw),
                DriverPodSubmission.driver_name.ilike(raw),
                DriverPodSubmission.driver_phone.ilike(raw),
                DriverPodSubmission.vehicle_no.ilike(raw),
                DriverPodSubmission.gate_pass_no.ilike(raw),
                DriverPodSubmission.pod_gate_pass_no.ilike(raw),
                DriverPodSubmission.gdn_number.ilike(raw),
                DriverPodSubmission.customer.ilike(raw),
            ))
        total = query.count()
        order = DriverPodSubmission.created_at.asc() if st == "PENDING" else DriverPodSubmission.created_at.desc()
        rows = query.order_by(order).offset(max(0, skip)).limit(limit).all()
        return {"total": total, "submissions": [agent.to_dict(r) for r in rows]}
    finally:
        db.close()


@router.get("/driver-pods/stats", dependencies=[Depends(get_current_user)])
def driver_pod_stats():
    db = SessionLocal()
    try:
        counts = dict(db.query(DriverPodSubmission.status, func.count(DriverPodSubmission.id))
                      .group_by(DriverPodSubmission.status).all())
        return {"pending": counts.get("PENDING", 0), "approved": counts.get("APPROVED", 0),
                "declined": counts.get("DECLINED", 0)}
    finally:
        db.close()


def _base_url(request: Request) -> str:
    """Public site address for the driver link (PUBLIC_BASE_URL wins over the request address)."""
    return (settings.PUBLIC_BASE_URL or str(request.base_url)).rstrip("/")


@router.get("/driver-pods/link")
def driver_link(request: Request, admin=Depends(require_admin)):
    key = agent.get_link_key()
    path = f"/driver?k={quote(key)}"
    return {"key": key, "path": path, "url": _base_url(request) + path,
            "from_env": agent.link_key_from_env()}


@router.post("/driver-pods/link/regenerate")
def driver_link_regenerate(request: Request, admin=Depends(require_admin)):
    try:
        key = agent.regenerate_link_key()
    except DriverPodError as e:
        _err(e)
    print(f"[DriverPOD] Driver link key regenerated by {admin.get('email')}")
    path = f"/driver?k={quote(key)}"
    return {"key": key, "path": path, "url": _base_url(request) + path, "from_env": False}


@router.get("/driver-pods/{sub_id}", dependencies=[Depends(get_current_user)])
def get_driver_pod(sub_id: str):
    db = SessionLocal()
    try:
        return agent.to_dict(_get_row(db, sub_id))
    finally:
        db.close()


@router.get("/driver-pods/{sub_id}/pdf")
def get_driver_pod_pdf(sub_id: str, token: Optional[str] = None, download: bool = False,
                       authorization: Optional[str] = Header(None)):
    auth = verify_token(token=token, authorization=authorization, db=None)
    if auth.get("type") != "user":
        raise HTTPException(status_code=403, detail="Human user session required.")
    db = SessionLocal()
    try:
        row = _get_row(db, sub_id)
    finally:
        db.close()
    data = agent.read_bytes(f"{row.folder_path}/{agent.PDF_NAME}")
    if not data:
        raise HTTPException(status_code=404, detail="Driver POD file not found.")
    name = f"{row.reference_no}.pdf"
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"',
        "Cache-Control": "private, max-age=60",
        "X-Content-Type-Options": "nosniff",
    })


class ApproveRequest(BaseModel):
    gdn_number: Optional[str] = None
    gate_pass_no: Optional[str] = None
    pod_date: Optional[str] = None
    customer: Optional[str] = None
    warehouse: Optional[str] = None


class DeclineRequest(BaseModel):
    reason: str


@router.post("/driver-pods/{sub_id}/approve")
async def approve_driver_pod(sub_id: str, body: ApproveRequest, admin=Depends(require_admin)):
    pod_date = _clean(body.pod_date, 20) or None
    if pod_date:
        try:
            datetime.strptime(pod_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="Date must be in yyyy-mm-dd format.")
    gp = re.sub(r"(?i)^\s*(gp|gate\s*pass)\s*[-_#:]?\s*", "", _clean(body.gate_pass_no, 30)) or None
    fields = {"gdn_number": _clean(body.gdn_number, 50).upper() or None, "gate_pass_no": gp,
              "pod_date": pod_date, "customer": _clean(body.customer, 200) or None}
    if not fields["gate_pass_no"] and not fields["gdn_number"]:
        raise HTTPException(status_code=400, detail="Enter at least the Gate Pass No or the GDN Number before approving.")
    wh = find_warehouse(body.warehouse)
    warehouse = wh["name"] if wh else DEFAULT_WAREHOUSE
    reviewer = admin.get("full_name") or admin.get("email") or "admin"
    try:
        return await run_in_threadpool(agent.approve, sub_id, fields, warehouse, reviewer)
    except DriverPodError as e:
        _err(e)


@router.post("/driver-pods/{sub_id}/decline")
async def decline_driver_pod(sub_id: str, body: DeclineRequest, admin=Depends(require_admin)):
    reason = _clean(body.reason, 500)
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="Please enter a reason for declining.")
    reviewer = admin.get("full_name") or admin.get("email") or "admin"
    try:
        return await run_in_threadpool(agent.decline, sub_id, reason, reviewer)
    except DriverPodError as e:
        _err(e)
