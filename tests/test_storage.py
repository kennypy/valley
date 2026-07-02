"""Tests for S3/MinIO storage module."""

from unittest.mock import MagicMock, patch

from app.config import settings


class TestStorageClient:
    @patch("app.storage.boto3")
    def test_get_client_uses_settings(self, mock_boto3):
        from app.storage import _get_client

        _get_client()
        mock_boto3.client.assert_called_once_with(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
        )

    @patch("app.storage._get_client")
    def test_upload_sync_skips_sse_in_dev(self, mock_get_client):
        from app.storage import _upload_sync

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        _upload_sync("/tmp/test.jpg", "originals/123/test.jpg")

        mock_client.upload_file.assert_called_once_with(
            "/tmp/test.jpg",
            settings.S3_BUCKET,
            "originals/123/test.jpg",
            ExtraArgs={},
        )

    @patch("app.storage.settings")
    @patch("app.storage._get_client")
    def test_upload_sync_uses_sse_in_production(self, mock_get_client, mock_settings):
        from app.storage import _upload_sync

        mock_settings.ENVIRONMENT = "production"
        mock_settings.S3_BUCKET = settings.S3_BUCKET
        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        _upload_sync("/tmp/test.jpg", "originals/123/test.jpg")

        mock_client.upload_file.assert_called_once_with(
            "/tmp/test.jpg",
            mock_settings.S3_BUCKET,
            "originals/123/test.jpg",
            ExtraArgs={"ServerSideEncryption": "AES256"},
        )

    @patch("app.storage._get_client")
    def test_upload_fileobj_skips_sse_in_dev(self, mock_get_client):
        from io import BytesIO

        from app.storage import _upload_fileobj_sync

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        fileobj = BytesIO(b"test data")
        _upload_fileobj_sync(fileobj, "originals/123/test.jpg")

        mock_client.upload_fileobj.assert_called_once()
        call_args = mock_client.upload_fileobj.call_args
        assert call_args[1]["ExtraArgs"] == {}

    @patch("app.storage.settings")
    @patch("app.storage._get_client")
    def test_upload_fileobj_uses_sse_in_production(self, mock_get_client, mock_settings):
        from io import BytesIO

        from app.storage import _upload_fileobj_sync

        mock_settings.ENVIRONMENT = "production"
        mock_settings.S3_BUCKET = settings.S3_BUCKET
        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        fileobj = BytesIO(b"test data")
        _upload_fileobj_sync(fileobj, "originals/123/test.jpg")

        mock_client.upload_fileobj.assert_called_once()
        call_args = mock_client.upload_fileobj.call_args
        assert call_args[1]["ExtraArgs"] == {"ServerSideEncryption": "AES256"}

    @patch("app.storage._get_client")
    def test_download_sync(self, mock_get_client):
        from app.storage import _download_sync

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        _download_sync("originals/123/test.jpg", "/tmp/test.jpg")

        mock_client.download_file.assert_called_once_with(
            settings.S3_BUCKET, "originals/123/test.jpg", "/tmp/test.jpg"
        )

    @patch("app.storage._get_presign_client")
    def test_generate_presigned_url(self, mock_get_client):
        from app.storage import generate_presigned_url

        mock_client = MagicMock()
        mock_client.generate_presigned_url.return_value = "https://minio/signed-url"
        mock_get_client.return_value = mock_client

        url = generate_presigned_url("compressed/123/output.webp", expires_in=1800)

        assert url == "https://minio/signed-url"
        mock_client.generate_presigned_url.assert_called_once_with(
            "get_object",
            Params={"Bucket": settings.S3_BUCKET, "Key": "compressed/123/output.webp"},
            ExpiresIn=1800,
        )

    @patch("app.storage._get_presign_client")
    def test_generate_presigned_url_default_expiry(self, mock_get_client):
        from app.storage import generate_presigned_url

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        generate_presigned_url("test/key")

        call_args = mock_client.generate_presigned_url.call_args
        assert call_args[1]["ExpiresIn"] == settings.PRESIGNED_URL_EXPIRY

    @patch("app.storage.boto3")
    def test_presign_client_uses_public_endpoint_when_set(self, mock_boto3):
        from app.storage import _get_presign_client

        with patch.object(settings, "S3_PUBLIC_ENDPOINT_URL", "https://public.example"):
            _get_presign_client()

        assert mock_boto3.client.call_args[1]["endpoint_url"] == "https://public.example"

    @patch("app.storage.boto3")
    def test_presign_client_falls_back_to_internal_endpoint(self, mock_boto3):
        from app.storage import _get_presign_client

        with patch.object(settings, "S3_PUBLIC_ENDPOINT_URL", ""):
            _get_presign_client()

        assert mock_boto3.client.call_args[1]["endpoint_url"] == settings.S3_ENDPOINT_URL

    @patch("app.storage._get_client")
    def test_delete_file(self, mock_get_client):
        from app.storage import delete_file

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        delete_file("originals/123/test.jpg")

        mock_client.delete_object.assert_called_once_with(
            Bucket=settings.S3_BUCKET, Key="originals/123/test.jpg"
        )

    @patch("app.storage._get_client")
    def test_ensure_bucket_creates_when_missing(self, mock_get_client):
        from botocore.exceptions import ClientError

        from app.storage import _ensure_bucket_sync

        mock_client = MagicMock()
        mock_client.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadBucket")
        mock_get_client.return_value = mock_client

        _ensure_bucket_sync()

        mock_client.create_bucket.assert_called_once_with(Bucket=settings.S3_BUCKET)
        mock_client.put_bucket_encryption.assert_called_once()

    @patch("app.storage._get_client")
    def test_ensure_bucket_skips_when_exists(self, mock_get_client):
        from app.storage import _ensure_bucket_sync

        mock_client = MagicMock()
        mock_get_client.return_value = mock_client

        _ensure_bucket_sync()

        mock_client.create_bucket.assert_not_called()
        # Still sets encryption config
        mock_client.put_bucket_encryption.assert_called_once()
