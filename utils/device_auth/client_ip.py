"""The one way device sign-in reads a client's address and network.

Every place this feature uses a client's address (the origin shown to the
approver, the same-or-different-network rule, rate limits and caps,
``last_used_ip``, the audit log) uses this resolver, never
``utils.ip_helper.get_real_ip()`` or ``request.remote_addr`` directly (I-2,
I-8). ``get_real_ip()`` prefers ``CF-Connecting-IP`` and ``True-Client-IP``,
which the official nginx blocks pass through from the client untouched, so a
request from the internet could claim to come from the trader's own network.

1. The peer is ``REMOTE_ADDR``; an empty peer is a Unix socket.
2. A trusted peer (``DEVICE_AUTH_TRUSTED_PROXIES``) may name the client in one
   header (``DEVICE_AUTH_CLIENT_IP_HEADER``, default ``X-Real-IP``, which the
   official nginx sets from ``$remote_addr``); for ``X-Forwarded-For`` the
   right-most entry. A missing or unparseable value falls back to the peer.
3. Any other peer is the client, and every forwarded header is ignored.
   ``X-Forwarded-Host`` is never read; ``X-Forwarded-Proto`` only from a
   trusted peer.

Docker: inside a container every connection arrives from the bridge gateway.
Unless ``docker_gateway`` is trusted, an address equal to it is ``unknown``:
never the same network as anything, never counted toward the IP ban.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import struct
from collections.abc import Mapping
from pathlib import Path

from utils.logging import get_logger

logger = get_logger(__name__)

LOCAL_NETWORK = "local network"
INTERNET = "internet"
UNKNOWN = "unknown"

DEFAULT_TRUSTED = "local"
DEFAULT_HEADER = "X-Real-IP"
_PROC_ROUTE = Path("/proc/net/route")

_LOCAL_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

#: (raw setting, parsed) for DEVICE_AUTH_TRUSTED_PROXIES. Replaced whole.
_parsed_trust: tuple[str, tuple[bool, bool, tuple]] | None = None
_gateway_cache: list = []


def _parse_ip(value) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if not value or len(value) > 64:
        return None
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address) and ip.scope_id:
        return ipaddress.IPv6Address(str(ip).split("%", 1)[0])
    return ip


def _read_default_gateway(path: Path = _PROC_ROUTE) -> str | None:
    """The default route's gateway from ``/proc/net/route``, or None."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 3 or fields[1] != "00000000":
            continue
        try:
            return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
        except (ValueError, struct.error, OSError):
            return None
    return None


def _in_container() -> bool:
    return os.path.exists("/.dockerenv")


def _docker_gateway() -> str | None:
    """The container's gateway, read once; None outside a container."""
    if not _gateway_cache:
        _gateway_cache.append(_read_default_gateway() if _in_container() else None)
    return _gateway_cache[0]


def _trust() -> tuple[bool, bool, tuple]:
    """(trust local peers, trust the docker gateway, extra networks)."""
    global _parsed_trust
    raw = os.getenv("DEVICE_AUTH_TRUSTED_PROXIES")
    raw = DEFAULT_TRUSTED if raw is None else raw.strip().strip("'\"")
    cached = _parsed_trust
    if cached is not None and cached[0] == raw:
        return cached[1]
    local = docker = False
    nets = []
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if "none" in (p.lower() for p in parts):
        parsed = (False, False, ())
    else:
        for part in parts:
            lowered = part.lower()
            if lowered == "local":
                local = True
            elif lowered == "docker_gateway":
                docker = True
            else:
                try:
                    nets.append(ipaddress.ip_network(part, strict=False))
                except ValueError:
                    logger.warning(
                        f"DEVICE_AUTH_TRUSTED_PROXIES has an entry that is not an address: {part!r}"
                    )
        parsed = (local, docker, tuple(nets))
    _parsed_trust = (raw, parsed)
    return parsed


def _peer_is_trusted(peer: str) -> bool:
    local, docker, nets = _trust()
    if not peer:
        # A Unix socket: how the installers' nginx reaches gunicorn.
        return local
    ip = _parse_ip(peer)
    if ip is None:
        return False
    if local and ip.is_loopback:
        return True
    if docker:
        gateway = _docker_gateway()
        if gateway is not None and str(ip) == gateway:
            return True
    return any(ip.version == net.version and ip in net for net in nets)


