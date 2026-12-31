"""The one way device sign-in reads a client's address and network.

Every place this feature uses a client's address (the origin shown to the
approver, the same-or-different-network rule, rate limits and caps,
``last_used_ip``, the audit log) uses this resolver, never
``utils.ip_helper.get_real_ip()`` or ``request.remote_addr`` directly (I-2,
I-8). ``get_real_ip()`` prefers ``CF-Connecting-IP`` and ``True-Client-IP``,
which the official nginx blocks pass through from the client untouched, so a
request from the internet could claim to come from the trader's own network.

1. The peer is ``REMOTE_ADDR``; an empty peer is a Unix socket.
2. A trusted peer (the admin's "Trusted proxies", default ``local``) may name
   the client in one header (the admin's "Client IP header", default
   ``X-Real-IP``, which the official nginx sets from ``$remote_addr``; both on
   Admin, Device sign-in, Advanced, read when used); for ``X-Forwarded-For`` the
   right-most entry that is not itself a trusted proxy (each proxy appends
   the address it saw, so a tunnel in front of nginx is read through).
3. From a trusted peer the client is ``unknown`` (fail safe) when that proxy
   did not name it in a way this can rely on: the configured header is
   missing or names no address while another forwarding header is present
   (OpenAlgo's own ngrok tunnel, cloudflared or Caddy on the same machine
   send ``X-Forwarded-For``, not ``X-Real-IP``); or, for ``X-Real-IP``, the
   right-most ``X-Forwarded-For`` entry is another address (the official
   nginx sets both from ``$remote_addr``, so the client's own ``X-Real-IP``
   came through a proxy that passes it on), or the address named is itself a
   trusted proxy with an earlier hop listed (a tunnel in front of nginx).
   Falling back to the peer there would make every client of the tunnel
   ``127.0.0.1``, "your local network". With no forwarding header at all the
   peer is the client.
4. Any other peer is the client, and every forwarded header is ignored.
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
#: What a Docker install behind the host's nginx trusts.
DOCKER_TRUSTED = "local,docker_gateway"
_PROC_ROUTE = Path("/proc/net/route")

#: Headers a proxy names its client in. From a trusted peer, one of these
#: without a usable configured header is a proxy this install was not set up
#: for, so its client is unknown rather than the proxy's own address.
FORWARDING_HEADERS = (
    "X-Real-IP",
    "X-Forwarded-For",
    "Forwarded",
    "CF-Connecting-IP",
    "True-Client-IP",
)

#: Where the admin changes the two settings this module reads.
WHERE = "Admin, Device sign-in, Advanced"

#: The operator's next step, in a warning about an unknown client.
_FIX = (
    "If that is your own tunnel or reverse proxy (ngrok, cloudflared, Caddy), set "
    f"Client IP header to X-Forwarded-For in {WHERE}."
)
_FIX_OTHER_HEADER = f"Set Client IP header in {WHERE} to the header that proxy names the device in."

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

#: (raw setting, parsed) for the trusted proxies. Replaced whole.
_parsed_trust: tuple[str, tuple[bool, bool, tuple]] | None = None
_gateway_cache: list = []
#: Why a client was unknown, for the warnings already logged (at most three).
_warned: set[str] = set()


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


def _settings():
    """The admin's settings in force now (cached for a few seconds, see settings.py)."""
    from utils.device_auth import settings

    return settings.current()


def parse_trusted_proxies(raw: str) -> tuple[tuple[bool, bool, tuple], list[str]]:
    """Parse the trusted-proxies setting.

    Comma-separated: ``local`` (a loopback or Unix-socket peer),
    ``docker_gateway`` (the container's gateway), IP addresses and CIDR
    ranges; ``none`` anywhere trusts nobody.

    Returns:
        ((trust local peers, trust the docker gateway, extra networks),
        the entries that are none of those, which are skipped).
    """
    local = docker = False
    nets = []
    bad: list[str] = []
    parts = [p.strip() for p in (raw or "").split(",") if p.strip()]
    for part in parts:
        lowered = part.lower()
        if lowered == "none":
            continue
        if lowered == "local":
            local = True
        elif lowered == "docker_gateway":
            docker = True
        else:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                bad.append(part)
    if "none" in (p.lower() for p in parts):
        return (False, False, ()), bad
    return (local, docker, tuple(nets)), bad


