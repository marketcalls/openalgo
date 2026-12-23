"""The bridge's MCP endpoint over HTTP, for an engine that takes MCP servers only by URL.

Each test opens a real bridge session with ``http=True`` and talks to its
endpoint over loopback as an engine's MCP client does: one ``POST`` per
JSON-RPC message. Requests that must be refused are written byte for byte.
The service layer is stubbed where a call has to answer.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import pytest
from agent_engines_harness import wait_until

from services.agent.engines import bridge_host
from services.agent.tools import ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")


@pytest.fixture
def bridge(monkeypatch):
    from services import quotes_service
    from services.agent import builder

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr("services.agent.mcp.registry.connectors", lambda: ())
    monkeypatch.setattr("services.agent.mcp.registry.servers_for_surface", lambda surface: ())
    monkeypatch.setattr(
        quotes_service,
        "get_quotes",
        lambda symbol, exchange, api_key=None: (
            True,
            {"status": "success", "data": {"ltp": 101.5}},
            200,
        ),
    )
    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    assert not bridge_host.running()


def open_http(conversation_id: int = 7, **kwargs):
    context = ToolContext(api_key="k", conversation_id=conversation_id, web_search_enabled=False)
    return bridge_host.open_session(context, http=True, **kwargs)


def endpoint(session) -> tuple[int, str, str]:
    """The endpoint's port, path and bearer header value."""
    mounted = session.mcp_http
    url = urlsplit(mounted["url"])
    assert url.scheme == "http" and url.hostname == "127.0.0.1"
    return int(url.port), url.path, mounted["headers"]["Authorization"]


def exchange(port: int, raw: bytes, *, timeout: float = 10.0) -> tuple[int, dict[str, str], bytes]:
    """Write ``raw`` on a fresh connection and read one response."""
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.sendall(raw)
        return read_response(sock)


def read_response(sock: socket.socket) -> tuple[int, dict[str, str], bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            raise ConnectionError("closed before a response")
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.decode("ascii").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    while len(rest) < length:
        chunk = sock.recv(65536)
        if not chunk:
            raise ConnectionError("closed inside a body")
        rest += chunk
    return status, headers, rest[:length]


def post(
    port: int,
    message: Any,
    *,
    bearer: str | None,
    host: str | None = None,
    path: str = "/mcp",
    method: str = "POST",
    extra: str = "",
) -> bytes:
    body = json.dumps(message).encode("utf-8") if message is not None else b""
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}"]
    if bearer is not None:
        lines.append(f"Authorization: {bearer}")
    lines += ["Content-Type: application/json", "Accept: application/json, text/event-stream"]
    if method == "POST":
        lines.append(f"Content-Length: {len(body)}")
    raw = "\r\n".join(lines) + "\r\n" + extra + "\r\n"
    return raw.encode("ascii") + body


def rpc(request_id: int | str, method: str, params: dict | None = None) -> dict:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


class Client:
    """One keep-alive connection, as an engine's MCP client holds it."""

    def __init__(self, session) -> None:
        self.port, self.path, self.bearer = endpoint(session)
        self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=30)

    def send(self, message: Any, **kwargs) -> tuple[int, dict[str, str], bytes]:
        kwargs.setdefault("bearer", self.bearer)
        self.sock.sendall(post(self.port, message, **kwargs))
        return read_response(self.sock)

    def call(self, request_id: int | str, method: str, params: dict | None = None) -> dict:
        status, headers, body = self.send(rpc(request_id, method, params))
        assert status == 200 and headers["content-type"] == "application/json"
        return json.loads(body)

    def close(self) -> None:
        self.sock.close()


def test_the_endpoint_listens_on_loopback_only_with_a_fresh_token_per_session(bridge):
    with open_http(7) as first, open_http(8) as second:
        first_port, path, first_bearer = endpoint(first)
        second_port, _path, second_bearer = endpoint(second)

        assert path == "/mcp"
        assert first_bearer.startswith("Bearer ") and len(first_bearer) >= len("Bearer ") + 43
        assert first_bearer != second_bearer
        assert first_port != second_port and first.port not in (first_port, second_port)
        bound = first._endpoint.sock.getsockname()
        assert bound == ("127.0.0.1", first_port)


