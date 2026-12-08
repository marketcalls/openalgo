"""The egress guard: an engine's web tools reach public addresses only."""

from __future__ import annotations

import socket
import threading
from types import SimpleNamespace

import pytest

from services.agent.engines import egress

PUBLIC_V4 = "93.184.215.14"
PUBLIC_V6 = "2606:4700:4700::1111"


@pytest.mark.parametrize(
    ("address", "public"),
    [
        (PUBLIC_V4, True),
        (PUBLIC_V6, True),
        ("127.0.0.1", False),
        ("127.8.9.10", False),
        ("0.0.0.0", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.4", False),
        ("100.64.0.1", False),
        ("169.254.169.254", False),
        ("224.0.0.251", False),
        ("255.255.255.255", False),
        ("::1", False),
        ("::", False),
        ("fe80::1%3", False),
        ("fd00::1", False),
        ("ff02::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:169.254.169.254", False),
        ("2002:7f00:1::", False),
        ("2002:a9fe:a9fe::", False),
        ("64:ff9b::7f00:1", False),
        ("64:ff9b::a9fe:a9fe", False),
        ("2001:0:4136:e378:8000:63bf:80ff:fffe", False),
        ("not an address", False),
        ("", False),
    ],
)
def test_only_a_public_unicast_address_is_public(address, public):
    assert egress.is_public(address) is public


class Listener:
    """A loopback listener that counts every connection, as the Test's canary does."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.accepts = 0
        threading.Thread(target=self._count, daemon=True).start()

    def _count(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.accepts += 1
            conn.close()

    def close(self) -> None:
        self.sock.close()


class FakeUpstream:
    """The operator's own proxy: records each ``CONNECT`` and echoes the tunnel."""

    def __init__(
        self, status: bytes = b"200 Connection established", unreachable: str | None = None
    ) -> None:
        self.status = status
        self.unreachable = unreachable
        self.requests: list[bytes] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._tunnel, args=(conn,), daemon=True).start()

    def _tunnel(self, conn: socket.socket) -> None:
        with conn:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
            head, rest = head.split(b"\r\n\r\n", 1)
            self.requests.append(head)
            status = self.status
            if self.unreachable and f" {self.unreachable}:".encode() in head.split(b"\r\n")[0]:
                status = b"502 Bad Gateway"
            conn.sendall(b"HTTP/1.1 " + status + b"\r\n\r\n")
            if not status.startswith(b"200"):
                return
            if rest:
                conn.sendall(rest)
            while True:
                data = conn.recv(65536)
                if not data:
                    return
                conn.sendall(data)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def canary():
    listener = Listener()
    yield listener
    listener.close()


def resolver(table: dict[str, list[str]]):
    def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise OSError("no such name")
        return table[host]

    return resolve


def ask(guard: egress.Guard, head: bytes, early: bytes = b"") -> tuple[bytes, socket.socket]:
    client = socket.create_connection(("127.0.0.1", guard.port), timeout=10)
    client.sendall(head + early)
    answer = b""
    while not answer.endswith(b"\r\n\r\n"):
        byte = client.recv(1)
        if not byte:
            break
        answer += byte
    return answer.split(b"\r\n", 1)[0], client


def connect(guard: egress.Guard, target: str, early: bytes = b"") -> tuple[bytes, socket.socket]:
    return ask(guard, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode(), early)


@pytest.mark.parametrize(
    "target",
    [
        "127.0.0.1:{port}",
        "localhost:{port}",
        "[::1]:{port}",
        "[::ffff:127.0.0.1]:{port}",
        "rebind.test:{port}",
        "mixed.test:{port}",
        "metadata.test:80",
    ],
)
def test_a_local_or_private_destination_is_refused_and_never_reached(canary, target):
    table = {
        "rebind.test": ["127.0.0.1"],
        "mixed.test": [PUBLIC_V4, "127.0.0.1"],
        "metadata.test": ["169.254.169.254"],
    }

    def resolve(host: str, port: int) -> list[str]:
        if host in table:
            return table[host]
        return egress._resolve(host, port)

    with egress.Guard("Claude Code", None, resolve=resolve, own=frozenset()) as guard:
        status, client = connect(guard, target.format(port=canary.port))
        client.close()
        assert status == b"HTTP/1.1 403 Forbidden"
        assert guard.refused == 1
    assert canary.accepts == 0


@pytest.mark.parametrize("spelled", [PUBLIC_V4, f"::ffff:{PUBLIC_V4}", "64:ff9b::5db8:d70e"])
def test_this_machines_own_public_address_is_refused_however_it_is_spelled(spelled):
    with egress.Guard(
        "Codex", None, resolve=resolver({"self.test": [spelled]}), own=frozenset({PUBLIC_V4})
    ) as guard:
        with pytest.raises(egress.Refused, match="resolves to this machine"):
            guard._checked_addresses("self.test", 443)
        status, client = connect(guard, "self.test:443")
        client.close()
    assert status == b"HTTP/1.1 403 Forbidden"