def _header(headers: Mapping[str, str], name: str) -> str | None:
    value = headers.get(name)
    if value is None and isinstance(headers, dict):
        lowered = name.lower()
        for key, candidate in headers.items():
            if isinstance(key, str) and key.lower() == lowered:
                return candidate
    return value


def _header_name() -> str:
    raw = os.getenv("DEVICE_AUTH_CLIENT_IP_HEADER")
    raw = (raw or "").strip().strip("'\"")
    return raw or DEFAULT_HEADER


def client_address_from_headers(peer: str | None, headers: Mapping[str, str]) -> str:
    """The client's address from the connection's peer and its headers.

    Also used by the WebSocket proxy with its handshake headers.

    Returns:
        The address as a normalised string; the peer (``""`` for a Unix
        socket) when the peer is not trusted or names nobody parseable.
    """
    peer_ip = _parse_ip(peer or "")
    peer_str = str(peer_ip) if peer_ip is not None else (peer or "").strip()
    if not _peer_is_trusted(peer_str):
        return peer_str
    name = _header_name()
    value = _header(headers, name)
    if isinstance(value, str) and value:
        if name.lower() == "x-forwarded-for":
            value = value.split(",")[-1]
        ip = _parse_ip(value)
        if ip is not None:
            return str(ip)
    return peer_str


def client_address() -> str:
    """The current Flask request's client address."""
    from flask import request

    return client_address_from_headers(request.environ.get("REMOTE_ADDR", ""), request.headers)


def request_is_tls() -> bool:
    """Whether the current request arrived over TLS, directly or via a trusted proxy."""
    from flask import request

    if request.environ.get("wsgi.url_scheme") == "https":
        return True
    peer = request.environ.get("REMOTE_ADDR", "")
    peer_ip = _parse_ip(peer)
    if not _peer_is_trusted(str(peer_ip) if peer_ip is not None else (peer or "")):
        return False
    proto = request.headers.get("X-Forwarded-Proto", "")
    return proto.split(",")[-1].strip().lower() == "https"


def network_class(ip: str) -> str:
    """``local network``, ``internet`` or ``unknown``."""
    parsed = _parse_ip(ip)
    if parsed is None or parsed.is_unspecified or parsed.is_multicast:
        return UNKNOWN
    gateway = _docker_gateway()
    if gateway is not None and str(parsed) == gateway:
        # Trusted or not, the gateway's own address is never a real client.
        return UNKNOWN
    if any(parsed.version == net.version and parsed in net for net in _LOCAL_NETS):
        return LOCAL_NETWORK
    return INTERNET


def same_network(a: str, b: str) -> bool:
    """Equal addresses, two local ones, or two public ones in one /24 (IPv4) or /64 (IPv6)."""
    class_a, class_b = network_class(a), network_class(b)
    if UNKNOWN in (class_a, class_b):
        return False
    ip_a, ip_b = _parse_ip(a), _parse_ip(b)
    if ip_a == ip_b:
        return True
    if class_a == LOCAL_NETWORK and class_b == LOCAL_NETWORK:
        return True
    if class_a != INTERNET or class_b != INTERNET or ip_a.version != ip_b.version:
        return False
    prefix = 24 if ip_a.version == 4 else 64
    return ip_b in ipaddress.ip_network(f"{ip_a}/{prefix}", strict=False)


def counts_toward_ban(ip: str) -> bool:
    """False for an ``unknown`` address: banning the Docker gateway bans everyone."""
    return network_class(ip) != UNKNOWN


def check_docker_gateway_trust() -> bool:
    """At startup: warn once when running in a container whose gateway is not trusted.

    Returns:
        True when the warning was logged.
    """
    gateway = _docker_gateway()
    if gateway is None:
        return False
    _local, docker, _nets = _trust()
    if docker:
        return False
    logger.warning(
        "Device sign-in: OpenAlgo runs in a container and every connection arrives from "
        f"its gateway {gateway}, so it cannot tell your own network from the internet and "
        "treats every device approval as coming from a different network. If the host's "
        "nginx is in front of this container, set DEVICE_AUTH_TRUSTED_PROXIES = "
        "'local,docker_gateway' in .env and restart."
    )
    return True


__all__ = [
    "INTERNET",
    "LOCAL_NETWORK",
    "UNKNOWN",
    "check_docker_gateway_trust",
    "client_address",
    "client_address_from_headers",
    "counts_toward_ban",
    "network_class",
    "request_is_tls",
    "same_network",
]
