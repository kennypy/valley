"""Prometheus metrics for Valley."""

import secrets
import time

from fastapi import Request
from prometheus_client import Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

# --- Counters ---
REQUEST_COUNT = Counter(
    "valley_http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status_code"],
)

JOBS_CREATED = Counter(
    "valley_jobs_created_total",
    "Total compression jobs created",
    ["media_type"],
)

JOBS_COMPLETED = Counter(
    "valley_jobs_completed_total",
    "Total compression jobs completed",
    ["media_type"],
)

JOBS_FAILED = Counter(
    "valley_jobs_failed_total",
    "Total compression jobs failed",
)

WEBHOOK_DELIVERIES = Counter(
    "valley_webhook_deliveries_total",
    "Total webhook delivery attempts",
    ["status"],
)

# --- Gauges ---
CELERY_QUEUE_DEPTH = Gauge(
    "valley_celery_queue_depth",
    "Number of tasks waiting in the Celery queue",
    ["queue"],
)

# --- Histograms ---
REQUEST_LATENCY = Histogram(
    "valley_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "endpoint"],
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
)

COMPRESSION_RATIO = Histogram(
    "valley_compression_ratio",
    "Compression ratio achieved",
    ["media_type"],
    buckets=[1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0, 50.0],
)

PROCESSING_TIME = Histogram(
    "valley_processing_time_seconds",
    "Job processing time in seconds",
    ["media_type"],
    buckets=[0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0],
)

# --- Gauges ---
UPLOAD_SIZE_BYTES = Histogram(
    "valley_upload_size_bytes",
    "Upload file sizes in bytes",
    buckets=[1e4, 1e5, 1e6, 5e6, 1e7, 5e7, 1e8, 5e8],
)


def _normalize_path(path: str) -> str:
    """Collapse UUIDs in paths to {id} for metric labels."""
    import re

    return re.sub(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        "{id}",
        path,
    )


class PrometheusMiddleware(BaseHTTPMiddleware):
    """Middleware that records request count and latency metrics."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)

        method = request.method
        path = _normalize_path(request.url.path)
        start = time.perf_counter()

        response = await call_next(request)

        elapsed = time.perf_counter() - start
        status_code = str(response.status_code)

        REQUEST_COUNT.labels(method=method, endpoint=path, status_code=status_code).inc()
        REQUEST_LATENCY.labels(method=method, endpoint=path).observe(elapsed)

        return response


def metrics_endpoint(request: Request) -> Response:
    """Expose Prometheus metrics at /metrics.

    When ``METRICS_TOKEN`` is set, callers must supply
    ``Authorization: Bearer <token>``.  When empty (development),
    the endpoint is open.
    """
    from app.config import settings

    token = settings.METRICS_TOKEN
    if token:
        auth = request.headers.get("Authorization", "")
        expected = f"Bearer {token}"
        if not secrets.compare_digest(auth.encode(), expected.encode()):
            return Response(
                content="Unauthorized",
                status_code=401,
                media_type="text/plain",
            )

    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
