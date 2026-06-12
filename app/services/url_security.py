from __future__ import annotations

import ipaddress
from urllib.parse import urlparse


_ALLOWED_EXTERNAL_SCHEMES = {"http", "https"}
_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain"}
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local")


def _clean_url(raw: str | None) -> str:
    value = str(raw or "").strip()
    if not value:
        return ""
    if any(ch.isspace() for ch in value):
        return ""
    return value


def _hostname_is_safe(hostname: str | None, *, allow_private: bool) -> bool:
    host = (hostname or "").strip().strip(".").lower()
    if not host:
        return False
    if host in _BLOCKED_HOSTNAMES or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    if allow_private:
        return True
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def safe_external_http_url(raw: str | None, *, allow_private: bool = False) -> str:
    value = _clean_url(raw)
    if not value:
        return ""
    try:
        parsed = urlparse(value)
    except ValueError:
        return ""
    if (parsed.scheme or "").lower() not in _ALLOWED_EXTERNAL_SCHEMES:
        return ""
    if not parsed.netloc or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    if not _hostname_is_safe(parsed.hostname, allow_private=allow_private):
        return ""
    return value
