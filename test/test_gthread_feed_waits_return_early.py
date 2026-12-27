"""Quote and depth waits on a broker feed end when the data is complete.

Motilal and Tradejini answer a quote or depth request by subscribing on a
WebSocket and waiting for the data. They used to wait a fixed time (Motilal
three seconds for a book), or look once a second (Tradejini), whatever had
arrived. Each wait holds the request's thread, which under gthread is one of a
fixed pool.

They now look every few hundredths of a second and stop as soon as what they
read is complete. The rule each test pins is the same: the answer is the one
the fixed wait gave for the same packets, only sooner; and when the data is
not complete the wait lasts exactly as long as before. "Complete" is decided
per feed, because one packet is not always the whole answer:

* A Tradejini book: one packet is the whole book.
* Motilal: one packet per field group, so every group the read uses.
* Tradejini L1: a snapshot plus changes, so every field the answer reads.

No network: every socket is a fake that delivers packets on a timer.
"""

from __future__ import annotations

import struct
import threading
import time
from types import SimpleNamespace

import pytest

from broker.motilal.api import data as motilal
from broker.motilal.api.motilal_websocket import MotilalWebSocket
from broker.tradejini.api import data as tradejini
from utils import runtime


@pytest.fixture(autouse=True)
def not_gthread(monkeypatch):
    """The feed gate is not what is under test here."""
    monkeypatch.setattr(runtime, "gthread_active", lambda: False)


def later(seconds, action):
    """Run ``action`` on a timer thread, as a feed delivers a packet."""
    timer = threading.Timer(seconds, action)
    timer.daemon = True
    timer.start()
    return timer


def timed(call):
    started = time.monotonic()
    result = call()
    return result, time.monotonic() - started


# ---------------------------------------------------------------- Motilal


def _mo_packet(scrip: int, kind: str, body: bytes, wire: bytes = b"N") -> bytes:
    return (
        wire
        + struct.pack("<i", scrip)
        + struct.pack("<i", 0)
        + kind.encode()
        + body.ljust(20, b"\0")
    )


def _mo_ltp(scrip, ltp=500.5, oi=0):
    return _mo_packet(scrip, "A", struct.pack("<fiifi", ltp, 7, 90000, ltp, oi))


def _mo_ohlc(scrip):
    return _mo_packet(scrip, "G", struct.pack("<ffff", 495.0, 502.5, 494.25, 498.0))


def _mo_level(scrip, level, bid=500.25, ask=500.75):
    kind = "BCDEF"[level - 1]
    return _mo_packet(
        scrip,
        kind,
        struct.pack("<fihfih", bid - level, 10 * level, level, ask + level, 20 * level, level),
    )


def _mo_oi(scrip, oi=123400):
    return _mo_packet(scrip, "m", struct.pack("<iii", oi, oi + 100, oi - 100))


class _MotilalWire:
    """The socket under a real MotilalWebSocket: a register starts the feed."""

    def __init__(self, client: MotilalWebSocket, packets_for, delay: float):
        self.client = client
        self.packets_for = packets_for
        self.delay = delay

    def send(self, packet, opcode=None):
        # register_scrip's frame is "=cHcciB", ending 1 to register, 0 to leave.
        if isinstance(packet, bytes) and packet[:1] == b"D" and packet[-1:] == b"\x01":
            scrip = struct.unpack("=i", packet[5:9])[0]
            packets = self.packets_for(scrip)
            later(self.delay, lambda: self.client._parse_binary_market_data(b"".join(packets)))


def _motilal(monkeypatch, packets_for, delay=0.1, token="2885"):
    client = MotilalWebSocket("AA0", "tok", "key")
    client.is_connected = True
    client.ws = _MotilalWire(client, packets_for, delay)
    broker = motilal.BrokerData.__new__(motilal.BrokerData)
    broker.auth_token = "tok"
    broker._websocket = client
    monkeypatch.setattr(broker, "get_websocket", lambda force_new=False: client, raising=False)
    monkeypatch.setattr(motilal, "get_token", lambda symbol, exchange: token)
    monkeypatch.setattr(motilal, "get_br_symbol", lambda symbol, exchange: symbol)
    return broker, client


def _whole_book(scrip, oi=False):
    packets = [_mo_ltp(scrip), _mo_ohlc(scrip)] + [_mo_level(scrip, n) for n in range(1, 6)]
    return packets + ([_mo_oi(scrip)] if oi else [])


