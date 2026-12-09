"""The HTTP requests of an MCP sign-in, and of a connector address not saved yet.

Every request runs in the world that owns the network
(``utils.real_threading.run_on_hub``), never follows a redirect, and reads at
most :data:`MAX_BODY_BYTES` of the answer. Only plain data crosses back.
Nothing here logs a URL's query, a form field or a body.

Security invariants
-------------------

* Every request names the connector it signs in to. Its own host is the
  trader's choice and may be any address but a link-local, multicast or
  reserved one; every other host is checked as below. Every host is resolved
  once, checked, and dialled by the address that was checked, so a name
  cannot resolve to one address for the check and another for the
  connection. TLS still verifies the name.
* A connector whose host resolves only to public addresses reaches public
  addresses only. A connector on this computer may reach this computer, and
  one on a private network may reach private addresses. Link-local,
  multicast and reserved addresses are never reached.
* No proxy is used: a proxy would resolve the name itself, past the check.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any
from urllib.parse import urlencode

import certifi
import httpcore
import httpx

from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "ADDRESS_REFUSED",
    "MAX_BODY_BYTES",
    "AddressRefused",
    "Answer",
    "NoAnswer",
    "NotSent",
    "connector_client",
    "get_json",
    "may_reach",
    "post_form",
    "post_json",
    "refuses_connector",
]

ADDRESS_REFUSED = (
    "OpenAlgo does not connect to this address: it is a link-local, multicast or reserved "
    "network address, such as a cloud metadata service."
)

MAX_BODY_BYTES = 65_536
DISCOVERY_TIMEOUT_S = 5.0
REQUEST_TIMEOUT_S = 10.0
_HUB_GRACE_S = 2.0


class NotSent(Exception):
    """The request never left this computer, so the server saw nothing."""


class NoAnswer(Exception):
    """The request may have reached the server, but no answer came back."""


class AddressRefused(httpcore.ConnectError):
    """The host resolved to an address this connector's sign-in may not reach. Nothing was sent."""


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_LOOPBACK = "loopback"
_PRIVATE = "private"
_PUBLIC = "public"
_FORBIDDEN = "forbidden"
_DEFAULT_PORTS = {"http": 80, "https": 443}
_NUMBER_HOST = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]+)){0,3}", re.IGNORECASE)


