"""
Integration tests: end-to-end flows through the API.

These mock S3 and DB at the boundaries but exercise the full request lifecycle.
Run with: pytest tests/test_integration.py -v
Skip with: pytest -m "not integration"
"""

import io
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models import Job


@pytest.fixture
def mock_db_session():
    """Create a mock async DB session."""
    session = AsyncMock()
    return session


@pytest.fixture
def sample_job(mock_user):
    """Create a sample job object."""
    now = datetime.now(timezone.utc)
    job = Job(
        id=uuid.uuid4(),
        user_id=mock_user.id,
        status="completed",
        media_type="image",
        original_filename="test.jpg",
        original_s3_key="originals/test-id/test.jpg",
        compressed_s3_key="compressed/test-id/output.webp",
        quality_preset="medium",
        use_ai_compression=True,
        priority=5,
        input_size_bytes=2_400_000,
        output_size_bytes=420_000,
        compression_ratio=5.71,
        processing_time_sec=3.2,
        regions_detected={"person": 1},
        progress_pct=100,
        created_at=now,
        updated_at=now,
    )
    return job


@pytest.mark.integration
class TestUploadFlow:
    def test_upload_valid_jpeg(self, client):
        """Upload a valid JPEG → job should be created."""
        # Create a minimal valid JPEG (starts with FF D8 FF)
        jpeg_header = bytes(
            [
                0xFF,
                0xD8,
                0xFF,
                0xE0,
                0x00,
                0x10,
                0x4A,
                0x46,
                0x49,
                0x46,
                0x00,
                0x01,
                0x01,
                0x00,
                0x00,
                0x01,
                0x00,
                0x01,
                0x00,
                0x00,
            ]
        )
        fake_jpeg = jpeg_header + b"\x00" * 200

        with patch("app.api.jobs.upload_fileobj", new_callable=AsyncMock) as mock_upload:
            with patch("app.api.jobs.get_db"):
                mock_session = AsyncMock()
                mock_session.commit = AsyncMock()

                async def override_db():
                    yield mock_session

                from app.database import get_db as orig_get_db

                client.app.dependency_overrides[orig_get_db] = override_db

                with patch("app.workers.celery_app.celery_app.send_task") as mock_task:
                    mock_task.return_value = MagicMock(id="celery-task-123")

                    response = client.post(
                        "/api/jobs/upload",
                        files={"file": ("photo.jpg", io.BytesIO(fake_jpeg), "image/jpeg")},
                        data={"quality_preset": "medium"},
                    )

                assert response.status_code == 201
                data = response.json()
                assert "job_id" in data
                assert data["status"] == "pending"

                # Verify S3 upload was called
                mock_upload.assert_called_once()

                # Verify celery task was dispatched
                mock_task.assert_called_once()

                client.app.dependency_overrides.pop(orig_get_db, None)

    def test_upload_rejects_text_file(self, client):
        """Uploading a text file should return 400."""
        fake_text = io.BytesIO(b"This is plain text, not an image")
        response = client.post(
            "/api/jobs/upload",
            files={"file": ("readme.txt", fake_text, "text/plain")},
            data={"quality_preset": "medium"},
        )
        assert response.status_code == 400
        assert "Unsupported file type" in response.json()["detail"]

    def test_upload_rejects_empty_file(self, client):
        """Uploading an empty file should return 400."""
        response = client.post(
            "/api/jobs/upload",
            files={"file": ("empty.jpg", io.BytesIO(b""), "image/jpeg")},
            data={"quality_preset": "medium"},
        )
        assert response.status_code == 400

    def test_upload_rejects_oversized_file(self, client):
        """Files exceeding MAX_UPLOAD_SIZE_MB should be rejected."""
        with patch("app.config.settings.MAX_UPLOAD_SIZE_MB", 0):  # 0 MB limit
            jpeg_header = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"\x00" * 200
            response = client.post(
                "/api/jobs/upload",
                files={"file": ("big.jpg", io.BytesIO(jpeg_header), "image/jpeg")},
                data={"quality_preset": "medium"},
            )
            assert response.status_code == 400
            assert "too large" in response.json()["detail"].lower()


@pytest.mark.integration
class TestJobStatusFlow:
    def test_get_job_returns_details(self, client, sample_job):
        """GET /api/jobs/{id} returns job details."""
        from app.database import get_db as orig_get_db

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_job
        mock_session.execute = AsyncMock(return_value=mock_result)

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        response = client.get(f"/api/jobs/{sample_job.id}")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "completed"
        assert data["compression_ratio"] == 5.71
        assert data["regions_detected"] == {"person": 1}

        client.app.dependency_overrides.pop(orig_get_db, None)

    def test_get_nonexistent_job_returns_404(self, client):
        """GET /api/jobs/{bad_id} returns 404."""
        from app.database import get_db as orig_get_db

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = None
        mock_session.execute = AsyncMock(return_value=mock_result)

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        response = client.get(f"/api/jobs/{uuid.uuid4()}")
        assert response.status_code == 404

        client.app.dependency_overrides.pop(orig_get_db, None)


@pytest.mark.integration
class TestDownloadFlow:
    def test_download_completed_job(self, client, sample_job):
        """GET /api/jobs/{id}/download returns presigned URL for completed job."""
        from app.database import get_db as orig_get_db

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_job
        mock_session.execute = AsyncMock(return_value=mock_result)

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        with patch("app.api.jobs.generate_presigned_url", return_value="https://minio/signed"):
            response = client.get(f"/api/jobs/{sample_job.id}/download")

        assert response.status_code == 200
        assert response.json()["download_url"] == "https://minio/signed"

        client.app.dependency_overrides.pop(orig_get_db, None)

    def test_download_pending_job_returns_400(self, client, sample_job):
        """Cannot download a job that isn't completed."""
        from app.database import get_db as orig_get_db

        sample_job.status = "pending"
        sample_job.compressed_s3_key = None

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_job
        mock_session.execute = AsyncMock(return_value=mock_result)

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        response = client.get(f"/api/jobs/{sample_job.id}/download")
        assert response.status_code == 400

        client.app.dependency_overrides.pop(orig_get_db, None)


@pytest.mark.integration
class TestDeleteFlow:
    def test_delete_job_removes_s3_objects(self, client, sample_job):
        """DELETE /api/jobs/{id} removes S3 objects and DB record."""
        from app.database import get_db as orig_get_db

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_job
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.delete = AsyncMock()
        mock_session.commit = AsyncMock()

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        with patch("app.api.jobs.delete_file_async", new_callable=AsyncMock) as mock_delete:
            response = client.delete(f"/api/jobs/{sample_job.id}")

        assert response.status_code == 204
        # Should delete both original and compressed S3 objects
        assert mock_delete.call_count == 2
        mock_session.delete.assert_called_once_with(sample_job)
        mock_session.commit.assert_called()

        client.app.dependency_overrides.pop(orig_get_db, None)


@pytest.mark.integration
class TestPreviewFlow:
    def test_preview_returns_urls(self, client, sample_job):
        """GET /api/jobs/{id}/preview returns original and compressed URLs."""
        from app.database import get_db as orig_get_db

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = sample_job
        mock_session.execute = AsyncMock(return_value=mock_result)

        async def override_db():
            yield mock_session

        client.app.dependency_overrides[orig_get_db] = override_db

        with patch("app.api.jobs.generate_presigned_url", return_value="https://minio/signed"):
            response = client.get(f"/api/jobs/{sample_job.id}/preview")

        assert response.status_code == 200
        data = response.json()
        assert "original_url" in data
        assert "compressed_url" in data

        client.app.dependency_overrides.pop(orig_get_db, None)
