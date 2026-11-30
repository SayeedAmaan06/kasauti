"""Which URLs a target or a judge may call. Owned by the lead."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata.azure.internal"})


def check_target_url(url: str) -> None:
    """Refuse a target URL that would send secrets in clear text or reach link-local hosts.

    ``https`` is required except for loopback hosts, where a product's own dev
    server runs. Cloud metadata endpoints and link-local addresses are refused.
    """
    parts = urlsplit(url)
    # A trailing dot names the same host; strip it so it cannot dodge the checks below.
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme not in {"http", "https"} or not host:
        raise ValueError("a target url must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise ValueError("a target url may not carry credentials; use env and headers")
    if host in _METADATA_HOSTS:
        raise ValueError("a target url may not point at a cloud metadata endpoint")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and address.is_link_local:
        raise ValueError("a target url may not point at a link-local address")
    loopback = host in _LOOPBACK_HOSTS or (address is not None and address.is_loopback)
    if parts.scheme == "http" and not loopback:
        raise ValueError("a target url must use https unless the host is loopback")
