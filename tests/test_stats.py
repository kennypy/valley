"""Tests for stats API endpoints."""

import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch


def test_stats_summary_empty(client):
    """Stats summary with no jobs returns zeros."""
    mock_db = AsyncMock()

    # Mock total count, completed count, failed count
    mock_scalar = MagicMock()
    mock_scalar.scalar.return_value = 0
    mock_db.execute.return_value = mock_scalar

    # Also mock the aggregate row
    mock_agg_row = MagicMock()
    mock_agg_row.one.return_value = (None, 0, 0)

    call_count = 0

    async def mock_execute(query):
        nonlocal call_count
        call_count += 1
        if call_count <= 3:
            # Count queries
            result = MagicMock()
            result.scalar.return_value = 0
            return result
        else:
            # Aggregate query
            result = MagicMock()
            result.one.return_value = (None, 0, 0)
            return result

    mock_db.execute = mock_execute

    with patch("app.api.stats.get_db", return_value=mock_db):
        from app.database import get_db

        app = client.app
        app.dependency_overrides[get_db] = lambda: mock_db

        response = client.get("/api/stats/summary")

        # Clean up
        del app.dependency_overrides[get_db]

    assert response.status_code == 200
    data = response.json()
    assert data["total_jobs"] == 0
    assert data["completed_jobs"] == 0
    assert data["failed_jobs"] == 0
    assert data["avg_compression_ratio"] is None
    assert data["total_bytes_saved"] == 0


def test_stats_summary_with_jobs(client):
    """Stats summary with completed jobs returns aggregates."""
    call_count = 0

    async def mock_execute(query):
        nonlocal call_count
        call_count += 1
        result = MagicMock()
        if call_count == 1:
            result.scalar.return_value = 10  # total
        elif call_count == 2:
            result.scalar.return_value = 7  # completed
        elif call_count == 3:
            result.scalar.return_value = 2  # failed
        else:
            result.one.return_value = (2.5, 10000, 4000)  # avg_ratio, total_input, total_output
        return result

    mock_db = AsyncMock()
    mock_db.execute = mock_execute

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.get("/api/stats/summary")
    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    data = response.json()
    assert data["total_jobs"] == 10
    assert data["completed_jobs"] == 7
    assert data["failed_jobs"] == 2
    assert data["avg_compression_ratio"] == 2.5
    assert data["total_bytes_saved"] == 6000
    assert data["total_input_bytes"] == 10000
    assert data["total_output_bytes"] == 4000


def test_stats_recent_empty(client):
    """Recent stats with no completed jobs returns empty list."""
    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.get("/api/stats/recent")
    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    assert response.json() == []


def test_stats_recent_returns_jobs(client):
    """Recent stats returns completed job data."""
    mock_job = MagicMock()
    mock_job.id = uuid.uuid4()
    mock_job.media_type = "image"
    mock_job.compression_ratio = 2.5
    mock_job.input_size_bytes = 10000
    mock_job.output_size_bytes = 4000
    mock_job.processing_time_sec = 1.5
    mock_job.created_at = datetime(2026, 1, 1)

    # Configure model_config for pydantic serialization
    mock_job.__class__ = type(
        "Job",
        (),
        {
            "__dict__": {
                "id": mock_job.id,
                "media_type": "image",
                "compression_ratio": 2.5,
                "input_size_bytes": 10000,
                "output_size_bytes": 4000,
                "processing_time_sec": 1.5,
                "created_at": datetime(2026, 1, 1),
            }
        },
    )

    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [mock_job]
    mock_db.execute.return_value = mock_result

    from app.database import get_db

    app = client.app
    app.dependency_overrides[get_db] = lambda: mock_db

    response = client.get("/api/stats/recent")
    del app.dependency_overrides[get_db]

    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["media_type"] == "image"
