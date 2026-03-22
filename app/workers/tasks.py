import logging
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _get_db_session():
    from app.database import SyncSessionLocal

    return SyncSessionLocal()


def _update_job(session, job_id: str, **kwargs):
    from app.models import Job

    job = session.query(Job).filter(Job.id == uuid.UUID(job_id)).one()
    for k, v in kwargs.items():
        setattr(job, k, v)
    session.commit()
    return job


@celery_app.task(
    bind=True,
    name="app.workers.tasks.compress_media",
    max_retries=2,
    acks_late=True,
)
def compress_media(self, job_id: str):
    """
    Main compression task. Downloads original from S3, runs the appropriate
    compression pipeline, uploads result, and updates the DB.
    """
    from app.models import Job
    from app.storage import download_file_sync, upload_file_sync

    session = _get_db_session()
    tmp_dir = None

    try:
        # Fetch job
        job = session.query(Job).filter(Job.id == uuid.UUID(job_id)).one()
        job.status = "processing"
        job.progress_pct = 0
        session.commit()

        start_time = time.time()

        # Create temp working directory
        tmp_dir = Path(tempfile.mkdtemp(prefix="valley_"))
        input_path = tmp_dir / job.original_filename
        output_ext = _get_output_extension(job.media_type, job.original_filename)
        output_path = tmp_dir / f"compressed{output_ext}"

        # Download original from S3
        download_file_sync(job.original_s3_key, input_path)

        # Run compression pipeline
        if job.media_type == "image":
            result = _compress_image(
                input_path=input_path,
                output_path=output_path,
                quality_preset=job.quality_preset,
                use_ai=job.use_ai_compression,
                semantic_priorities=job.semantic_priorities,
                task_guarantees=job.task_guarantees,
            )
        else:
            result = _compress_video(
                input_path=input_path,
                output_path=output_path,
                quality_preset=job.quality_preset,
                progress_callback=lambda pct: _update_job(
                    session, job_id, progress_pct=pct
                ),
            )

        # Upload compressed file to S3
        s3_key = f"compressed/{job_id}/output{output_ext}"
        upload_file_sync(output_path, s3_key)

        # Update job with results
        elapsed = time.time() - start_time
        output_size = output_path.stat().st_size
        input_size = job.input_size_bytes or input_path.stat().st_size
        ratio = input_size / output_size if output_size > 0 else 0

        job.status = "completed"
        job.compressed_s3_key = s3_key
        job.output_size_bytes = output_size
        job.compression_ratio = round(ratio, 2)
        job.processing_time_sec = round(elapsed, 2)
        job.regions_detected = result.get("regions_detected")
        job.progress_pct = 100
        session.commit()

        logger.info(
            f"Job completed: {input_size} -> {output_size} bytes "
            f"(ratio: {ratio:.2f}x, time: {elapsed:.1f}s)",
            extra={"job_id": job_id},
        )

    except Exception as exc:
        logger.exception(f"Job {job_id} failed: {exc}")
        try:
            _update_job(
                session,
                job_id,
                status="failed",
                error_message=str(exc)[:1000],
            )
        except Exception:
            logger.exception("Failed to update job status to failed")

        # Retry if retries remaining
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=30 * (self.request.retries + 1))

    finally:
        session.close()
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _get_output_extension(media_type: str, original_filename: str) -> str:
    if media_type == "video":
        return ".mp4"
    # For images, use WebP as the default output format
    return ".webp"


def _compress_image(
    input_path: Path,
    output_path: Path,
    quality_preset: str,
    use_ai: bool,
    semantic_priorities: dict | None,
    task_guarantees: dict | None,
) -> dict:
    """Run the image compression pipeline."""
    from app.compression.image import compress_image

    result = compress_image(
        input_path=input_path,
        output_path=output_path,
        quality_preset=quality_preset,
        use_ai=use_ai,
        semantic_priorities=semantic_priorities,
        task_guarantees=task_guarantees,
    )
    return result


def _compress_video(
    input_path: Path,
    output_path: Path,
    quality_preset: str,
    progress_callback=None,
) -> dict:
    """Run the video compression pipeline."""
    from app.compression.video import compress_video

    result = compress_video(
        input_path=input_path,
        output_path=output_path,
        quality_preset=quality_preset,
        progress_callback=progress_callback,
    )
    return result


@celery_app.task(name="app.workers.tasks.cleanup_expired_jobs")
def cleanup_expired_jobs():
    """Periodic task: delete jobs older than JOB_RETENTION_DAYS."""
    from datetime import datetime, timedelta, timezone

    from app.config import settings
    from app.models import Job
    from app.storage import delete_file

    session = _get_db_session()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.JOB_RETENTION_DAYS)
        expired = session.query(Job).filter(Job.created_at < cutoff).all()

        if not expired:
            logger.info("No expired jobs to clean up")
            return

        deleted = 0
        for job in expired:
            for s3_key in [job.original_s3_key, job.compressed_s3_key]:
                if s3_key:
                    try:
                        delete_file(s3_key)
                    except Exception as e:
                        logger.warning(f"Failed to delete S3 key {s3_key}: {e}")
            session.delete(job)
            deleted += 1

        session.commit()
        logger.info(f"Cleaned up {deleted} expired jobs")
    except Exception as e:
        session.rollback()
        logger.exception(f"Cleanup failed: {e}")
    finally:
        session.close()