def _number_host(host: str) -> IPAddress | None:
    """A host written as a number, such as ``127.1`` or ``0x7f.1``, as the address it means."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if not _NUMBER_HOST.fullmatch(host):
        return None
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except OSError:
        return None


def _resolve(host: str, port: int) -> list[IPAddress]:
    """Every address ``host`` resolves to now; empty when it does not resolve."""
    name = host.strip("[]").rstrip(".")
    number = _number_host(name)
    if number is not None:
        return [number]
    try:
        infos = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    addresses: list[IPAddress] = []
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except ValueError:
            continue
        if address not in addresses:
            addresses.append(address)
    return addresses


def _kind(address: IPAddress) -> str:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if address.is_loopback or address.is_unspecified:
        return _LOOPBACK
    if address.is_link_local or address.is_multicast or address.is_reserved:
        return _FORBIDDEN
    return _PUBLIC if address.is_global else _PRIVATE


def _connector_kind(addresses: Iterable[IPAddress]) -> str:
    kinds = {_kind(address) for address in addresses}
    if kinds == {_LOOPBACK}:
        return _LOOPBACK
    return _PUBLIC if kinds == {_PUBLIC} else _PRIVATE


def may_reach(addresses: Iterable[IPAddress], connector_addresses: Iterable[IPAddress]) -> bool:
    """Whether a host at ``addresses``, named by a remote document, may be reached.

    Args:
        addresses: What the host resolves to.
        connector_addresses: What the connector's own host resolves to.
    """
    kinds = {_kind(address) for address in addresses}
    connector = list(connector_addresses)
    if not kinds or not connector or _FORBIDDEN in kinds:
        return False
    connector_kind = _connector_kind(connector)
    if _LOOPBACK in kinds and connector_kind != _LOOPBACK:
        return False
    return not (_PRIVATE in kinds and connector_kind == _PUBLIC)


def _endpoint(url: str) -> tuple[str, str, int] | None:
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, TypeError):
        return None
    if parsed.scheme not in _DEFAULT_PORTS or not parsed.host:
        return None
    port = parsed.port or _DEFAULT_PORTS[parsed.scheme]
    return parsed.scheme, parsed.host.rstrip(".").lower(), port


def _dial(
    address: str,
    port: int,
    timeout: float | None,
    local_address: str | None,
    socket_options: Iterable[Any] | None,
) -> httpcore.NetworkStream:
    return httpcore.SyncBackend().connect_tcp(
        address,
        port,
        timeout=timeout,
        local_address=local_address,
        socket_options=socket_options,
    )


def _own_host_refused(addresses: Iterable[IPAddress]) -> bool:
    return any(_kind(address) == _FORBIDDEN for address in addresses)


def refuses_connector(url: str) -> bool:
    """Whether a connector's address resolves now to an address OpenAlgo never dials.

    For the trader's message only: the request checks the addresses again as it
    connects. False when the name does not resolve.
    """
    target = _endpoint(url)
    if target is None:
        return False
    return _own_host_refused(_resolve(target[1], target[2]))


class _CheckedBackend(httpcore.NetworkBackend):
    """Resolves the host once, checks every address, and dials those addresses by number."""

    def __init__(self, *, own_host: bool, connector: tuple[str, int] | None) -> None:
        self._own_host = own_host
        self._connector = connector

    def _addresses(self, host: str, port: int) -> list[IPAddress]:
        addresses = _resolve(host, port)
        if self._own_host and addresses and not _own_host_refused(addresses):
            return addresses
        connector = _resolve(*self._connector) if self._connector is not None else []
        if not may_reach(addresses, connector):
            logger.warning(
                "An MCP sign-in request to %s was refused: it does not resolve to an address "
                "this connector may reach",
                host,
            )
            raise AddressRefused("address refused")
        return addresses

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        failure: httpcore.ConnectError | httpcore.ConnectTimeout | None = None
        for address in self._addresses(host, port):
            try:
                return _dial(str(address), port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or AddressRefused("no address")

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        raise AddressRefused("no unix sockets")

    def sleep(self, seconds: float) -> None:
        httpcore.SyncBackend().sleep(seconds)


@cache
def _tls() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where())


class _CheckedTransport(httpx.HTTPTransport):
    def __init__(self, backend: httpcore.NetworkBackend) -> None:
        super().__init__(verify=_tls(), trust_env=False)
        # httpx 0.28 builds its httpcore pool here and takes no network
        # backend, so the pool is built again with one.
        self._pool = httpcore.ConnectionPool(
            ssl_context=_tls(), max_connections=1, network_backend=backend
        )


def _client(url: str, connector_url: str) -> httpx.Client:
    """A client for one request to ``url`` while signing in to the connector at ``connector_url``."""
    target = _endpoint(url)
    connector = _endpoint(connector_url)
    backend = _CheckedBackend(
        own_host=target is not None and target == connector,
        connector=(connector[1], connector[2]) if connector is not None else None,
    )
    return httpx.Client(transport=_CheckedTransport(backend), trust_env=False)


def connector_client(url: str) -> httpx.Client:
    """A client for one request to a connector's own address, under the rules above."""
    return _client(url, url)


