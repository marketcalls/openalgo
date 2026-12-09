"""Refuses every connection a test makes to the ports a running OpenAlgo holds on this computer.

A developer's OpenAlgo holds their broker session, so a test that reaches it
places real orders or changes real state. ``test/conftest.py`` already moves
this session's own ports elsewhere (``utils/isolated_ports.py``); this guard
stops a test that names the app's address outright, such as a script that
posts to ``http://127.0.0.1:5000``. It covers Python sockets (``requests``,
``httpx``, ``urllib``, ``websockets`` and ``asyncio`` connect through them,
and the Windows proactor through its own ``connect``) and ZeroMQ, whose
sockets connect in C, past Python's.

Known gap: a child process a test starts runs without the guard, though it
inherits the session's isolated environment.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from utils.isolated_ports import DEFAULT_PORTS

#: The app's default ports: refused always.
APP_DEFAULT_PORTS: frozenset[int] = frozenset(DEFAULT_PORTS.values())
_PORT_VARIABLES: tuple[str, ...] = (*DEFAULT_PORTS, "PORT")
_URL_AUTHORITY = re.compile(
    r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/?#]*@)?(\[[^\]/?#]*\]|[^:/?#]*)(?::(\d+))?"
)
_URL_VARIABLES: tuple[str, ...] = (
    "HOST_SERVER",
    "OPENALGO_HOST",
    "WEBSOCKET_URL",
    "MCP_LOOPBACK_URL",
)


class RunningAppRefused(RuntimeError):
    """A test tried to connect to a port a running OpenAlgo on this computer may hold.

    Not an ``OSError``, so a client that reads a refused connection as "the
    server is down" does not swallow it.
    """


def named_ports(environ: Mapping[str, str]) -> frozenset[int]:
    """The ports ``environ`` names for the app on this computer, other than its defaults."""
    ports = set()
    for name in _PORT_VARIABLES:
        raw = (environ.get(name) or "").strip().strip("'\"")
        if raw.isdigit():
            ports.add(int(raw))
    for name in _URL_VARIABLES:
        url = _URL_AUTHORITY.match((environ.get(name) or "").strip().strip("'\""))
        if url and url.group(2) and is_this_computer(url.group(1)):
            ports.add(int(url.group(2)))
    return frozenset(ports - APP_DEFAULT_PORTS)


def is_this_computer(host: str) -> bool:
    """Whether ``host`` is a loopback or unspecified address, or ``localhost``."""
    name = host.strip("[]").split("%", 1)[0].lower()
    if name in ("", "localhost", "*") or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback or address.ipv4_mapped.is_unspecified
    return address.is_loopback or address.is_unspecified


def zmq_endpoint(address: str) -> tuple[str, int] | None:
    """The host and port of a ``tcp://`` ZeroMQ endpoint, past any ``source;`` prefix."""
    scheme, _, rest = address.partition("://")
    if scheme.lower() != "tcp":
        return None
    host, _, port = rest.rpartition(";")[2].rpartition(":")
    return (host, int(port)) if port.isdigit() else None


def _current_test() -> str:
    running = os.environ.get("PYTEST_CURRENT_TEST")
    return running.rsplit(" (", 1)[0] if running else "a test module being collected"


@dataclass
class LiveAppGuard:
    """What is refused, and every refusal so far, so a test that swallows one still fails.

    Attributes:
        always: The app's default ports, refused whoever listens on them.
        named: Ports the session's starting environment names for the app.
            Refused unless this process bound them itself: a test's own
            server may land on one by chance.
        bound: Ports this process bound.
    """

    always: frozenset[int]
    named: frozenset[int]
    bound: set[int] = field(default_factory=set)
    refusals: list[str] = field(default_factory=list)
    _unreported: list[str] = field(default_factory=list)
    _lock: Any = field(default_factory=threading.Lock)

    def refuses(self, host: str, port: int) -> bool:
        if not is_this_computer(host):
            return False
        return port in self.always or (port in self.named and port not in self.bound)

    def check(self, host: str, port: int, how: str) -> None:
        """Raise :class:`RunningAppRefused` when ``host:port`` may be the running app."""
        if not self.refuses(host, port):
            return
        message = (
            f"{_current_test()} tried to connect to {host}:{port} ({how}). Tests never "
            f"connect to a running OpenAlgo at {host}:{port}; start an isolated app on a "
            "free port instead."
        )
        with self._lock:
            self.refusals.append(message)
            self._unreported.append(message)
        raise RunningAppRefused(message)

    def record_bound(self, port: int) -> None:
        with self._lock:
            self.bound.add(port)

    def take_unreported(self) -> list[str]:
        """The refusals since the last call, for the report of the test that made them."""
        with self._lock:
            taken, self._unreported = self._unreported, []
        return taken


