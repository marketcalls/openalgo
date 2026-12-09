"""The egress guard: the one way out for an engine turn that has the engine's own web tools.

Claude Code's WebFetch runs on the machine running OpenAlgo, so a page could
steer it at loopback, the LAN or a cloud metadata address. A turn with web
tools opens a :class:`Guard` and starts its program with ``HTTP_PROXY``,
``HTTPS_PROXY`` and ``ALL_PROXY`` naming it and ``NO_PROXY`` empty
(:func:`proxy_env`); every connection the program makes is then a ``CONNECT``
through the guard. Measured on Claude Code 2.1.337 and codex-cli 0.174.0:
both send their model traffic and every web fetch through the variables, with
no exception for loopback.

Security invariant: the guard tunnels a ``CONNECT`` only when every address
its host resolves to is public (:func:`is_public`) and none is this machine's
own, and then connects only to the addresses it checked, so a name cannot
resolve to another address between the check and the connection. Every other
request is refused. Through an operator's own proxy (``upstream``), the
``CONNECT`` it sends names a checked address too.

Threads, all real: ``engine-egress`` accepts for one guard, and each tunnel
runs on its own ``engine-egress-tunnel`` thread through the unpatched
``socket`` and ``select``. A guard holds at most :data:`MAX_TUNNELS` at once;
:meth:`Guard.close` stops it and ends its tunnels.
"""

from __future__ import annotations

import base64
import ipaddress
import time
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass
from socket import socket as Socket
from urllib.parse import unquote, urlsplit

import psutil

from utils import real_threading, runtime
from utils.logging import get_logger

logger = get_logger(__name__)

_socket = runtime.original("socket")
_select = runtime.original("select")

#: The variables a program reads its proxy from, in both spellings.
PROXY_VARIABLES: tuple[str, ...] = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
NO_PROXY_VARIABLES: tuple[str, ...] = ("NO_PROXY", "no_proxy")
#: Tunnels one guard holds open at once; another connection is refused.
MAX_TUNNELS = 48
#: Bytes and seconds a client has to send its ``CONNECT`` head.
HEAD_MAX_BYTES = 8192
HEAD_LIMIT_S = 10.0
#: Seconds to resolve and reach a destination, or the operator's proxy.
CONNECT_LIMIT_S = 20.0
#: How often a tunnel looks up from its sockets to see the guard closed.
TICK_S = 1.0
#: Seconds the host name's addresses are reused. Every turn with the web opens
#: a guard, and on macOS resolving the host name can wait several seconds on
#: multicast DNS; the interfaces are still listed for every guard.
HOST_NAME_TTL_S = 600.0
_CHUNK = 65536
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_host_name_lock = real_threading.Lock()
_host_name_found: tuple[float, frozenset[str]] | None = None


class Refused(Exception):
    """A destination the guard does not tunnel to; the message is a log reason."""


def is_public(address: str) -> bool:
    """Whether ``address`` is a public unicast address, including one embedded in IPv6.

    An IPv4-mapped, 6to4, Teredo or NAT64 address is judged by the IPv4
    address it carries, so ``::ffff:127.0.0.1`` is not public.
    """
    ip = _parsed(address)
    if ip is None or ip.is_multicast or not ip.is_global:
        return False
    return all(is_public(str(inner)) for inner in _embedded_ipv4(ip))


