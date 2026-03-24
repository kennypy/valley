import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# --- Job schemas ---


class JobUploadParams(BaseModel):
    quality_preset: str = Field(default="medium", pattern="^(low|medium|high|max)$")
    use_ai_compression: bool = True
    priority: int = Field(default=5, ge=1, le=10)
    semantic_priorities: Optional[dict[str, float]] = Field(
        default=None,
        description='Per-class quality weights, e.g. {"face": 0.95, "text": 0.90, "background": 0.30}',
    )
    task_guarantees: Optional[dict[str, float]] = Field(
        default=None,
        description='Downstream task accuracy thresholds, e.g. {"ocr_accuracy": 0.95}',
    )
    target_size_bytes: Optional[int] = Field(
        default=None,
        ge=1024,
        description="Target output file size in bytes. Enables BCPRA rate allocation.",
    )
    target_compression_ratio: Optional[float] = Field(
        default=None,
        gt=1.0,
        description="Target compression ratio (e.g., 10.0 = 10x). Enables BCPRA rate allocation.",
    )


class JobResponse(BaseModel):
    id: uuid.UUID
    status: str
    media_type: str
    original_filename: str
    quality_preset: str
    use_ai_compression: bool
    priority: int
    semantic_priorities: Optional[dict] = None
    task_guarantees: Optional[dict] = None
    target_size_bytes: Optional[int] = None
    target_compression_ratio: Optional[float] = None
    input_size_bytes: Optional[int] = None
    output_size_bytes: Optional[int] = None
    compression_ratio: Optional[float] = None
    processing_time_sec: Optional[float] = None
    regions_detected: Optional[dict] = None
    error_message: Optional[str] = None
    bcpra_metadata: Optional[dict] = None
    progress_pct: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class JobCreateResponse(BaseModel):
    job_id: uuid.UUID
    status: str


class JobListResponse(BaseModel):
    jobs: list[JobResponse]
    total: int
    page: int
    per_page: int
    total_pages: int
    has_next: bool
    has_prev: bool


# --- Stats schemas ---


class StatsSummaryResponse(BaseModel):
    total_jobs: int
    completed_jobs: int
    failed_jobs: int
    avg_compression_ratio: Optional[float] = None
    total_bytes_saved: int
    total_input_bytes: int
    total_output_bytes: int


class RecentJobStat(BaseModel):
    id: uuid.UUID
    media_type: str
    compression_ratio: Optional[float]
    input_size_bytes: Optional[int]
    output_size_bytes: Optional[int]
    processing_time_sec: Optional[float]
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Auth schemas ---


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyResponse(BaseModel):
    id: uuid.UUID
    name: str
    key: str  # Only returned on creation
    created_at: datetime
    tier: str


class UserCreate(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=8)


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    created_at: datetime
    is_admin: bool
    account_type: str

    model_config = {"from_attributes": True}


# --- Webhook schemas ---


class WebhookCreate(BaseModel):
    url: str = Field(max_length=500)
    events: list[str] = Field(
        description='Event types to subscribe to, e.g. ["job.completed", "job.failed"]'
    )


class WebhookResponse(BaseModel):
    id: uuid.UUID
    url: str
    events: list[str]
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class WebhookCreateResponse(BaseModel):
    """Response returned when creating a webhook, includes the generated secret (shown once)."""

    id: uuid.UUID
    url: str
    events: list[str]
    is_active: bool
    created_at: datetime
    secret: str  # Only returned on creation

    model_config = {"from_attributes": True}


class WebhookListResponse(BaseModel):
    webhooks: list[WebhookResponse]
    total: int


# --- Batch schemas ---


class BatchUploadResponse(BaseModel):
    jobs: list[JobCreateResponse]
    total: int


class BatchDeleteRequest(BaseModel):
    job_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class BatchDeleteResponse(BaseModel):
    deleted: int
    not_found: int


# --- Auth / Token schemas ---


class RegisterRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=8)
    account_type: str = Field(default="personal", pattern="^(personal|business)$")
    organization_name: Optional[str] = Field(default=None, min_length=1, max_length=255)


class LoginRequest(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=8)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthResponse(BaseModel):
    user: UserResponse
    tokens: TokenResponse


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


# --- Organization schemas ---


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class OrgMemberResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    role: str
    joined_at: datetime


class OrgMemberListResponse(BaseModel):
    members: list[OrgMemberResponse]
    total: int


class AddMemberRequest(BaseModel):
    email: str = Field(max_length=255)
    role: str = Field(default="member", pattern="^(admin|member)$")


class UpdateMemberRoleRequest(BaseModel):
    role: str = Field(pattern="^(admin|member)$")
