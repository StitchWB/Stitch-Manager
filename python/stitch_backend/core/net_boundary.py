"""Network transport boundary helpers.

Centralizes the only IP question security code may ask: who is the direct
transport peer, and when is forwarded client metadata trustworthy enough to
refine that answer?

Security model:

* the direct TCP peer is authoritative and must be loopback for local-machine
  trust;
* ``X-Forwarded-For``/``X-Real-IP``/``Forwarded`` are client-controlled and
  are never used unless the direct peer is inside ``trusted_proxy_cidrs``;
* forwarding headers from an untrusted peer fail closed for machine-owner
  trust (they are evidence of an unaccounted proxy path, never a bypass);
* trusted-proxy chains are resolved right-to-left so a proxy that appends the
  real client after a spoofed client-supplied prefix does not honor the spoof.
"""

from __future__ import annotations

import ipaddress
import logging
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)

_FORWARDING_HEADER_NAMES = ("x-forwarded-for", "x-real-ip", "forwarded")


def parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse an IP literal, unwrapping IPv4-mapped IPv6 forms; fail closed."""
    if not value:
        return None
    text = value.strip()
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_loopback_ip(value: str | None) -> bool:
    """True for 127.0.0.0/8, ::1, and IPv4-mapped loopback spellings."""
    ip = parse_ip(value)
    return ip is not None and ip.is_loopback


def is_loopback_bind_host(host: str | None) -> bool:
    """True when a configured bind host is loopback-only (not a wildcard)."""
    if not host:
        return False
    if host.strip().lower() == "localhost":
        return True
    return is_loopback_ip(host)


@lru_cache(maxsize=32)
def _parse_trusted_proxy_networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in raw.split(","):
        entry = part.strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            # Fail closed: a typo must not accidentally widen trust.  The bad
            # entry is ignored; valid entries in the same setting still apply.
            logger.warning("Ignoring invalid trusted proxy CIDR %r", entry)
    return tuple(networks)


def trusted_proxy_networks(settings: Any | None = None) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Configured proxy CIDRs whose forwarding headers may be trusted."""
    if settings is None:
        from stitch_backend.config import get_settings

        settings = get_settings()
    raw = getattr(settings, "trusted_proxy_cidrs", "") or ""
    return _parse_trusted_proxy_networks(str(raw))


def _direct_peer_value(conn: Any) -> str | None:
    client = getattr(conn, "client", None)
    if client is None:
        return None
    host = getattr(client, "host", None)
    if host is None and isinstance(client, tuple) and client:
        host = client[0]
    return str(host) if host else None


def direct_peer_ip(conn: Any) -> str | None:
    """Canonical direct TCP peer IP, or ``None`` when absent/invalid."""
    ip = parse_ip(_direct_peer_value(conn))
    return str(ip) if ip is not None else None


def direct_peer_is_loopback(conn: Any) -> bool:
    """True only when the direct TCP peer itself is loopback."""
    ip = parse_ip(_direct_peer_value(conn))
    return ip is not None and ip.is_loopback


def _headers(conn: Any) -> Any:
    return getattr(conn, "headers", None) or {}


def _header(conn: Any, name: str) -> str:
    headers = _headers(conn)
    try:
        value = headers.get(name, "")
    except AttributeError:
        return ""
    if not value and isinstance(headers, dict):
        # Starlette Headers is already case-insensitive; plain dicts in tests
        # and lightweight websocket fakes are not.
        lowered = name.lower()
        value = next(
            (item_value for item_name, item_value in headers.items() if str(item_name).lower() == lowered),
            "",
        )
    return str(value or "")


def forwarded_for_entries(conn: Any) -> list[str]:
    raw = _header(conn, "x-forwarded-for")
    return [part.strip() for part in raw.split(",") if part.strip()]


def has_forwarding_headers(conn: Any) -> bool:
    """True when the request claims to have traversed a forwarding proxy."""
    return any(_header(conn, name).strip() for name in _FORWARDING_HEADER_NAMES)


def _ip_in_networks(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, networks: tuple[Any, ...]) -> bool:
    return any(ip in network for network in networks)


def direct_peer_is_trusted_proxy(conn: Any, settings: Any | None = None) -> bool:
    """True when the direct peer is an operator-configured trusted proxy."""
    ip = parse_ip(_direct_peer_value(conn))
    return ip is not None and _ip_in_networks(ip, trusted_proxy_networks(settings))


def resolve_client_ip(conn: Any, settings: Any | None = None) -> str | None:
    """Resolve the best client IP for throttling/audit without trusting spoofable input.

    Untrusted peers always resolve to their direct TCP address, no matter what
    forwarding headers they supply.  For a configured trusted proxy, XFF is
    walked right-to-left past trusted proxy hops; malformed chains return
    ``None`` (fail closed).  ``X-Real-IP`` is a single-hop fallback only when
    the peer is trusted.  The RFC ``Forwarded`` header is deliberately not
    interpreted yet; its presence therefore cannot broaden trust.
    """
    peer = parse_ip(_direct_peer_value(conn))
    if peer is None:
        return None

    networks = trusted_proxy_networks(settings)
    if not _ip_in_networks(peer, networks):
        return str(peer)

    entries = forwarded_for_entries(conn)
    if entries:
        parsed: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
        for raw in entries:
            ip = parse_ip(raw)
            if ip is None:
                return None
            parsed.append(ip)
        for ip in reversed(parsed):
            if _ip_in_networks(ip, networks):
                continue
            return str(ip)
        # Every visible hop is trusted infrastructure.  The leftmost entry is
        # the best remaining approximation (standard XFF chain semantics).
        return str(parsed[0])

    real_ip = _header(conn, "x-real-ip").strip()
    if real_ip:
        ip = parse_ip(real_ip)
        return str(ip) if ip is not None else None

    if _header(conn, "forwarded").strip():
        return None
    return str(peer)


def client_ip_for_throttle(conn: Any, settings: Any | None = None) -> str:
    """Client key for rate limits: trusted-proxy-aware, never XFF-spoofable."""
    return resolve_client_ip(conn, settings) or direct_peer_ip(conn) or "unknown"


def is_local_operator_connection(conn: Any, settings: Any | None = None) -> bool:
    """True only for a genuine local machine operator connection.

    The direct peer must be loopback.  Forwarding metadata makes the decision
    stricter, never weaker: untrusted forwarding metadata fails closed, while
    metadata from a configured trusted proxy must still resolve back to a
    loopback client.
    """
    if not direct_peer_is_loopback(conn):
        return False
    if not has_forwarding_headers(conn):
        return True
    if not direct_peer_is_trusted_proxy(conn, settings):
        return False
    resolved = resolve_client_ip(conn, settings)
    return is_loopback_ip(resolved)
