"""Reading one web page from this server, for ``web_fetch`` with no keyed provider.

The address has already passed ``check_fetch_url``: the operator wrote it or a
search returned it. This module guards the connection, because here, unlike with
a provider, the request leaves from the operator's own machine and network. Every
host name is resolved here, on every hop of a redirect, and a connection is made
only when every address it resolves to is on the public internet. The address
checked is the address connected to, so a name that answers differently the
second time it is asked reaches nothing it was not checked for. TLS still
verifies the certificate against the host name.

A page comes back as plain text with no links: a fetched page must not be able to
hand the agent an address to send data to.
"""

from __future__ import annotations

import codecs
import ipaddress
import re
import socket
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
DEADLINE_SECONDS = 20.0
USER_AGENT = "Mozilla/5.0 (compatible; OpenAlgo agent page reader)"

_TIMEOUTS = {"connect": 6.0, "read": 10.0, "write": 6.0, "pool": 6.0}
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_TEXT_TYPES = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "text/xml",
        "application/json",
        "application/xml",
        "application/rss+xml",
        "application/atom+xml",
    }
)
_PDF_TYPES = frozenset({"application/pdf", "application/x-pdf"})
_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?([A-Za-z0-9_.:-]+)""", re.IGNORECASE)

AddressRule = Callable[[str], bool]


class PageUnreadable(Exception):
    """Why a page could not be read, in words for the operator.

    Attributes:
        message: The reason, safe to show and to give the model.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class Page:
    """One page as text.

    Attributes:
        text: The readable text, with no links.
        title: The page's title, or empty.
        final_url: Where the last redirect ended.
        truncated: True when the page was longer than :data:`MAX_BYTES`.
    """

    text: str
    title: str
    final_url: str
    truncated: bool = False


def is_public(address: str) -> bool:
    """Whether a connection to ``address`` reaches the public internet only.

    Args:
        address: An IP address as text, possibly with an IPv6 zone.
    """
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


@dataclass(frozen=True, slots=True)
class Reach:
    """Where a read may connect. Only a test widens it.

    Attributes:
        address: Which resolved addresses may be connected to.
        ports: Which ports a hop may name.
    """

    address: AddressRule = is_public
    ports: frozenset[int] = frozenset({80, 443})


PUBLIC = Reach()


