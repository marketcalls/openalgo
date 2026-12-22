"""Dhan 200-level depth: wire format, connection limit and fallbacks.

Frames follow Dhan's Full Market Depth page: a 12-byte header whose last field
is the row count, then 16-byte rows. The end-to-end test runs the real client
against a local WebSocket server.
"""

import json
import struct
import threading
import time
from unittest.mock import MagicMock

import pytest

# Loaded first, as the app does; see test_dhan_quote_feed.py.
import websocket_proxy  # noqa: F401
from broker.dhan.streaming import dhan_adapter as mod
from broker.dhan.streaming.dhan_depth200 import DhanDepth200WebSocket

SEC_ID = 1333
INSTRUMENT = {"ExchangeSegment": "NSE_EQ", "SecurityId": str(SEC_ID)}


def side(code: int, rows: int = 200, sec: int = SEC_ID, start: float = 1000.0) -> bytes:
    """One bid (41) or ask (51) packet; rows past ``rows`` are zero padding."""
    step = -0.05 if code == 41 else 0.05
    body = b"".join(struct.pack("<dII", start + step * i, 10 + i, 1 + i) for i in range(rows))
    body = body.ljust(3200, b"\0")
    return struct.pack("<HBBII", 12 + len(body), code, 1, sec, rows) + body


def disconnect(code: int) -> bytes:
    return struct.pack("<HBBIIH", 14, 50, 1, SEC_ID, 0, code)


class RecordingClient(DhanDepth200WebSocket):
    books: list[dict]


@pytest.fixture
def client():
    c = RecordingClient("client", "token", INSTRUMENT)
    c.ws = MagicMock()
    c.books = []
    c.on_data = lambda ws, book: c.books.append(book)
    return c


def test_subscribe_request_is_flat(client):
    client._resubscribe_all()
    assert json.loads(client.ws.send.call_args[0][0]) == {
        "RequestCode": 23,
        "ExchangeSegment": "NSE_EQ",
        "SecurityId": "1333",
    }
    assert client.ws_url.startswith("wss://full-depth-api.dhan.co/twohundreddepth?token=token&")


def test_stacked_sides_give_one_200_level_book(client):
    client._parse_binary_message(side(41) + side(51, start=1000.05))
    (book,) = client.books
    assert len(book["buy"]) == len(book["sell"]) == 200
    assert book["buy"][0] == {"price": 1000.0, "quantity": 10, "orders": 1}
    assert book["sell"][199]["quantity"] == 209


def test_waits_for_both_sides_and_drops_padding_rows(client):
    client._parse_binary_message(side(41, rows=3))
    assert client.books == [] and not client.data_received
    client._parse_binary_message(side(51, rows=0))  # upper circuit: no sellers
    (book,) = client.books
    assert len(book["buy"]) == 3 and book["sell"] == []


def test_ignores_truncated_and_foreign_packets(client):
    client._parse_binary_message(side(41, sec=99) + side(51, sec=99))
    client._parse_binary_message(side(41)[:500])
    assert client.book == {}


def test_reconnect_discards_the_old_book(client):
    client._parse_binary_message(side(41))
    client._resubscribe_all()
    client._parse_binary_message(side(51))
    assert client.books == []


@pytest.mark.parametrize("code,fatal", [(805, True), (806, True), (807, False), (800, False)])
def test_disconnect_codes(client, code, fatal):
    client.running = True
    client._parse_binary_message(disconnect(code))
    assert client._fatal_error is fatal
    assert client.running is not fatal


@pytest.fixture
def adapter(monkeypatch):
    # Clients count as running, but open no socket
    monkeypatch.setattr(
        DhanDepth200WebSocket, "connect", lambda self: setattr(self, "running", True)
    )
    monkeypatch.setattr(mod.DhanWebSocketAdapter, "_clients_200depth", set())
    monkeypatch.setattr(
        mod.SymbolMapper,
        "get_token_from_symbol",
        lambda s, e: {"token": str(SEC_ID), "brexchange": e},
    )
    return make_adapter()


class RecordingAdapter(mod.DhanWebSocketAdapter):
    published: list[tuple[str, dict]]

    def _start_batch_timer(self):
        pass

    def publish_market_data(self, topic, data):
        self.published.append((topic, data))


def make_adapter():
    a = RecordingAdapter.__new__(RecordingAdapter)
    a.logger = MagicMock()
    a.lock = threading.Lock()
    a.client_id, a.user_id = "client", None
    a.batch_timer, a.batch_delay = None, 60
    for name in (
        "subscriptions",
        "subscriptions_5depth",
        "subscriptions_20depth",
        "subscriptions_200depth",
        "depth_20_accumulator",
        "depth_20_timeouts",
        "depth_20_data_received",
        "depth_20_fallbacks",
        "prev_close_data",
    ):
        setattr(a, name, {})
    a.subscription_queue = []
    a.ws_client_5depth = MagicMock(access_token="token")
    a.ws_client_20depth = MagicMock()
    a.published = []
    return a


