"""Account endpoints: register, login, token refresh, logout, and profile."""

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    _DUMMY_HASH,
    create_access_token,
    create_refresh_token_for_user,
    create_user,
    get_current_user,
    hash_refresh_token,
    verify_password,
)
from app.config import settings
from app.csrf import generate_csrf_token, require_csrf_token
from app.database import get_db
from app.models import Organization, OrganizationMembership, RefreshToken, User
from app.rate_limit import limiter
from app.schemas import (
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _build_user_response(user: User, orgs: list | None = None) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        created_at=user.created_at,
        is_admin=user.is_admin,
        account_type=user.account_type,
    )


async def _build_auth_response(user: User, db: AsyncSession) -> AuthResponse:
    access_token = create_access_token(user.id)
    _, raw_refresh = await create_refresh_token_for_user(user.id, db)
    return AuthResponse(
        user=_build_user_response(user),
        tokens=TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        ),
    )


@router.get("/csrf-token")
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_csrf_token(request: Request):
    """Return a CSRF token for unauthenticated form flows (login/register)."""
    return {"csrf_token": generate_csrf_token()}


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def register(request: Request, body: RegisterRequest, db: AsyncSession = Depends(get_db)):
    """Create a new personal or business account."""
    # Validate business accounts must provide org name
    if body.account_type == "business" and not body.organization_name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "organization_name is required for business accounts",
        )
    if body.account_type == "personal" and body.organization_name:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "organization_name must not be provided for personal accounts",
        )

    # Check email uniqueness
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    # Check org name uniqueness for business
    if body.account_type == "business":
        existing_org = await db.execute(
            select(Organization).where(Organization.name == body.organization_name)
        )
        if existing_org.scalar_one_or_none():
            raise HTTPException(status.HTTP_409_CONFLICT, "Organization name already taken")

    # Create user
    user = await create_user(
        email=body.email,
        password=body.password,
        db=db,
        account_type=body.account_type,
    )

    # Create org + membership for business accounts
    if body.account_type == "business":
        org = Organization(
            id=uuid.uuid4(),
            name=body.organization_name,
        )
        db.add(org)
        await db.flush()

        membership = OrganizationMembership(
            id=uuid.uuid4(),
            user_id=user.id,
            organization_id=org.id,
            role="admin",
        )
        db.add(membership)
        await db.commit()

    logger.info(
        "User registered",
        extra={"user_id": str(user.id), "account_type": body.account_type},
    )

    return await _build_auth_response(user, db)


@router.post(
    "/login",
    response_model=AuthResponse,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def login(request: Request, body: LoginRequest, db: AsyncSession = Depends(get_db)):
    """Authenticate with email and password, returns JWT token pair."""
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    # Constant-time comparison even when user not found (prevent timing attacks)
    if not user:
        verify_password(body.password, _DUMMY_HASH)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    logger.info("User logged in", extra={"user_id": str(user.id)})
    return await _build_auth_response(user, db)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def refresh_token(request: Request, body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    """Rotate refresh token and issue a new access + refresh token pair."""
    token_hash = hash_refresh_token(body.refresh_token)

    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.is_revoked.is_(False),
        )
    )
    stored = result.scalar_one_or_none()

    if not stored:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")

    if stored.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token has expired")

    # Revoke old token
    stored.is_revoked = True
    await db.flush()

    # Issue new pair
    access_token = create_access_token(stored.user_id)
    _, raw_refresh = await create_refresh_token_for_user(stored.user_id, db)

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def logout(
    request: Request,
    body: LogoutRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke a refresh token."""
    token_hash = hash_refresh_token(body.refresh_token)

    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.user_id == user.id,
            RefreshToken.is_revoked.is_(False),
        )
    )
    stored = result.scalar_one_or_none()

    if stored:
        stored.is_revoked = True
        await db.commit()


@router.get("/me", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_me(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the current authenticated user's profile."""
    return _build_user_response(user)
