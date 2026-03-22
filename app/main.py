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


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'"
        )
        return response


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Add a unique request ID to each request for structured logging."""

    async def dispatch(self, request: Request, call_next):
        request_id = str(uuid.uuid4())[:8]
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: ensure S3 bucket exists
    from app.storage import ensure_bucket

    await ensure_bucket()
    yield


def create_app() -> FastAPI:
    # Initialize structured logging
    from app.logging_config import configure_logging

    configure_logging()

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
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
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
        try:
            from app.workers.celery_app import celery_app

            result = celery_app.control.ping(timeout=2)
            if result:
                return {"status": "ok", "workers": len(result)}
            return Response(
                content='{"status": "unhealthy", "detail": "No workers responded"}',
                status_code=503,
                media_type="application/json",
            )
        except Exception as e:
            return Response(
                content=f'{{"status": "unhealthy", "detail": "{str(e)[:200]}"}}',
                status_code=503,
                media_type="application/json",
            )

    return app


app = create_app()
