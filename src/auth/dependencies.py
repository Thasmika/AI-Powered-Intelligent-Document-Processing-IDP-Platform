from fastapi import Depends, HTTPException, status, Header, Query
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
from src.database.session import get_db, SessionLocal
from src.database.models import User
from src.auth.security import decode_access_token
from src.config import settings

def extract_token(authorization: Any = None, token: Any = None) -> Optional[str]:
    """Extract token from Authorization header or token string."""
    auth_str = authorization if isinstance(authorization, str) else None
    tok_str = token if isinstance(token, str) else None

    if auth_str:
        parts = auth_str.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1]
        elif len(parts) == 1:
            return parts[0]
    if tok_str:
        cleaned = tok_str.strip()
        if cleaned.lower().startswith("bearer "):
            return cleaned[7:].strip()
        return cleaned
    return None

def verify_token(
    token: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
    db: Optional[Session] = Depends(get_db)
) -> Dict[str, Any]:
    """
    Dual-Track Token Verifier.
    Works BOTH as a FastAPI dependency AND as a direct function call (e.g. verify_token(token)).
    
    1. Machine / Service Token (Bat Servers):
       If token matches settings.MACHINE_API_KEY or "dummy-jwt-token",
       immediately approve as machine/service caller.
    2. Human / User JWT Token:
       Decode and verify JWT signature, expiration, and user active status.
    """
    # When called directly (verify_token(token)) instead of via FastAPI DI, the
    # defaults are FastAPI marker objects (Query/Header/Depends), not real values.
    # Normalise them so a direct call never touches a `Depends` object
    # (that previously raised AttributeError -> HTTP 500 in the PDF viewer).
    if not isinstance(db, Session):
        db = None
    raw_token = extract_token(authorization=authorization, token=token)
    
    # 1. Machine Token (Warehouse Scanner .bat servers)
    if raw_token in (settings.MACHINE_API_KEY, "dummy-jwt-token"):
        return {
            "type": "machine",
            "role": "service",
            "name": "Warehouse Scanner Bat Server"
        }
    
    # 2. Human JWT Token
    if raw_token:
        try:
            payload = decode_access_token(raw_token)
        except Exception:
            payload = None
        if payload and "sub" in payload:
            user_id = payload.get("sub")
            close_db_manually = False
            active_db = db
            if active_db is None:
                active_db = SessionLocal()
                close_db_manually = True
            
            try:
                user = active_db.query(User).filter(User.id == user_id, User.is_active == 1).first()
                if user:
                    return {
                        "type": "user",
                        "user_id": user.id,
                        "email": user.email,
                        "full_name": user.full_name,
                        "role": user.role,
                        "warehouse": user.warehouse
                    }
            finally:
                if close_db_manually:
                    active_db.close()
    
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid, expired, or missing authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

def get_current_user(
    auth_data: Dict[str, Any] = Depends(verify_token)
) -> Dict[str, Any]:
    """Dependency for routes requiring an authenticated human user session."""
    if auth_data.get("type") != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Human user session required for this operation"
        )
    return auth_data

def require_admin(
    current_user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    """Dependency requiring administrator privileges."""
    if current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator privileges required"
        )
    return current_user
