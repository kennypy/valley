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
    time_limit=3600,
    soft_time_limit=3300,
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

        # Compute target size for BCPRA
        target_size = job.target_size_bytes
        if target_size is None and job.target_compression_ratio and job.input_size_bytes:
            target_size = int(job.input_size_bytes / job.target_compression_ratio)

        # Run compression pipeline
        if job.media_type == "image":
            result = _compress_image(
                input_path=input_path,
                output_path=output_path,
                quality_preset=job.quality_preset,
                use_ai=job.use_ai_compression,
                semantic_priorities=job.semantic_priorities,
                task_guarantees=job.task_guarantees,
                target_size_bytes=target_size,
            )
        else:
            result = _compress_video(
                input_path=input_path,
                output_path=output_path,
                quality_preset=job.quality_preset,
                progress_callback=lambda pct: _update_job(session, job_id, progress_pct=pct),
            )

        # Compute results before S3 upload
        elapsed = time.time() - start_time
        output_size = output_path.stat().st_size
        input_size = job.input_size_bytes or input_path.stat().st_size
        ratio = input_size / output_size if output_size > 0 else 0

        # Upload compressed file to S3
        s3_key = f"compressed/{job_id}/output{output_ext}"
        upload_file_sync(output_path, s3_key)

        # Only mark completed after S3 upload succeeds
        job.status = "completed"
        job.compressed_s3_key = s3_key
        job.output_size_bytes = output_size
        job.compression_ratio = round(ratio, 2)
        job.processing_time_sec = round(elapsed, 2)
        job.regions_detected = result.get("regions_detected")
        job.bcpra_metadata = result.get("bcpra_metadata")
        job.progress_pct = 100
        session.commit()

        logger.info(
            f"Job completed: {input_size} -> {output_size} bytes "
            f"(ratio: {ratio:.2f}x, time: {elapsed:.1f}s)",
            extra={"job_id": job_id},
        )

        # Record Prometheus metrics
        try:
            from app.metrics import COMPRESSION_RATIO, JOBS_COMPLETED, PROCESSING_TIME

            JOBS_COMPLETED.labels(media_type=job.media_type).inc()
            COMPRESSION_RATIO.labels(media_type=job.media_type).observe(ratio)
            PROCESSING_TIME.labels(media_type=job.media_type).observe(elapsed)
        except Exception:
            pass  # Metrics are best-effort

        _dispatch_webhooks(session, job_id, "job.completed")

    except Exception as exc:
        logger.exception(f"Job {job_id} failed: {exc}")
        try:
            from app.metrics import JOBS_FAILED

            JOBS_FAILED.inc()
        except Exception:
            pass
        try:
            _update_job(
                session,
                job_id,
                status="failed",
                error_message=str(exc)[:200],
            )
            _dispatch_webhooks(session, job_id, "job.failed")
        except Exception:
            logger.exception("Failed to update job status to failed")

        # Retry if retries remaining, otherwise send to dead letter queue
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=30 * (self.request.retries + 1))
        else:
            # Permanently failed — route to dead letter queue
            celery_app.send_task(
                "app.workers.tasks.handle_dead_letter",
                args=[job_id, str(exc)[:200]],
                queue="dead_letter",
            )

    finally:
        session.close()
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _dispatch_webhooks(session, job_id: str, event_type: str):
    """Find matching webhooks for the job's user and dispatch delivery tasks."""
    from app.models import Job, Webhook

    try:
        job = session.query(Job).filter(Job.id == uuid.UUID(job_id)).one()
        webhooks = (
            session.query(Webhook)
            .filter(
                Webhook.user_id == job.user_id,
                Webhook.is_active.is_(True),
            )
            .all()
        )
        for wh in webhooks:
            if event_type in (wh.events or []):
                celery_app.send_task(
                    "app.workers.tasks.deliver_webhook",
                    args=[str(wh.id), str(job_id), event_type],
                )
    except Exception:
        logger.exception(f"Failed to dispatch webhooks for job {job_id}")


@celery_app.task(
    name="app.workers.tasks.deliver_webhook",
    bind=True,
    max_retries=3,
    acks_late=True,
)
def deliver_webhook(self, webhook_id: str, job_id: str, event_type: str):
    """Deliver a webhook notification to a registered URL."""
    import hashlib
    import hmac
    import json

    from app.models import Job, Webhook
    from app.safe_request import UnsafeURLError, post_pinned

    session = _get_db_session()
    try:
        wh = session.query(Webhook).filter(Webhook.id == uuid.UUID(webhook_id)).one()
        job = session.query(Job).filter(Job.id == uuid.UUID(job_id)).one()

        payload = json.dumps(
            {
                "event": event_type,
                "job_id": str(job.id),
                "status": job.status,
                "media_type": job.media_type,
                "original_filename": job.original_filename,
                "compression_ratio": job.compression_ratio,
                "processing_time_sec": job.processing_time_sec,
                "error_message": job.error_message,
            },
            default=str,
        )

        from app.crypto import decrypt_secret

        signing_key = decrypt_secret(wh.secret)
        signature = hmac.new(signing_key.encode(), payload.encode(), hashlib.sha256).hexdigest()

        # Delivery-time SSRF protection: post_pinned re-validates the URL,
        # pins the connection to the validated IP (defends against DNS
        # rebinding), and refuses to follow redirects.
        try:
            response = post_pinned(
                wh.url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Valley-Signature": signature,
                    "X-Valley-Event": event_type,
                },
                timeout=10,
            )
        except UnsafeURLError as exc:
            logger.warning(f"Webhook URL failed SSRF validation: {wh.url} ({exc})")
            return
        response.raise_for_status()
        logger.info(f"Webhook delivered: {event_type} for job {job_id} to {wh.url}")

        try:
            from app.metrics import WEBHOOK_DELIVERIES

            WEBHOOK_DELIVERIES.labels(status="success").inc()
        except Exception:
            pass

    except Exception as exc:
        logger.warning(f"Webhook delivery failed for {webhook_id}: {exc}")
        try:
            from app.metrics import WEBHOOK_DELIVERIES

            WEBHOOK_DELIVERIES.labels(status="failure").inc()
        except Exception:
            pass
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=5 * (2**self.request.retries))
    finally:
        session.close()


