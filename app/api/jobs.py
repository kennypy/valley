import uuid
from typing import Optional

import magic
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.config import settings
from app.csrf import require_csrf_token
from app.database import get_db
from app.rate_limit import limiter
from app.models import Job, User, Webhook
from app.schemas import (
    BatchDeleteRequest,
    BatchDeleteResponse,
    BatchUploadResponse,
    JobCreateResponse,
    JobListResponse,
    JobResponse,
)
from app.storage import delete_file_async, generate_presigned_url, upload_fileobj

router = APIRouter(prefix="/jobs", tags=["jobs"])

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/webm", "video/quicktime"}
ALLOWED_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES


def _sanitize_filename(filename: str) -> str:
    """Strip path components and dangerous characters from filename."""
    import os

    name = os.path.basename(filename)
    name = name.replace("\x00", "").replace("/", "_").replace("\\", "_")
    return name[:255] if name else "upload"


@router.post("/upload", response_model=JobCreateResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_UPLOAD)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    quality_preset: str = Form(default="medium"),
    use_ai_compression: bool = Form(default=True),
    priority: int = Form(default=5),
    semantic_priorities: Optional[str] = Form(default=None),
    task_guarantees: Optional[str] = Form(default=None),
    target_size_bytes: Optional[int] = Form(default=None),
    target_compression_ratio: Optional[float] = Form(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Upload a file for semantic compression."""
    import json

    # Validate quality_preset
    if quality_preset not in ("low", "medium", "high", "max"):
        raise HTTPException(400, "quality_preset must be one of: low, medium, high, max")
    if not 1 <= priority <= 10:
        raise HTTPException(400, "priority must be between 1 and 10")

    # Validate BCPRA parameters
    if target_size_bytes is not None and target_compression_ratio is not None:
        raise HTTPException(
            400, "Specify only one of target_size_bytes or target_compression_ratio"
        )
    if target_size_bytes is not None and target_size_bytes < 1024:
        raise HTTPException(400, "target_size_bytes must be at least 1024")
    if target_compression_ratio is not None and target_compression_ratio <= 1.0:
        raise HTTPException(400, "target_compression_ratio must be greater than 1.0")

    # Parse and validate optional JSON params
    parsed_priorities = None
    if semantic_priorities:
        try:
            parsed_priorities = json.loads(semantic_priorities)
        except json.JSONDecodeError:
            raise HTTPException(400, "semantic_priorities must be valid JSON")
        if not isinstance(parsed_priorities, dict):
            raise HTTPException(400, "semantic_priorities must be a JSON object")
        if len(parsed_priorities) > 50:
            raise HTTPException(400, "semantic_priorities must have at most 50 entries")
        for k, v in parsed_priorities.items():
            if not isinstance(k, str) or not isinstance(v, (int, float)):
                raise HTTPException(
                    400, "semantic_priorities must map string keys to numeric values"
                )

    parsed_guarantees = None
    if task_guarantees:
        try:
            parsed_guarantees = json.loads(task_guarantees)
        except json.JSONDecodeError:
            raise HTTPException(400, "task_guarantees must be valid JSON")
        if not isinstance(parsed_guarantees, dict):
            raise HTTPException(400, "task_guarantees must be a JSON object")
        if len(parsed_guarantees) > 50:
            raise HTTPException(400, "task_guarantees must have at most 50 entries")
        for k, v in parsed_guarantees.items():
            if not isinstance(k, str) or not isinstance(v, (int, float)):
                raise HTTPException(400, "task_guarantees must map string keys to numeric values")

    # Read file header for MIME detection (first 8KB)
    header = await file.read(8192)
    if len(header) == 0:
        raise HTTPException(400, "Empty file")

    detected_mime = magic.from_buffer(header, mime=True)
    if detected_mime not in ALLOWED_TYPES:
        raise HTTPException(
            400,
            f"Unsupported file type: {detected_mime}. Allowed: {', '.join(sorted(ALLOWED_TYPES))}",
        )

    # Check file size by reading in chunks (avoids loading entire file into memory)
    await file.seek(0)
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    file_size = 0
    while True:
        chunk = await file.read(1024 * 1024)  # 1MB chunks
        if not chunk:
            break
        file_size += len(chunk)
        if file_size > max_bytes:
            raise HTTPException(400, f"File too large. Max: {settings.MAX_UPLOAD_SIZE_MB}MB")

    # Determine media type
    media_type = "image" if detected_mime in ALLOWED_IMAGE_TYPES else "video"
    safe_filename = _sanitize_filename(file.filename or "upload")

    # Generate job ID and S3 key
    job_id = uuid.uuid4()
    s3_key = f"originals/{job_id}/{safe_filename}"

    # Stream directly to S3 (no memory accumulation)
    await file.seek(0)
    await upload_fileobj(file.file, s3_key)

    # Create job record — clean up S3 on DB failure
    try:
        job = Job(
            id=job_id,
            user_id=user.id,
            status="pending",
            media_type=media_type,
            original_filename=safe_filename,
            original_s3_key=s3_key,
            quality_preset=quality_preset,
            use_ai_compression=use_ai_compression,
            priority=priority,
            semantic_priorities=parsed_priorities,
            task_guarantees=parsed_guarantees,
            target_size_bytes=target_size_bytes,
            target_compression_ratio=target_compression_ratio,
            input_size_bytes=file_size,
        )
        db.add(job)
        await db.commit()
    except Exception:
        await delete_file_async(s3_key)
        raise

    # Enqueue compression task
    from app.workers.celery_app import celery_app

    task = celery_app.send_task(
        "app.workers.tasks.compress_media",
        args=[str(job_id)],
        queue="compression",
    )

    # Store celery task ID
    job.celery_task_id = task.id
    await db.commit()

    return JobCreateResponse(job_id=job_id, status="pending")


MAX_BATCH_FILES = 10


@router.post(
    "/upload/batch", response_model=BatchUploadResponse, status_code=status.HTTP_201_CREATED
)
@limiter.limit(settings.RATE_LIMIT_UPLOAD)
async def upload_batch(
    request: Request,
    files: list[UploadFile] = File(...),
    quality_preset: str = Form(default="medium"),
    use_ai_compression: bool = Form(default=True),
    priority: int = Form(default=5),
    semantic_priorities: Optional[str] = Form(default=None),
    task_guarantees: Optional[str] = Form(default=None),
    target_size_bytes: Optional[int] = Form(default=None),
    target_compression_ratio: Optional[float] = Form(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Upload multiple files for semantic compression in a single request."""
    import json

    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(400, f"Maximum {MAX_BATCH_FILES} files per batch")
    if len(files) == 0:
        raise HTTPException(400, "At least one file is required")

    # Validate shared params
    if quality_preset not in ("low", "medium", "high", "max"):
        raise HTTPException(400, "quality_preset must be one of: low, medium, high, max")
    if not 1 <= priority <= 10:
        raise HTTPException(400, "priority must be between 1 and 10")

    if target_size_bytes is not None and target_compression_ratio is not None:
        raise HTTPException(
            400, "Specify only one of target_size_bytes or target_compression_ratio"
        )
    if target_size_bytes is not None and target_size_bytes < 1024:
        raise HTTPException(400, "target_size_bytes must be at least 1024")
    if target_compression_ratio is not None and target_compression_ratio <= 1.0:
        raise HTTPException(400, "target_compression_ratio must be greater than 1.0")

    parsed_priorities = None
    if semantic_priorities:
        try:
            parsed_priorities = json.loads(semantic_priorities)
        except json.JSONDecodeError:
            raise HTTPException(400, "semantic_priorities must be valid JSON")
        if not isinstance(parsed_priorities, dict):
            raise HTTPException(400, "semantic_priorities must be a JSON object")
        if len(parsed_priorities) > 50:
            raise HTTPException(400, "semantic_priorities must have at most 50 entries")
        for k, v in parsed_priorities.items():
            if not isinstance(k, str) or not isinstance(v, (int, float)):
                raise HTTPException(
                    400, "semantic_priorities must map string keys to numeric values"
                )

    parsed_guarantees = None
    if task_guarantees:
        try:
            parsed_guarantees = json.loads(task_guarantees)
        except json.JSONDecodeError:
            raise HTTPException(400, "task_guarantees must be valid JSON")
        if not isinstance(parsed_guarantees, dict):
            raise HTTPException(400, "task_guarantees must be a JSON object")
        if len(parsed_guarantees) > 50:
            raise HTTPException(400, "task_guarantees must have at most 50 entries")
        for k, v in parsed_guarantees.items():
            if not isinstance(k, str) or not isinstance(v, (int, float)):
                raise HTTPException(400, "task_guarantees must map string keys to numeric values")

    created_jobs = []
    uploaded_s3_keys = []

    try:
        for file in files:
            # Read and validate each file
            header = await file.read(8192)
            if len(header) == 0:
                raise HTTPException(400, f"Empty file: {file.filename}")

            detected_mime = magic.from_buffer(header, mime=True)
            if detected_mime not in ALLOWED_TYPES:
                raise HTTPException(
                    400,
                    f"Unsupported file type for {file.filename}: {detected_mime}. "
                    f"Allowed: {', '.join(sorted(ALLOWED_TYPES))}",
                )

            await file.seek(0)
            max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
            file_size = 0
            while True:
                chunk = await file.read(1024 * 1024)  # 1MB chunks
                if not chunk:
                    break
                file_size += len(chunk)
                if file_size > max_bytes:
                    raise HTTPException(
                        400,
                        f"File too large: {file.filename}. Max: {settings.MAX_UPLOAD_SIZE_MB}MB",
                    )

            media_type = "image" if detected_mime in ALLOWED_IMAGE_TYPES else "video"
            safe_filename = _sanitize_filename(file.filename or "upload")

            job_id = uuid.uuid4()
            s3_key = f"originals/{job_id}/{safe_filename}"

            # Stream directly to S3 (no memory accumulation)
            await file.seek(0)
            await upload_fileobj(file.file, s3_key)
            uploaded_s3_keys.append(s3_key)

            job = Job(
                id=job_id,
                user_id=user.id,
                status="pending",
                media_type=media_type,
                original_filename=safe_filename,
                original_s3_key=s3_key,
                quality_preset=quality_preset,
                use_ai_compression=use_ai_compression,
                priority=priority,
                semantic_priorities=parsed_priorities,
                task_guarantees=parsed_guarantees,
                target_size_bytes=target_size_bytes,
                target_compression_ratio=target_compression_ratio,
                input_size_bytes=file_size,
            )
            db.add(job)
            created_jobs.append((job, job_id))

        await db.commit()
    except Exception:
        # Clean up any S3 objects uploaded before the failure
        for key in uploaded_s3_keys:
            try:
                await delete_file_async(key)
            except Exception:
                pass
        raise

    # Dispatch Celery tasks after commit
    from app.workers.celery_app import celery_app

    for job, job_id in created_jobs:
        task = celery_app.send_task(
            "app.workers.tasks.compress_media",
            args=[str(job_id)],
            queue="compression",
        )
        job.celery_task_id = task.id

    await db.commit()

    return BatchUploadResponse(
        jobs=[JobCreateResponse(job_id=j.id, status="pending") for j, _ in created_jobs],
        total=len(created_jobs),
    )


@router.get("/{job_id}", response_model=JobResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_job(
    request: Request,
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get job status and details."""
    result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/{job_id}/download")
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def download_job(
    request: Request,
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a presigned download URL for the compressed file."""
    result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")
    if job.status != "completed" or not job.compressed_s3_key:
        raise HTTPException(400, "Job not completed yet")

    url = generate_presigned_url(job.compressed_s3_key)
    return {"download_url": url}


@router.get("/{job_id}/preview")
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def preview_job(
    request: Request,
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get presigned URLs for both original and compressed files (image preview)."""
    result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")

    preview = {"original_url": generate_presigned_url(job.original_s3_key)}
    if job.compressed_s3_key:
        preview["compressed_url"] = generate_presigned_url(job.compressed_s3_key)
    return preview


@router.get("", response_model=JobListResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def list_jobs(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = None,
    media_type: Optional[str] = None,
    created_after: Optional[str] = None,
    created_before: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List jobs with pagination, filters, and date range."""
    import math
    from datetime import datetime

    query = select(Job).where(Job.user_id == user.id)

    if status_filter:
        query = query.where(Job.status == status_filter)
    if media_type:
        query = query.where(Job.media_type == media_type)
    if created_after:
        try:
            dt = datetime.fromisoformat(created_after)
            query = query.where(Job.created_at >= dt)
        except ValueError:
            raise HTTPException(400, "created_after must be ISO 8601 format")
    if created_before:
        try:
            dt = datetime.fromisoformat(created_before)
            query = query.where(Job.created_at <= dt)
        except ValueError:
            raise HTTPException(400, "created_before must be ISO 8601 format")

    # Count total
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    total_pages = max(1, math.ceil(total / per_page))

    # Paginate
    query = query.order_by(Job.created_at.desc()).offset((page - 1) * per_page).limit(per_page)
    result = await db.execute(query)
    jobs = result.scalars().all()

    return JobListResponse(
        jobs=jobs,
        total=total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_prev=page > 1,
    )


@router.post("/{job_id}/cancel", response_model=JobResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def cancel_job(
    request: Request,
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Cancel a pending or processing job."""
    result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")

    if job.status not in ("pending", "processing"):
        raise HTTPException(400, f"Cannot cancel job with status: {job.status}")

    if job.celery_task_id:
        from app.workers.celery_app import celery_app

        celery_app.control.revoke(job.celery_task_id, terminate=True, signal="SIGTERM")

    job.status = "cancelled"
    await db.commit()
    await db.refresh(job)

    # Dispatch job.cancelled webhooks
    try:
        from app.workers.celery_app import celery_app as _celery

        wh_result = await db.execute(
            select(Webhook).where(
                Webhook.user_id == user.id,
                Webhook.is_active.is_(True),
            )
        )
        for wh in wh_result.scalars().all():
            if "job.cancelled" in (wh.events or []):
                _celery.send_task(
                    "app.workers.tasks.deliver_webhook",
                    args=[str(wh.id), str(job_id), "job.cancelled"],
                )
    except Exception:
        pass  # Webhook dispatch is best-effort

    return job


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def delete_job(
    request: Request,
    job_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Delete a job and its S3 objects."""
    result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Job not found")

    # Cancel if still pending or processing
    if job.status in ("pending", "processing") and job.celery_task_id:
        from app.workers.celery_app import celery_app

        celery_app.control.revoke(job.celery_task_id, terminate=True, signal="SIGTERM")

    # Delete S3 objects
    if job.original_s3_key:
        await delete_file_async(job.original_s3_key)
    if job.compressed_s3_key:
        await delete_file_async(job.compressed_s3_key)

    await db.delete(job)
    await db.commit()


MAX_BATCH_DELETE = 50


@router.post("/batch-delete", response_model=BatchDeleteResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def batch_delete_jobs(
    request: Request,
    body: BatchDeleteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Delete multiple jobs and their S3 objects in a single request."""
    if len(body.job_ids) > MAX_BATCH_DELETE:
        raise HTTPException(400, f"Maximum {MAX_BATCH_DELETE} jobs per batch delete")
    if len(body.job_ids) == 0:
        raise HTTPException(400, "At least one job ID is required")

    deleted = 0
    not_found = 0

    for job_id in body.job_ids:
        result = await db.execute(select(Job).where(Job.id == job_id, Job.user_id == user.id))
        job = result.scalar_one_or_none()
        if not job:
            not_found += 1
            continue

        # Cancel if still running
        if job.status in ("pending", "processing") and job.celery_task_id:
            from app.workers.celery_app import celery_app

            celery_app.control.revoke(job.celery_task_id, terminate=True, signal="SIGTERM")

        # Delete S3 objects
        if job.original_s3_key:
            await delete_file_async(job.original_s3_key)
        if job.compressed_s3_key:
            await delete_file_async(job.compressed_s3_key)

        await db.delete(job)
        deleted += 1

    await db.commit()
    return BatchDeleteResponse(deleted=deleted, not_found=not_found)
