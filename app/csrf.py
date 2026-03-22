"""CSRF protection for dashboard forms using itsdangerous."""

import secrets

from fastapi import Header, HTTPException, Request
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from app.config import settings

_serializer = URLSafeTimedSerializer(settings.SECRET_KEY, salt="csrf-token")


def generate_csrf_token() -> str:
    """Generate a signed CSRF token."""
    return _serializer.dumps(secrets.token_hex(16))


def validate_csrf_token(token: str, max_age: int = 3600) -> bool:
    """Validate a CSRF token. Returns True if valid and not expired."""
    try:
        _serializer.loads(token, max_age=max_age)
        return True
    except (BadSignature, SignatureExpired):
        return False


async def require_csrf_token(
    request: Request,
    x_csrf_token: str = Header(None, alias="X-CSRF-Token"),
) -> None:
    """FastAPI dependency that validates CSRF token on state-changing requests.

    Only enforced when the request appears to come from a browser (has Referer
    or Origin header matching our host), since API key-authenticated requests
    from external clients don't need CSRF protection.
    """
    origin = request.headers.get("origin", "")
    referer = request.headers.get("referer", "")

    # Only enforce CSRF for browser-originated requests
    is_browser_request = bool(origin or referer)
    if not is_browser_request:
        return

    if not x_csrf_token:
        raise HTTPException(403, "Missing CSRF token")

    if not validate_csrf_token(x_csrf_token):
        raise HTTPException(403, "Invalid or expired CSRF token")
