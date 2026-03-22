"""Tests for API endpoints."""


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
