from celery import Celery
from celery.schedules import crontab

from app.config import settings
from app.logging_config import configure_logging

configure_logging()

celery_app = Celery("valley")
celery_app.config_from_object(
    {
        "broker_url": settings.REDIS_URL,
        "result_backend": settings.REDIS_URL,
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "task_routes": {
            "app.workers.tasks.compress_media": {"queue": "compression"},
        },
        "task_acks_late": True,
        "worker_prefetch_multiplier": 1,
        "worker_hijack_root_logger": False,
        # Beat schedule for periodic tasks
        "beat_schedule": {
            "cleanup-expired-jobs": {
                "task": "app.workers.tasks.cleanup_expired_jobs",
                "schedule": crontab(hour=2, minute=0),  # Daily at 2 AM
            },
            "report-queue-depth": {
                "task": "app.workers.tasks.report_queue_depth",
                "schedule": 30.0,  # Every 30 seconds
            },
        },
    }
)

# Auto-discover tasks
celery_app.autodiscover_tasks(["app.workers"])