GUARD: LiveAppGuard | None = None


def _guarded_connect(original: Callable[..., Any], guard: LiveAppGuard) -> Callable[..., Any]:
    def connect(self: socket.socket, address: Any) -> Any:
        if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            guard.check(str(address[0]), int(address[1]), "socket")
        return original(self, address)

    return connect


def _recorded_bind(original: Callable[..., Any], guard: LiveAppGuard) -> Callable[..., Any]:
    def bind(self: socket.socket, address: Any) -> Any:
        result = original(self, address)
        if self.family in (socket.AF_INET, socket.AF_INET6):
            guard.record_bound(int(self.getsockname()[1]))
        return result

    return bind


def _guarded_proactor_connect(
    original: Callable[..., Any], guard: LiveAppGuard
) -> Callable[..., Any]:
    def connect(self: Any, conn: socket.socket, address: Any) -> Any:
        if isinstance(address, tuple):
            guard.check(str(address[0]), int(address[1]), "asyncio")
        return original(self, conn, address)

    return connect


def _guarded_zmq_connect(original: Callable[..., Any], guard: LiveAppGuard) -> Callable[..., Any]:
    def connect(self: Any, addr: Any) -> Any:
        endpoint = zmq_endpoint(addr.decode() if isinstance(addr, bytes) else str(addr))
        if endpoint is not None:
            guard.check(endpoint[0], endpoint[1], "zmq")
        return original(self, addr)

    return connect


def _recorded_zmq_bind(original: Callable[..., Any], guard: LiveAppGuard) -> Callable[..., Any]:
    def bind(self: Any, addr: Any) -> Any:
        result = original(self, addr)
        last = self.last_endpoint
        endpoint = zmq_endpoint(last.decode() if isinstance(last, bytes) else str(last))
        if endpoint is not None:
            guard.record_bound(endpoint[1])
        return result

    return bind


def install(named: frozenset[int]) -> LiveAppGuard:
    """Refuse every connection to the app's ports on this computer for the rest of the process."""
    import zmq

    global GUARD
    if GUARD is not None:
        return GUARD
    guard = LiveAppGuard(APP_DEFAULT_PORTS, named)
    socket.socket.connect = _guarded_connect(socket.socket.connect, guard)  # type: ignore[method-assign]  # the guard is the point: every client in the process connects through it
    socket.socket.connect_ex = _guarded_connect(socket.socket.connect_ex, guard)  # type: ignore[method-assign]  # as above
    socket.socket.bind = _recorded_bind(socket.socket.bind, guard)  # type: ignore[method-assign]  # a port this process bound is its own server's
    zmq.Socket.connect = _guarded_zmq_connect(zmq.Socket.connect, guard)  # type: ignore[method-assign]  # ZeroMQ connects in C, past Python's sockets
    zmq.Socket.bind = _recorded_zmq_bind(zmq.Socket.bind, guard)  # type: ignore[method-assign]  # as for sockets
    if sys.platform == "win32":
        from asyncio import windows_events

        proactor = windows_events.IocpProactor
        proactor.connect = _guarded_proactor_connect(proactor.connect, guard)  # type: ignore[method-assign]  # the proactor connects with ConnectEx, past socket.connect
    GUARD = guard
    return guard
