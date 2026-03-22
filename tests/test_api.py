"""Tests for API endpoints."""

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


def test_list_jobs_empty(client):
    with patch("app.api.jobs.get_db") as mock_db:
        # Mock the database session
        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar.return_value = 0
        mock_result.scalars.return_value.all.return_value = []
        mock_session.execute = AsyncMock(return_value=mock_result)
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock()

        from app.database import get_db as orig_get_db
        from app.main import app

        async def override_db():
            yield mock_session

        app.dependency_overrides[orig_get_db] = override_db

        response = client.get("/api/jobs")
        assert response.status_code == 200
        data = response.json()
        assert "jobs" in data
        assert "total" in data

        app.dependency_overrides.pop(orig_get_db, None)