def _trust() -> tuple[bool, bool, tuple]:
    """(trust local peers, trust the docker gateway, extra networks)."""
    global _parsed_trust
    raw = (_settings().trusted_proxies or DEFAULT_TRUSTED).strip().strip("'\"")
    cached = _parsed_trust
    if cached is not None and cached[0] == raw:
        return cached[1]
    parsed, bad = parse_trusted_proxies(raw)
    for part in bad:
        # The admin page refuses these; only a hand-edited row can hold one.
        logger.warning(f"Device sign-in: a trusted proxy entry is not an address: {part!r}")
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
    try:
        value = headers.get(name)
    except LookupError:
        # The WebSocket handshake's Headers refuse get() for a header sent
        # twice; join the lines as a WSGI server does.
        get_all = getattr(headers, "get_all", None)
        value = ", ".join(get_all(name)) if get_all is not None else None
    if value is None and isinstance(headers, dict):
        lowered = name.lower()
        for key, candidate in headers.items():
            if isinstance(key, str) and key.lower() == lowered:
                return candidate
    return value


def _header_name() -> str:
    raw = (_settings().client_ip_header or "").strip().strip("'\"")
    return raw or DEFAULT_HEADER


def _forwarded_for(headers: Mapping[str, str]) -> list[str]:
    """The ``X-Forwarded-For`` entries, nearest hop last; empty entries dropped."""
    value = _header(headers, "X-Forwarded-For")
    if not isinstance(value, str):
        return []
    return [entry.strip() for entry in value.split(",") if entry.strip()]


def _client_from_hops(hops: list[str]):
    """The right-most hop that is not a trusted proxy, or None.

    Every proxy appends the address it saw, so the entries right of the
    client are the proxies on the way; when all of them are trusted, the
    left-most is the client. An entry that is no address ends the walk with
    no client.
    """
    client = None
    for entry in reversed(hops):
        ip = _parse_ip(entry)
        if ip is None:
            return None
        client = ip
        if not _peer_is_trusted(str(ip)):
            break
    return client


def _unknown(reason: str, message: str, fix: str = _FIX) -> str:
    """The address of a client a trusted proxy did not name reliably; warns once."""
    if reason not in _warned:
        _warned.add(reason)
        logger.warning(f"Device sign-in: {message} {fix}")
    return UNKNOWN


def client_address_from_headers(peer: str | None, headers: Mapping[str, str]) -> str:
    """The client's address from the connection's peer and its headers.

    Also used by the WebSocket proxy with its handshake headers.

    Returns:
        The address as a normalised string: the peer (``""`` for a Unix
        socket) when the peer is not trusted or the request carries no
        forwarding header; ``unknown`` when a trusted peer forwarded the
        request without naming its client reliably (see the module notes).
    """
    peer_ip = _parse_ip(peer or "")
    peer_str = str(peer_ip) if peer_ip is not None else (peer or "").strip()
    if not _peer_is_trusted(peer_str):
        return peer_str
    headers = headers if headers is not None else {}
    name = _header_name()
    hops = _forwarded_for(headers)
    if name.lower() == "x-forwarded-for":
        client = _client_from_hops(hops)
    else:
        value = _header(headers, name)
        client = _parse_ip(value) if isinstance(value, str) else None
        if client is not None and name.lower() == "x-real-ip" and hops:
            if _parse_ip(hops[-1]) != client:
                return _unknown(
                    "mismatch",
                    "a request reached OpenAlgo through a proxy on this machine that passed "
                    "on the X-Real-IP the request came with instead of setting its own, so "
                    "OpenAlgo cannot tell where requests through it come from and treats "
                    "every device approval through it as coming from a different network.",
                )
            if len(hops) > 1 and _peer_is_trusted(str(client)):
                return _unknown(
                    "chained",
                    "requests reach OpenAlgo through two proxies on this machine (a tunnel "
                    "in front of nginx, say), so OpenAlgo cannot tell where they come from "
                    "and treats every device approval through them as coming from a "
                    "different network.",
                )
    if client is not None:
        return str(client)
    if any(_header(headers, other) is not None for other in FORWARDING_HEADERS):
        return _unknown(
            "unnamed",
            f"requests reach OpenAlgo through a proxy on this machine that does not "
            f"name the device in {name}, so OpenAlgo cannot tell where they come from "
            "and treats every device approval through it as coming from a different "
            "network.",
            _FIX_OTHER_HEADER if name.lower() == "x-forwarded-for" else _FIX,
        )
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
        f"nginx is in front of this container, set Trusted proxies to {DOCKER_TRUSTED} in "
        f"{WHERE}."
    )
    return True


def docker_gateway_untrusted() -> str | None:
    """The container's gateway when OpenAlgo runs in one that does not trust it, else None.

    For the admin page's hint; logs nothing.
    """
    gateway = _docker_gateway()
    if gateway is None:
        return None
    _local, docker, _nets = _trust()
    return None if docker else gateway


__all__ = [
    "INTERNET",
    "LOCAL_NETWORK",
    "UNKNOWN",
    "check_docker_gateway_trust",
    "client_address",
    "client_address_from_headers",
    "counts_toward_ban",
    "docker_gateway_untrusted",
    "network_class",
    "parse_trusted_proxies",
    "request_is_tls",
    "same_network",
]
