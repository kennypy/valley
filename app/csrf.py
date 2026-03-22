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

    Skips CSRF validation for programmatic API clients that authenticate via
    X-API-Key header, since those requests are not vulnerable to CSRF.
    All other requests (including browser requests that omit Origin/Referer)
    must provide a valid CSRF token.
    """
    # API key-authenticated requests are immune to CSRF — the browser
    # cannot set custom headers in cross-origin form submissions.
    if request.headers.get("X-API-Key"):
        return

    # JWT Bearer-authenticated requests are also immune to CSRF — the browser
    # cannot attach an Authorization header in cross-origin form submissions.
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return

    if not x_csrf_token:
        raise HTTPException(403, "Missing CSRF token")

    if not validate_csrf_token(x_csrf_token):
        raise HTTPException(403, "Invalid or expired CSRF token")
