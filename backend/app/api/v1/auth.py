from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_roles
from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    create_stream_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models.system import AuditLog
from app.models.user import User
from app.schemas.auth import (
    InitialAdminSetupRequest,
    LoginRequest,
    TokenResponse,
    UserCreate,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get("/setup-status")
async def get_setup_status(db: AsyncSession = Depends(get_db)):
    existing_admin = await db.scalar(
        select(User.id).where(User.role.in_(["admin", "ceo"])).limit(1)
    )
    return {"setup_required": existing_admin is None}


@router.post("/setup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def setup_initial_admin(
    payload: InitialAdminSetupRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    First-time administrator onboarding.
    Permanently locked once any admin or ceo account exists.
    """
    existing_admin = await db.scalar(
        select(User.id).where(User.role.in_(["admin", "ceo"])).limit(1)
    )
    if existing_admin is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial administrator setup is locked; an administrator already exists.",
        )

    settings = get_settings()
    if settings.initial_admin_email and payload.email.lower() != settings.initial_admin_email.lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email does not match configured INITIAL_ADMIN_EMAIL.",
        )

    admin_user = User(
        email=payload.email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
        role="admin",
        is_active=True,
    )
    db.add(admin_user)
    await db.flush()
    db.add(
        AuditLog(
            actor_user_id=admin_user.id,
            actor_type="system",
            event_type="initial_admin_created",
            entity_type="user",
            entity_id=admin_user.id,
            summary=f"Created initial administrator {admin_user.email} via first-time setup",
        )
    )
    await db.commit()
    await db.refresh(admin_user)
    return UserOut.model_validate(admin_user)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == payload.email))
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    user.last_login_at = datetime.now(timezone.utc)
    db.add(
        AuditLog(
            actor_user_id=user.id,
            actor_type="user",
            event_type="user_login",
            entity_type="user",
            entity_id=user.id,
            summary=f"User {user.email} logged in",
            metadata_json={"role": user.role},
        )
    )
    await db.commit()
    await db.refresh(user)

    settings = get_settings()
    token = create_access_token(subject=user.id, role=user.role)
    return TokenResponse(
        access_token=token,
        expires_in_minutes=settings.access_token_expire_minutes,
        user=UserOut.model_validate(user),
    )


@router.get("/me", response_model=UserOut)
async def get_me(current_user: User = Depends(get_current_user)):
    return UserOut.model_validate(current_user)


@router.post("/stream-token")
async def issue_sse_stream_token(
    response: Response,
    current_user: User = Depends(require_roles("ceo", "executive_assistant", "admin")),
):
    """Issue a short-lived (60s), SSE-scoped token and HttpOnly cookie for EventSource."""
    settings = get_settings()
    token = create_stream_token(subject=current_user.id, role=current_user.role, ttl_seconds=60)
    response.set_cookie(
        key="aicraise_sse_token",
        value=token,
        max_age=60,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
    )
    return {"stream_token": token, "expires_in_seconds": 60}


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("ceo", "admin")),
):
    existing = await db.scalar(select(User).where(User.email == payload.email))
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    new_user = User(
        email=payload.email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(new_user)
    db.add(
        AuditLog(
            actor_user_id=current_user.id,
            actor_type="user",
            event_type="user_created",
            entity_type="user",
            entity_id=new_user.id,
            summary=f"Created user {new_user.email} with role {new_user.role}",
        )
    )
    await db.commit()
    await db.refresh(new_user)
    return UserOut.model_validate(new_user)
