"""Tests for rate limiting module."""

from unittest.mock import MagicMock

from app.rate_limit import _get_rate_limit_key, dynamic_rate_limit


class TestGetRateLimitKey:
    def test_returns_api_key_hash_when_header_present(self):
        import hashlib

        request = MagicMock()
        api_key = "valley_abcdefghijklmnop1234567890"
        request.headers.get.return_value = api_key
        result = _get_rate_limit_key(request)
        expected_hash = hashlib.sha256(api_key.encode()).hexdigest()[:16]
        assert result == f"apikey:{expected_hash}"

    def test_different_keys_get_different_buckets(self):
        """Two keys with the same prefix but different full values get separate buckets."""
        request1 = MagicMock()
        request1.headers.get.return_value = "valley_abcdefghXXXXXXXXXX"
        request2 = MagicMock()
        request2.headers.get.return_value = "valley_abcdefghYYYYYYYYYY"
        result1 = _get_rate_limit_key(request1)
        result2 = _get_rate_limit_key(request2)
        assert result1 != result2

    def test_returns_ip_when_no_api_key(self):
        request = MagicMock()
        request.headers.get.return_value = ""
        request.client.host = "192.168.1.1"
        # Falls back to get_remote_address which reads request.client.host
        result = _get_rate_limit_key(request)
        # Should not start with "apikey:"
        assert not result.startswith("apikey:")

    def test_returns_ip_when_key_too_short(self):
        request = MagicMock()
        request.headers.get.return_value = "short"
        request.client.host = "10.0.0.1"
        result = _get_rate_limit_key(request)
        assert not result.startswith("apikey:")


class TestDynamicRateLimit:
    def test_returns_per_key_limit_when_set(self):
        request = MagicMock()
        request.state.api_key_rate_limit = 200
        result = dynamic_rate_limit(request)
        assert result == "200/minute"

    def test_returns_default_when_no_state(self):
        request = MagicMock()
        # Simulate request.state without api_key_rate_limit attribute
        request.state = MagicMock(spec=[])
        result = dynamic_rate_limit(request)
        from app.config import settings

        assert result == settings.RATE_LIMIT_DEFAULT

    def test_returns_default_when_state_is_none(self):
        request = MagicMock()
        request.state.api_key_rate_limit = None
        result = dynamic_rate_limit(request)
        from app.config import settings

        assert result == settings.RATE_LIMIT_DEFAULT
