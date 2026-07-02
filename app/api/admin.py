"""Admin endpoints for user and organization management."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.admin_schemas import (
    AdminApiKeyResponse,
    AdminCreateApiKeyRequest,
    AdminCreateUserRequest,
    AdminOrgListResponse,
    AdminOrgResponse,
    AdminUpdateUserRequest,
    AdminUserListResponse,
    AdminUserResponse,
)
from app.api.auth import create_api_key_for_user, create_user, get_current_user
from app.config import settings
from app.csrf import require_csrf_token
from app.database import get_db
from app.models import Organization, OrganizationMembership, User
from app.rate_limit import limiter

router = APIRouter(prefix="/admin", tags=["admin"])


async def require_admin(
    user: User = Depends(get_current_user),
) -> User:
    """Dependency that requires the current user to be an admin."""
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return user


def _build_admin_user(user: User, api_key_count: int, org_names: list[str]) -> AdminUserResponse:
    return AdminUserResponse(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        account_type=user.account_type,
        created_at=user.created_at,
        api_key_count=api_key_count,
        organizations=org_names,
    )


@router.get("/users", response_model=AdminUserListResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def list_users(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """List all users with their API key counts and organizations."""
    offset = (page - 1) * per_page

    # Total count
    total_result = await db.execute(select(func.count(User.id)))
    total = total_result.scalar_one()

    # Users with eager-loaded relationships
    result = await db.execute(
        select(User)
        .options(
            selectinload(User.api_keys),
            selectinload(User.memberships).selectinload(OrganizationMembership.organization),
        )
        .order_by(User.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    users = result.scalars().all()

    user_responses = []
    for u in users:
        org_names = [m.organization.name for m in u.memberships]
        api_key_count = len([k for k in u.api_keys if k.is_active])
        user_responses.append(_build_admin_user(u, api_key_count, org_names))

    return AdminUserListResponse(
        users=user_responses,
        total=total,
        page=page,
        per_page=per_page,
    )


@router.get("/users/{user_id}", response_model=AdminUserResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_user(
    request: Request,
    user_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Get a single user's details."""
    result = await db.execute(
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.api_keys),
            selectinload(User.memberships).selectinload(OrganizationMembership.organization),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    org_names = [m.organization.name for m in user.memberships]
    api_key_count = len([k for k in user.api_keys if k.is_active])
    return _build_admin_user(user, api_key_count, org_names)


@router.put(
    "/users/{user_id}",
    response_model=AdminUserResponse,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def update_user(
    request: Request,
    user_id: uuid.UUID,
    body: AdminUpdateUserRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update a user's admin status."""
    result = await db.execute(
        select(User)
        .where(User.id == user_id)
        .options(
            selectinload(User.api_keys),
            selectinload(User.memberships).selectinload(OrganizationMembership.organization),
        )
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    if body.is_admin is not None:
        user.is_admin = body.is_admin
        await db.commit()
        await db.refresh(user)

    org_names = [m.organization.name for m in user.memberships]
    api_key_count = len([k for k in user.api_keys if k.is_active])
    return _build_admin_user(user, api_key_count, org_names)


@router.post(
    "/users/{user_id}/api-keys",
    response_model=AdminApiKeyResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def create_api_key(
    request: Request,
    user_id: uuid.UUID,
    body: AdminCreateApiKeyRequest = AdminCreateApiKeyRequest(),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Create an API key for any user. Returns the raw key once."""
    # Verify target user exists
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    api_key, raw_key = await create_api_key_for_user(user_id, body.name, db)
    return AdminApiKeyResponse(
        id=api_key.id,
        name=api_key.name,
        key=raw_key,
        created_at=api_key.created_at,
    )


@router.post(
    "/users",
    response_model=AdminUserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf_token)],
)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def admin_create_user(
    request: Request,
    body: AdminCreateUserRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Create a new user (admin only)."""
    # Check email uniqueness
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    user = await create_user(
        email=body.email,
        password=body.password,
        db=db,
        is_admin=body.is_admin,
        account_type=body.account_type,
    )
    return _build_admin_user(user, 0, [])


@router.get("/orgs", response_model=AdminOrgListResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def list_orgs(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """List all organizations with member counts."""
    offset = (page - 1) * per_page

    total_result = await db.execute(select(func.count(Organization.id)))
    total = total_result.scalar_one()

    result = await db.execute(
        select(Organization)
        .options(selectinload(Organization.memberships))
        .order_by(Organization.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    orgs = result.scalars().all()

    org_responses = [
        AdminOrgResponse(
            id=org.id,
            name=org.name,
            created_at=org.created_at,
            member_count=len(org.memberships),
        )
        for org in orgs
    ]

    return AdminOrgListResponse(
        orgs=org_responses,
        total=total,
        page=page,
        per_page=per_page,
    )