def test_motilal_depth_answers_as_soon_as_the_snapshot_is_complete(monkeypatch):
    broker, _ = _motilal(monkeypatch, lambda scrip: _whole_book(scrip))
    early, elapsed = timed(lambda: broker.get_depth("SBIN", "NSE"))
    assert elapsed < 1.5, f"waited {elapsed:.2f}s for data that arrived at 0.1s"

    # The same packets, read after the whole fixed wait, give the same answer.
    monkeypatch.setattr(MotilalWebSocket, "has_snapshot", lambda *a, **k: False)
    monkeypatch.setattr(motilal, "_DEPTH_WAIT_SECONDS", 0.5)
    broker, _ = _motilal(monkeypatch, lambda scrip: _whole_book(scrip))
    full, _ = timed(lambda: broker.get_depth("SBIN", "NSE"))
    assert early == full
    assert early["bids"][4] == {"price": 495.25, "quantity": 50}
    assert early["open"] == 495.0 and early["ltp"] == 500.5


def test_motilal_depth_keeps_the_full_wait_when_a_level_never_arrives(monkeypatch):
    monkeypatch.setattr(motilal, "_DEPTH_WAIT_SECONDS", 0.6)
    only_level_one = lambda scrip: [_mo_ltp(scrip), _mo_ohlc(scrip), _mo_level(scrip, 1)]  # noqa: E731
    broker, _ = _motilal(monkeypatch, only_level_one)
    result, elapsed = timed(lambda: broker.get_depth("SBIN", "NSE"))
    assert elapsed >= 0.6
    assert result["bids"][0]["price"] == 499.25
    assert result["bids"][1] == {"price": 0, "quantity": 0}


def test_motilal_derivative_depth_waits_for_its_open_interest(monkeypatch):
    monkeypatch.setattr(motilal, "_DEPTH_WAIT_SECONDS", 0.6)
    broker, _ = _motilal(monkeypatch, lambda scrip: _whole_book(scrip, oi=False))
    _, elapsed = timed(lambda: broker.get_depth("NIFTY26SEP25000CE", "NFO"))
    assert elapsed >= 0.6, "answered a derivative without its open interest packet"

    broker, _ = _motilal(monkeypatch, lambda scrip: _whole_book(scrip, oi=True))
    result, elapsed = timed(lambda: broker.get_depth("NIFTY26SEP25000CE", "NFO"))
    assert elapsed < 0.5
    assert result["oi"] == 123400


def test_motilal_quotes_answer_on_level_one_when_it_is_priced(monkeypatch):
    first_level = lambda scrip: [_mo_ltp(scrip), _mo_ohlc(scrip), _mo_level(scrip, 1)]  # noqa: E731
    broker, _ = _motilal(monkeypatch, first_level)
    quotes, elapsed = timed(lambda: broker.get_multiquotes([{"symbol": "SBIN", "exchange": "NSE"}]))
    assert elapsed < 1.5, f"waited {elapsed:.2f}s"
    assert quotes[0]["data"]["bid"] == 499.25 and quotes[0]["data"]["ask"] == 501.75


def test_motilal_quotes_with_an_empty_side_wait_for_the_whole_book(monkeypatch):
    """A quote reads the first level with a price, so an unpriced level one is not enough."""
    empty_bid = lambda scrip: [  # noqa: E731
        _mo_ltp(scrip),
        _mo_ohlc(scrip),
        _mo_packet(scrip, "B", struct.pack("<fihfih", 0.0, 0, 0, 501.0, 5, 1)),
    ]
    broker, _ = _motilal(monkeypatch, empty_bid)
    _, elapsed = timed(lambda: broker.get_multiquotes([{"symbol": "SBIN", "exchange": "NSE"}]))
    assert elapsed >= 2.0


def test_motilal_quotes_with_an_index_keep_the_full_wait(monkeypatch):
    """Index data outlives its registration, so what is there may be from before."""
    broker, client = _motilal(monkeypatch, lambda scrip: _whole_book(scrip))
    client.register_index = lambda exchange: True
    client.unregister_index = lambda exchange: True
    monkeypatch.setattr(
        motilal, "get_token", lambda symbol, exchange: "26000" if "INDEX" in exchange else "2885"
    )
    _, elapsed = timed(
        lambda: broker.get_multiquotes(
            [{"symbol": "SBIN", "exchange": "NSE"}, {"symbol": "NIFTY", "exchange": "NSE_INDEX"}]
        )
    )
    assert elapsed >= 2.0


def test_has_snapshot_needs_every_packet_group():
    client = MotilalWebSocket("AA0", "tok", "key")
    assert client.has_snapshot("NSE", 1) is False
    client._parse_binary_market_data(b"".join(_whole_book(1)))
    assert client.has_snapshot("NSE", 1) is True
    assert client.has_snapshot("NSE", 1, need_oi=True) is False


# Pocketful answers quotes and depth over REST since its new API, so it has no
# feed wait to return early from: test/test_pocketful_data.py covers it.


# ---------------------------------------------------------------- Tradejini


