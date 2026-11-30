"""
API keys for external systems (e.g. a partner / head-office system that looks up
Gate Passes).  Keys look like `efl_live_<random>`; only their SHA-256 hash is stored.
"""
import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Tuple

from fastapi import Header, Query, HTTPException, status
from sqlalchemy.orm import Session

from src.database.session import SessionLocal
from src.database.models import ApiKey

KEY_PREFIX = "efl_live_"


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key(db: Session, name: str, warehouse: str = "ALL",
                     created_by: Optional[str] = None) -> Tuple[ApiKey, str]:
    """Create a key. Returns (record, plain_key) — the plain key is never retrievable again."""
    raw_key = KEY_PREFIX + secrets.token_urlsafe(32)
    record = ApiKey(
        id=str(uuid.uuid4()),
        name=(name or "External System").strip(),
        key_prefix=raw_key[:14],
        key_hash=_hash_key(raw_key),
        warehouse=(warehouse or "ALL").strip(),
        is_active=1,
        created_by=created_by,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record, raw_key


# Keys that must exist on every server (e.g. the shared key already handed to the
# supervisor). Only the SHA-256 hash is listed — never the plain key.
PRESET_API_KEYS = [
    {
        "id": "2cf43d40-ba2b-4306-8363-17bec6abaf74",
        "name": "Supervisor System",
        "key_prefix": "efl_live_fOVaJ",
        "key_hash": "87998da513ba7205a3a8fa696f7779e7ecbc0695c0ce1f17a3d8e57e211e06ac",
        "warehouse": "ALL",
    },
]


def seed_preset_api_keys(db: Session) -> None:
    """Register PRESET_API_KEYS if missing. Never re-activates a key an admin revoked."""
    for preset in PRESET_API_KEYS:
        exists = db.query(ApiKey).filter(ApiKey.key_hash == preset["key_hash"]).first()
        if exists:
            continue
        db.add(ApiKey(is_active=1, created_by="preset", **preset))
        db.commit()
        print(f"[Auth] Registered preset API key: {preset['name']} ({preset['key_prefix']}...)")


def verify_api_key(
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    api_key: Optional[str] = Query(None, description="Alternative to the X-API-Key header (for direct PDF links)"),
) -> Dict[str, Any]:
    """FastAPI dependency: validates the X-API-Key header (or ?api_key=)."""
    raw_key = (x_api_key or api_key or "").strip()
    if not raw_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Missing API key. Send it in the 'X-API-Key' header.")

    db = SessionLocal()
    try:
        record = db.query(ApiKey).filter(ApiKey.key_hash == _hash_key(raw_key)).first()
        if not record or not record.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="Invalid or revoked API key.")
        try:
            record.last_used_at = datetime.now(timezone.utc)
            db.commit()
        except Exception:
            db.rollback()
        return {"type": "api_key", "key_id": record.id, "name": record.name,
                "warehouse": record.warehouse or "ALL"}
    finally:
        db.close()
