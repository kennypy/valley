import secrets
import uuid
from datetime import datetime

import bcrypt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import ApiKey, User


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


async def get_current_user(
    x_api_key: str = Header(..., alias="X-API-Key"),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate via API key and return the associated user."""
    # Fetch all active keys and check against provided key
    result = await db.execute(select(ApiKey).where(ApiKey.is_active.is_(True)))
    api_keys = result.scalars().all()

    for ak in api_keys:
        if verify_api_key(x_api_key, ak.key_hash):
            # Load the user
            user_result = await db.execute(select(User).where(User.id == ak.user_id))
            user = user_result.scalar_one_or_none()
            if user:
                return user

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or inactive API key",
    )


async def create_user(email: str, password: str, db: AsyncSession, is_admin: bool = False) -> User:
    """Create a new user with hashed password."""
    user = User(
        id=uuid.uuid4(),
        email=email,
        password_hash=hash_password(password),
        is_admin=is_admin,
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
        name=name,
    )
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)
    return api_key, raw_key
