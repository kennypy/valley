import asyncio
from pathlib import Path

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.config import settings


def _upload_extra_args() -> dict:
    """Return ExtraArgs for S3 uploads. Skip SSE in development (MinIO)."""
    if settings.ENVIRONMENT == "development":
        return {}
    return {"ServerSideEncryption": "AES256"}


def _get_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
    )


async def ensure_bucket():
    """Create the media bucket if it doesn't exist. Enable default encryption."""
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _ensure_bucket_sync)


def _ensure_bucket_sync():
    client = _get_client()
    try:
        client.head_bucket(Bucket=settings.S3_BUCKET)
    except ClientError:
        client.create_bucket(Bucket=settings.S3_BUCKET)
    # Enable server-side encryption (AES-256)
    try:
        client.put_bucket_encryption(
            Bucket=settings.S3_BUCKET,
            ServerSideEncryptionConfiguration={
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
            },
        )
    except ClientError:
        pass  # MinIO may not support all encryption config calls


async def upload_file(file_path: Path, s3_key: str) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _upload_sync, str(file_path), s3_key)


def _upload_sync(file_path: str, s3_key: str):
    client = _get_client()
    client.upload_file(
        file_path,
        settings.S3_BUCKET,
        s3_key,
        ExtraArgs=_upload_extra_args(),
    )


async def upload_fileobj(fileobj, s3_key: str) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _upload_fileobj_sync, fileobj, s3_key)


def _upload_fileobj_sync(fileobj, s3_key: str):
    client = _get_client()
    client.upload_fileobj(
        fileobj,
        settings.S3_BUCKET,
        s3_key,
        ExtraArgs=_upload_extra_args(),
    )


async def download_file(s3_key: str, local_path: Path) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _download_sync, s3_key, str(local_path))


def _download_sync(s3_key: str, local_path: str):
    client = _get_client()
    client.download_file(settings.S3_BUCKET, s3_key, local_path)


def download_file_sync(s3_key: str, local_path: Path) -> None:
    _download_sync(s3_key, str(local_path))


def upload_file_sync(file_path: Path, s3_key: str) -> None:
    _upload_sync(str(file_path), s3_key)


def _get_presign_client():
    """Client for generating presigned URLs.

    Signs against S3_PUBLIC_ENDPOINT_URL when set, so the URL works from the
    user's browser (SigV4 signs the Host header — the URL is only valid for
    the endpoint it was signed against). Path-style addressing guarantees the
    /<bucket>/<key> URL shape that the nginx MinIO route expects.
    """
    return boto3.client(
        "s3",
        endpoint_url=settings.S3_PUBLIC_ENDPOINT_URL or settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def generate_presigned_url(s3_key: str, expires_in: int | None = None) -> str:
    if expires_in is None:
        expires_in = settings.PRESIGNED_URL_EXPIRY
    client = _get_presign_client()
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": settings.S3_BUCKET, "Key": s3_key},
        ExpiresIn=expires_in,
    )


def delete_file(s3_key: str) -> None:
    client = _get_client()
    client.delete_object(Bucket=settings.S3_BUCKET, Key=s3_key)


async def delete_file_async(s3_key: str) -> None:
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, delete_file, s3_key)
