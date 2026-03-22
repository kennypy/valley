"""Tests for API endpoints."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch


def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "valley"


def test_upload_missing_file(client):
    response = client.post("/api/jobs/upload")
    assert response.status_code == 422  # Missing required file field


def test_upload_invalid_file_type(client):
    """Uploading a non-image/video file should return 400."""
    from io import BytesIO

    # Create a fake text file
    fake_file = BytesIO(b"This is not an image or video file, just plain text content")
    response = client.post(
        "/api/jobs/upload",
        files={"file": ("test.txt", fake_file, "text/plain")},
        data={"quality_preset": "medium"},
    )
    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]


def test_upload_invalid_preset(client):
    """Invalid quality preset should return 400."""
    from io import BytesIO

    # Create minimal valid JPEG header
    fake_jpg = BytesIO(b"\xff\xd8\xff\xe0" + b"\x00" * 100)
    response = client.post(
        "/api/jobs/upload",
        files={"file": ("test.jpg", fake_jpg, "image/jpeg")},
        data={"quality_preset": "invalid"},
    )
    assert response.status_code == 400


def test_batch_upload_too_many_files(client):
    """Batch upload with more than 10 files should return 400."""
    from io import BytesIO

    files = [
        ("files", (f"test_{i}.jpg", BytesIO(b"\xff\xd8\xff\xe0" + b"\x00" * 100), "image/jpeg"))
        for i in range(11)
    ]
    response = client.post(
        "/api/jobs/upload/batch",
        files=files,
        data={"quality_preset": "medium"},
    )
    assert response.status_code == 400
    assert "Maximum" in response.json()["detail"]


def test_batch_upload_invalid_preset(client):
    """Batch upload with invalid preset should return 400."""
    from io import BytesIO

    files = [
        ("files", ("test.jpg", BytesIO(b"\xff\xd8\xff\xe0" + b"\x00" * 100), "image/jpeg"))
    ]
    response = client.post(
        "/api/jobs/upload/batch",
        files=files,
        data={"quality_preset": "invalid"},
    )
    assert response.status_code == 400


def test_batch_upload_invalid_file_type(client):
    """Batch upload with unsupported file type should return 400."""
    from io import BytesIO

    files = [
        ("files", ("test.txt", BytesIO(b"This is plain text content, not an image"), "text/plain"))
    ]
    response = client.post(
        "/api/jobs/upload/batch",
        files=files,
        data={"quality_preset": "medium"},
    )
    assert response.status_code == 400
    assert "Unsupported file type" in response.json()["detail"]


def test_metrics_endpoint(client):
    """Prometheus metrics endpoint should return metrics data."""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "valley_http_requests_total" in response.text


# --- Cancel endpoint tests ---


def test_cancel_pending_job(client):
    """Cancelling a pending job should set status to cancelled and revoke task."""
    job_id = uuid.uuid4()
    mock_job = MagicMock()
    mock_job.id = job_id
    mock_job.status = "pending"
    mock_job.celery_task_id = "celery-task-123"
    mock_job.media_type = "image"
    mock_job.original_filename = "test.jpg"
    mock_job.quality_preset = "medium"
    mock_job.use_ai_compression = True
    mock_job.priority = 5
    mock_job.semantic_priorities = None
    mock_job.task_guarantees = None
    mock_job.input_size_bytes = None
    mock_job.output_size_bytes = None
    mock_job.compression_ratio = None
    mock_job.processing_time_sec = None
    mock_job.regions_detected = None
    mock_job.error_message = None
    mock_job.progress_pct = 0
    mock_job.created_at = "2026-01-01T00:00:00+00:00"
    mock_job.updated_at = "2026-01-01T00:00:00+00:00"

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = mock_job
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    with patch("app.workers.celery_app.celery_app") as mock_celery:
        response = client.post(f"/api/jobs/{job_id}/cancel")

    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    assert mock_job.status == "cancelled"
    mock_celery.control.revoke.assert_called_once_with(
        "celery-task-123", terminate=True, signal="SIGTERM"
    )


def test_cancel_completed_job_fails(client):
    """Cannot cancel a completed job."""
    job_id = uuid.uuid4()
    mock_job = MagicMock()
    mock_job.id = job_id
    mock_job.status = "completed"

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = mock_job
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.post(f"/api/jobs/{job_id}/cancel")
    del app.dependency_overrides[get_db]

    assert response.status_code == 400
    assert "Cannot cancel" in response.json()["detail"]


def test_cancel_nonexistent_job(client):
    """Cancelling a nonexistent job returns 404."""
    job_id = uuid.uuid4()

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.post(f"/api/jobs/{job_id}/cancel")
    del app.dependency_overrides[get_db]

    assert response.status_code == 404


def test_cancel_job_without_celery_task_id(client):
    """Job without celery_task_id still cancels but doesn't call revoke."""
    job_id = uuid.uuid4()
    mock_job = MagicMock()
    mock_job.id = job_id
    mock_job.status = "pending"
    mock_job.celery_task_id = None
    mock_job.media_type = "image"
    mock_job.original_filename = "test.jpg"
    mock_job.quality_preset = "medium"
    mock_job.use_ai_compression = True
    mock_job.priority = 5
    mock_job.semantic_priorities = None
    mock_job.task_guarantees = None
    mock_job.input_size_bytes = None
    mock_job.output_size_bytes = None
    mock_job.compression_ratio = None
    mock_job.processing_time_sec = None
    mock_job.regions_detected = None
    mock_job.error_message = None
    mock_job.progress_pct = 0
    mock_job.created_at = "2026-01-01T00:00:00+00:00"
    mock_job.updated_at = "2026-01-01T00:00:00+00:00"

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = mock_job
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    with patch("app.workers.celery_app.celery_app") as mock_celery:
        response = client.post(f"/api/jobs/{job_id}/cancel")

    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    assert mock_job.status == "cancelled"
    mock_celery.control.revoke.assert_not_called()
