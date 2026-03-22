"""Tests for CSRF protection."""

from app.csrf import generate_csrf_token, validate_csrf_token


class TestCsrfTokens:
    def test_generate_and_validate(self):
        token = generate_csrf_token()
        assert validate_csrf_token(token)

    def test_invalid_token(self):
        assert not validate_csrf_token("invalid-garbage-token")

    def test_tampered_token(self):
        token = generate_csrf_token()
        tampered = token[:-3] + "abc"
        assert not validate_csrf_token(tampered)

    def test_different_tokens_each_call(self):
        t1 = generate_csrf_token()
        t2 = generate_csrf_token()
        assert t1 != t2
        assert validate_csrf_token(t1)
        assert validate_csrf_token(t2)


class TestCsrfMiddleware:
    def test_api_without_browser_headers_passes(self, client):
        """API requests without Origin/Referer should not require CSRF."""
        response = client.get("/health")
        assert response.status_code == 200

    def test_browser_post_without_csrf_rejected(self, client):
        """POST with Origin header but no CSRF token should be rejected."""
        response = client.post(
            "/api/jobs/upload",
            headers={"Origin": "http://localhost:8000"},
        )
        # Should get 403 (CSRF) rather than 422 (missing file)
        assert response.status_code == 403
        assert "CSRF" in response.json()["detail"]

    def test_browser_post_with_valid_csrf_passes(self, client):
        """POST with valid CSRF token should proceed past CSRF check."""
        token = generate_csrf_token()
        response = client.post(
            "/api/jobs/upload",
            headers={
                "Origin": "http://localhost:8000",
                "X-CSRF-Token": token,
            },
        )
        # Should get 422 (missing file) not 403 (CSRF)
        assert response.status_code == 422

    def test_browser_post_with_invalid_csrf_rejected(self, client):
        """POST with invalid CSRF token should be rejected."""
        response = client.post(
            "/api/jobs/upload",
            headers={
                "Origin": "http://localhost:8000",
                "X-CSRF-Token": "bad-token",
            },
        )
        assert response.status_code == 403
