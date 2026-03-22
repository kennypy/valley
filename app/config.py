from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://valley:valley@localhost:5432/valley"
    DATABASE_URL_SYNC: str = "postgresql+psycopg2://valley:valley@localhost:5432/valley"

    # Redis
    REDIS_URL: str = "redis://:valley@localhost:6379/0"

    # S3 / MinIO
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "valley-media"

    # App
    MAX_UPLOAD_SIZE_MB: int = 500
    SECRET_KEY: str = "change-me-in-production"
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

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
