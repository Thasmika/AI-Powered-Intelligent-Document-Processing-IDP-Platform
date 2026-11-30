import uuid
from datetime import datetime, timezone
from typing import Optional, List
from sqlalchemy.orm import Session
from src.database.models import User
from src.auth.security import hash_password, verify_password, create_access_token
from src.config import settings

def get_user_by_email(db: Session, email: str) -> Optional[User]:
    """Fetch user by case-insensitive email."""
    if not email:
        return None
    return db.query(User).filter(User.email == email.strip().lower()).first()

def get_user_by_id(db: Session, user_id: str) -> Optional[User]:
    """Fetch user by primary key ID."""
    return db.query(User).filter(User.id == user_id).first()

def authenticate_user(db: Session, email: str, password: str) -> Optional[User]:
    """Validate credentials and return user if active."""
    user = get_user_by_email(db, email)
    if not user:
        return None
    if not user.is_active:
        return None
    if not verify_password(password, user.password_hash):
        return None
    
    # Update last login timestamp
    try:
        user.last_login = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user)
    except Exception:
        db.rollback()
        
    return user

def create_user(
    db: Session,
    email: str,
    password: str,
    full_name: str = "EFL User",
    role: str = "operator",
    warehouse: str = "ALL"
) -> User:
    """Create a new user with securely hashed password."""
    normalized_email = email.strip().lower()
    existing = get_user_by_email(db, normalized_email)
    if existing:
        raise ValueError(f"User with email '{normalized_email}' already exists.")
    
    user = User(
        id=str(uuid.uuid4()),
        email=normalized_email,
        password_hash=hash_password(password),
        full_name=full_name.strip(),
        role=role.strip().lower(),
        warehouse=warehouse.strip(),
        is_active=1
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user

def seed_default_admin(db: Session) -> Optional[User]:
    """Ensure the configured admin account exists and has the active password on startup."""
    admin_email = settings.ADMIN_DEFAULT_EMAIL.strip().lower()
    existing_admin = get_user_by_email(db, admin_email)
    
    if existing_admin:
        # If password hash doesn't match current config password, update it
        if not verify_password(settings.ADMIN_DEFAULT_PASSWORD, existing_admin.password_hash):
            existing_admin.password_hash = hash_password(settings.ADMIN_DEFAULT_PASSWORD)
            existing_admin.is_active = 1
            db.commit()
            db.refresh(existing_admin)
            print(f"[Auth] Updated credentials for configured admin: {admin_email}")
        return existing_admin

    # Create configured admin account
    admin = create_user(
        db=db,
        email=admin_email,
        password=settings.ADMIN_DEFAULT_PASSWORD,
        full_name="EFL Administrator",
        role="admin",
        warehouse="ALL"
    )
    print(f"[Auth] Initialized configured admin account: {admin_email}")
    return admin
