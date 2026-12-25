"""Every symbol after an index in one Fyers message gets its first answer.

Fyers answers a subscribe with one snapshot per symbol and packs several into
one HSM message. Each snapshot ends with the same trailing part: two unused
bytes, multiplier, precision and three length-prefixed strings. When the index
reader stops after the prices, the next symbol is read from inside that
trailing part, the rest of the message is dropped, and the dropped symbols have
no stored topic id, so their later updates are dropped as well.

The messages below are built byte for byte the way HSM sends them.
"""

import struct
import threading
from unittest.mock import Mock

import pytest

from broker.fyers.streaming.fyers_adapter import FyersAdapter
from broker.fyers.streaming.fyers_hsm_websocket import FyersHSMWebSocket
from broker.fyers.streaming.fyers_mapping import FyersDataMapper

NO_VALUE = -2147483648

NIFTY, NIFTY_ID = "if|nse_cm|Nifty 50", 1
VIX, VIX_ID = "if|nse_cm|India VIX", 2
OPTION, OPTION_ID = "sf|nse_fo|41234", 3

BROKER_SYMBOLS = {
    NIFTY: "NSE:NIFTY50-INDEX",
    VIX: "NSE:INDIAVIX-INDEX",
    OPTION: "NSE:NIFTY26DEC25000CE",
}
OPENALGO_SYMBOLS = {
    NIFTY: ("NSE_INDEX", "NIFTY"),
    VIX: ("NSE_INDEX", "INDIAVIX"),
    OPTION: ("NFO", "NIFTY29DEC2625000CE"),
}


def _message(*parts: bytes) -> bytearray:
    return bytearray(bytes([0, 0, 6, 0, 0, 0, 0]) + struct.pack("!H", len(parts)) + b"".join(parts))


def _prices(names: list[str], values: dict[str, int]) -> bytes:
    fields = b"".join(struct.pack(">i", values.get(name, NO_VALUE)) for name in names)
    return bytes([len(names)]) + fields


def _trailer(exchange: str, token: str, symbol: str) -> bytes:
    """Two unused bytes, multiplier 1, precision 2, then the three strings."""
    trailer = b"\x00\x00" + struct.pack(">H", 1) + bytes([2])
    for text in (exchange, token, symbol):
        trailer += bytes([len(text)]) + text.encode()
    return trailer


def _first_answer(topic_id: int, topic: str, prices: bytes, trailer: bytes) -> bytes:
    head = bytes([83]) + struct.pack("H", topic_id) + bytes([len(topic)]) + topic.encode()
    return head + prices + trailer


NIFTY_PRICES = _prices(
    FyersHSMWebSocket.INDEX_FIELDS,
    {"ltp": 2512345, "prev_close_price": 2500000, "high_price": 2520000, "low_price": 2495050},
)
NIFTY_TRAILER = _trailer("NSE", "26000", "NIFTY50-INDEX")
NIFTY_FIRST = _first_answer(NIFTY_ID, NIFTY, NIFTY_PRICES, NIFTY_TRAILER)
VIX_FIRST = _first_answer(
    VIX_ID,
    VIX,
    _prices(FyersHSMWebSocket.INDEX_FIELDS, {"ltp": 1342, "prev_close_price": 1300}),
    _trailer("NSE", "26017", "INDIAVIX-INDEX"),
)
OPTION_FIRST = _first_answer(
    OPTION_ID,
    OPTION,
    _prices(FyersHSMWebSocket.DATA_FIELDS, {"ltp": 18550, "vol_traded_today": 7500}),
    _trailer("NSE", "41234", "NIFTY26DEC25000CE"),
)


