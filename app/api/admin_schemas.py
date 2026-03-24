"""Pydantic schemas for admin endpoints."""

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class AdminUserResponse(BaseModel):
    id: uuid.UUID
    email: str
    is_admin: bool
    account_type: str
    created_at: datetime
    api_key_count: int
    organizations: list[str]

    model_config = {"from_attributes": True}


class AdminUserListResponse(BaseModel):
    users: list[AdminUserResponse]
    total: int
    page: int
    per_page: int


class AdminUserDetailResponse(AdminUserResponse):
    pass


class AdminUpdateUserRequest(BaseModel):
    is_admin: Optional[bool] = None


class AdminCreateUserRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=8)
    is_admin: bool = False
    account_type: str = Field(default="personal", pattern="^(personal|business)$")


class AdminCreateApiKeyRequest(BaseModel):
    name: str = Field(default="admin-created", min_length=1, max_length=100)


class AdminApiKeyResponse(BaseModel):
    id: uuid.UUID
    name: str
    key: str
    created_at: datetime


class AdminOrgResponse(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    member_count: int

    model_config = {"from_attributes": True}


class AdminOrgListResponse(BaseModel):
    orgs: list[AdminOrgResponse]
    total: int
    page: int
    per_page: int
