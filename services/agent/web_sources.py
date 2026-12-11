"""The web pages one turn's own web steps returned or opened, for a view to cite.

A view never fetches a page. It may cite pages with ``WebSources`` so its
Sources line names where figures written into it came from, and ``render_ui``
accepts a citation only for a URL this turn's web search, research or page read
returned or opened:

* an API model's ``web_search``, ``web_research`` and ``web_fetch``
  (:mod:`services.agent.tools.websearch`);
* Claude Code's ``WebSearch`` results and ``WebFetch`` addresses, and Codex's
  ``webSearch`` results and page reads, which the engine streams record through
  the turn's bridge session.

The record lives in ``ToolContext.extras`` under :data:`KEY`, created per
request beside the viz sink, so every toolkit the run builds and the bridge
session of an engine turn share one. No agno import, so the engine streams can
use it.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from services.agent.tools import context_value

__all__ = ["KEY", "MAX_URL_CHARS", "WebPageLog", "citable", "log_of", "url_key", "urls_in"]

KEY = "web_sources"

#: Longest URL a view may cite.
MAX_URL_CHARS = 2048
#: Pages one turn keeps; a turn's searches return a few dozen at most.
MAX_PAGES = 300

_SCHEMES = frozenset({"http", "https"})
#: A URL inside text, such as a search result listing, up to a quote, a bracket
#: or white space.
_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>`\\()\[\]{}]+", re.IGNORECASE)
#: Characters a citable URL never holds: white space, quotes, angle brackets,
#: backslashes and control characters.
_UNSAFE = re.compile(r"[\s\"'<>`\\\x00-\x1f\x7f]")


def url_key(url: str) -> str:
    """A form of a URL that two spellings of one page share.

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


def citable(url: object) -> str | None:
    """Why ``url`` cannot be cited, or None when it can.

    Security invariant: a citation is an http or https address with a host and
    no user name or password, at most :data:`MAX_URL_CHARS` long, holding no
    white space, quote, angle bracket, backslash or control character.
    """
    if not isinstance(url, str) or not url:
        return "a cited page needs its URL"
    if len(url) > MAX_URL_CHARS:
        return f"a cited URL is longer than {MAX_URL_CHARS} characters"
    if _UNSAFE.search(url):
        return "a cited URL holds a space, a quote, a bracket or a control character"
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "a cited URL cannot be read as an address"
    if parts.scheme.lower() not in _SCHEMES:
        return "only http and https pages can be cited"
    if not host:
        return "a cited URL names no site"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "a cited URL carries a user name or password"
    return None


def urls_in(text: str) -> list[str]:
    """Every http or https URL written in ``text``, in order."""
    return [match.rstrip(".,;:!?") for match in _URL_IN_TEXT.findall(text)]


class WebPageLog:
    """The pages one turn's web steps returned or opened. Safe across threads."""

    def __init__(self) -> None:
        self._keys: set[str] = set()
        self._lock = threading.Lock()

    def note(self, urls: Iterable[object]) -> None:
        """Record each citable URL in ``urls``, minus its fragment."""
        with self._lock:
            for url in urls:
                if not isinstance(url, str):
                    continue
                exact = url.strip().split("#", 1)[0]
                if citable(exact) is None and len(self._keys) < MAX_PAGES:
                    self._keys.add(url_key(exact))

    def has(self, url: str) -> bool:
        """Whether this turn's web steps returned or opened ``url``."""
        with self._lock:
            return url_key(url.split("#", 1)[0]) in self._keys

    def __len__(self) -> int:
        with self._lock:
            return len(self._keys)


def log_of(context: Any) -> WebPageLog | None:
    """The turn's page record, or None when the surface made none."""
    found = context_value(context, KEY)
    return found if isinstance(found, WebPageLog) else None
