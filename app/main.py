import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from starlette.responses import Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.rate_limit import limiter


def _sanitize_csp_origin(url: str) -> str:
    """Validate and extract a safe origin for CSP directives."""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{parsed.hostname}{port}"
    return ""


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        import secrets

        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        s3_origin = _sanitize_csp_origin(settings.S3_ENDPOINT_URL)
        s3_img = f" {s3_origin}" if s3_origin else ""
        s3_media = f" {s3_origin}" if s3_origin else ""

        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            f"img-src 'self' blob:{s3_img}; "
            f"media-src 'self'{s3_media}; "
            "connect-src 'self'"
        )
        return response


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Add a unique request ID to each request for structured logging."""

    async def dispatch(self, request: Request, call_next):
        from app.logging_config import request_id_ctx

        request_id = str(uuid.uuid4())
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            request_id_ctx.reset(token)


async def _run_startup_checks() -> None:
    """Verify connectivity to Postgres, Redis, and S3 before accepting traffic."""
    import logging

    import sqlalchemy

    logger = logging.getLogger(__name__)

    # 1. Database connectivity
    try:
        from app.database import async_engine

        async with async_engine.connect() as conn:
            await conn.execute(sqlalchemy.text("SELECT 1"))
        logger.info("Startup check: PostgreSQL connection OK")
    except Exception as e:
        logger.error(f"Startup check: PostgreSQL connection FAILED: {e}")
        raise RuntimeError(f"Cannot connect to PostgreSQL: {e}") from e

    # 2. Redis connectivity
    try:
        import redis as redis_lib

        r = redis_lib.from_url(settings.REDIS_URL, socket_connect_timeout=5)
        r.ping()
        r.close()
        logger.info("Startup check: Redis connection OK")
    except Exception as e:
        logger.error(f"Startup check: Redis connection FAILED: {e}")
        raise RuntimeError(f"Cannot connect to Redis: {e}") from e

    # 3. S3 bucket
    from app.storage import ensure_bucket

    await ensure_bucket()
    logger.info("Startup check: S3 bucket OK")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _run_startup_checks()
    yield


def create_app() -> FastAPI:
    # Initialize structured logging (JSON in production)
    from app.logging_config import configure_logging

    configure_logging(json_format=settings.ENVIRONMENT != "development")

    app = FastAPI(
        title="Valley",
        description="Semantic compression service for images and video",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Rate limiting
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    # Request ID
    app.add_middleware(RequestIdMiddleware)

    # Security headers
    app.add_middleware(SecurityHeadersMiddleware)

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-API-Key", "X-CSRF-Token", "Authorization"],
    )

    # Prometheus metrics
    from app.metrics import PrometheusMiddleware, metrics_endpoint

    app.add_middleware(PrometheusMiddleware)
    app.add_route("/metrics", metrics_endpoint)

    # Routes
    from app.api.router import api_router
    from app.dashboard.views import dashboard_router

    app.include_router(api_router, prefix="/api")
    app.include_router(dashboard_router)

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "service": "valley"}

    @app.get("/health/worker")
    async def worker_health():
        """Check if Celery workers are responsive."""
        import json as _json

        try:
            from app.workers.celery_app import celery_app

            result = celery_app.control.ping(timeout=2)
            if result:
                return {"status": "ok", "workers": len(result)}
            return Response(
                content=_json.dumps({"status": "unhealthy", "detail": "No workers responded"}),
                status_code=503,
                media_type="application/json",
            )
        except Exception as e:
            return Response(
                content=_json.dumps({"status": "unhealthy", "detail": str(e)[:200]}),
                status_code=503,
                media_type="application/json",
            )

    return app


app = create_app()