def test_subscribe_publish_unsubscribe(adapter):
    result = adapter.subscribe("HDFCBANK", "NSE", 3, 200)
    assert (result["status"], result["actual_depth"]) == ("success", 200)
    assert not adapter.subscriptions_20depth and not adapter.subscriptions_5depth

    (entry,) = adapter.subscriptions_200depth.values()
    entry["client"]._parse_binary_message(side(41) + side(51))
    ((topic, data),) = adapter.published
    assert topic == "NSE_HDFCBANK_DEPTH"
    assert data["depth_level"] == 200 and len(data["depth"]["buy"]) == 200

    assert adapter.unsubscribe("HDFCBANK", "NSE", 3)["status"] == "success"
    assert not adapter.subscriptions_200depth and not adapter._clients_200depth
    assert not entry["client"].running


@pytest.mark.parametrize("exchange", ["BSE", "BFO", "MCX", "CDS"])
def test_other_exchanges_stay_at_5(adapter, exchange):
    assert adapter.subscribe("X", exchange, 3, 200)["actual_depth"] == 5
    assert not adapter._clients_200depth


def test_connection_limit_is_shared_across_adapters(adapter):
    other = make_adapter()
    assert [adapter.subscribe(s, "NSE", 3, 200)["actual_depth"] for s in "AB"] == [200, 200]
    assert other.subscribe("C", "NFO", 3, 200)["actual_depth"] == 200

    fourth = other.subscribe("D", "NSE", 3, 200)
    assert (fourth["actual_depth"], fourth["is_fallback"]) == (20, True)

    adapter.unsubscribe("A", "NSE", 3)
    assert other.subscribe("E", "NSE", 3, 200)["actual_depth"] == 200


@pytest.mark.parametrize("cause", ["silent", "no pro plan"])
def test_falls_back_to_20_levels(adapter, cause):
    adapter.subscribe("HDFCBANK", "NSE", 3, 200)
    (entry,) = adapter.subscriptions_200depth.values()
    adapter._check_200depth_fallbacks()
    assert adapter.subscriptions_200depth  # still within its first 30 seconds

    if cause == "silent":
        entry["started"] -= 31
    else:
        entry["client"]._parse_binary_message(disconnect(806))
    adapter._check_200depth_fallbacks()
    assert not adapter.subscriptions_200depth and not adapter._clients_200depth
    assert list(adapter.subscriptions_20depth) == ["HDFCBANK_NSE_3_20"]


def test_quiet_symbol_that_has_delivered_keeps_200(adapter):
    adapter.subscribe("HDFCBANK", "NSE", 3, 200)
    (entry,) = adapter.subscriptions_200depth.values()
    entry["client"]._parse_binary_message(side(41) + side(51))
    entry["started"] -= 3600
    adapter._check_200depth_fallbacks()
    assert adapter.subscriptions_200depth


def test_unsubscribe_all_closes_connections(adapter):
    adapter.subscribe("A", "NSE", 3, 200)
    adapter.subscribe("B", "NSE", 3, 200)
    assert adapter.unsubscribe_all()["unsubscribed_count"] == 2
    assert not adapter.subscriptions_200depth and not adapter._clients_200depth


def idle_client():
    return MagicMock(access_token="token", connected=False, running=False, _fatal_error=False)


@pytest.mark.parametrize(
    "mode,depth,opened", [(1, 5, 5), (2, 5, 5), (3, 5, 5), (3, 20, 20), (3, 200, 200)]
)
def test_only_the_endpoint_needed_is_opened(adapter, mode, depth, opened):
    adapter.ws_client_5depth, adapter.ws_client_20depth = idle_client(), idle_client()
    adapter.connect()
    assert not adapter.ws_client_5depth.connect.called

    adapter.subscribe("HDFCBANK", "NSE", mode, depth)
    assert adapter.ws_client_5depth.connect.called is (opened == 5)
    assert adapter.ws_client_20depth.connect.called is (opened == 20)
    assert len(adapter._clients_200depth) == (opened == 200)


def test_blocked_endpoint_is_not_retried_by_each_subscribe(adapter):
    adapter.ws_client_5depth = idle_client()
    adapter.ws_client_5depth._fatal_error = True
    adapter.subscribe("HDFCBANK", "NSE", 1)
    assert not adapter.ws_client_5depth.connect.called


def test_fallback_to_5_opens_the_5_level_endpoint(adapter):
    adapter.ws_client_5depth = idle_client()
    adapter.subscribe("HDFCBANK", "NSE", 3, 20)
    adapter._perform_fallback_to_5depth("HDFCBANK_NSE_3_20")
    assert adapter.ws_client_5depth.connect.called
    assert list(adapter.subscriptions_5depth) == ["HDFCBANK_NSE_3_5"]


