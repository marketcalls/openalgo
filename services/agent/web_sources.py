"""The web pages one turn's own web steps returned or opened, for a view to cite.

A view never fetches a page. It may cite pages with ``WebSources`` so its
Sources line names where figures written into it came from, and ``render_ui``
accepts a citation only for a URL this turn's web search, research or page read
returned or opened:

* an API model's ``web_search``, ``web_research`` and ``web_fetch``
  (:mod:`services.agent.tools.websearch`);
* the links Claude Code's ``WebSearch`` listed and the addresses its
  ``WebFetch`` opened, and the pages Codex's ``webSearch`` opened, which the
  engine streams record through the turn's bridge session.

A citation matches a recorded page on :func:`citation_key`: the same scheme,
host, port, path and query, only the fragment ignored. :func:`url_key` is the
looser form ``web_fetch`` uses to recognise a page it has already read.

The record lives in ``ToolContext.extras`` under :data:`KEY`, created per
request beside the viz sink, so every toolkit the run builds and the bridge
session of an engine turn share one. No agno import, so the engine streams can
use it.
"""

from __future__ import annotations

import ipaddress
import os
import re
import unicodedata
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from flask import has_request_context, request

from services.agent.tools import context_value
from utils import real_threading

__all__ = [
    "KEY",
    "MAX_URL_CHARS",
    "WebPageLog",
    "citable",
    "citation_key",
    "log_of",
    "url_key",
    "urls_in",
]

KEY = "web_sources"

#: Longest URL a view may cite.
MAX_URL_CHARS = 2048
#: Pages one turn keeps; a turn's searches return a few dozen at most.
MAX_PAGES = 300

_SCHEMES = frozenset({"http", "https"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
#: A URL inside text, such as a search result listing, up to a quote, a bracket
#: or white space.
_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>`\\()\[\]{}]+", re.IGNORECASE)
#: Characters a citable URL never holds: white space, quotes, angle brackets,
#: backslashes and control characters.
_UNSAFE = re.compile(r"[\s\"'<>`\\\x00-\x1f\x7f]")
#: A host label a browser reads as part of an IPv4 address (WHATWG URL "ends in
#: a number"): decimal digits, or ``0x`` and hex digits.
_NUMERIC_LABEL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")
_LOCAL_NAMES = frozenset({"localhost"})
_LOCAL_SUFFIXES = (".localhost", ".local")

_NOT_PUBLIC = "a cited page must be on the public web, not this machine or a private network"


def url_key(url: str) -> str:
    """A form of a URL that two spellings of one page share, for ``web_fetch``.

    Args:
        url: An absolute http or https URL.

    Returns:
        ``host/path?query`` in lower case without scheme, ``www.``, fragment or
        a trailing slash.
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{path}{query}".lower()


def citation_key(url: str) -> str:
    """The form a cited address and a recorded page must share to match.

    Args:
        url: An absolute http or https URL that :func:`citable` accepts.

    Returns:
        ``scheme://host[:port]path[?query]``: scheme and host in lower case,
        the port only when it is not the scheme's default, the path (``/``
        when empty) and the query exactly as written, no fragment.

    Raises:
        ValueError: The URL's port cannot be read.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    netloc = host if port is None or port == _DEFAULT_PORTS.get(scheme) else f"{host}:{port}"
    query = f"?{parts.query}" if parts.query else ""
    return f"{scheme}://{netloc}{parts.path or '/'}{query}"


def citable(url: object) -> str | None:
    """Why ``url`` cannot be cited, or None when it can.

    Security invariant: a citation is an http or https address on the public
    web, with a host and no user name or password, at most
    :data:`MAX_URL_CHARS` long, holding no white space, quote, angle bracket,
    backslash, control character or invisible format character. Its host is
    not this machine (``localhost``, ``*.localhost``, ``*.local``), not a
    loopback, private, link-local, unspecified, reserved or multicast address,
    not a numeric host written any way but four plain numbers, and not
    OpenAlgo's own host.
    """
    if not isinstance(url, str) or not url:
        return "a cited page needs its URL"
    if len(url) > MAX_URL_CHARS:
        return f"a cited URL is longer than {MAX_URL_CHARS} characters"
    if _UNSAFE.search(url):
        return "a cited URL holds a space, a quote, a bracket or a control character"
    if any(unicodedata.category(char) == "Cf" for char in url):
        return "a cited URL holds an invisible formatting character"
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _port = parts.port
    except ValueError:
        return "a cited URL cannot be read as an address"
    if parts.scheme.lower() not in _SCHEMES:
        return "only http and https pages can be cited"
    if not host:
        return "a cited URL names no site"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "a cited URL carries a user name or password"
    return _host_refusal(host)


def _host_refusal(host: str) -> str | None:
    """Why a cited page's host is not a public site, or None when it is."""
    if ":" in host:
        return _address_refusal(host)
    try:
        name = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        return "a cited URL's site name cannot be read"
    if not name:
        return "a cited URL names no site"
    if name in _LOCAL_NAMES or name.endswith(_LOCAL_SUFFIXES):
        return _NOT_PUBLIC
    if _NUMERIC_LABEL.fullmatch(name.rsplit(".", 1)[-1]):
        refused = _address_refusal(name)
        if refused is not None:
            return refused
    if name in _own_hosts():
        return "a cited page must be on another site, not on OpenAlgo itself"
    return None


def _address_refusal(text: str) -> str | None:
    """Why a numeric host is not a public address, or None when it is."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return "a cited URL's numeric address is not written as a plain IP address"
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if not address.is_global or address.is_multicast:
        return _NOT_PUBLIC
    return None


def _own_hosts() -> set[str]:
    """OpenAlgo's own host names: from ``HOST_SERVER``, and the request's host."""
    hosts = {_hostname(os.environ.get("HOST_SERVER", ""))}
    if has_request_context():
        hosts.add(_hostname(request.host))
    hosts.discard("")
    return hosts


def _hostname(address: str) -> str:
    text = address.strip()
    try:
        host = urlsplit(text if "//" in text else f"//{text}").hostname
    except ValueError:
        return ""
    return (host or "").lower().rstrip(".")


def urls_in(text: str) -> list[str]:
    """Every http or https URL written in ``text``, in order."""
    return [match.rstrip(".,;:!?") for match in _URL_IN_TEXT.findall(text)]


class WebPageLog:
    """The pages one turn's web steps returned or opened. Safe across threads."""

    def __init__(self) -> None:
        self._keys: set[str] = set()
        self._lock = real_threading.Lock()

    def note(self, urls: Iterable[object]) -> None:
        """Record each citable URL in ``urls``, minus its fragment."""
        keys = [
            citation_key(exact)
            for url in urls
            if isinstance(url, str) and citable(exact := url.strip().split("#", 1)[0]) is None
        ]
        with self._lock:
            for key in keys:
                if len(self._keys) < MAX_PAGES:
                    self._keys.add(key)

    def has(self, url: str) -> bool:
        """Whether this turn's web steps returned or opened ``url``."""
        exact = url.split("#", 1)[0]
        if citable(exact) is not None:
            return False
        key = citation_key(exact)
        with self._lock:
            return key in self._keys

    def __len__(self) -> int:
        with self._lock:
            return len(self._keys)


def log_of(context: Any) -> WebPageLog | None:
    """The turn's page record, or None when the surface made none."""
    found = context_value(context, KEY)
    return found if isinstance(found, WebPageLog) else None
