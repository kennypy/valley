"""Tests for account registration, login, token refresh, and logout."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app.api.auth import (
    create_access_token,
    create_refresh_token_value,
    decode_access_token,
    hash_refresh_token,
)


class TestJWTHelpers:
    def test_create_and_decode_access_token(self):
        user_id = uuid.uuid4()
        token = create_access_token(user_id)
        payload = decode_access_token(token)
        assert payload["sub"] == str(user_id)
        assert payload["type"] == "access"

    def test_decode_expired_token(self):
        import jwt as pyjwt

        from app.config import settings
        from fastapi import HTTPException

        payload = {
            "sub": str(uuid.uuid4()),
            "iat": datetime.now(timezone.utc) - timedelta(hours=2),
            "exp": datetime.now(timezone.utc) - timedelta(hours=1),
            "type": "access",
        }
        token = pyjwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

        with pytest.raises(HTTPException) as exc_info:
            decode_access_token(token)
        assert exc_info.value.status_code == 401

    def test_decode_invalid_token(self):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            decode_access_token("not-a-valid-token")
        assert exc_info.value.status_code == 401

    def test_decode_wrong_type(self):
        import jwt as pyjwt

        from app.config import settings
        from fastapi import HTTPException

        payload = {
            "sub": str(uuid.uuid4()),
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
            "type": "refresh",  # wrong type
        }
        token = pyjwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

        with pytest.raises(HTTPException) as exc_info:
            decode_access_token(token)
        assert exc_info.value.status_code == 401

    def test_refresh_token_generation(self):
        t1 = create_refresh_token_value()
        t2 = create_refresh_token_value()
        assert t1 != t2
        assert len(t1) > 20

    def test_hash_refresh_token_deterministic(self):
        token = create_refresh_token_value()
        h1 = hash_refresh_token(token)
        h2 = hash_refresh_token(token)
        assert h1 == h2

    def test_hash_refresh_token_different_tokens(self):
        t1 = create_refresh_token_value()
        t2 = create_refresh_token_value()
        assert hash_refresh_token(t1) != hash_refresh_token(t2)


class TestRegisterEndpoint:
    def test_register_business_missing_org_name(self, client):
        response = client.post(
            "/api/auth/register",
            json={
                "email": "biz@example.com",
                "password": "securepassword123",
                "account_type": "business",
            },
        )
        # Validation happens before DB, so we get 422
        assert response.status_code == 422

    def test_register_personal_with_org_name_rejected(self, client):
        response = client.post(
            "/api/auth/register",
            json={
                "email": "personal@example.com",
                "password": "securepassword123",
                "account_type": "personal",
                "organization_name": "ShouldNotBeHere",
            },
        )
        assert response.status_code == 422

    def test_register_invalid_account_type(self, client):
        response = client.post(
            "/api/auth/register",
            json={
                "email": "bad@example.com",
                "password": "securepassword123",
                "account_type": "enterprise",
            },
        )
        assert response.status_code == 422

    def test_register_password_too_short(self, client):
        response = client.post(
            "/api/auth/register",
            json={
                "email": "short@example.com",
                "password": "short",
                "account_type": "personal",
            },
        )
        assert response.status_code == 422


class TestLoginEndpoint:
    def test_login_missing_password(self, client):
        response = client.post(
            "/api/auth/login",
            json={"email": "test@example.com"},
        )
        assert response.status_code == 422

    def test_login_missing_email(self, client):
        response = client.post(
            "/api/auth/login",
            json={"password": "securepassword123"},
        )
        assert response.status_code == 422


class TestCsrfTokenEndpoint:
    def test_get_csrf_token(self, client):
        response = client.get("/api/auth/csrf-token")
        assert response.status_code == 200
        data = response.json()
        assert "csrf_token" in data
        assert len(data["csrf_token"]) > 10

    def test_csrf_token_changes(self, client):
        r1 = client.get("/api/auth/csrf-token")
        r2 = client.get("/api/auth/csrf-token")
        assert r1.json()["csrf_token"] != r2.json()["csrf_token"]


class TestMeEndpoint:
    def test_get_me(self, client, mock_user):
        mock_user.account_type = "personal"
        mock_user.created_at = datetime.now(timezone.utc)
        response = client.get("/api/auth/me")
        assert response.status_code == 200
        data = response.json()
        assert data["email"] == mock_user.email
        assert data["account_type"] == "personal"


class TestDualAuth:
    def test_get_current_user_no_credentials(self):
        """Without overrides, missing both headers should return 401."""
        with patch("app.main._run_startup_checks", new_callable=AsyncMock):
            from app.rate_limit import limiter

            limiter.enabled = False

            from app.main import create_app
            from fastapi.testclient import TestClient

            app = create_app()
            # No dependency overrides — real auth
            with TestClient(app) as c:
                response = c.get("/api/auth/me")
                assert response.status_code == 401

            limiter.enabled = True

    def test_get_current_user_invalid_bearer(self):
        """An invalid Bearer token should return 401."""
        with patch("app.main._run_startup_checks", new_callable=AsyncMock):
            from app.rate_limit import limiter

            limiter.enabled = False

            from app.main import create_app
            from fastapi.testclient import TestClient

            app = create_app()
            with TestClient(app) as c:
                response = c.get(
                    "/api/auth/me",
                    headers={"Authorization": "Bearer invalid-token"},
                )
                assert response.status_code == 401

            limiter.enabled = True
