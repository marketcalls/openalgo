import ipaddress
import logging
import os
from collections.abc import Mapping
from typing import Any

from flask import request

logger = logging.getLogger(__name__)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

#: Cloudflare's addresses, from https://www.cloudflare.com/ips/ (read 1 January 2027).
#: A visitor who comes through a range missing here is seen as that Cloudflare address.
CLOUDFLARE_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "173.245.48.0/20",
        "103.21.244.0/22",
        "103.22.200.0/22",
        "103.31.4.0/22",
        "141.101.64.0/18",
        "108.162.192.0/18",
        "190.93.240.0/20",
        "188.114.96.0/20",
        "197.234.240.0/22",
        "198.41.128.0/17",
        "162.158.0.0/15",
        "104.16.0.0/13",
        "104.24.0.0/14",
        "172.64.0.0/13",
        "131.0.72.0/22",
        "2400:cb00::/32",
        "2606:4700::/32",
        "2803:f800::/32",
        "2405:b500::/32",
        "2405:8100::/32",
        "2a06:98c0::/29",
        "2c0f:f248::/32",
    )
)


def _trust_proxy_headers() -> bool:
    """Whether to honour client-supplied forwarded-IP headers.

    Defaults to False. When False, ``get_real_ip()`` and
    ``get_real_ip_from_environ()`` return the immediate peer only and
    ignore ``X-Forwarded-For`` and ``X-Real-IP``.

    Set ``TRUST_PROXY_HEADERS=TRUE`` in .env ONLY when a reverse proxy
    (nginx / Cloudflare / a load balancer) sits in front of OpenAlgo and
    that proxy is the only path to the gunicorn/Flask listener. The
    ``install.sh``, ``install-docker.sh``, ``install-multi.sh``, and
    ``install-docker-multi-custom-ssl.sh`` scripts set this automatically
    because they configure the proxy as part of the install and bind
    gunicorn on a Unix socket / container-gateway-only port that cannot
    be reached directly from the internet.

    If gunicorn is bound on ``0.0.0.0`` with nothing in front of it,
    leave this OFF — any client could otherwise spoof any source IP just
    by sending forwarded-IP headers themselves, bypassing the IP ban
    list, the per-IP login rate-limiter, the 404 auto-ban tracker, and
    the login-attempt audit log.
    """
    return os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("true", "1", "yes", "t")


def _parse_ip(value: str | None) -> IPAddress | None:
    try:
        ip = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _passes_on_visitors(ip: IPAddress) -> bool:
    """Whether ``ip`` is a tunnel on this machine or Cloudflare, rather than a visitor."""
    return ip.is_loopback or any(ip in network for network in CLOUDFLARE_NETWORKS)


def _named_by_the_proxy(environ: Mapping[str, Any]) -> IPAddress | None:
    """The client our own reverse proxy names, or None when it names none.

    Security: a visitor can send any of these headers. Only two things are the
    proxy's own: ``X-Real-IP``, which nginx overwrites, and the last
    ``X-Forwarded-For`` entry, which every proxy appends. When that address is
    Cloudflare or a tunnel, the entry before it is the one they appended, and
    the search ends there: anything further left is the visitor's own text, and
    a Cloudflare Worker is a visitor with a Cloudflare address.
    ``CF-Connecting-IP`` and ``True-Client-IP`` are never read, because nginx
    passes a visitor's own copy of them on.
    """
    hops = [_parse_ip(hop) for hop in environ.get("HTTP_X_FORWARDED_FOR", "").split(",")]
    connected = _parse_ip(environ.get("HTTP_X_REAL_IP")) or hops[-1]
    if connected is None or not _passes_on_visitors(connected):
        return connected
    if len(hops) > 1 and hops[-1] == connected and hops[-2] is not None:
        return hops[-2]
    return connected


def get_real_ip_from_environ(environ: Mapping[str, Any]) -> str:
    """The client's address, from a WSGI environ.

    For middleware that runs before Flask's request context exists
    (``utils/security_middleware.SecurityMiddleware``). With
    ``TRUST_PROXY_HEADERS`` off it is the address that connected to OpenAlgo;
    with it on, the client the reverse proxy names, see ``_named_by_the_proxy``.
    """
    if _trust_proxy_headers():
        client = _named_by_the_proxy(environ)
        if client is not None:
            return str(client)
    return environ.get("REMOTE_ADDR", "")


def get_real_ip() -> str:
    """The current request's client address, see ``get_real_ip_from_environ``."""
    return get_real_ip_from_environ(request.environ)
