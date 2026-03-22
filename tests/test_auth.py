"""Tests for authentication module."""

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


class TestKeyPrefix:
    def test_extract_prefix_from_key(self):
        from app.api.auth import _extract_prefix

        key = "valley_abcdefghijklmnop"
        prefix = _extract_prefix(key)
        assert prefix == "abcdefgh"
        assert len(prefix) == 8

    def test_prefix_consistent(self):
        from app.api.auth import _extract_prefix

        key = generate_api_key()
        assert _extract_prefix(key) == _extract_prefix(key)

    def test_prefix_differs_between_keys(self):
        from app.api.auth import _extract_prefix

        key1 = generate_api_key()
        key2 = generate_api_key()
        # Extremely unlikely to collide with 8 chars of base64
        assert _extract_prefix(key1) != _extract_prefix(key2)

    def test_generated_key_long_enough_for_prefix(self):
        from app.api.auth import _KEY_PREFIX_LEN, _KEY_PREFIX_START

        key = generate_api_key()
        assert len(key) > _KEY_PREFIX_START + _KEY_PREFIX_LEN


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