@celery_app.task(
    name="app.workers.tasks.deliver_webhook_test",
    bind=True,
    max_retries=0,
    acks_late=True,
)
def deliver_webhook_test(self, webhook_id: str):
    """Send a test ping to a webhook URL."""
    import hashlib
    import hmac
    import json

    from app.models import Webhook
    from app.safe_request import UnsafeURLError, post_pinned

    session = _get_db_session()
    try:
        wh = session.query(Webhook).filter(Webhook.id == uuid.UUID(webhook_id)).one()

        payload = json.dumps(
            {
                "event": "webhook.test",
                "webhook_id": str(wh.id),
                "message": "This is a test ping from Valley.",
            }
        )

        from app.crypto import decrypt_secret

        signing_key = decrypt_secret(wh.secret)
        signature = hmac.new(signing_key.encode(), payload.encode(), hashlib.sha256).hexdigest()

        # Delivery-time SSRF protection: post_pinned re-validates the URL,
        # pins the connection to the validated IP (defends against DNS
        # rebinding), and refuses to follow redirects.
        try:
            response = post_pinned(
                wh.url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Valley-Signature": signature,
                    "X-Valley-Event": "webhook.test",
                },
                timeout=10,
            )
        except UnsafeURLError as exc:
            logger.warning(f"Test webhook URL failed SSRF validation: {wh.url} ({exc})")
            return
        response.raise_for_status()
        logger.info(f"Test webhook delivered to {wh.url}")

    except Exception as exc:
        logger.warning(f"Test webhook delivery failed for {webhook_id}: {exc}")
    finally:
        session.close()


# Queues to measure: compression and dead_letter are explicitly routed in
# celery_app.task_routes; everything else (webhook deliveries, cleanup)
# lands on Celery's default "celery" queue.
_MONITORED_QUEUES = ("compression", "celery", "dead_letter")


@celery_app.task(name="app.workers.tasks.report_queue_depth")
def report_queue_depth():
    """Periodic task: report Celery queue depth to Prometheus."""
    try:
        import redis as redis_lib

        from app.config import settings
        from app.metrics import CELERY_QUEUE_DEPTH

        r = redis_lib.from_url(settings.REDIS_URL)
        depths = {}
        for queue in _MONITORED_QUEUES:
            depth = r.llen(queue) or 0
            CELERY_QUEUE_DEPTH.labels(queue=queue).set(depth)
            depths[queue] = depth
        return {"depths": depths}
    except Exception:
        logger.debug("Failed to report queue depth", exc_info=True)
        return {"error": "failed"}


@celery_app.task(name="app.workers.tasks.handle_dead_letter")
def handle_dead_letter(job_id: str, error_message: str):
    """Handle permanently failed tasks after all retries exhausted."""
    from app.models import Job

    session = _get_db_session()
    try:
        job = session.query(Job).filter(Job.id == uuid.UUID(job_id)).one()
        if job.status != "failed":
            job.status = "failed"
            job.error_message = f"Permanently failed: {error_message}"[:200]
            session.commit()

        logger.error(
            f"Dead letter: job {job_id} permanently failed after all retries: "
            f"{error_message[:200]}",
            extra={"job_id": job_id},
        )
    except Exception:
        logger.exception(f"Dead letter handler failed for job {job_id}")
    finally:
        session.close()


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
    target_size_bytes: int | None = None,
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
        target_size_bytes=target_size_bytes,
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
            return {"deleted": 0, "bytes_reclaimed": 0}

        deleted = 0
        bytes_reclaimed = 0
        for job in expired:
            bytes_reclaimed += (job.input_size_bytes or 0) + (job.output_size_bytes or 0)
            for s3_key in [job.original_s3_key, job.compressed_s3_key]:
                if s3_key:
                    try:
                        delete_file(s3_key)
                    except Exception as e:
                        logger.warning(f"Failed to delete S3 key {s3_key}: {e}")
            session.delete(job)
            deleted += 1

        session.commit()
        logger.info(f"Cleaned up {deleted} expired jobs, reclaimed {bytes_reclaimed} bytes")
        return {"deleted": deleted, "bytes_reclaimed": bytes_reclaimed}
    except Exception as e:
        session.rollback()
        logger.exception(f"Cleanup failed: {e}")
        return {"deleted": 0, "bytes_reclaimed": 0, "error": str(e)}
    finally:
        session.close()
