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

    files = [("files", ("test.jpg", BytesIO(b"\xff\xd8\xff\xe0" + b"\x00" * 100), "image/jpeg"))]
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
    mock_job.bcpra_metadata = None
    mock_job.target_size_bytes = None
    mock_job.target_compression_ratio = None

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
    mock_job.bcpra_metadata = None
    mock_job.target_size_bytes = None
    mock_job.target_compression_ratio = None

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


# --- Batch delete endpoint tests ---


@patch("app.api.jobs.delete_file_async", new_callable=AsyncMock)
def test_batch_delete_success(mock_s3_delete, client):
    """Batch delete with valid job IDs returns correct counts."""
    job_id1 = uuid.uuid4()
    job_id2 = uuid.uuid4()

    mock_job1 = MagicMock()
    mock_job1.status = "completed"
    mock_job1.celery_task_id = None
    mock_job1.original_s3_key = "originals/1/test.jpg"
    mock_job1.compressed_s3_key = "compressed/1/test.webp"

    mock_job2 = MagicMock()
    mock_job2.status = "completed"
    mock_job2.celery_task_id = None
    mock_job2.original_s3_key = "originals/2/test.jpg"
    mock_job2.compressed_s3_key = None

    call_count = 0

    async def mock_execute(query):
        nonlocal call_count
        call_count += 1
        result = MagicMock()
        if call_count == 1:
            result.scalar_one_or_none.return_value = mock_job1
        elif call_count == 2:
            result.scalar_one_or_none.return_value = mock_job2
        return result

    mock_db = AsyncMock()
    mock_db.execute = mock_execute

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.post(
        "/api/jobs/batch-delete",
        json={"job_ids": [str(job_id1), str(job_id2)]},
    )
    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    data = response.json()
    assert data["deleted"] == 2
    assert data["not_found"] == 0


@patch("app.api.jobs.delete_file_async", new_callable=AsyncMock)
def test_batch_delete_partial_not_found(mock_s3_delete, client):
    """Batch delete with mix of found and not-found IDs."""
    job_id1 = uuid.uuid4()
    job_id2 = uuid.uuid4()
    job_id3 = uuid.uuid4()

    mock_job = MagicMock()
    mock_job.status = "completed"
    mock_job.celery_task_id = None
    mock_job.original_s3_key = "originals/1/test.jpg"
    mock_job.compressed_s3_key = None

    call_count = 0

    async def mock_execute(query):
        nonlocal call_count
        call_count += 1
        result = MagicMock()
        if call_count == 1:
            result.scalar_one_or_none.return_value = mock_job
        else:
            result.scalar_one_or_none.return_value = None
        return result

    mock_db = AsyncMock()
    mock_db.execute = mock_execute

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.post(
        "/api/jobs/batch-delete",
        json={"job_ids": [str(job_id1), str(job_id2), str(job_id3)]},
    )
    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    data = response.json()
    assert data["deleted"] == 1
    assert data["not_found"] == 2


def test_batch_delete_empty_list(client):
    """Batch delete with empty job_ids list returns 422 (pydantic validation)."""
    response = client.post(
        "/api/jobs/batch-delete",
        json={"job_ids": []},
    )
    assert response.status_code == 422


@patch("app.api.jobs.delete_file_async", new_callable=AsyncMock)
def test_batch_delete_cancels_running_jobs(mock_s3_delete, client):
    """Batch delete revokes running Celery tasks before deleting."""
    job_id = uuid.uuid4()

    mock_job = MagicMock()
    mock_job.status = "pending"
    mock_job.celery_task_id = "celery-task-456"
    mock_job.original_s3_key = "originals/1/test.jpg"
    mock_job.compressed_s3_key = None

    async def mock_execute(query):
        result = MagicMock()
        result.scalar_one_or_none.return_value = mock_job
        return result

    mock_db = AsyncMock()
    mock_db.execute = mock_execute

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    with patch("app.workers.celery_app.celery_app") as mock_celery:
        response = client.post(
            "/api/jobs/batch-delete",
            json={"job_ids": [str(job_id)]},
        )

    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    mock_celery.control.revoke.assert_called_once_with(
        "celery-task-456", terminate=True, signal="SIGTERM"
    )


# --- Worker health endpoint tests ---


def test_worker_health_ok(client):
    """Worker health returns 200 when workers respond to ping."""
    with patch("app.workers.celery_app.celery_app") as mock_celery:
        mock_celery.control.ping.return_value = [{"worker1": {"ok": "pong"}}]
        response = client.get("/health/worker")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["workers"] == 1


def test_worker_health_no_workers(client):
    """Worker health returns 503 when no workers respond."""
    with patch("app.workers.celery_app.celery_app") as mock_celery:
        mock_celery.control.ping.return_value = []
        response = client.get("/health/worker")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "unhealthy"


def test_worker_health_error(client):
    """Worker health returns 503 when ping raises."""
    with patch("app.workers.celery_app.celery_app") as mock_celery:
        mock_celery.control.ping.side_effect = Exception("Connection refused")
        response = client.get("/health/worker")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "unhealthy"


class TestListJobsPaginationBounds:
    """Out-of-range pagination params must be rejected with 422, not crash."""

    def test_page_zero_rejected(self, client):
        response = client.get("/api/jobs?page=0")
        assert response.status_code == 422

    def test_negative_page_rejected(self, client):
        response = client.get("/api/jobs?page=-5")
        assert response.status_code == 422

    def test_per_page_zero_rejected(self, client):
        response = client.get("/api/jobs?per_page=0")
        assert response.status_code == 422

    def test_per_page_over_limit_rejected(self, client):
        response = client.get("/api/jobs?per_page=100000")
        assert response.status_code == 422
