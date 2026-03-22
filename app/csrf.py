"""CSRF protection for dashboard forms using itsdangerous."""

import secrets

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