def test_a_stdio_session_has_no_http_endpoint(bridge):
    context = ToolContext(api_key="k", conversation_id=7, web_search_enabled=False)
    with bridge.open_session(context) as session:
        with pytest.raises(ValueError):
            _ = session.mcp_http


def test_the_turns_client_lists_and_calls_the_bridge_tools(bridge):
    with open_http() as session:
        client = Client(session)
        try:
            answer = client.call(1, "initialize", {"protocolVersion": "2025-06-18"})
            assert answer["result"]["protocolVersion"] == "2025-06-18"
            assert answer["result"]["capabilities"] == {"tools": {"listChanged": False}}

            status, _headers, body = client.send(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}
            )
            assert (status, body) == (202, b"")
            assert session.listed is False

            listed = client.call(2, "tools/list")["result"]["tools"]
            assert [tool["name"] for tool in listed] == [tool["name"] for tool in session.listing]
            assert session.listed is True

            called = client.call(
                3,
                "tools/call",
                {"name": "get_quote", "arguments": {"symbol": "INFY", "exchange": "NSE"}},
            )
            assert called["id"] == 3
            assert called["result"].get("isError") is not True
            assert "101.5" in json.dumps(called["result"])
            assert session.calls_made == 1

            assert client.call(4, "ping") == {"jsonrpc": "2.0", "id": 4, "result": {}}
            unknown = client.call(5, "resources/list")
            assert unknown["error"]["code"] == -32601
        finally:
            client.close()


def test_a_string_request_id_comes_back_unchanged(bridge):
    with open_http() as session:
        client = Client(session)
        try:
            called = client.call(
                "call-a",
                "tools/call",
                {"name": "get_quote", "arguments": {"symbol": "INFY", "exchange": "NSE"}},
            )
            assert called["id"] == "call-a"
        finally:
            client.close()


@pytest.mark.parametrize(
    "bearer",
    [None, "Bearer wrong", "bearer {token}", "Bearer {token}x", "Basic {token}", "{token}"],
    ids=["missing", "wrong", "lower case scheme", "longer", "other scheme", "bare token"],
)
def test_a_request_without_the_turns_token_is_refused(bridge, bearer):
    with open_http() as session:
        port, _path, good = endpoint(session)
        token = good.removeprefix("Bearer ")
        sent = bearer.format(token=token) if bearer is not None else None

        status, headers, body = exchange(port, post(port, rpc(1, "tools/list"), bearer=sent))

        assert status == 401 and body == b"" and headers.get("connection") == "close"
        assert session.listed is False


def test_another_turns_token_is_refused(bridge):
    with open_http(7) as first, open_http(8) as second:
        port, _path, _good = endpoint(first)
        _port, _path, other = endpoint(second)

        status, _headers, _body = exchange(port, post(port, rpc(1, "tools/list"), bearer=other))

        assert status == 401
        assert first.listed is False and second.listed is False


@pytest.mark.parametrize(
    "host",
    ["localhost:{port}", "evil.example:{port}", "127.0.0.1:{other}", "127.0.0.1", ""],
    ids=["localhost", "rebound name", "other port", "no port", "empty"],
)
def test_a_request_for_another_host_is_refused(bridge, host):
    with open_http() as session:
        port, _path, bearer = endpoint(session)
        named = host.format(port=port, other=port + 1)

        status, _headers, _body = exchange(
            port, post(port, rpc(1, "tools/list"), bearer=bearer, host=named or " ")
        )

        assert status == 403
        assert session.listed is False


