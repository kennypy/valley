import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import ApiKey, RefreshToken, User

# API keys are formatted as "valley_{token}" — prefix is chars 7:15
_KEY_PREFIX_START = 7
_KEY_PREFIX_LEN = 8

# Dummy hash for constant-time comparison when user is not found
_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt()).decode()


def _extract_prefix(raw_key: str) -> str:
    """Extract the lookup prefix from a raw API key."""
    return raw_key[_KEY_PREFIX_START : _KEY_PREFIX_START + _KEY_PREFIX_LEN]


def hash_api_key(key: str) -> str:
    return bcrypt.hashpw(key.encode(), bcrypt.gensalt()).decode()


def verify_api_key(key: str, key_hash: str) -> bool:
    return bcrypt.checkpw(key.encode(), key_hash.encode())


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def generate_api_key() -> str:
    return f"valley_{secrets.token_urlsafe(32)}"


# ---------------------------------------------------------------------------
# JWT helpers
# ---------------------------------------------------------------------------


def create_access_token(user_id: uuid.UUID) -> str:
    """Create a signed JWT access token."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES),
        "type": "access",
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Decode and validate a JWT access token. Raises on invalid/expired."""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token has expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")

    if payload.get("type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token type")
    return payload


def create_refresh_token_value() -> str:
    """Generate a cryptographically secure refresh token string."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """Hash a refresh token with SHA-256 for fast DB lookup."""
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Dual-auth dependency: JWT Bearer OR X-API-Key
# ---------------------------------------------------------------------------


async def _authenticate_via_jwt(token: str, request: Request, db: AsyncSession) -> Optional[User]:
    """Try to authenticate using a JWT access token. Returns User or None."""
    payload = decode_access_token(token)
    user_id = payload.get("sub")
    if not user_id:
        return None

    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        return None

    result = await db.execute(select(User).where(User.id == uid))
    user = result.scalar_one_or_none()
    if user:
        request.state.auth_method = "jwt"
        request.state.api_key_rate_limit = None  # use default rate limit
        request.state.jwt_user_id = str(user.id)
    return user


async def _authenticate_via_api_key(
    api_key: str, request: Request, db: AsyncSession
) -> Optional[User]:
    """Try to authenticate using an API key. Returns User or None."""
    prefix = (
        _extract_prefix(api_key) if len(api_key) > _KEY_PREFIX_START + _KEY_PREFIX_LEN else None
    )

    if prefix:
        result = await db.execute(
            select(ApiKey).where(
                ApiKey.key_prefix == prefix,
                ApiKey.is_active.is_(True),
            )
        )
        candidates = result.scalars().all()

        for ak in candidates:
            if verify_api_key(api_key, ak.key_hash):
                request.state.api_key_rate_limit = ak.rate_limit_per_min
                request.state.auth_method = "api_key"
                user_result = await db.execute(select(User).where(User.id == ak.user_id))
                user = user_result.scalar_one_or_none()
                if user:
                    return user

    # Fallback: check legacy keys that have no prefix stored.
    # Limit scan to prevent DoS via O(n) bcrypt comparisons.
    _MAX_LEGACY_KEY_SCAN = 10
    result = await db.execute(
        select(ApiKey)
        .where(
            ApiKey.key_prefix.is_(None),
            ApiKey.is_active.is_(True),
        )
        .limit(_MAX_LEGACY_KEY_SCAN)
    )
    legacy_keys = result.scalars().all()

    for ak in legacy_keys:
        if verify_api_key(api_key, ak.key_hash):
            request.state.api_key_rate_limit = ak.rate_limit_per_min
            request.state.auth_method = "api_key"
            user_result = await db.execute(select(User).where(User.id == ak.user_id))
            user = user_result.scalar_one_or_none()
            if user:
                return user

    return None


async def get_current_user(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate via JWT Bearer token or API key and return the associated user.

    Tries Authorization: Bearer <jwt> first, then falls back to X-API-Key.
    """
    # 1. Try JWT Bearer
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:]
        user = await _authenticate_via_jwt(token, request, db)
        if user:
            return user
        # decode_access_token raises HTTPException on invalid tokens,
        # so reaching here means the user_id in the token didn't match a user
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")

    # 2. Try API key
    if x_api_key:
        user = await _authenticate_via_api_key(x_api_key, request, db)
        if user:
            return user
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or inactive API key")

    # 3. Try cookie-based JWT
    access_cookie = request.cookies.get("valley_access")
    if access_cookie:
        user = await _authenticate_via_jwt(access_cookie, request, db)
        if user:
            request.state.auth_method = "cookie"
            return user
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired session")

    # 4. Neither provided
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing authentication: provide Authorization Bearer token or X-API-Key header",
    )


async def create_user(
    email: str,
    password: str,
    db: AsyncSession,
    is_admin: bool = False,
    account_type: str = "personal",
) -> User:
    """Create a new user with hashed password."""
    user = User(
        id=uuid.uuid4(),
        email=email,
        password_hash=hash_password(password),
        is_admin=is_admin,
        account_type=account_type,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def create_api_key_for_user(
    user_id: uuid.UUID, name: str, db: AsyncSession
) -> tuple[ApiKey, str]:
    """Create an API key for a user. Returns (ApiKey model, raw key string)."""
    raw_key = generate_api_key()
    api_key = ApiKey(
        id=uuid.uuid4(),
        user_id=user_id,
        key_hash=hash_api_key(raw_key),
        key_prefix=_extract_prefix(raw_key),
        name=name,
    )
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)
    return api_key, raw_key


async def create_refresh_token_for_user(
    user_id: uuid.UUID, db: AsyncSession
) -> tuple[RefreshToken, str]:
    """Create a refresh token for a user. Returns (model, raw token string)."""
    raw_token = create_refresh_token_value()
    token = RefreshToken(
        id=uuid.uuid4(),
        user_id=user_id,
        token_hash=hash_refresh_token(raw_token),
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(token)
    await db.commit()
    await db.refresh(token)
    return token, raw_token
