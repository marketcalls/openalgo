"""
Zerodha ticks carry the exchange's trade time, never the server clock (#2143).

Kite's 44-byte quote packet has no time and no open interest; only the 184-byte
full packet carries the last traded time (bytes 44-48), OI (48-52) and the
exchange timestamp (60-64), all times in epoch seconds. The adapter used to
subscribe Quote in Kite's quote mode and fill `ltt` from `time.time()`, and a
full tick published the exchange timestamp in seconds as `ltt`.

Now Quote streams the full packet, `ltt` is the last traded time in epoch ms
(an index's is the exchange time of its value), `exchange_timestamp` is in ms,
and a packet without a time leaves both out. Depth is published only to a
Depth subscriber, since Quote-only tokens now receive full packets too.
"""

import logging
import struct
import threading

import pytest

# The streaming package's __init__ imports the adapter, which imports
# websocket_proxy, which imports the adapter back. Loading the proxy first is
# the order the application uses.
import websocket_proxy  # noqa: F401
from broker.zerodha.streaming import zerodha_adapter as adapter_module
from broker.zerodha.streaming.zerodha_adapter import ZerodhaWebSocketAdapter
from broker.zerodha.streaming.zerodha_websocket import ZerodhaWebSocket

FUT_TOKEN = 9485826
INDEX_TOKEN = 256265
LAST_TRADE_TIME = 1795425800
EXCHANGE_TS = 1795425819
INDEX_TS = 1795425821
OI = 4932265

QUOTE_PART = struct.pack(
    ">11i",
    FUT_TOKEN,
    2539500,
    65,
    2559263,
    4688645,
    83395,
    107575,
    2596900,
    2600000,
    2537750,
    2577530,
)
EXTENDED = struct.pack(">5I", LAST_TRADE_TIME, OI, 5100000, 4800000, EXCHANGE_TS)
DEPTH = b"".join(struct.pack(">IIHH", 100 + i, 2539000 + i, 1, 0) for i in range(10))
FULL = QUOTE_PART + EXTENDED + DEPTH
QUOTE = QUOTE_PART
LTP = struct.pack(">ii", FUT_TOKEN, 2539500)
# Index full packet: token, ltp, high, low, open, close, change, exchange time.
INDEX_FULL = struct.pack(
    ">7iI", INDEX_TOKEN, 2540000, 2550000, 2530000, 2535000, 2545000, -5000, INDEX_TS
)
INDEX_QUOTE = INDEX_FULL[:28]


@pytest.fixture
def parser():
    client = ZerodhaWebSocket.__new__(ZerodhaWebSocket)
    client.lock = threading.Lock()
    client.token_exchange_map = {FUT_TOKEN: "NFO", INDEX_TOKEN: "NSE_INDEX"}
    client.mode_map = {}
    client.logger = logging.getLogger(__name__)
    return client


class _FakeClient:
    def is_connected(self):
        return True

    def stop(self):
        pass


@pytest.fixture
def adapter(monkeypatch):
    """An adapter with no connection or ZeroMQ: publishes are recorded."""
    monkeypatch.setattr(
        adapter_module.BaseBrokerWebSocketAdapter, "__init__", lambda self, *a, **k: None
    )
    a = ZerodhaWebSocketAdapter()
    a.published = []
    a.publish_market_data = lambda topic, data: a.published.append((topic, data))
    a.ws_client = _FakeClient()
    a.running = True
    a._start_batch_timer = lambda: None
    a.token_to_symbol = {FUT_TOKEN: ("NIFTY23NOV26FUT", "NFO"), INDEX_TOKEN: ("NIFTY", "NSE_INDEX")}
    return a


def _subscribe(adapter, symbol, exchange, token, modes):
    for mode in modes:
        adapter.subscribed_symbols[f"{exchange}:{symbol}:{mode}"] = {
            "exchange": exchange,
            "symbol": symbol,
            "token": token,
            "mode": mode,
            "mapped_exchange": exchange,
        }


def _published(adapter, suffix):
    return [data for topic, data in adapter.published if topic.endswith(suffix)]


def test_quote_subscription_streams_kite_full_mode(adapter, monkeypatch):
    monkeypatch.setattr(adapter_module, "get_token", lambda symbol, exchange: str(FUT_TOKEN))

    assert adapter.subscribe("NIFTY23NOV26FUT", "NFO", mode=2)["status"] == "success"

    assert adapter.subscription_queue[-1]["mode"] == ZerodhaWebSocket.MODE_FULL


def test_ltp_subscription_stays_on_kite_ltp_mode(adapter, monkeypatch):
    monkeypatch.setattr(adapter_module, "get_token", lambda symbol, exchange: str(FUT_TOKEN))

    adapter.subscribe("NIFTY23NOV26FUT", "NFO", mode=1)

    assert adapter.subscription_queue[-1]["mode"] == ZerodhaWebSocket.MODE_LTP


def test_quote_tick_carries_trade_time_and_oi(adapter, parser):
    _subscribe(adapter, "NIFTY23NOV26FUT", "NFO", FUT_TOKEN, [2])

    adapter._handle_ticks([parser._parse_packet(FULL)])

    [quote] = _published(adapter, "_QUOTE")
    assert quote["ltt"] == LAST_TRADE_TIME * 1000
    assert quote["exchange_timestamp"] == EXCHANGE_TS * 1000
    assert quote["oi"] == OI
    assert "depth" not in quote
    # Nobody subscribed depth, so none is published.
    assert _published(adapter, "_DEPTH") == []


def test_depth_and_ltp_fan_out_carry_trade_time(adapter, parser):
    _subscribe(adapter, "NIFTY23NOV26FUT", "NFO", FUT_TOKEN, [1, 3])

    adapter._handle_ticks([parser._parse_packet(FULL)])

    [depth] = _published(adapter, "_DEPTH")
    [ltp] = _published(adapter, "_LTP")
    assert depth["ltt"] == LAST_TRADE_TIME * 1000
    assert len(depth["depth"]["buy"]) == 5
    assert ltp["ltt"] == LAST_TRADE_TIME * 1000
    assert _published(adapter, "_QUOTE") == []


@pytest.mark.parametrize("packet", [QUOTE, LTP], ids=["quote_packet", "ltp_packet"])
def test_packet_without_time_has_no_ltt(adapter, parser, packet):
    _subscribe(adapter, "NIFTY23NOV26FUT", "NFO", FUT_TOKEN, [1, 2])

    adapter._handle_ticks([parser._parse_packet(packet)])

    assert adapter.published
    for _topic, data in adapter.published:
        assert "ltt" not in data
        assert "exchange_timestamp" not in data
        # The receive time stays available as timestamp.
        assert data["timestamp"] > 0


def test_index_full_tick_ltt_is_its_exchange_time(adapter, parser):
    _subscribe(adapter, "NIFTY", "NSE_INDEX", INDEX_TOKEN, [2])

    adapter._handle_ticks([parser._parse_packet(INDEX_FULL)])

    [quote] = _published(adapter, "_QUOTE")
    assert quote["ltt"] == INDEX_TS * 1000
    assert quote["exchange_timestamp"] == INDEX_TS * 1000


def test_index_quote_packet_has_no_ltt(adapter, parser):
    _subscribe(adapter, "NIFTY", "NSE_INDEX", INDEX_TOKEN, [2])

    adapter._handle_ticks([parser._parse_packet(INDEX_QUOTE)])

    [quote] = _published(adapter, "_QUOTE")
    assert "ltt" not in quote
    assert "exchange_timestamp" not in quote
