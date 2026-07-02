"""Tests for SSRF-safe outbound request helpers."""

import socket
from unittest.mock import MagicMock, patch

import pytest

from app.safe_request import (
    MAX_URL_LENGTH,
    UnsafeURLError,
    _resolve_and_validate,
    post_pinned,
)


def _addrinfo(ip: str):
    """Build a getaddrinfo-shaped result for a single address."""
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    sockaddr = (ip, 0, 0, 0) if family == socket.AF_INET6 else (ip, 0)
    return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]


class TestResolveAndValidate:
    def test_rejects_bad_scheme(self):
        with pytest.raises(UnsafeURLError, match="http or https"):
            _resolve_and_validate("ftp://example.com/hook")

    def test_rejects_missing_hostname(self):
        with pytest.raises(UnsafeURLError, match="hostname"):
            _resolve_and_validate("https:///hook")

    def test_rejects_overlong_url(self):
        url = "https://example.com/" + "a" * MAX_URL_LENGTH
        with pytest.raises(UnsafeURLError, match="too long"):
            _resolve_and_validate(url)

    @pytest.mark.parametrize(
        "ip",
        [
            "127.0.0.1",  # loopback
            "10.0.0.5",  # private
            "192.168.1.1",  # private
            "172.16.0.1",  # private
            "169.254.169.254",  # link-local (cloud metadata)
            "0.0.0.0",  # unspecified
            "224.0.0.1",  # multicast
            "::1",  # IPv6 loopback
            "fd00::1",  # IPv6 unique-local (private)
        ],
    )
    def test_rejects_forbidden_ips(self, ip):
        with patch("app.safe_request.socket.getaddrinfo", return_value=_addrinfo(ip)):
            with pytest.raises(UnsafeURLError, match="private, loopback, or reserved"):
                _resolve_and_validate("https://example.com/hook")

    def test_rejects_if_any_resolved_ip_is_forbidden(self):
        mixed = _addrinfo("93.184.216.34") + _addrinfo("10.0.0.5")
        with patch("app.safe_request.socket.getaddrinfo", return_value=mixed):
            with pytest.raises(UnsafeURLError):
                _resolve_and_validate("https://example.com/hook")

    def test_rejects_unresolvable_hostname(self):
        with patch("app.safe_request.socket.getaddrinfo", side_effect=socket.gaierror):
            with pytest.raises(UnsafeURLError, match="cannot be resolved"):
                _resolve_and_validate("https://nonexistent.example/hook")

    def test_accepts_public_ip_and_returns_pin(self):
        with patch("app.safe_request.socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")):
            parsed, pinned_ip = _resolve_and_validate("https://example.com/hook")
        assert parsed.hostname == "example.com"
        assert pinned_ip == "93.184.216.34"


class TestPostPinned:
    def _run(self, url, ip, status_code=200):
        mock_response = MagicMock()
        mock_response.status_code = status_code
        mock_response.is_redirect = 300 <= status_code < 400
        mock_session = MagicMock()
        mock_session.post.return_value = mock_response
        mock_session.__enter__ = MagicMock(return_value=mock_session)
        mock_session.__exit__ = MagicMock(return_value=False)

        with (
            patch("app.safe_request.socket.getaddrinfo", return_value=_addrinfo(ip)),
            patch("app.safe_request.requests.Session", return_value=mock_session),
        ):
            response = post_pinned(url, data="{}", headers={"Content-Type": "application/json"})
        return mock_session, response

    def test_connects_to_pinned_ip_with_host_header(self):
        mock_session, _ = self._run("https://example.com/hook", "93.184.216.34")
        call = mock_session.post.call_args
        assert call[0][0] == "https://93.184.216.34/hook"
        assert call[1]["headers"]["Host"] == "example.com"
        assert call[1]["allow_redirects"] is False

    def test_preserves_explicit_port(self):
        mock_session, _ = self._run("http://example.com:8080/hook", "93.184.216.34")
        call = mock_session.post.call_args
        assert call[0][0] == "http://93.184.216.34:8080/hook"
        assert call[1]["headers"]["Host"] == "example.com:8080"

    def test_brackets_ipv6_literal(self):
        mock_session, _ = self._run("https://example.com/hook", "2606:2800:220:1::1")
        call = mock_session.post.call_args
        assert call[0][0] == "https://[2606:2800:220:1::1]/hook"

    def test_mounts_pinned_adapter_for_https(self):
        mock_session, _ = self._run("https://example.com/hook", "93.184.216.34")
        mock_session.mount.assert_called_once()
        assert mock_session.mount.call_args[0][0] == "https://"

    def test_no_tls_adapter_for_http(self):
        mock_session, _ = self._run("http://example.com/hook", "93.184.216.34")
        mock_session.mount.assert_not_called()

    def test_rejects_redirect_response(self):
        with pytest.raises(UnsafeURLError, match="redirect"):
            self._run("https://example.com/hook", "93.184.216.34", status_code=302)

    def test_rejects_private_ip_before_connecting(self):
        mock_session = MagicMock()
        with (
            patch(
                "app.safe_request.socket.getaddrinfo",
                return_value=_addrinfo("169.254.169.254"),
            ),
            patch("app.safe_request.requests.Session", return_value=mock_session),
        ):
            with pytest.raises(UnsafeURLError):
                post_pinned("https://example.com/hook", data="{}", headers={})
        mock_session.post.assert_not_called()
