"""SSRF-safe outbound HTTP requests for user-provided URLs.

Validates the target URL, resolves the hostname exactly once, rejects
private/internal addresses, and pins the connection to the validated IP so a
DNS rebinding between validation and delivery cannot redirect the request
into the internal network. Redirects are never followed.

This module must stay importable from Celery workers — no FastAPI imports.
"""

import ipaddress
import socket
from urllib.parse import ParseResult, urlparse, urlunparse

import requests
from requests.adapters import HTTPAdapter

MAX_URL_LENGTH = 500  # Matches WebhookCreate schema and webhooks.url column


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF validation or delivery safety checks."""


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def _resolve_and_validate(url: str) -> tuple[ParseResult, str]:
    """Validate a user-provided URL and resolve it to a safe, pinned IP.

    Returns the parsed URL and the validated IP address to connect to.
    Raises UnsafeURLError on any validation failure.
    """
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeURLError(f"URL too long (max {MAX_URL_LENGTH} chars)")

    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError("URL must use http or https scheme")

    hostname = parsed.hostname
    if not hostname:
        raise UnsafeURLError("URL must have a valid hostname")

    try:
        resolved = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror:
        raise UnsafeURLError(f"URL hostname cannot be resolved: {hostname}")

    if not resolved:
        raise UnsafeURLError(f"URL hostname cannot be resolved: {hostname}")

    for _family, _, _, _, sockaddr in resolved:
        ip = ipaddress.ip_address(sockaddr[0])
        if _is_forbidden_ip(ip):
            raise UnsafeURLError(
                "URL must not point to a private, loopback, or reserved IP address"
            )

    return parsed, resolved[0][4][0]


class _PinnedHostnameAdapter(HTTPAdapter):
    """HTTPS adapter for connecting to an IP while validating TLS against
    the original hostname (SNI + certificate hostname check)."""

    def __init__(self, hostname: str, **kwargs):
        self._hostname = hostname
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        pool_kwargs["server_hostname"] = self._hostname
        pool_kwargs["assert_hostname"] = self._hostname
        super().init_poolmanager(connections, maxsize, block, **pool_kwargs)


def post_pinned(url: str, *, data: str, headers: dict, timeout: int = 10) -> requests.Response:
    """POST to a user-provided URL with SSRF protections.

    Re-validates the URL, resolves the hostname once, and connects to the
    validated IP (closing the DNS-rebinding TOCTOU window). Redirects are
    not followed; a 3xx response is treated as an unsafe delivery attempt.
    """
    parsed, pinned_ip = _resolve_and_validate(url)
    hostname = parsed.hostname

    ip_literal = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    netloc = ip_literal if parsed.port is None else f"{ip_literal}:{parsed.port}"
    pinned_url = urlunparse(parsed._replace(netloc=netloc))

    request_headers = dict(headers)
    host_header = hostname if parsed.port is None else f"{hostname}:{parsed.port}"
    request_headers["Host"] = host_header

    with requests.Session() as session:
        if parsed.scheme == "https":
            session.mount("https://", _PinnedHostnameAdapter(hostname))
        response = session.post(
            pinned_url,
            data=data,
            headers=request_headers,
            timeout=timeout,
            allow_redirects=False,
        )

    if response.is_redirect or 300 <= response.status_code < 400:
        raise UnsafeURLError(
            f"Refusing to follow redirect (HTTP {response.status_code}) from {url}"
        )

    return response
