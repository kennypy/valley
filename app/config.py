import logging
import warnings

from pydantic_settings import BaseSettings

_INSECURE_SECRET = "change-me-in-production"


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://valley:valley@localhost:5432/valley"
    DATABASE_URL_SYNC: str = "postgresql+psycopg2://valley:valley@localhost:5432/valley"
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 3600

    # Redis
    REDIS_URL: str = "redis://:valley@localhost:6379/0"

    # S3 / MinIO
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "valley-media"

    # App
    ENVIRONMENT: str = "development"
    MAX_UPLOAD_SIZE_MB: int = 500
    SECRET_KEY: str = _INSECURE_SECRET
    JOB_RETENTION_DAYS: int = 30
    ALLOWED_ORIGINS: list[str] = ["http://localhost:8000"]

    # AI Models
    YOLO_MODEL: str = "yolov8x.pt"
    SAM_MODEL: str = "sam_b.pt"
    COMPRESSAI_MODEL: str = "cheng2020-anchor"
    COMPRESSAI_QUALITY: int = 3

    # Rate limiting
    RATE_LIMIT_DEFAULT: str = "100/minute"
    RATE_LIMIT_UPLOAD: str = "10/minute"

    # Security
    PRESIGNED_URL_EXPIRY: int = 3600  # seconds
    MAX_IMAGE_PIXELS: int = 178_000_000  # Pillow decompression bomb limit
    MAX_VIDEO_DURATION_SEC: int = 3600  # 1 hour
    MAX_VIDEO_RESOLUTION: int = 7680  # 8K width

    # JWT
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    JWT_ALGORITHM: str = "HS256"

    # BCPRA (Budget-Constrained Perceptual Rate Allocation)
    BCPRA_PROBE_LEVELS: int = 6
    BCPRA_MAX_ITERATIONS: int = 20
    BCPRA_TOLERANCE: float = 0.05
    BCPRA_MAX_REGIONS: int = 50
    BCPRA_DISTORTION_SSIM_WEIGHT: float = 1.0
    BCPRA_POST_COMPRESSION_ADJUST: bool = True

    # Database SSL (set to "require" in production)
    DB_SSLMODE: str = ""

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()

if settings.SECRET_KEY == _INSECURE_SECRET:
    if settings.ENVIRONMENT != "development":
        raise RuntimeError(
            "SECRET_KEY is set to the insecure default. "
            "Set the SECRET_KEY environment variable before deploying to production, "
            "or set ENVIRONMENT=development to suppress this error."
        )
    warnings.warn(
        "SECRET_KEY is set to the insecure default. "
        "Set the SECRET_KEY environment variable before deploying to production.",
        stacklevel=1,
    )
    logging.getLogger(__name__).warning(
        "SECURITY: SECRET_KEY is using the insecure default value. "
        "Set SECRET_KEY in your .env file or environment."
    )

if settings.ENVIRONMENT != "development" and not settings.DB_SSLMODE:
    logging.getLogger(__name__).warning(
        "SECURITY: DB_SSLMODE is not set. Use DB_SSLMODE=require in production "
        "to encrypt database connections."
    )
