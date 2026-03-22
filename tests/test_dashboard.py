"""Tests for dashboard views."""


def test_dashboard_index_returns_html(client):
    """Dashboard index page returns HTML."""
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_dashboard_job_detail_returns_html(client):
    """Job detail page returns HTML."""
    response = client.get("/jobs/some-job-id")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_dashboard_setup_returns_html(client):
    """Setup page returns HTML."""
    response = client.get("/setup")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_dashboard_stats_returns_html(client):
    """Stats page returns HTML."""
    response = client.get("/stats")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