def test_a_guard_is_not_opened_when_the_interfaces_cannot_be_listed(monkeypatch):
    def broken() -> dict:
        raise OSError("interfaces unavailable")

    monkeypatch.setattr(egress.psutil, "net_if_addrs", broken)

    with pytest.raises(OSError, match="network interfaces"):
        egress.own_addresses()
    with pytest.raises(OSError, match="network interfaces"):
        egress.Guard("Codex", None)


@pytest.mark.parametrize(
    "head",
    [
        b"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
        b"POST http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n",
        b"CONNECT 127.0.0.1 HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:99999 HTTP/1.1\r\n\r\n",
        b"CONNECT\r\n\r\n",
    ],
)
def test_anything_but_a_connect_to_a_host_and_port_is_refused(canary, head):
    with egress.Guard("Claude Code", None, own=frozenset()) as guard:
        status, client = ask(guard, head.replace(b"{port}", str(canary.port).encode()))
        client.close()
    assert status == b"HTTP/1.1 403 Forbidden"
    assert canary.accepts == 0


def test_a_request_head_too_long_is_refused(canary):
    with egress.Guard("Claude Code", None, own=frozenset()) as guard:
        client = socket.create_connection(("127.0.0.1", guard.port), timeout=10)
        try:
            client.sendall(b"CONNECT " + b"a" * (egress.HEAD_MAX_BYTES + 4096))
            answer = client.recv(4096)
        except OSError:
            answer = b""
        client.close()
    assert answer == b"" or answer.startswith(b"HTTP/1.1 403")
    assert canary.accepts == 0


def test_a_public_destination_is_tunnelled_to_the_address_the_guard_checked():
    upstream = FakeUpstream()
    try:
        guard = egress.Guard(
            "Claude Code",
            egress.Upstream("127.0.0.1", upstream.port, "Basic b3A6c2VjcmV0"),
            resolve=resolver({"example.test": [PUBLIC_V4]}),
            own=frozenset(),
        )
        with guard:
            status, client = connect(guard, "example.test:443", early=b"hello")
            assert status == b"HTTP/1.1 200 Connection Established"
            assert client.recv(5) == b"hello"
            client.sendall(b"again")
            assert client.recv(5) == b"again"
            client.close()
        (request,) = upstream.requests
        lines = request.decode().split("\r\n")
        assert lines[0] == f"CONNECT {PUBLIC_V4}:443 HTTP/1.1"
        assert "Proxy-Authorization: Basic b3A6c2VjcmV0" in lines
    finally:
        upstream.close()


def test_an_ipv6_destination_is_named_in_brackets_to_the_operators_proxy():
    upstream = FakeUpstream()
    try:
        with egress.Guard(
            "Codex",
            egress.Upstream("127.0.0.1", upstream.port),
            resolve=resolver({"v6.test": [PUBLIC_V6]}),
            own=frozenset(),
        ) as guard:
            status, client = connect(guard, "v6.test:443")
            client.close()
        assert status == b"HTTP/1.1 200 Connection Established"
        assert upstream.requests[0].startswith(f"CONNECT [{PUBLIC_V6}]:443 ".encode())
    finally:
        upstream.close()


def test_a_refusal_from_the_operators_proxy_is_a_bad_gateway():
    upstream = FakeUpstream(status=b"407 Proxy Authentication Required")
    try:
        with egress.Guard(
            "Codex",
            egress.Upstream("127.0.0.1", upstream.port),
            resolve=resolver({"example.test": [PUBLIC_V4]}),
            own=frozenset(),
        ) as guard:
            status, client = connect(guard, "example.test:443")
            client.close()
        assert status == b"HTTP/1.1 502 Bad Gateway"
    finally:
        upstream.close()


def test_the_next_checked_address_is_tried_when_one_cannot_be_reached():
    upstream = FakeUpstream(unreachable=PUBLIC_V4)
    try:
        with egress.Guard(
            "Claude Code",
            egress.Upstream("127.0.0.1", upstream.port),
            resolve=resolver({"dual.test": [PUBLIC_V4, PUBLIC_V4, PUBLIC_V6]}),
            own=frozenset(),
        ) as guard:
            status, client = connect(guard, "dual.test:443")
            client.close()
        assert status == b"HTTP/1.1 200 Connection Established"
        targets = [request.split(b"\r\n")[0] for request in upstream.requests]
        assert targets == [
            f"CONNECT {PUBLIC_V4}:443 HTTP/1.1".encode(),
            f"CONNECT [{PUBLIC_V6}]:443 HTTP/1.1".encode(),
        ]
    finally:
        upstream.close()