def _parsed(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None


def _embedded_ipv4(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses an IPv4-mapped, 6to4, Teredo or NAT64 address carries."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return []
    found = [ip.ipv4_mapped, ip.sixtofour]
    if ip.teredo is not None:
        found.extend(ip.teredo)
    if ip in _NAT64:
        found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return [inner for inner in found if inner is not None]


def _every_form(
    addresses: frozenset[str],
) -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Each address parsed, with every IPv4 address it carries."""
    forms: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for address in addresses:
        ip = _parsed(address)
        if ip is not None:
            forms.add(ip)
            forms.update(_embedded_ipv4(ip))
    return frozenset(forms)


def own_addresses() -> frozenset[str]:
    """This machine's addresses: every interface's, and what its host name resolves to.

    Raises:
        OSError: The interfaces could not be listed. A guard with only some of
            this machine's addresses could tunnel to one it missed.
    """
    found: set[str] = set()
    try:
        for entries in psutil.net_if_addrs().values():
            for entry in entries:
                if entry.family in (_socket.AF_INET, _socket.AF_INET6):
                    found.add(str(entry.address).split("%", 1)[0])
    except (OSError, psutil.Error) as exc:
        raise OSError("Could not list this machine's network interfaces") from exc
    return frozenset(found | _host_name_addresses())


def _host_name_addresses() -> frozenset[str]:
    """What this machine's host name resolves to, looked up at most every :data:`HOST_NAME_TTL_S`."""
    global _host_name_found
    with _host_name_lock:
        cached = _host_name_found
    if cached is not None and time.monotonic() - cached[0] < HOST_NAME_TTL_S:
        return cached[1]
    found: set[str] = set()
    try:
        for info in _socket.getaddrinfo(_socket.gethostname(), None):
            found.add(str(info[4][0]).split("%", 1)[0])
    except OSError:
        pass
    addresses = frozenset(found)
    with _host_name_lock:
        _host_name_found = (time.monotonic(), addresses)
    return addresses


@dataclass(frozen=True)
class Upstream:
    """The operator's own proxy: host, port and an optional ``Proxy-Authorization`` value."""

    host: str
    port: int
    authorization: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Upstream | None:
        """The ``http://`` proxy the environment names for HTTPS, or None."""
        for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            value = env.get(name)
            if not value:
                continue
            parts = urlsplit(value if "://" in value else f"http://{value}")
            if parts.scheme != "http" or not parts.hostname:
                logger.warning(f"The proxy in {name} is not an http:// proxy; it is not used")
                return None
            authorization = None
            if parts.username is not None:
                pair = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
                authorization = "Basic " + base64.b64encode(pair.encode()).decode("ascii")
            return cls(parts.hostname, parts.port or 80, authorization)
        return None


def proxy_env(env: MutableMapping[str, str], url: str) -> None:
    """Point every proxy variable in ``env`` at ``url`` and empty ``NO_PROXY``."""
    for name in PROXY_VARIABLES:
        env[name] = url
        env[name.lower()] = url
    for name in NO_PROXY_VARIABLES:
        env[name] = ""


def _split_target(target: str) -> tuple[str, int]:
    host, sep, port_text = target.rpartition(":")
    if not sep or not port_text.isdigit():
        raise Refused("no port")
    port = int(port_text)
    if not 0 < port < 65536:
        raise Refused("bad port")
    host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    if not host or len(host) > 253:
        raise Refused("bad host")
    return host, port


def _end(sock: Socket) -> None:
    """Shut a socket down, then close it.

    On Linux, close alone leaves a socket that another thread is blocked in
    ``accept`` on listening until that call returns, which for the guard's
    listener is never: the shutdown wakes it and refuses new connections.
    """
    try:
        sock.shutdown(_socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


class Guard:
    """One turn's egress proxy on ``127.0.0.1``. Use :func:`open_guard`."""

    def __init__(
        self,
        label: str,
        upstream: Upstream | None,
        resolve: Callable[[str, int], list[str]] | None = None,
        own: frozenset[str] | None = None,
    ) -> None:
        self.label = label
        self._upstream = upstream
        self._resolve = resolve or _resolve
        self._own = _every_form(own if own is not None else own_addresses())
        self._lock = real_threading.Lock()
        self._sockets: set[Socket] = set()
        self._tunnels = 0
        self._closed = False
        self.refused = 0
        listener = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", 0))
            listener.listen(64)
        except OSError:
            listener.close()
            raise
        self._listener = listener
        self.port = int(listener.getsockname()[1])
        self.url = f"http://127.0.0.1:{self.port}"
        thread = real_threading.Thread(target=self._accept, name="engine-egress", daemon=True)
        try:
            thread.start()
        except RuntimeError:
            listener.close()
            raise OSError("could not start the egress guard") from None

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        """Stop accepting and end every tunnel. Idempotent; never blocks."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sockets = list(self._sockets)
            self._sockets.clear()
        for sock in (self._listener, *sockets):
            _end(sock)

    def __enter__(self) -> Guard:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _track(self, sock: Socket) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._sockets.add(sock)
            return True

    def _forget(self, sock: Socket) -> None:
        with self._lock:
            self._sockets.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept(self) -> None:
        while not self._closed:
            try:
                client, _peer = self._listener.accept()
            except OSError:
                return
            with self._lock:
                full = self._tunnels >= MAX_TUNNELS
                if not full and not self._closed:
                    self._tunnels += 1
            if full or not self._track(client):
                client.close()
                continue
            thread = real_threading.Thread(
                target=self._serve, args=(client,), name="engine-egress-tunnel", daemon=True
            )
            try:
                thread.start()
            except RuntimeError:
                self._done(client)

    def _done(self, *socks: Socket) -> None:
        for sock in socks:
            self._forget(sock)
        with self._lock:
            self._tunnels -= 1

    def _serve(self, client: Socket) -> None:
        upstream_sock = None
        try:
            target, early = self._read_connect(client)
            host, port = _split_target(target)
            addresses = self._checked_addresses(host, port)
            upstream_sock = self._connect_any(addresses, port)
            if not self._track(upstream_sock):
                return
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if early:
                upstream_sock.sendall(early)
            self._pipe(client, upstream_sock)
        except Refused as exc:
            self.refused += 1
            logger.info(f"{self.label}'s program was refused a connection: {exc}")
            self._answer(client, b"403 Forbidden")
        except OSError as exc:
            logger.info(f"{self.label}'s program could not reach a public address: {exc}")
            self._answer(client, b"502 Bad Gateway")
        except Exception:
            logger.exception(f"The egress guard of {self.label} failed on a connection")
            self._answer(client, b"502 Bad Gateway")
        finally:
            if upstream_sock is not None:
                self._done(client, upstream_sock)
            else:
                self._done(client)

    @staticmethod
    def _answer(client: Socket, status: bytes) -> None:
        try:
            client.sendall(b"HTTP/1.1 " + status + b"\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass

    @staticmethod
    def _read_connect(client: Socket) -> tuple[str, bytes]:
        """The ``CONNECT`` target, and any bytes the client sent after its head."""
        client.settimeout(HEAD_LIMIT_S)
        head = b""
        while b"\r\n\r\n" not in head:
            if len(head) > HEAD_MAX_BYTES:
                raise Refused("request head too long")
            chunk = client.recv(4096)
            if not chunk:
                raise Refused("closed before its request")
            head += chunk
        head, early = head.split(b"\r\n\r\n", 1)
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        parts = line.split(" ")
        if len(parts) != 3 or parts[0] != "CONNECT":
            raise Refused(f"a {parts[0][:16]!r} request, not CONNECT")
        client.settimeout(None)
        return parts[1], early

    def _checked_addresses(self, host: str, port: int) -> list[str]:
        try:
            addresses = list(dict.fromkeys(self._resolve(host, port)))
        except OSError as exc:
            raise Refused(f"{host} did not resolve") from exc
        if not addresses:
            raise Refused(f"{host} did not resolve")
        for address in addresses:
            if not is_public(address):
                raise Refused(f"{host}:{port} resolves to a non-public address")
            if not _every_form(frozenset({address})).isdisjoint(self._own):
                raise Refused(f"{host}:{port} resolves to this machine")
        return addresses

    def _connect_any(self, addresses: list[str], port: int) -> Socket:
        """Connect to the first of the checked ``addresses`` that answers."""
        failure = OSError("no address to connect to")
        for address in addresses:
            try:
                return self._connect(address, port)
            except OSError as exc:
                failure = exc
        raise failure

    def _connect(self, address: str, port: int) -> Socket:
        upstream = self._upstream
        if upstream is None:
            return _socket.create_connection((address, port), timeout=CONNECT_LIMIT_S)
        sock = _socket.create_connection((upstream.host, upstream.port), timeout=CONNECT_LIMIT_S)
        try:
            literal = f"[{address}]" if ":" in address else address
            lines = [f"CONNECT {literal}:{port} HTTP/1.1", f"Host: {literal}:{port}"]
            if upstream.authorization:
                lines.append(f"Proxy-Authorization: {upstream.authorization}")
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
            answer = b""
            while b"\r\n\r\n" not in answer:
                if len(answer) > HEAD_MAX_BYTES:
                    raise OSError("the operator's proxy sent a head too long")
                chunk = sock.recv(4096)
                if not chunk:
                    raise OSError("the operator's proxy closed the connection")
                answer += chunk
            status = answer.split(b"\r\n", 1)[0].split(b" ")
            if len(status) < 2 or status[1] != b"200":
                raise OSError("the operator's proxy refused the connection")
            sock.settimeout(None)
            return sock
        except BaseException:
            sock.close()
            raise

    def _pipe(self, a: Socket, b: Socket) -> None:
        pair = [a, b]
        while not self._closed:
            try:
                ready, _, _ = _select.select(pair, [], [], TICK_S)
            except (OSError, ValueError):
                return
            for sock in ready:
                try:
                    data = sock.recv(_CHUNK)
                except OSError:
                    return
                if not data:
                    return
                other = b if sock is a else a
                try:
                    other.sendall(data)
                except OSError:
                    return


def _resolve(host: str, port: int) -> list[str]:
    infos = _socket.getaddrinfo(host, port, type=_socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def open_guard(label: str, env: Mapping[str, str]) -> Guard:
    """Open a guard for one turn of ``label``, chained to the proxy ``env`` names, if any.

    Raises:
        OSError: The guard could not listen.
    """
    return Guard(label, Upstream.from_env(env))
