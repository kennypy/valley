import ipaddress
import secrets
import socket
import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.config import settings
from app.crypto import encrypt_secret
from app.csrf import require_csrf_token
from app.database import get_db
from app.models import User, Webhook
from app.rate_limit import limiter
from app.schemas import WebhookCreate, WebhookCreateResponse, WebhookListResponse

VALID_EVENTS = {"job.completed", "job.failed", "job.cancelled"}

_MAX_WEBHOOK_URL_LEN = 2048

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def validate_webhook_url(url: str) -> None:
    """Validate webhook URL to prevent SSRF attacks.

    Rejects private/loopback IPs, non-HTTP(S) schemes, and overly long URLs.
    """
    if len(url) > _MAX_WEBHOOK_URL_LEN:
        raise HTTPException(400, f"Webhook URL too long (max {_MAX_WEBHOOK_URL_LEN} chars)")

    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(400, "Webhook URL must use http or https scheme")

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(400, "Webhook URL must have a valid hostname")

    try:
        resolved = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror:
        raise HTTPException(400, f"Cannot resolve webhook hostname: {hostname}")

    for family, _, _, _, sockaddr in resolved:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(
                400,
                "Webhook URL must not point to a private, loopback, or reserved IP address",
            )


@router.post("", response_model=WebhookCreateResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def create_webhook(
    request: Request,
    body: WebhookCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Register a webhook to receive job event notifications."""
    invalid = set(body.events) - VALID_EVENTS
    if invalid:
        raise HTTPException(
            400,
            f"Invalid event types: {', '.join(sorted(invalid))}. Valid: {', '.join(sorted(VALID_EVENTS))}",
        )

    if not body.events:
        raise HTTPException(400, "At least one event type is required")

    validate_webhook_url(body.url)

    # System-generate a cryptographically strong secret
    raw_secret = secrets.token_urlsafe(32)

    webhook = Webhook(
        id=uuid.uuid4(),
        user_id=user.id,
        url=body.url,
        events=body.events,
        secret=encrypt_secret(raw_secret),
    )
    db.add(webhook)
    await db.commit()
    await db.refresh(webhook)

    return WebhookCreateResponse(
        id=webhook.id,
        url=webhook.url,
        events=webhook.events,
        is_active=webhook.is_active,
        created_at=webhook.created_at,
        secret=raw_secret,
    )


@router.get("", response_model=WebhookListResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def list_webhooks(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all webhooks for the authenticated user."""
    result = await db.execute(
        select(Webhook).where(Webhook.user_id == user.id).order_by(Webhook.created_at.desc())
    )
    webhooks = result.scalars().all()

    count_result = await db.execute(
        select(func.count()).select_from(Webhook).where(Webhook.user_id == user.id)
    )
    total = count_result.scalar() or 0

    return WebhookListResponse(webhooks=webhooks, total=total)


@router.delete("/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def delete_webhook(
    request: Request,
    webhook_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Delete a webhook."""
    result = await db.execute(
        select(Webhook).where(Webhook.id == webhook_id, Webhook.user_id == user.id)
    )
    webhook = result.scalar_one_or_none()
    if not webhook:
        raise HTTPException(404, "Webhook not found")

    await db.delete(webhook)
    await db.commit()


@router.post("/{webhook_id}/test", status_code=status.HTTP_200_OK)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def test_webhook(
    request: Request,
    webhook_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _csrf: None = Depends(require_csrf_token),
):
    """Send a test ping to a webhook URL."""
    result = await db.execute(
        select(Webhook).where(Webhook.id == webhook_id, Webhook.user_id == user.id)
    )
    webhook = result.scalar_one_or_none()
    if not webhook:
        raise HTTPException(404, "Webhook not found")

    from app.workers.celery_app import celery_app

    celery_app.send_task(
        "app.workers.tasks.deliver_webhook_test",
        args=[str(webhook.id)],
    )
    return {"status": "test_sent", "webhook_id": str(webhook_id)}
