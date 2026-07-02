from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


# libpq sslmode values accepted by both psycopg2 (sslmode=) and asyncpg
# (ssl=, parsed via asyncpg's SSLMode since 0.25).
_VALID_SSLMODES = ("disable", "allow", "prefer", "require", "verify-ca", "verify-full")


def _validated_sslmode() -> str:
    """Return DB_SSLMODE, failing fast at import if it's not a valid mode."""
    sslmode = settings.DB_SSLMODE
    if sslmode and sslmode not in _VALID_SSLMODES:
        raise RuntimeError(
            f"Invalid DB_SSLMODE {sslmode!r}. Must be one of: {', '.join(_VALID_SSLMODES)}"
        )
    return sslmode


def _connect_args() -> dict:
    """Build SSL connect_args for asyncpg if DB_SSLMODE is set."""
    sslmode = _validated_sslmode()
    if sslmode:
        return {"ssl": sslmode}
    return {}


def _sync_connect_args() -> dict:
    """Build SSL connect_args for psycopg2 if DB_SSLMODE is set."""
    sslmode = _validated_sslmode()
    if sslmode:
        return {"sslmode": sslmode}
    return {}


# Async engine for FastAPI
async_engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_pre_ping=True,
    pool_recycle=settings.DB_POOL_RECYCLE,
    connect_args=_connect_args(),
)
AsyncSessionLocal = async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)

# Sync engine for Celery workers
sync_engine = create_engine(
    settings.DATABASE_URL_SYNC,
    echo=False,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_pre_ping=True,
    pool_recycle=settings.DB_POOL_RECYCLE,
    connect_args=_sync_connect_args(),
)
SyncSessionLocal = sessionmaker(sync_engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session


def get_sync_db():
    session = SyncSessionLocal()
    try:
        yield session
    finally:
        session.close()
