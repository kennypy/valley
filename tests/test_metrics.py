"""Tests for Prometheus metrics."""

from app.metrics import _normalize_path


class TestMetricsHelpers:
    def test_normalize_path_with_uuid(self):
        path = "/api/jobs/550e8400-e29b-41d4-a716-446655440000"
        assert _normalize_path(path) == "/api/jobs/{id}"

    def test_normalize_path_without_uuid(self):
        path = "/api/jobs/upload"
        assert _normalize_path(path) == "/api/jobs/upload"

    def test_normalize_path_multiple_uuids(self):
        path = "/api/jobs/550e8400-e29b-41d4-a716-446655440000/preview"
        assert _normalize_path(path) == "/api/jobs/{id}/preview"


class TestMetricsEndpoint:
    def test_metrics_returns_prometheus_format(self, client):
        """GET /metrics should return Prometheus text format."""
        response = client.get("/metrics")
        assert response.status_code == 200
        # Should contain our custom metrics
        assert "valley_http_requests_total" in response.text
        assert "valley_http_request_duration_seconds" in response.text

    def test_metrics_not_counted_in_metrics(self, client):
        """The /metrics endpoint itself should not be tracked."""
        # Make a few requests to /metrics
        for _ in range(3):
            client.get("/metrics")

        response = client.get("/metrics")
        # /metrics path should not appear in the counter labels
        assert 'endpoint="/metrics"' not in response.text
