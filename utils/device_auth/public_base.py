"""Every URL a device receives, built from the address the device used.

``HOST_SERVER`` (often ``http://127.0.0.1:5000``) and ``MCP_PUBLIC_URL`` are
never used for device links, because a phone cannot reach ``127.0.0.1``.

1. The host is the request's ``Host`` header (never ``X-Forwarded-Host``,
   which the official nginx blocks pass through from the client), accepted only
   as a hostname, an IPv4 address or a bracketed IPv6 address with an optional
   port, at most 255 characters. Anything else is :class:`InvalidHost`.
2. The scheme is ``https`` when the request arrived over TLS, or through a
   trusted proxy that said so, or the host is ``HOST_SERVER``'s and that is
   ``https``. Otherwise ``http``.

Echoing the Host into the device's own links is safe: they go back only to the
device that sent the request. Showing it to the approver is different, so the
approval page names it only when :func:`host_is_recognised`.
"""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import urlsplit

import psutil

from utils.device_auth.client_ip import request_is_tls
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_HOST_LENGTH = 255
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_machine: list[frozenset[str]] = []


class InvalidHost(ValueError):
    """The request's Host header is not a plain host and optional port."""


def parse_host(raw: str | None) -> tuple[str, int | None] | None:
    """Split a Host header into (host, port), or None when it is not acceptable.

    The host is lowercased; an IPv6 address keeps its brackets.
    """
    if not isinstance(raw, str) or not raw or len(raw) > MAX_HOST_LENGTH:
        return None
    if raw != raw.strip() or any(c.isspace() for c in raw):
        return None
    if any(c in raw for c in "@/\\?#%"):
        return None
    value = raw.lower()
    port: int | None = None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        host = value[: end + 1]
        rest = value[end + 1 :]
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return None
        if rest:
            if not rest.startswith(":"):
                return None
            port_text = rest[1:]
        else:
            port_text = None
    else:
        if value.count(":") > 1:
            return None
        host, sep, port_text = value.partition(":")
        if not sep:
            port_text = None
        if not host:
            return None
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            labels = host.rstrip(".").split(".") if host != "." else []
            if not labels or not all(_LABEL.match(label) for label in labels):
                return None
    if port_text is not None:
        if not port_text.isdigit() or len(port_text) > 5:
            return None
        port = int(port_text)
        if not 0 < port < 65536:
            return None
    return host, port


def _hostname(raw: str) -> str | None:
    parsed = parse_host(raw)
    return parsed[0] if parsed else None


def _url_host(url: str | None) -> str | None:
    if not url:
        return None
    try:
        split = urlsplit(url.strip().strip("'\""))
    except ValueError:
        return None
    if not split.hostname:
        return None
    host = split.hostname.lower()
    return f"[{host}]" if ":" in host else host


def device_facing_base() -> str:
    """``scheme://host[:port]`` from the current request's Host, with no path.

    Raises:
        InvalidHost: The Host header is not acceptable.
    """
    from flask import request

    raw = request.headers.get("Host", "")
    parsed = parse_host(raw)
    if parsed is None:
        raise InvalidHost(raw[:64])
    host, port = parsed
    scheme = "http"
    if request_is_tls():
        scheme = "https"
    else:
        server = os.getenv("HOST_SERVER", "")
        if server.strip().lower().startswith("https://") and _url_host(server) == host:
            scheme = "https"
    return f"{scheme}://{host}" + (f":{port}" if port is not None else "")


def _is_loopback(host: str | None) -> bool:
    if not host:
        return True
    host = host.strip().strip("'\"").strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def websocket_hint(base: str) -> dict:
    """Where the device's live feed is, as discovery reports it.

    ``WEBSOCKET_URL`` as configured when its host is the host the device used
    (a domain install: ``wss://demo.openalgo.in/ws``); otherwise
    ``ws://<host>:<WEBSOCKET_PORT>`` (``wss`` when the base is https), and
    ``reachable_from_network`` is False when ``WEBSOCKET_HOST`` is loopback.
    """
    split = urlsplit(base)
    request_host = _url_host(base)
    configured = (os.getenv("WEBSOCKET_URL") or "").strip().strip("'\"")
    if configured and _url_host(configured) == request_host:
        return {"url": configured, "auth_field": "access_token", "reachable_from_network": True}
    try:
        port = int((os.getenv("WEBSOCKET_PORT") or "8765").strip().strip("'\""))
    except ValueError:
        port = 8765
    scheme = "wss" if split.scheme == "https" else "ws"
    reachable = not _is_loopback(os.getenv("WEBSOCKET_HOST", "127.0.0.1"))
    return {
        "url": f"{scheme}://{request_host}:{port}",
        "auth_field": "access_token",
        "reachable_from_network": reachable,
    }


def _reset_for_tests() -> None:
    _machine.clear()


def _machine_addresses() -> frozenset[str]:
    """This machine's own addresses, read once."""
    if not _machine:
        found = set()
        try:
            for addresses in psutil.net_if_addrs().values():
                for entry in addresses:
                    address = str(getattr(entry, "address", "") or "").split("%", 1)[0]
                    try:
                        ip = ipaddress.ip_address(address)
                    except ValueError:
                        continue
                    found.add(f"[{ip}]" if ip.version == 6 else str(ip))
        except Exception:
            logger.exception("Could not read this machine's addresses")
        _machine.append(frozenset(found))
    return _machine[0]


def host_is_recognised(host: str) -> bool:
    """Whether the approval page may name this Host as an address of this server."""
    name = _hostname(host)
    if name is None:
        return False
    known = {
        _url_host(os.getenv("HOST_SERVER", "")),
        _url_host(os.getenv("WEBSOCKET_URL", "")),
    }
    if name in known:
        return True
    return name in _machine_addresses()


__all__ = [
    "InvalidHost",
    "device_facing_base",
    "host_is_recognised",
    "parse_host",
    "websocket_hint",
]
