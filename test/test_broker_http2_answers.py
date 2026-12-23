"""An exit over HTTP/2 to a server that closes the connection while it answers.

RFC 9113 lets a server send GOAWAY and still finish the streams it took, and a
load balancer that is being replaced does exactly that. When both share a
packet, httpcore 1.0 drops the answer it has already received. The broker has
the order then, so it must not go out again. The server lives in memory: no
socket is opened.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import h2.config
import h2.connection
import h2.events
import httpcore
import httpx
import pytest
from scalping_desk import PLACED

from utils import httpx_client
from utils.lazy import LazyInit

pytest_plugins = ["scalping_desk"]

HANDLE_REQUEST = httpx.HTTPTransport.handle_request

HOW = {
    "plain": lambda head, body, goaway: [head + body],
    "the answer, then close": lambda head, body, goaway: [head + body + goaway],
    "close, then the answer": lambda head, body, goaway: [goaway, head + body],
    "close and the answer in one read": lambda head, body, goaway: [goaway + head + body],
    "headers, then close and the body in one read": lambda head, body, goaway: [
        head,
        goaway + body,
    ],
}


class Server(httpcore.NetworkStream):
    """One HTTP/2 connection. ``answer`` maps a method and path to a status, a payload and HOW."""

    def __init__(self, answer) -> None:
        self._answer = answer
        self._unread: list[bytes] = []
        self._h2 = h2.connection.H2Connection(h2.config.H2Configuration(client_side=False))
        self._h2.initiate_connection()
        self._unread.append(self._h2.data_to_send())
        self._requests: dict[int, dict[str, str]] = {}

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        for event in self._h2.receive_data(buffer):
            if isinstance(event, h2.events.RequestReceived):
                self._requests[event.stream_id] = {
                    _text(name): _text(value) for name, value in event.headers
                }
            if isinstance(event, h2.events.StreamEnded):
                self._reply(event.stream_id)
        self._unread += filter(None, [self._h2.data_to_send()])

    def _reply(self, stream: int) -> None:
        request = self._requests[stream]
        status, payload, how = self._answer(request[":method"], request[":path"])
        self._h2.send_headers(
            stream, [(":status", str(status)), ("content-type", "application/json")]
        )
        head = self._h2.data_to_send()
        self._h2.send_data(stream, json.dumps(payload).encode(), end_stream=True)
        body = self._h2.data_to_send()
        # Length 8, type GOAWAY, stream 0, then the last stream taken and NO_ERROR.
        goaway = b"\x00\x00\x08\x07\x00\x00\x00\x00\x00" + stream.to_bytes(4, "big") + bytes(4)
        self._unread += HOW[how](head, body, goaway)

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._unread.pop(0) if self._unread else b""

    def close(self) -> None:
        pass

    def start_tls(self, *_args, **_kwargs) -> Server:
        return self

    def get_extra_info(self, info: str) -> object:
        if info == "ssl_object":
            return SimpleNamespace(selected_alpn_protocol=lambda: "h2")
        return False if info == "is_readable" else None


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


class Network(httpcore.NetworkBackend):
    def __init__(self, answer) -> None:
        self._answer = answer

    def connect_tcp(self, *_args, **_kwargs) -> Server:
        return Server(self._answer)


@pytest.fixture
def exit_over_http2(make_desk, monkeypatch):
    """Runs a stop's exit of one order against a broker that answers it in a given way."""

    def run(broker: str, how: str):
        desk = make_desk(broker)
        exchange = desk.open(75, [])
        exchange.position_lag = 20.0
        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", HANDLE_REQUEST)

        def answer(method: str, _path: str) -> tuple[int, dict, str]:
            if method == "GET":
                return 503, {"status": "error", "message": "busy"}, "plain"
            exchange.place("SELL", 75)
            number = len(exchange.placed)
            return 200, PLACED[broker](str(number)), how if number == 1 else "plain"

        client = httpx_client._create_http_client()
        pool = client._transport._pool  # type: ignore[attr-defined]
        pool._network_backend = Network(answer)
        monkeypatch.setattr(httpx_client, "_client", LazyInit(lambda: client, name="http2"))
        desk.breach(15)
        return desk, exchange

    return run


@pytest.mark.parametrize("broker", ["zerodha", "fyers", "upstox"])
@pytest.mark.parametrize("how", HOW)
def test_an_order_the_broker_took_is_not_sent_again(exit_over_http2, broker, how) -> None:
    desk, exchange = exit_over_http2(broker, how)
    assert len(exchange.placed) == 1
    row = desk.stop_row()
    assert row is None or row["exit_state"] == "needs_you"


def test_an_ordinary_answer_over_http2_is_an_accepted_order(exit_over_http2) -> None:
    desk, _exchange = exit_over_http2("zerodha", "plain")
    assert desk.stop_row() is None


@pytest.mark.parametrize(
    ("error", "may_be_there"),
    [
        (httpx.LocalProtocolError("invalid state"), True),
        (httpx.RemoteProtocolError("disconnected"), True),
        (httpx.WriteError("broken pipe"), True),
        (httpx.WriteTimeout("slow"), True),
        (httpx.ReadTimeout("slow"), True),
        (KeyError(1), True),
        (httpx.ConnectError("refused"), False),
        (httpx.ConnectTimeout("slow"), False),
        (httpx.PoolTimeout("busy"), False),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else "",
)
def test_only_a_connection_that_was_never_made_proves_that_nothing_went_out(
    monkeypatch, error, may_be_there
) -> None:
    def fail(_transport, _request):
        raise error

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fail)
    client = httpx_client._create_http_client()
    with httpx_client.watch_for_answers() as answers, pytest.raises(type(error)):
        client.post("https://broker.invalid/orders")
    ((is_write, status, was_sent),) = [(a.is_write, a.status, a.was_sent) for a in answers]
    assert (is_write, status, was_sent) == (True, None, may_be_there)


def test_a_write_is_on_record_before_it_goes_out(monkeypatch) -> None:
    seen = []

    def look(_transport, request):
        seen.extend(answers)
        return httpx.Response(200, json={}, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", look)
    client = httpx_client._create_http_client()
    with httpx_client.watch_for_answers() as answers:
        client.post("https://broker.invalid/orders")
    assert [(entry.status, entry.was_sent) for entry in seen] == [(None, True)]
    assert [entry.status for entry in answers] == [200]
