from celery import Celery

from app.config import settings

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
    }
)

# Auto-discover tasks
celery_app.autodiscover_tasks(["app.workers"])
