"""Fyers HSM subscribes go out in small frames, and symbol-token in chunks.

Measured on OpenAlgo Desktop (same HSM protocol): one subscribe frame of up to
250 topics streamed, 300 or more streamed nothing although each was
acknowledged, and a 500 + 100 request streamed only the 100. The suspected
cause, a limit near 4096 bytes per subscribe message, is unproven, so the
client now keeps every frame within MAX_TOPICS_PER_FRAME topics and
MAX_FRAME_BYTES bytes. The frames here are built by the real frame builder and
decoded byte for byte.

Depth and quote topics also go in separate frames. Measured on a live Fyers
login (Dec 2026): a symbol whose dp and sf topics were in one frame streamed
its depth and never its quote; in different frames both streamed.
"""

import struct
import threading
from dataclasses import dataclass, field

import pytest
import requests

from broker.fyers.streaming import fyers_adapter, fyers_token_converter
from broker.fyers.streaming.fyers_hsm_websocket import (
    MAX_FRAME_BYTES,
    MAX_TOPICS_PER_FRAME,
    FyersHSMWebSocket,
    _chunk_topics,
)
from broker.fyers.streaming.fyers_token_converter import FyersTokenConverter
from utils.logging import get_logger

INDEX_NAMES = [
    "Nifty 50",
    "Nifty Bank",
    "Nifty Financial Services 25/50",
    "Nifty Midcap Select",
    "NIFTY50",
    "Nifty Microcap 250",
]


def _mixed_topics(count):
    topics = []
    for i in range(count):
        kind = i % 7
        if kind == 0:
            topics.append(f"if|nse_cm|{INDEX_NAMES[i % len(INDEX_NAMES)]} {i}")
        elif kind == 1:
            topics.append(f"dp|nse_fo|{40000 + i}")
        else:
            topics.append(f"sf|nse_cm|{2885 + i}")
    return topics


def _quotes_then_depth(topics):
    return [t for t in topics if t[:3] != "dp|"] + [t for t in topics if t[:3] == "dp|"]


def _decode(frame):
    """Decode a subscribe frame into (topics, channel)."""
    assert frame[2] == 4, "request type is subscribe"
    assert frame[3] == 2, "two fields"
    assert frame[4] == 1
    blob_len = struct.unpack(">H", frame[5:7])[0]
    blob = frame[7 : 7 + blob_len]
    count = struct.unpack(">H", blob[0:2])[0]
    offset = 2
    topics = []
    for _ in range(count):
        size = blob[offset]
        topics.append(blob[offset + 1 : offset + 1 + size].decode("ascii"))
        offset += 1 + size
    assert offset == blob_len
    rest = frame[7 + blob_len :]
    assert rest[0] == 2 and struct.unpack(">H", rest[1:3])[0] == 1
    assert len(rest) == 4
    return topics, rest[3]


class CountingClient(FyersHSMWebSocket):
    """The real client with the gap between frames counted instead of slept."""

    pauses: int

    def _pause_between_frames(self) -> None:
        self.pauses += 1


class DroppingClient(CountingClient):
    """Loses authentication during the first gap, as a reconnect would."""

    def _pause_between_frames(self) -> None:
        super()._pause_between_frames()
        self.authenticated = False


def _client(cls=CountingClient):
    ws = object.__new__(cls)
    ws.logger = get_logger("test_hsm_chunks")
    ws.lock = threading.Lock()
    ws._pending_hsm_symbols = []
    ws.symbol_mappings = {}
    ws.authenticated = True
    ws.pauses = 0
    return ws


class FakeSocket:
    def __init__(self):
        self.frames = []

    def send(self, data, opcode=None):
        self.frames.append(bytes(data))


def _decode_all(frames):
    topics = []
    for frame in frames:
        decoded, channel = _decode(frame)
        assert channel == 11
        topics.extend(decoded)
    return topics