def test_idle_connection_is_closed_and_a_used_one_kept(adapter):
    adapter.running = True
    for name in ("ws_client_5depth", "ws_client_20depth"):
        setattr(adapter, name, MagicMock(connected=True, idle_since=None))
    adapter.subscribe("HDFCBANK", "NSE", 3, 20)

    adapter._close_idle_connections()
    assert not adapter.ws_client_5depth.disconnect.called  # only just idle

    adapter.ws_client_5depth.idle_since -= 31
    adapter._close_idle_connections()
    assert adapter.ws_client_5depth.disconnect.called
    assert not adapter.ws_client_20depth.disconnect.called


def test_subscribe_during_idle_close_reconnects(adapter):
    adapter.running = True
    client = adapter.ws_client_5depth = idle_client()
    adapter.ws_client_20depth = idle_client()
    client.connected, client.running, client.idle_since = True, True, time.time() - 31

    def close():
        adapter.subscribe("HDFCBANK", "NSE", 1)  # still looks connected here
        client.connected = client.running = False

    client.disconnect.side_effect = close
    adapter._close_idle_connections()
    assert client.connect.called


@pytest.mark.parametrize(
    "suffix,exchange,level", [("200", "NSE", 200), ("20", "NFO", 20), ("200", "BSE", 5)]
)
def test_level_in_the_symbol(adapter, monkeypatch, suffix, exchange, level):
    asked = []

    def look_up(looked_up, on_exchange):
        asked.append(looked_up)
        return {"token": str(SEC_ID), "brexchange": on_exchange}

    monkeypatch.setattr(mod.SymbolMapper, "get_token_from_symbol", look_up)
    name = f"HDFCBANK:{suffix}"
    assert adapter.subscribe(name, exchange, 3)["actual_depth"] == level
    assert adapter.unsubscribe(name, exchange, 3)["status"] == "success"
    assert set(asked) == {"HDFCBANK"}
    for held in (5, 20, 200):
        assert not getattr(adapter, f"subscriptions_{held}depth")


def test_suffixed_symbol_falls_back_to_20(adapter):
    adapter.subscribe("HDFCBANK:200", "NSE", 3)
    (entry,) = adapter.subscriptions_200depth.values()
    entry["started"] -= 31
    adapter._check_200depth_fallbacks()
    assert not adapter.subscriptions_200depth
    assert list(adapter.subscriptions_20depth) == ["HDFCBANK:200_NSE_3_20"]


def test_two_names_of_one_instrument_share_a_connection(adapter):
    adapter.subscribe("HDFCBANK", "BSE", 1)
    adapter.subscribe("HDFCBANK:200", "BSE", 3)
    tick = {"type": "ticker", "security_id": str(SEC_ID), "exchange_segment": 4, "ltp": 9.0}
    adapter._on_data_5depth(None, tick)
    assert [t for t, _ in adapter.published] == ["BSE_HDFCBANK_LTP", "BSE_HDFCBANK:200_LTP"]

    adapter.ws_client_5depth.subscribe.reset_mock()
    adapter.unsubscribe("HDFCBANK:200", "BSE", 3)
    assert adapter.ws_client_5depth.subscribe.call_args[0][1] == "TICKER"


def test_20_level_book_reaches_both_names(adapter):
    adapter.subscribe("HDFCBANK", "NSE", 3, 20)
    adapter.subscribe("HDFCBANK:20", "NSE", 3)
    part = {"type": "depth_20", "security_id": str(SEC_ID), "exchange_segment": 1, "levels": []}
    for book_side in ("buy", "sell"):
        adapter._on_data_20depth(None, {**part, "side": book_side})
    assert [t for t, _ in adapter.published] == ["NSE_HDFCBANK_DEPTH", "NSE_HDFCBANK:20_DEPTH"]
    assert not adapter.depth_20_accumulator


def test_unsubscribe_code_for_20_level():
    assert mod.DhanWebSocket.REQUEST_CODES["UNSUBSCRIBE_20_DEPTH"] == 25


def test_end_to_end_against_local_server(monkeypatch):
    from websockets.sync.server import serve

    requests = []

    def handler(ws):
        requests.append(json.loads(ws.recv()))
        ws.send(side(41) + side(51))
        for _ in ws:
            pass

    with serve(handler, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.socket.getsockname()[1]
        monkeypatch.setattr(DhanDepth200WebSocket, "URL", f"ws://127.0.0.1:{port}")
        client = DhanDepth200WebSocket("client", "token", INSTRUMENT)
        got = threading.Event()
        client.on_data = lambda ws, book: got.set()
        client.connect()
        try:
            assert got.wait(5)
            assert requests[0]["RequestCode"] == 23
        finally:
            started = time.time()
            client.cleanup()
        assert time.time() - started < 2.5
        server.shutdown()
