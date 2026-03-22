from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings


def _get_rate_limit_key(request: Request) -> str:
    """Use a hash of the full API key as rate limit key (per-key bucket), fall back to IP."""
    import hashlib

    api_key = request.headers.get("X-API-Key", "")
    if api_key and len(api_key) > 15:
        key_hash = hashlib.sha256(api_key.encode()).hexdigest()[:16]
        return f"apikey:{key_hash}"
    return get_remote_address(request)


limiter = Limiter(
    key_func=_get_rate_limit_key,
    storage_uri=settings.REDIS_URL,
    default_limits=[settings.RATE_LIMIT_DEFAULT],
)


def dynamic_rate_limit(request: Request) -> str:
    """Return per-key rate limit if available, otherwise the default."""
    limit = getattr(request.state, "api_key_rate_limit", None)
    if limit:
        return f"{limit}/minute"
    return settings.RATE_LIMIT_DEFAULT