@dataclass(frozen=True)
class Answer:
    """One answer, as plain data.

    Attributes:
        status: HTTP status.
        body: The JSON object it carried, or empty when it carried none.
        headers: Response headers, names lower-cased.
    """

    status: int
    body: Mapping[str, Any] = field(default_factory=dict, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class _Raw:
    status: int
    headers: dict[str, str]
    data: bytes | None


def _exchange(
    method: str,
    url: str,
    *,
    connector_url: str,
    headers: Mapping[str, str],
    content: bytes | None,
    timeout_s: float,
) -> _Raw:
    started: dict[str, bool] = {}

    def send() -> _Raw:
        started["sent"] = True
        chunks: list[bytes] = []
        size = 0
        with (
            _client(url, connector_url) as client,
            client.stream(
                method,
                url,
                content=content,
                headers=dict(headers),
                timeout=httpx.Timeout(timeout_s),
                follow_redirects=False,
            ) as response,
        ):
            data: bytes | None = None
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BODY_BYTES:
                    break
                chunks.append(chunk)
            else:
                data = b"".join(chunks)
            return _Raw(
                status=response.status_code,
                headers={name.lower(): value for name, value in response.headers.items()},
                data=data,
            )

    try:
        return real_threading.run_on_hub(send, timeout=timeout_s * 2 + _HUB_GRACE_S)
    except httpx.TransportError as exc:
        from utils.httpx_client import request_may_have_been_sent

        if request_may_have_been_sent(exc):
            raise NoAnswer(type(exc).__name__) from None
        raise NotSent(type(exc).__name__) from None
    except httpx.InvalidURL:
        raise NotSent("invalid address") from None
    except real_threading.HubQueueFull:
        raise NotSent("hub queue full") from None
    except TimeoutError:
        if started.get("sent"):
            raise NoAnswer("hub wait ran out") from None
        raise NotSent("hub never started the request") from None


def _json_object(data: bytes | None) -> dict[str, Any]:
    if not data:
        return {}
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def get_json(url: str, *, connector_url: str) -> dict[str, Any] | None:
    """One metadata document: a JSON object from a 200, or None for anything else.

    The caller checks ``url`` is allowed before calling.

    Args:
        url: The document.
        connector_url: The connector being signed in to.
    """
    try:
        raw = _exchange(
            "GET",
            url,
            connector_url=connector_url,
            headers={"Accept": "application/json"},
            content=None,
            timeout_s=DISCOVERY_TIMEOUT_S,
        )
    except (NotSent, NoAnswer) as exc:
        logger.info("MCP sign-in metadata could not be fetched: %s", exc)
        return None
    if raw.status != 200 or raw.data is None:
        return None
    parsed = _json_object(raw.data)
    return parsed or None


def post_form(
    url: str,
    fields: Mapping[str, str],
    *,
    connector_url: str,
    authorization: str | None = None,
) -> Answer:
    """POST an ``application/x-www-form-urlencoded`` body, as a token endpoint takes it.

    Args:
        url: The endpoint.
        fields: The form fields.
        connector_url: The connector being signed in to.
        authorization: An ``Authorization`` header value, for HTTP Basic
            client authentication.

    Raises:
        NotSent: The request never left.
        NoAnswer: It may have been sent, and no answer came back.
    """
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    if authorization:
        headers["Authorization"] = authorization
    raw = _exchange(
        "POST",
        url,
        connector_url=connector_url,
        headers=headers,
        content=urlencode(dict(fields)).encode("ascii"),
        timeout_s=REQUEST_TIMEOUT_S,
    )
    return Answer(status=raw.status, body=_json_object(raw.data), headers=raw.headers)


def post_json(
    url: str,
    body: Mapping[str, Any],
    *,
    connector_url: str,
    accept: str = "application/json",
) -> Answer:
    """POST a JSON body, for ``connector_url``'s sign-in.

    Raises:
        NotSent: The request never left.
        NoAnswer: It may have been sent, and no answer came back.
    """
    raw = _exchange(
        "POST",
        url,
        connector_url=connector_url,
        headers={"Content-Type": "application/json", "Accept": accept},
        content=json.dumps(dict(body), separators=(",", ":")).encode("utf-8"),
        timeout_s=REQUEST_TIMEOUT_S,
    )
    return Answer(status=raw.status, body=_json_object(raw.data), headers=raw.headers)