class Feed:
    """The real HSM reader wired to the real adapter, with no socket."""

    def __init__(self) -> None:
        self.quotes: list[dict] = []
        self.log = Mock()
        self.reader = object.__new__(FyersHSMWebSocket)
        self.reader.logger = self.log
        self.reader.subscriptions = {}
        self.reader.scrips_data, self.reader.index_data, self.reader.depth_data = {}, {}, {}
        self.reader.symbol_mappings = dict(BROKER_SYMBOLS)

        adapter = object.__new__(FyersAdapter)
        adapter.logger = Mock()
        adapter.data_mapper = FyersDataMapper()
        adapter.lock = threading.Lock()
        adapter.last_ltp = {}
        adapter.active_subscriptions = {}
        adapter.subscription_callbacks = {}
        adapter.hsm_to_symbol = {}
        adapter.symbol_to_hsm = {}
        for topic, (exchange, symbol) in OPENALGO_SYMBOLS.items():
            full_symbol = f"{exchange}:{symbol}"
            adapter.active_subscriptions[full_symbol] = {"symbol": symbol, "exchange": exchange}
            adapter.subscription_callbacks[f"SymbolUpdate_{full_symbol}"] = self.quotes.append
            adapter.hsm_to_symbol[topic] = full_symbol
            adapter.symbol_to_hsm[full_symbol] = topic
        self.reader.set_callbacks(on_message=adapter._on_message)

    def receive(self, message: bytearray) -> None:
        self.reader._parse_binary_message(message)

    def published(self) -> list[tuple[str, str, float]]:
        return [(q["exchange"], q["symbol"], q["ltp"]) for q in self.quotes]


@pytest.fixture()
def feed() -> Feed:
    return Feed()


def test_symbol_after_an_index_in_one_message_is_published(feed: Feed) -> None:
    feed.receive(_message(NIFTY_FIRST, OPTION_FIRST))

    assert feed.published() == [
        ("NSE_INDEX", "NIFTY", 25123.45),
        ("NFO", "NIFTY29DEC2625000CE", 185.5),
    ]
    assert feed.reader.subscriptions == {NIFTY_ID: NIFTY, OPTION_ID: OPTION}


def test_index_after_an_index_in_one_message_is_published(feed: Feed) -> None:
    feed.receive(_message(NIFTY_FIRST, VIX_FIRST))

    assert feed.published() == [
        ("NSE_INDEX", "NIFTY", 25123.45),
        ("NSE_INDEX", "INDIAVIX", 13.42),
    ]
    assert feed.reader.subscriptions == {NIFTY_ID: NIFTY, VIX_ID: VIX}


def test_later_update_for_the_symbol_after_an_index_is_delivered(feed: Feed) -> None:
    feed.receive(_message(NIFTY_FIRST, OPTION_FIRST))
    feed.quotes.clear()

    update = _prices(FyersHSMWebSocket.DATA_FIELDS, {"ltp": 18725, "vol_traded_today": 7575})
    feed.receive(_message(bytes([85]) + struct.pack("H", OPTION_ID) + update))

    assert feed.published() == [("NFO", "NIFTY29DEC2625000CE", 187.25)]
    assert feed.quotes[0]["volume"] == 7575


def test_index_alone_keeps_its_price_name_and_exchange(feed: Feed) -> None:
    feed.receive(_message(NIFTY_FIRST))

    assert feed.published() == [("NSE_INDEX", "NIFTY", 25123.45)]
    quote = feed.quotes[0]
    assert (quote["high"], quote["low"], quote["close"]) == (25200.0, 24950.5, 25000.0)


def test_index_multiplier_precision_and_names_are_read(feed: Feed) -> None:
    feed.receive(_message(NIFTY_FIRST))

    index = feed.reader.index_data[NIFTY_ID]
    assert (index.get("multiplier"), index.get("precision")) == (1, 2)
    assert (index.get("exchange"), index.get("exchange_token"), index.get("symbol")) == (
        "NSE",
        "26000",
        "NIFTY50-INDEX",
    )


@pytest.mark.parametrize("kept", range(len(NIFTY_TRAILER)))
def test_index_cut_short_in_its_trailing_part_keeps_its_price(feed: Feed, kept: int) -> None:
    cut = _first_answer(NIFTY_ID, NIFTY, NIFTY_PRICES, NIFTY_TRAILER[:kept])
    feed.receive(_message(OPTION_FIRST, cut))

    assert feed.published() == [
        ("NFO", "NIFTY29DEC2625000CE", 185.5),
        ("NSE_INDEX", "NIFTY", 25123.45),
    ]
    feed.log.error.assert_not_called()
