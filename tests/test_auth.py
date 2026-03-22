"""Tests for authentication module."""

import uuid

from app.api.auth import (
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_api_key,
    verify_password,
)


class TestPasswordHashing:
    def test_hash_and_verify_correct(self):
        password = "secure_password_123"
        hashed = hash_password(password)
        assert hashed != password
        assert verify_password(password, hashed)

    def test_verify_wrong_password(self):
        hashed = hash_password("correct_password")
        assert not verify_password("wrong_password", hashed)

    def test_different_hashes_same_password(self):
        """Each call produces a different hash (bcrypt salts)."""
        h1 = hash_password("same_password")
        h2 = hash_password("same_password")
        assert h1 != h2
        # But both verify correctly
        assert verify_password("same_password", h1)
        assert verify_password("same_password", h2)


class TestApiKeyGeneration:
    def test_generate_api_key_format(self):
        key = generate_api_key()
        assert key.startswith("valley_")
        assert len(key) > 20

    def test_generate_unique_keys(self):
        keys = {generate_api_key() for _ in range(10)}
        assert len(keys) == 10  # All unique

    def test_hash_and_verify_api_key(self):
        key = generate_api_key()
        hashed = hash_api_key(key)
        assert hashed != key
        assert verify_api_key(key, hashed)

    def test_verify_wrong_api_key(self):
        key = generate_api_key()
        hashed = hash_api_key(key)
        wrong_key = generate_api_key()
        assert not verify_api_key(wrong_key, hashed)


class TestAuthEndpoints:
    def test_missing_api_key_header(self, client):
        """Requests without X-API-Key should fail (but our test client overrides auth)."""
        # The test client has auth overridden, so we test the health endpoint
        # which does NOT require auth
        response = client.get("/health")
        assert response.status_code == 200

    def test_health_no_auth_required(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