def test_a_request_without_a_host_is_refused(bridge):
    with open_http() as session:
        port, _path, bearer = endpoint(session)
        raw = post(port, rpc(1, "tools/list"), bearer=bearer).replace(
            f"Host: 127.0.0.1:{port}\r\n".encode(), b""
        )

        status, _headers, _body = exchange(port, raw)

        assert status == 403


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"path": "/other"}, 404),
        ({"method": "GET"}, 405),
        ({"method": "DELETE"}, 405),
        ({"extra": "Transfer-Encoding: chunked\r\n"}, 501),
        ({"extra": "Host: evil.example\r\n"}, 400),
        ({"extra": "X-Pad: " + "a" * 5000 + "\r\n"}, 431),
    ],
    ids=["path", "get", "delete", "chunked", "second host", "long head"],
)
def test_a_request_the_endpoint_does_not_serve_is_refused(bridge, change, status):
    with open_http() as session:
        port, _path, bearer = endpoint(session)

        got, headers, _body = exchange(
            port, post(port, rpc(1, "tools/list"), bearer=bearer, **change)
        )

        assert got == status and headers.get("connection") == "close"
        assert session.listed is False


def test_the_clients_event_stream_get_is_a_quiet_405_and_a_stranger_still_warns(bridge, caplog):
    caplog.set_level(logging.WARNING)
    with open_http() as session:
        port, _path, bearer = endpoint(session)

        got, headers, _body = exchange(port, post(port, None, bearer=bearer, method="GET"))
        quiet = "refused an HTTP request" not in caplog.text
        stranger, _headers, _body = exchange(port, post(port, rpc(1, "tools/list"), bearer=None))

        assert got == 405 and headers.get("allow") == "POST" and quiet
        assert stranger == 401 and "refused an HTTP request" in caplog.text


def test_the_bridge_serves_no_resources_and_says_so(bridge):
    with open_http() as session:
        port, _path, bearer = endpoint(session)
        opened = json.loads(exchange(port, post(port, rpc(1, "initialize"), bearer=bearer))[2])
        asked = {
            method: json.loads(exchange(port, post(port, rpc(2, method, params), bearer=bearer))[2])
            for method, params in (
                ("resources/list", {}),
                ("resources/templates/list", {}),
                ("resources/read", {"uri": "file:///etc/passwd"}),
            )
        }

        assert set(opened["result"]["capabilities"]) == {"tools"}
        assert all(answer["error"]["code"] == -32601 for answer in asked.values())


def test_a_body_over_the_frame_cap_is_refused_before_it_is_read(bridge):
    with open_http() as session:
        port, _path, bearer = endpoint(session)
        size = bridge_host.MAX_FRAME_BYTES + 1
        head = (
            f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: {bearer}\r\n"
            f"Content-Length: {size}\r\n\r\n"
        )

        status, _headers, _body = exchange(port, head.encode("ascii"))

        assert status == 413


def test_a_head_that_never_ends_is_closed_without_an_answer_after_the_handshake_limit(
    bridge, monkeypatch
):
    monkeypatch.setattr(bridge_host, "HANDSHAKE_LIMIT_S", 0.5)
    with open_http() as session:
        port, _path, _bearer = endpoint(session)
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1")
            started = time.monotonic()
            assert sock.recv(4096) == b""
            assert time.monotonic() - started < 5


def test_the_endpoint_and_its_token_end_with_the_turn(bridge):
    session = open_http()
    client = Client(session)
    port, _path, bearer = endpoint(session)
    assert client.call(1, "ping")["result"] == {}

    session.close()

    assert wait_until(lambda: _refused(port), 10)
    client.sock.settimeout(10)
    try:
        assert client.sock.recv(4096) == b""
    except ConnectionError:
        pass
    client.close()


