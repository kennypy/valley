import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, Float, Index, Integer, String, Text, Boolean, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)

    api_keys: Mapped[list["ApiKey"]] = relationship(back_populates="user", cascade="all, delete")
    jobs: Mapped[list["Job"]] = relationship(back_populates="user", cascade="all, delete")
    webhooks: Mapped[list["Webhook"]] = relationship(back_populates="user", cascade="all, delete")


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        Index("ix_api_keys_prefix_active", "key_prefix", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key_hash: Mapped[str] = mapped_column(String(255))
    key_prefix: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    rate_limit_per_min: Mapped[int] = mapped_column(Integer, default=100)
    tier: Mapped[str] = mapped_column(String(20), default="free")  # free | pro | enterprise

    user: Mapped["User"] = relationship(back_populates="api_keys")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Status
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # pending | processing | completed | failed | cancelled

    # Input metadata
    media_type: Mapped[str] = mapped_column(String(10))  # image | video
    original_filename: Mapped[str] = mapped_column(String(255))
    original_s3_key: Mapped[str] = mapped_column(String(500))
    compressed_s3_key: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Compression settings
    quality_preset: Mapped[str] = mapped_column(String(20), default="medium")
    use_ai_compression: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=5)
    semantic_priorities: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    task_guarantees: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    target_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target_compression_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    # Results (populated after completion)
    input_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    output_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    compression_ratio: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    processing_time_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    regions_detected: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bcpra_metadata: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    progress_pct: Mapped[int] = mapped_column(Integer, default=0)

    # Celery tracking
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    user: Mapped["User"] = relationship(back_populates="jobs")


class Webhook(Base):
    __tablename__ = "webhooks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(String(500))
    events: Mapped[list] = mapped_column(JSON, default=list)  # ["job.completed", "job.failed"]
    secret: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="webhooks")
