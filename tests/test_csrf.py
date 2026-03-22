"""Tests for CSRF protection."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.csrf import generate_csrf_token, validate_csrf_token
from app.models import User


@pytest.fixture
def csrf_client():
    """Test client with CSRF enforcement enabled (no CSRF override)."""
    mock_user = MagicMock(spec=User)
    mock_user.id = uuid.uuid4()
    mock_user.email = "test@example.com"
    mock_user.is_admin = False

    with patch("app.main._run_startup_checks", new_callable=AsyncMock):
        from app.rate_limit import limiter

        limiter.enabled = False

        from app.api.auth import get_current_user
        from app.main import create_app

        app = create_app()
        app.dependency_overrides[get_current_user] = lambda: mock_user

        with TestClient(app) as c:
            yield c

        app.dependency_overrides.clear()
        limiter.enabled = True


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
    def test_api_key_skips_csrf(self, csrf_client):
        """Requests with X-API-Key header skip CSRF validation."""
        response = csrf_client.get(
            "/health",
            headers={"X-API-Key": "valley_test123456789"},
        )
        assert response.status_code == 200

    def test_post_without_api_key_or_csrf_rejected(self, csrf_client):
        """POST without X-API-Key and without CSRF token should be rejected."""
        response = csrf_client.post(
            "/api/jobs/upload",
        )
        # Should get 403 (CSRF) rather than 422 (missing file)
        assert response.status_code == 403
        assert "CSRF" in response.json()["detail"]

    def test_post_with_valid_csrf_passes(self, csrf_client):
        """POST with valid CSRF token should proceed past CSRF check."""
        token = generate_csrf_token()
        response = csrf_client.post(
            "/api/jobs/upload",
            headers={
                "X-CSRF-Token": token,
            },
        )
        # Should get 422 (missing file) not 403 (CSRF)
        assert response.status_code == 422

    def test_post_with_invalid_csrf_rejected(self, csrf_client):
        """POST with invalid CSRF token should be rejected."""
        response = csrf_client.post(
            "/api/jobs/upload",
            headers={
                "X-CSRF-Token": "bad-token",
            },
        )
        assert response.status_code == 403