# --- chunking -----------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 100, 101, 699, 5000])
def test_every_frame_stays_within_both_caps_and_keeps_every_topic_once(count):
    topics = _mixed_topics(count)
    builder = _client()
    frames = [builder._create_subscription_message(c, channel=11) for c in _chunk_topics(topics)]

    assert frames
    for frame in frames:
        assert len(frame) <= MAX_FRAME_BYTES
        sent = _decode(frame)[0]
        assert len(sent) <= MAX_TOPICS_PER_FRAME
        assert len({t[:3] == "dp|" for t in sent}) == 1, "depth and quotes never share a frame"
    assert _decode_all(frames) == _quotes_then_depth(topics)
    assert len(frames) >= -(-count // MAX_TOPICS_PER_FRAME)


def test_frame_counts_at_the_topic_cap():
    short = [f"sf|nse_cm|{1000 + i}" for i in range(101)]
    assert [len(c) for c in _chunk_topics(short[:1])] == [1]
    assert [len(c) for c in _chunk_topics(short[:100])] == [100]
    assert [len(c) for c in _chunk_topics(short)] == [100, 1]
    assert _chunk_topics([]) == []


def test_long_index_names_close_a_frame_on_bytes_before_the_topic_cap():
    # 39-byte topics cost 40 bytes each: (2048 - 13) // 40 = 50 per frame
    long_names = [f"if|nse_cm|Nifty Financial Services {i:04d}" for i in range(120)]
    assert all(len(t) == 39 for t in long_names)
    chunks = _chunk_topics(long_names)
    assert [len(c) for c in chunks] == [50, 50, 20]
    builder = _client()
    sizes = [len(builder._create_subscription_message(c)) for c in chunks]
    assert sizes == [2013, 2013, 813]


# --- subscribe and reconnect replay -------------------------------------------


def test_subscribe_sends_one_frame_per_chunk_with_a_gap_between():
    ws = _client()
    ws.ws = FakeSocket()
    topics = [f"sf|nse_cm|{1000 + i}" for i in range(250)]

    ws.subscribe_symbols(topics, {t: f"NSE:S{t}" for t in topics})

    assert len(ws.ws.frames) == 3
    assert ws.pauses == 2
    assert _decode_all(ws.ws.frames) == topics
    assert ws._pending_hsm_symbols == topics


def test_subscribe_merges_pending_topics_without_duplicates():
    ws = _client()
    ws.ws = FakeSocket()
    first = [f"sf|nse_cm|{1000 + i}" for i in range(150)]
    second = first[100:] + [f"sf|nse_cm|{5000 + i}" for i in range(20)]

    ws.subscribe_symbols(first)
    ws.subscribe_symbols(second)

    assert ws._pending_hsm_symbols == first + second[50:]
    # Each call sends exactly what it was asked for, in its own frames
    assert len(ws.ws.frames) == 2 + 1
    assert _decode_all(ws.ws.frames[2:]) == second


def test_subscribe_stops_when_the_connection_drops_mid_call():
    ws = _client(DroppingClient)
    ws.ws = FakeSocket()
    sent_on = ws.ws
    topics = [f"sf|nse_cm|{1000 + i}" for i in range(250)]

    ws.subscribe_symbols(topics)

    assert len(sent_on.frames) == 1
    # Every topic is kept for the reconnect replay
    assert ws._pending_hsm_symbols == topics


class OptionConverter:
    """Stands in for the symbol-token API: "41001" -> dp|nse_fo|41001."""

    def convert_openalgo_symbols_to_hsm(self, symbols, data_type):
        assert data_type == "DepthUpdate"
        mappings = {f"dp|nse_fo|{s['symbol']}": f"NSE:{s['symbol']}" for s in symbols}
        return list(mappings), mappings, []


def test_depth_subscription_sends_its_quotes_in_a_frame_of_their_own(monkeypatch):
    monkeypatch.setattr(fyers_adapter, "get_br_symbol", lambda symbol, exchange: f"NSE:{symbol}")
    ws = _client()
    ws.ws = FakeSocket()
    adapter = fyers_adapter.FyersAdapter("token", "user")
    adapter.token_converter = OptionConverter()
    adapter.ws_client, adapter.connected = ws, True

    options = ["41001", "41002", "41003"]
    symbols = [{"exchange": "NFO", "symbol": s} for s in options]
    assert adapter.subscribe_depth(symbols, print)

    expected = [[f"{feed}|nse_fo|{s}" for s in options] for feed in ("sf", "dp")]
    assert [_decode(frame)[0] for frame in ws.ws.frames] == expected

    ws.ws = FakeSocket()
    ws._resubscribe_all()
    assert [_decode(frame)[0] for frame in ws.ws.frames] == expected


def test_reconnect_replay_sends_the_same_chunks_back_to_back():
    ws = _client()
    ws.ws = FakeSocket()
    topics = _mixed_topics(699)
    ws.subscribe_symbols(topics)
    subscribed = list(ws.ws.frames)
    pauses_on_subscribe = ws.pauses

    ws.ws = FakeSocket()
    ws._resubscribe_all()

    assert ws.ws.frames == subscribed
    assert len(subscribed) >= 7
    assert ws.pauses == pauses_on_subscribe, "the reader thread never waits"
    for frame in ws.ws.frames:
        assert len(frame) <= MAX_FRAME_BYTES


# --- symbol-token conversion ---------------------------------------------------


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _brsymbols(count):
    return [f"NSE:SYM{i}-EQ" for i in range(count)]


def _fytoken(symbol):
    number = int(symbol[len("NSE:SYM") : -len("-EQ")])
    return f"1010000000{10000 + number}"


@dataclass
class ConverterHarness:
    conv: FyersTokenConverter
    posts: list[list[str]] = field(default_factory=list)
    manual_calls: list[list[str]] = field(default_factory=list)
    # POST indexes that raise, and those Fyers answers with an error
    failing: set[int] = field(default_factory=set)
    refused: set[int] = field(default_factory=set)

    def convert_symbols_to_hsm(self, symbols):
        return self.conv.convert_symbols_to_hsm(symbols)


@pytest.fixture()
def converter(monkeypatch):
    harness = ConverterHarness(FyersTokenConverter("app:token"))

    def fake_post(url, headers, json, timeout):
        index = len(harness.posts)
        harness.posts.append(list(json["symbols"]))
        assert headers["Content-Type"] == "application/json"
        assert timeout == 10
        if index in harness.failing:
            raise requests.exceptions.ConnectionError("down")
        if index in harness.refused:
            return FakeResponse({"s": "error", "message": "busy"})
        return FakeResponse(
            {
                "s": "ok",
                "validSymbol": {s: _fytoken(s) for s in json["symbols"]},
                "invalidSymbol": [],
            }
        )

    monkeypatch.setattr(fyers_token_converter.requests, "post", fake_post)
    real_manual = harness.conv._manual_conversion

    def spy_manual(symbols, data_type):
        harness.manual_calls.append(list(symbols))
        return real_manual(symbols, data_type)

    monkeypatch.setattr(harness.conv, "_manual_conversion", spy_manual)
    return harness


def test_converter_posts_699_symbols_in_7_chunks(converter):
    symbols = _brsymbols(699)
    tokens, mappings, invalid = converter.convert_symbols_to_hsm(symbols)

    assert len(converter.posts) == 7
    assert [len(p) for p in converter.posts] == [100, 100, 100, 100, 100, 100, 99]
    assert [s for p in converter.posts for s in p] == symbols
    assert invalid == []
    assert len(tokens) == 699
    assert mappings["sf|nse_cm|10000"] == "NSE:SYM0-EQ"
    assert mappings["sf|nse_cm|10698"] == "NSE:SYM698-EQ"
    assert converter.manual_calls == []


@pytest.mark.parametrize("failure", ["failing", "refused"])
def test_one_failed_chunk_falls_back_only_for_its_own_symbols(converter, failure):
    getattr(converter, failure).add(2)
    symbols = _brsymbols(699)

    tokens, mappings, invalid = converter.convert_symbols_to_hsm(symbols)

    assert len(converter.posts) == 7
    assert converter.manual_calls == [symbols[200:300]]
    assert invalid == []
    # The other chunks keep the tokens Fyers returned
    assert mappings["sf|nse_cm|10199"] == "NSE:SYM199-EQ"
    assert mappings["sf|nse_cm|10300"] == "NSE:SYM300-EQ"
    # The failed chunk is converted by hand, from the symbol name
    assert mappings["sf|nse_cm|SYM200-EQ"] == "NSE:SYM200-EQ"
    assert "sf|nse_cm|10200" not in mappings
    assert len(tokens) == 699