def _refused(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
            sock.sendall(post(port, rpc(1, "ping"), bearer="Bearer x"))
            return sock.recv(4096) == b""
    except OSError:
        return True


def test_a_call_still_running_when_the_turn_ends_is_cut_off(bridge, monkeypatch):
    from services import quotes_service

    release = threading.Event()

    def slow(symbol, exchange, api_key=None):
        release.wait(30)
        return True, {"status": "success", "data": {"ltp": 1}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", slow)
    session = open_http()
    client = Client(session)
    try:
        client.sock.sendall(
            post(
                client.port,
                rpc(
                    1,
                    "tools/call",
                    {"name": "get_quote", "arguments": {"symbol": "A", "exchange": "NSE"}},
                ),
                bearer=client.bearer,
            )
        )
        assert wait_until(lambda: session.calls_made == 1, 10)
        session.close()
        client.sock.settimeout(10)
        try:
            assert client.sock.recv(4096) == b""
        except ConnectionError:
            pass
    finally:
        release.set()
        client.close()


def test_a_connection_that_sends_on_while_its_call_runs_is_closed_past_one_request(
    bridge, monkeypatch
):
    from services import quotes_service

    release = threading.Event()

    def slow(symbol, exchange, api_key=None):
        release.wait(30)
        return True, {"status": "success", "data": {"ltp": 1}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", slow)
    monkeypatch.setattr(bridge_host, "MAX_HTTP_INBOX_BYTES", 65536)
    session = open_http()
    client = Client(session)
    try:
        client.sock.sendall(
            post(
                client.port,
                rpc(
                    1,
                    "tools/call",
                    {"name": "get_quote", "arguments": {"symbol": "A", "exchange": "NSE"}},
                ),
                bearer=client.bearer,
            )
        )
        assert wait_until(lambda: session.calls_made == 1, 10)
        client.sock.settimeout(10)
        try:
            client.sock.sendall(b"x" * (2 * 65536))
            assert client.sock.recv(4096) == b""
        except ConnectionError:
            pass
    finally:
        release.set()
        client.close()
        session.close()


def test_the_token_reaches_no_log_and_no_answer(bridge, caplog):
    caplog.set_level(logging.DEBUG)
    with open_http() as session:
        port, _path, bearer = endpoint(session)
        token = bearer.removeprefix("Bearer ")
        answers = [
            exchange(port, post(port, rpc(1, "tools/list"), bearer="Bearer wrong")),
            exchange(port, post(port, rpc(1, "tools/list"), bearer=bearer, host="evil.example")),
            exchange(port, post(port, rpc(1, "tools/list"), bearer=bearer, path="/x")),
            exchange(port, post(port, rpc(1, "nothing"), bearer=bearer)),
            exchange(port, post(port, rpc(2, "tools/list"), bearer=bearer)),
        ]
        listing = json.dumps(session.listing)
    assert token not in caplog.text
    assert all(token.encode() not in body for _status, _headers, body in answers)
    assert token not in listing


def test_one_session_serves_only_its_own_tools(bridge):
    with open_http(7) as first, open_http(8, name_key="other") as second:
        client = Client(first)
        try:
            listed = client.call(1, "tools/list")["result"]["tools"]
        finally:
            client.close()
        assert first.listed is True and second.listed is False
        assert [tool["name"] for tool in listed] == [tool["name"] for tool in first.listing]


def _call_once(session, request_id: int, start: threading.Barrier) -> dict:
    """One call on a connection of its own, closed after its answer, as the
    Windows relay makes each request."""
    client = Client(session)
    try:
        start.wait(10)
        return client.call(
            request_id,
            "tools/call",
            {"name": "get_quote", "arguments": {"symbol": "INFY", "exchange": "NSE"}},
        )
    finally:
        client.close()


@pytest.mark.parametrize("limit", [None, 8])
def test_ten_calls_at_once_all_get_their_answer(bridge, limit):
    from concurrent.futures import ThreadPoolExecutor

    with open_http(connection_limit=limit) as session:
        start = threading.Barrier(10)
        with ThreadPoolExecutor(10) as pool:
            answers = list(pool.map(lambda n: _call_once(session, n, start), range(10)))

        assert sorted(answer["id"] for answer in answers) == list(range(10))
        assert all("101.5" in json.dumps(answer["result"]) for answer in answers)


def test_silent_connections_do_not_keep_a_chat_s_own_call_out(bridge):
    with open_http(connection_limit=8) as session:
        port, _path, _bearer = endpoint(session)
        silent = [socket.create_connection(("127.0.0.1", port), timeout=10) for _ in range(12)]
        try:
            client = Client(session)
            try:
                called = client.call(
                    1,
                    "tools/call",
                    {"name": "get_quote", "arguments": {"symbol": "INFY", "exchange": "NSE"}},
                )
            finally:
                client.close()
        finally:
            for sock in silent:
                sock.close()

        assert "101.5" in json.dumps(called["result"])
