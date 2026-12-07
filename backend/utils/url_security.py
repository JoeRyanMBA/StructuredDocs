"""Shared validation helpers for externally supplied HTTP URLs."""

import ipaddress
import socket
from urllib.parse import urlsplit


def resolve_public_http_url(url: str, resolver=None):
    """Return (parsed URL, pinned public addresses), or (None, [])."""
    resolver = resolver or socket.getaddrinfo
    try:
        parsed = urlsplit(str(url).strip())
        if (
            parsed.scheme.lower() not in ('http', 'https')
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None, []

        host = parsed.hostname.lower().rstrip('.')
        if host in ('localhost', 'localhost.localdomain'):
            return None, []

        port = parsed.port or (443 if parsed.scheme.lower() == 'https' else 80)
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            addresses = list(dict.fromkeys(
                ipaddress.ip_address(item[4][0])
                for item in resolver(host, port, type=socket.SOCK_STREAM)
            ))

        if not addresses or any(not address.is_global for address in addresses):
            return None, []
        return parsed, [str(address) for address in addresses]
    except (OSError, socket.gaierror, ValueError):
        return None, []


def is_public_http_url(url: str) -> bool:
    """Validate a URL for use in outbound HTTP requests or redirects."""
    parsed, _ = resolve_public_http_url(url)
    return parsed is not None
