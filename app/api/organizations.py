"""Organization admin console: member management endpoints."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.csrf import require_csrf_token
from app.database import get_db
from app.models import Organization, OrganizationMembership, User
from app.schemas import (
    AddMemberRequest,
    OrgMemberListResponse,
    OrgMemberResponse,
    OrganizationResponse,
    UpdateMemberRoleRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orgs", tags=["organizations"])


async def _require_org_member(
    org_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> OrganizationMembership:
    """Verify user is a member of the org. Returns the membership."""
    result = await db.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == user.id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not a member of this organization")
    return membership


async def _require_org_admin(
    org_id: uuid.UUID,
    user: User,
    db: AsyncSession,
) -> OrganizationMembership:
    """Verify user is an admin of the org. Returns the membership."""
    membership = await _require_org_member(org_id, user, db)
    if membership.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return membership


async def _get_org_or_404(org_id: uuid.UUID, db: AsyncSession) -> Organization:
    result = await db.execute(select(Organization).where(Organization.id == org_id))
    org = result.scalar_one_or_none()
    if not org:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    return org


@router.get("/{org_id}", response_model=OrganizationResponse)
async def get_organization(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get organization details. Requires membership."""
    org = await _get_org_or_404(org_id, db)
    await _require_org_member(org_id, user, db)
    return org


@router.get("/{org_id}/members", response_model=OrgMemberListResponse)
async def list_members(
    org_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all members of an organization. Requires admin role."""
    await _get_org_or_404(org_id, db)
    await _require_org_admin(org_id, user, db)

    result = await db.execute(
        select(OrganizationMembership, User.email)
        .join(User, OrganizationMembership.user_id == User.id)
        .where(OrganizationMembership.organization_id == org_id)
        .order_by(OrganizationMembership.created_at)
    )
    rows = result.all()

    members = [
        OrgMemberResponse(
            user_id=m.user_id,
            email=email,
            role=m.role,
            joined_at=m.created_at,
        )
        for m, email in rows
    ]
    return OrgMemberListResponse(members=members, total=len(members))


@router.post(
    "/{org_id}/members",
    response_model=OrgMemberResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf_token)],
)
async def add_member(
    org_id: uuid.UUID,
    body: AddMemberRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add a member to the organization by email. Requires admin role."""
    await _get_org_or_404(org_id, db)
    await _require_org_admin(org_id, user, db)

    # Find the user to add
    result = await db.execute(select(User).where(User.email == body.email))
    target_user = result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

    # Check not already a member
    existing = await db.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == target_user.id,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "User is already a member")

    # Create membership
    membership = OrganizationMembership(
        id=uuid.uuid4(),
        user_id=target_user.id,
        organization_id=org_id,
        role=body.role,
    )
    db.add(membership)

    # Update account type to business if it was personal
    if target_user.account_type == "personal":
        target_user.account_type = "business"

    await db.commit()
    await db.refresh(membership)

    logger.info(
        "Member added to org",
        extra={
            "org_id": str(org_id),
            "target_user_id": str(target_user.id),
            "role": body.role,
            "added_by": str(user.id),
        },
    )

    return OrgMemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.put(
    "/{org_id}/members/{member_user_id}",
    response_model=OrgMemberResponse,
    dependencies=[Depends(require_csrf_token)],
)
async def update_member_role(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    body: UpdateMemberRoleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update a member's role. Requires admin role."""
    await _get_org_or_404(org_id, db)
    await _require_org_admin(org_id, user, db)

    # Find the membership
    result = await db.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == member_user_id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")

    # Prevent demoting the last admin
    if membership.role == "admin" and body.role == "member":
        admin_count = await db.execute(
            select(func.count())
            .select_from(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == org_id,
                OrganizationMembership.role == "admin",
            )
        )
        if admin_count.scalar_one() <= 1:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Cannot demote the last admin",
            )

    membership.role = body.role
    await db.commit()
    await db.refresh(membership)

    # Get email for response
    user_result = await db.execute(select(User).where(User.id == member_user_id))
    target_user = user_result.scalar_one()

    logger.info(
        "Member role updated",
        extra={
            "org_id": str(org_id),
            "target_user_id": str(member_user_id),
            "new_role": body.role,
            "updated_by": str(user.id),
        },
    )

    return OrgMemberResponse(
        user_id=target_user.id,
        email=target_user.email,
        role=membership.role,
        joined_at=membership.created_at,
    )


@router.delete(
    "/{org_id}/members/{member_user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf_token)],
)
async def remove_member(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove a member from the organization. Requires admin role."""
    await _get_org_or_404(org_id, db)
    await _require_org_admin(org_id, user, db)

    # Find the membership
    result = await db.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == member_user_id,
        )
    )
    membership = result.scalar_one_or_none()
    if not membership:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")

    # Prevent removing the last admin
    if membership.role == "admin":
        admin_count = await db.execute(
            select(func.count())
            .select_from(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == org_id,
                OrganizationMembership.role == "admin",
            )
        )
        if admin_count.scalar_one() <= 1:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Cannot remove the last admin",
            )

    await db.delete(membership)

    # If user has no remaining memberships, revert to personal
    remaining = await db.execute(
        select(func.count())
        .select_from(OrganizationMembership)
        .where(
            OrganizationMembership.user_id == member_user_id,
            OrganizationMembership.id != membership.id,
        )
    )
    if remaining.scalar_one() == 0:
        user_result = await db.execute(select(User).where(User.id == member_user_id))
        target_user = user_result.scalar_one_or_none()
        if target_user:
            target_user.account_type = "personal"

    await db.commit()

    logger.info(
        "Member removed from org",
        extra={
            "org_id": str(org_id),
            "target_user_id": str(member_user_id),
            "removed_by": str(user.id),
        },
    )
