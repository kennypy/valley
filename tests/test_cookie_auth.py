"""Tests for cookie-based authentication."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.models import User


@pytest.fixture
def unauthed_client():
    """Test client WITHOUT auth dependency overrides — tests real auth flow."""
    with patch("app.main._run_startup_checks", new_callable=AsyncMock):
        from app.rate_limit import limiter

        limiter.enabled = False

        from app.csrf import require_csrf_token
        from app.main import create_app

        app = create_app()
        # Only override CSRF, keep real auth
        app.dependency_overrides[require_csrf_token] = lambda: None

        with TestClient(app) as c:
            yield c

        app.dependency_overrides.clear()
        limiter.enabled = True


class TestCookieAuth:
    def test_login_sets_cookies(self, client):
        """_set_auth_cookies should set HttpOnly cookies on a response."""
        from fastapi.responses import JSONResponse

        from app.api.accounts import _set_auth_cookies

        response = JSONResponse(content={"test": True})
        _set_auth_cookies(response, "test-access-token", "test-refresh-token")

        cookie_headers = [v for k, v in response.headers.items() if k.lower() == "set-cookie"]
        assert len(cookie_headers) == 2

        cookie_str = "; ".join(cookie_headers)
        assert "valley_access" in cookie_str
        assert "valley_refresh" in cookie_str
        assert "httponly" in cookie_str.lower()
        assert "samesite=lax" in cookie_str.lower()

    def test_clear_auth_cookies(self):
        """_clear_auth_cookies should delete both cookies."""
        from fastapi.responses import JSONResponse

        from app.api.accounts import _clear_auth_cookies

        response = JSONResponse(content=None, status_code=204)
        _clear_auth_cookies(response)

        cookie_headers = [v for k, v in response.headers.items() if k.lower() == "set-cookie"]
        assert len(cookie_headers) == 2
        cookie_str = "; ".join(cookie_headers)
        assert "valley_access" in cookie_str
        assert "valley_refresh" in cookie_str

    def test_cookie_auth_in_get_current_user(self, unauthed_client):
        """Cookie-based JWT should authenticate requests."""
        from app.api.auth import create_access_token

        user_id = uuid.uuid4()
        token = create_access_token(user_id)

        mock_user = MagicMock(spec=User)
        mock_user.id = user_id
        mock_user.email = "cookie@test.com"
        mock_user.is_admin = False
        mock_user.account_type = "personal"
        mock_user.created_at = "2026-01-01T00:00:00Z"

        mock_session = AsyncMock()
        mock_result = MagicMock()
        mock_result.scalar_one_or_none.return_value = mock_user
        mock_session.execute.return_value = mock_result

        from app.database import get_db

        unauthed_client.app.dependency_overrides[get_db] = lambda: mock_session

        # Use client.cookies to set the cookie
        unauthed_client.cookies.set("valley_access", token)
        response = unauthed_client.get("/api/auth/me")
        assert response.status_code == 200

        # Clean up
        unauthed_client.cookies.clear()
        unauthed_client.app.dependency_overrides.pop(get_db, None)

    def test_expired_cookie_returns_401(self, unauthed_client):
        """Expired JWT in cookie should return 401."""
        unauthed_client.cookies.set("valley_access", "expired.invalid.token")
        response = unauthed_client.get("/api/auth/me")
        assert response.status_code == 401
        unauthed_client.cookies.clear()

    def test_no_auth_returns_401(self, unauthed_client):
        """No auth at all should return 401."""
        response = unauthed_client.get("/api/auth/me")
        assert response.status_code == 401
