from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from typing import Optional, List
from sqlalchemy.orm import Session
from src.database.session import get_db
from src.auth.service import authenticate_user, create_user, get_user_by_email, seed_default_admin
from src.auth.security import create_access_token
from src.auth.dependencies import get_current_user, require_admin
from src.database.models import User

router = APIRouter(prefix="/auth", tags=["Authentication"])

class LoginRequest(BaseModel):
    email: str
    password: str

class UserResponse(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    warehouse: str
    is_active: int

class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse

class CreateUserRequest(BaseModel):
    email: str
    password: str
    full_name: str
    role: Optional[str] = "operator"
    warehouse: Optional[str] = "ALL"

@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    """Authenticate user with email and password, returning JWT access token."""
    email = payload.email.strip().lower()
    user = authenticate_user(db, email, payload.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    token_data = {
        "sub": user.id,
        "email": user.email,
        "role": user.role,
        "warehouse": user.warehouse,
    }
    access_token = create_access_token(token_data)
    
    return LoginResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            warehouse=user.warehouse,
            is_active=user.is_active,
        )
    )

@router.get("/me", response_model=UserResponse)
def get_my_profile(current_user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return the profile of the currently logged-in user."""
    user = db.query(User).filter(User.id == current_user["user_id"]).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        warehouse=user.warehouse,
        is_active=user.is_active,
    )

@router.post("/logout")
def logout():
    """Client-side token disposal endpoint."""
    return {"message": "Logged out successfully"}

@router.get("/users", response_model=List[UserResponse], dependencies=[Depends(require_admin)])
def list_users(db: Session = Depends(get_db)):
    """List all registered users (Admin only)."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    return [
        UserResponse(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=u.role,
            warehouse=u.warehouse,
            is_active=u.is_active,
        )
        for u in users
    ]

@router.post("/users", response_model=UserResponse, dependencies=[Depends(require_admin)])
def register_user(payload: CreateUserRequest, db: Session = Depends(get_db)):
    """Create a new user account (Admin only)."""
    try:
        user = create_user(
            db=db,
            email=payload.email,
            password=payload.password,
            full_name=payload.full_name,
            role=payload.role or "operator",
            warehouse=payload.warehouse or "ALL"
        )
        return UserResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            warehouse=user.warehouse,
            is_active=user.is_active,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