def _l1(symbol_key, **overrides):
    quote = {
        "symbol": symbol_key,
        "msgType": "L1",
        "ltp": 500.5,
        "open": 495.0,
        "high": 502.5,
        "low": 494.25,
        "close": 498.0,
        "vol": 90000,
        "bidPrice": 500.25,
        "askPrice": 500.75,
    }
    quote.update(overrides)
    return quote


class _TradejiniStream:
    """TradejiniWebSocket, connected, with a feed that answers a subscribe on a timer."""

    def __init__(self, l1_packets=(), l5_packets=(), delay=0.1):
        self.ws = tradejini.TradejiniWebSocket()
        self.ws.connected = True
        self.ws.nx_stream = SimpleNamespace(disconnect=lambda: None)
        self.subscribed_at = None
        self.l1_packets = list(l1_packets)
        self.l5_packets = list(l5_packets)
        self.delay = delay
        self.ws.subscribe_quotes = self._subscribe_quotes
        self.ws.subscribe_depth = self._subscribe_depth

    def _deliver(self, packets):
        for i, packet in enumerate(packets):
            later(self.delay * (i + 1), lambda p=packet: self.ws._on_data(None, dict(p)))

    def _subscribe_quotes(self, tokens):
        self.subscribed_at = time.monotonic()
        self._deliver(self.l1_packets)
        return True

    def _subscribe_depth(self, symbol, exchange, token):
        self.subscribed_at = time.monotonic()
        self._deliver(self.l5_packets)
        return True


def _tradejini(monkeypatch, stream):
    broker = tradejini.BrokerData("key:tok")
    broker.ws = stream.ws
    monkeypatch.setattr(tradejini, "get_token", lambda symbol, exchange: "2885")
    return broker


def test_tradejini_quote_answers_as_soon_as_the_quote_is_complete(monkeypatch):
    stream = _TradejiniStream(l1_packets=[_l1("2885_NSE")])
    broker = _tradejini(monkeypatch, stream)
    quote = broker.get_quotes("SBIN", "NSE")
    since_subscribe = time.monotonic() - stream.subscribed_at
    assert since_subscribe < 0.8, f"answered {since_subscribe:.2f}s after subscribing"
    assert quote["ltp"] == 500.5 and quote["ask"] == 500.75


def test_tradejini_quote_missing_a_field_is_read_on_the_second_as_before(monkeypatch):
    stream = _TradejiniStream(l1_packets=[_l1("2885_NSE", askPrice=None)])
    del stream.l1_packets[0]["askPrice"]
    broker = _tradejini(monkeypatch, stream)
    quote = broker.get_quotes("SBIN", "NSE")
    since_subscribe = time.monotonic() - stream.subscribed_at
    assert since_subscribe >= 1.0
    assert quote["ask"] == 0.0 and quote["ltp"] == 500.5


def test_tradejini_depth_takes_the_first_book(monkeypatch):
    book = {
        "symbol": "2885_NSE",
        "msgType": "L5",
        "bid": [{"price": 500.25 - i, "qty": 10 * (i + 1)} for i in range(5)],
        "ask": [{"price": 500.75 + i, "qty": 20 * (i + 1)} for i in range(5)],
    }
    stream = _TradejiniStream(l5_packets=[book])
    broker = _tradejini(monkeypatch, stream)
    depth, elapsed = timed(lambda: broker.get_depth("SBIN", "NSE"))
    assert elapsed < 0.8
    assert depth["bids"][4] == {"price": 496.25, "quantity": 50}
    assert depth["totalbuyqty"] == 150


def test_tradejini_batch_ends_when_every_quote_is_complete(monkeypatch):
    stream = _TradejiniStream(l1_packets=[_l1("2885_NFO", OI=4500), _l1("11_NSE")])
    broker = _tradejini(monkeypatch, stream)
    tokens = {"NIFTYFUT": "2885", "INFY": "11"}
    monkeypatch.setattr(tradejini, "get_token", lambda symbol, exchange: tokens[symbol])
    quotes = broker._process_multiquotes_batch(
        [{"symbol": "NIFTYFUT", "exchange": "NFO"}, {"symbol": "INFY", "exchange": "NSE"}]
    )
    since_subscribe = time.monotonic() - stream.subscribed_at
    assert since_subscribe < 1.0, f"answered {since_subscribe:.2f}s after subscribing"
    by_symbol = {q["symbol"]: q["data"] for q in quotes}
    assert by_symbol["NIFTYFUT"]["oi"] == 4500 and by_symbol["INFY"]["ltp"] == 500.5


def test_tradejini_batch_waits_for_open_interest_on_a_derivative(monkeypatch):
    stream = _TradejiniStream(l1_packets=[_l1("2885_NFO")])
    broker = _tradejini(monkeypatch, stream)
    broker._process_multiquotes_batch([{"symbol": "NIFTYFUT", "exchange": "NFO"}])
    since_subscribe = time.monotonic() - stream.subscribed_at
    assert since_subscribe >= 2.0