class GuardedBackend(httpcore.SyncBackend):
    """Connects only to an address that passed ``allowed``, and to that address."""

    def __init__(self, allowed: AddressRule) -> None:
        self._allowed = allowed

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        address = checked_address(host, port, self._allowed)
        return super().connect_tcp(
            address,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def checked_address(host: str, port: int, allowed: AddressRule = is_public) -> str:
    """The address to connect to for ``host``, once every address it has is allowed.

    Args:
        host: A host name or an IP address.
        port: The port, for the lookup.
        allowed: Which addresses may be reached.

    Raises:
        PageUnreadable: When the name does not resolve, or any address it resolves to
            is not allowed.
    """
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise PageUnreadable(f"{host} could not be found.") from None
    addresses = [str(entry[4][0]) for entry in found]
    if not addresses:
        raise PageUnreadable(f"{host} could not be found.")
    if not all(allowed(address) for address in addresses):
        raise PageUnreadable(f"{host} leads to a private or local address, so it is not read.")
    return addresses[0]


def read(url: str, *, reach: Reach = PUBLIC) -> Page:
    """Read the page at ``url`` as text, following redirects.

    Args:
        url: An http or https address that has passed ``check_fetch_url``.
        reach: Where the read may connect.

    Raises:
        PageUnreadable: When the page cannot be read, with the reason.
    """
    deadline = time.monotonic() + DEADLINE_SECONDS
    current = url
    with httpcore.ConnectionPool(
        network_backend=GuardedBackend(reach.address), max_connections=2, retries=0
    ) as pool:
        for _hop in range(MAX_REDIRECTS + 1):
            _check_hop(current, reach)
            try:
                with pool.stream(
                    "GET",
                    current,
                    headers=_HEADERS,
                    extensions={"timeout": _TIMEOUTS},
                ) as response:
                    location = _header(response.headers, b"location")
                    if response.status in _REDIRECTS and location:
                        current = urljoin(current, location)
                        continue
                    if response.status >= 400:
                        raise PageUnreadable(
                            f"The page answered with HTTP {response.status}, so there was "
                            "nothing to read."
                        )
                    body, truncated = _body(response.iter_stream(), deadline)
                    return _page(body, response.headers, current, truncated)
            except httpcore.TimeoutException:
                raise PageUnreadable("The page took too long to answer.") from None
            except (httpcore.NetworkError, httpcore.ProtocolError, httpcore.UnsupportedProtocol):
                raise PageUnreadable("The page could not be reached.") from None
    raise PageUnreadable("The page redirected too many times to be read.")


_HEADERS = [
    (b"User-Agent", USER_AGENT.encode()),
    (b"Accept", b"text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5"),
    (b"Accept-Encoding", b"gzip, deflate"),
    (b"Accept-Language", b"en-IN,en;q=0.9"),
]


def _check_hop(url: str, reach: Reach) -> None:
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise PageUnreadable("The page redirected to an address that is not valid.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PageUnreadable("The page redirected to an address that is not a web page.")
    if parts.username or parts.password:
        raise PageUnreadable("The page redirected to an address that carries a login.")
    if port not in reach.ports:
        raise PageUnreadable("The page redirected to a non-standard port, so it is not read.")


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1").strip()
    return ""


def _body(chunks: Iterator[bytes], deadline: float) -> tuple[bytes, bool]:
    received = bytearray()
    for chunk in chunks:
        if time.monotonic() > deadline:
            raise PageUnreadable("The page took too long to arrive.")
        received.extend(chunk)
        if len(received) > MAX_BYTES:
            return bytes(received[:MAX_BYTES]), True
    return bytes(received), False


def _decoded(body: bytes, encoding: str) -> tuple[bytes, bool]:
    """``body`` with its content encoding removed, cut at :data:`MAX_BYTES`, and whether it was cut."""
    kind = encoding.lower().strip()
    if kind in ("", "identity"):
        return body, False
    if kind not in ("gzip", "x-gzip", "deflate"):
        raise PageUnreadable(f"The page was sent compressed as {encoding}, which cannot be read.")
    # 47 detects a gzip or a zlib header; -15 is a raw deflate stream, which some servers send.
    for wbits in (47, -zlib.MAX_WBITS):
        inflater = zlib.decompressobj(wbits)
        try:
            inflated = inflater.decompress(body, MAX_BYTES)
        except zlib.error:
            continue
        return inflated, bool(inflater.unconsumed_tail)
    raise PageUnreadable("The page was sent compressed and could not be unpacked.")


def _page(body: bytes, headers: list[tuple[bytes, bytes]], url: str, truncated: bool) -> Page:
    declared = Message()
    declared["content-type"] = _header(headers, b"content-type") or "text/html"
    kind = declared.get_content_type()
    if kind in _PDF_TYPES:
        raise PageUnreadable(
            "That link is a PDF. Download it and attach it to the message: a model that "
            "reads PDFs then reads it whole."
        )
    if kind not in _HTML_TYPES and kind not in _TEXT_TYPES:
        raise PageUnreadable(f"That link is a {kind} file, not a page that can be read as text.")
    raw, cut = _decoded(body, _header(headers, b"content-encoding"))
    text = raw.decode(_charset(declared.get_param("charset"), raw), errors="replace")
    if kind in _HTML_TYPES:
        reader = _TextOf()
        reader.feed(text)
        reader.close()
        text, title = reader.result(), reader.title.strip()
    else:
        title = ""
    if not text.strip():
        raise PageUnreadable(
            "The page has no readable text without a browser. An Exa, Firecrawl or TinyFish "
            "key under Web search in the agent settings reads such pages."
        )
    return Page(text=text, title=title, final_url=url, truncated=truncated or cut)


def _charset(declared: Any, raw: bytes) -> str:
    candidates = [declared if isinstance(declared, str) else ""]
    found = _META_CHARSET.search(raw[:4096])
    if found:
        candidates.append(found.group(1).decode("ascii", "ignore"))
    for name in candidates:
        if not name.strip():
            continue
        try:
            return codecs.lookup(name.strip()).name
        except LookupError:
            continue
    return "utf-8"


_SKIPPED = frozenset(
    {"script", "style", "noscript", "template", "svg", "canvas", "iframe", "object", "head"}
)
_BLOCKS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "footer",
        "nav",
        "aside",
        "ul",
        "ol",
        "table",
        "blockquote",
        "pre",
        "form",
        "figure",
        "figcaption",
        "dl",
        "dt",
        "dd",
        "hr",
        "address",
        "details",
        "summary",
    }
)
_HEADINGS = {f"h{level}": level for level in range(1, 7)}


class _TextOf(HTMLParser):
    """Collects a page's text with its headings, lists and tables, and none of its links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._parts: list[str] = []
        self._skipping = 0
        self._in_title = False
        self._in_pre = 0
        self._cells = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "body":
            # A page may leave </head> to be implied, and the parser infers no tag.
            self._skipping = 0
        elif tag in _SKIPPED:
            self._skipping += 1
        elif tag in _HEADINGS:
            self._parts.append("\n\n" + "#" * _HEADINGS[tag] + " ")
        elif tag == "li":
            self._parts.append("\n- ")
        elif tag == "br":
            self._parts.append("\n")
        elif tag == "tr":
            self._parts.append("\n")
            self._cells = 0
        elif tag in ("td", "th"):
            if self._cells:
                self._parts.append(" | ")
            self._cells += 1
        elif tag in _BLOCKS:
            self._parts.append("\n\n")
            if tag == "pre":
                self._in_pre += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in _SKIPPED:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _HEADINGS or tag in _BLOCKS:
            self._parts.append("\n\n")
            if tag == "pre":
                self._in_pre = max(0, self._in_pre - 1)

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skipping:
            self._parts.append(data if self._in_pre else re.sub(r"\s+", " ", data))

    def result(self) -> str:
        lines = (line.strip() for line in "".join(self._parts).splitlines())
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