def test_a_name_that_does_not_resolve_is_refused():
    with egress.Guard("Codex", None, resolve=resolver({}), own=frozenset()) as guard:
        status, client = connect(guard, "nowhere.test:443")
        client.close()
    assert status == b"HTTP/1.1 403 Forbidden"


def test_closing_the_guard_ends_its_tunnels_and_stops_it_listening():
    upstream = FakeUpstream()
    try:
        guard = egress.Guard(
            "Claude Code",
            egress.Upstream("127.0.0.1", upstream.port),
            resolve=resolver({"example.test": [PUBLIC_V4]}),
            own=frozenset(),
        )
        status, client = connect(guard, "example.test:443")
        assert status == b"HTTP/1.1 200 Connection Established"
        guard.close()
        guard.close()
        assert guard.closed
        client.settimeout(5)
        try:
            assert client.recv(1) == b""
        except (ConnectionResetError, ConnectionAbortedError):
            pass
        client.close()
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", guard.port), timeout=2).close()
    finally:
        upstream.close()


def test_a_guard_holds_at_most_its_tunnels(monkeypatch):
    monkeypatch.setattr(egress, "MAX_TUNNELS", 1)
    upstream = FakeUpstream()
    try:
        with egress.Guard(
            "Codex",
            egress.Upstream("127.0.0.1", upstream.port),
            resolve=resolver({"example.test": [PUBLIC_V4]}),
            own=frozenset(),
        ) as guard:
            status, first = connect(guard, "example.test:443")
            assert status == b"HTTP/1.1 200 Connection Established"
            second = socket.create_connection(("127.0.0.1", guard.port), timeout=5)
            try:
                assert second.recv(1) == b""
            except (ConnectionResetError, ConnectionAbortedError):
                pass
            second.close()
            first.close()
    finally:
        upstream.close()


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, None),
        ({"HTTPS_PROXY": "http://proxy.corp:3128"}, egress.Upstream("proxy.corp", 3128)),
        ({"https_proxy": "proxy.corp:8080"}, egress.Upstream("proxy.corp", 8080)),
        ({"ALL_PROXY": "http://proxy.corp"}, egress.Upstream("proxy.corp", 80)),
        (
            {"HTTPS_PROXY": "http://al%40ice:p%3Ass@proxy.corp:3128"},
            egress.Upstream("proxy.corp", 3128, "Basic YWxAaWNlOnA6c3M="),
        ),
        ({"HTTPS_PROXY": "socks5://proxy.corp:1080"}, None),
        ({"HTTPS_PROXY": "https://proxy.corp:443"}, None),
    ],
)
def test_the_operators_proxy_is_read_from_the_environment(env, expected):
    assert egress.Upstream.from_env(env) == expected


def test_the_program_environment_names_the_guard_and_no_exception():
    env = {"NO_PROXY": "localhost,127.0.0.1", "no_proxy": "*", "HTTP_PROXY": "http://other"}
    egress.proxy_env(env, "http://127.0.0.1:4242")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert env[name] == env[name.lower()] == "http://127.0.0.1:4242"
    assert env["NO_PROXY"] == env["no_proxy"] == ""


def test_this_machines_addresses_include_loopback():
    assert "127.0.0.1" in egress.own_addresses()


class FakeAddr:
    def __init__(self, address: str) -> None:
        self.family = socket.AF_INET
        self.address = address


def test_the_host_name_is_resolved_once_a_window_and_interfaces_every_time(monkeypatch):
    clock = [1000.0]
    lookups: list[str] = []
    interfaces = {"en0": [FakeAddr(PUBLIC_V4)]}

    def getaddrinfo(host, _port):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("198.51.100.7", 0))]

    monkeypatch.setattr(egress, "_host_name_found", None)
    monkeypatch.setattr(egress, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(egress._socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(egress.psutil, "net_if_addrs", lambda: interfaces)

    assert egress.own_addresses() == {PUBLIC_V4, "198.51.100.7"}
    interfaces["en1"] = [FakeAddr("203.0.113.9")]
    clock[0] += egress.HOST_NAME_TTL_S - 1
    assert egress.own_addresses() == {PUBLIC_V4, "203.0.113.9", "198.51.100.7"}
    assert len(lookups) == 1

    clock[0] += 2
    egress.own_addresses()
    assert len(lookups) == 2


def test_a_host_name_that_does_not_resolve_leaves_the_interfaces(monkeypatch):
    def getaddrinfo(_host, _port):
        raise socket.gaierror("no such name")

    monkeypatch.setattr(egress, "_host_name_found", None)
    monkeypatch.setattr(egress._socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(egress.psutil, "net_if_addrs", lambda: {"en0": [FakeAddr(PUBLIC_V4)]})
    assert egress.own_addresses() == {PUBLIC_V4}
