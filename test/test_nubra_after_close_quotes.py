"""Nubra quotes after the close: the feed is silent, and REST still has the last values."""

from collections.abc import Callable
from typing import Any

import pytest

import broker.nubra.api.data as nubra_data
from database.token_db import SymbolData

CHAIN = "/optionchains/NIFTY?exchange=NSE&expiry=20261229"
CALL = {"symbol": "NIFTY29DEC2625500CE", "exchange": "NFO"}
PUT = {"symbol": "NIFTY29DEC2625500PE", "exchange": "NFO"}
FUTURE = {"symbol": "NIFTY29DEC26FUT", "exchange": "NFO"}
NIFTY = {"symbol": "NIFTY", "exchange": "NSE_INDEX"}

TOKENS = {CALL["symbol"]: "101", PUT["symbol"]: "102", FUTURE["symbol"]: "103"}
FEED_NAMES = {"MIDCPNIFTY": "NIFTY MID SELECT"}

RESPONSES: dict[str, dict[str, Any]] = {
    "/optionchains/NIFTY/price?exchange=NSE": {"price": 2546520, "prev_close": 2556255},
    "/optionchains/SENSEX/price?exchange=BSE": {"price": 8283156, "prev_close": 8327782},
    "/optionchains/MIDCPNIFTY/price?exchange=NSE": {"price": 1429555, "prev_close": 1442440},
    "/orderbooks/101?levels=1": {"orderBook": {"ltp": 14605, "prev_close": 22810, "volume": 900}},
    "/orderbooks/102?levels=1": {"orderBook": {"ltp": 0, "prev_close": 13325, "volume": 0}},
    "/orderbooks/103?levels=1": {"orderBook": {"ltp": 2548470, "prev_close": 2559740}},
    "/orderbooks/101?levels=5": {"orderBook": {"ltp": 14605, "prev_close": 22810}},
    CHAIN: {
        "chain": {
            "ce": [{"ref_id": 101, "ltp": 14700, "oi": 8662095, "volume": 950}],
            "pe": [{"ref_id": 102, "ltp": 15870, "oi": 10254985, "volume": 700}],
        }
    },
}


class SilentFeed:
    """A connected socket that delivers only what the test put in its depth cache."""

    is_connected = True

    def __init__(self, depth: dict[int, dict[str, Any]] | None = None) -> None:
        self.depth = depth or {}

    def get_quote(self, exchange: str, symbol: str) -> None:
        return None

    def get_market_depth(self, ref_id: int) -> dict[str, Any] | None:
        return self.depth.get(ref_id)

    def close(self) -> None:
        return None

    def __getattr__(self, name: str) -> Callable[..., bool]:
        if name.startswith(("subscribe_", "unsubscribe_", "change_")):
            return lambda *args, **kwargs: True
        raise AttributeError(name)


def symbol_info(symbol: str, exchange: str) -> SymbolData:
    kind = symbol[-2:] if symbol[-2:] in ("CE", "PE") else "FUT"
    return SymbolData(
        symbol=symbol,
        brsymbol=symbol,
        name="NIFTY",
        exchange=exchange,
        brexchange="NSE",
        token=TOKENS[symbol],
        expiry="29-DEC-26",
        instrumenttype=kind,
    )


@pytest.fixture
def calls() -> list[str]:
    return []


@pytest.fixture
def data(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> nubra_data.BrokerData:
    def respond(endpoint: str, auth: str, method: str = "GET", payload: Any = "") -> dict[str, Any]:
        calls.append(endpoint)
        return RESPONSES.get(endpoint, {"error": "Invalid asset name"})

    monkeypatch.setattr(nubra_data, "get_api_response", respond)
    monkeypatch.setattr(nubra_data, "get_br_symbol", lambda s, e: FEED_NAMES.get(s, s))
    monkeypatch.setattr(nubra_data, "get_token", lambda s, e: TOKENS.get(s))
    monkeypatch.setattr(nubra_data, "get_symbol_info", symbol_info, raising=False)
    monkeypatch.setattr(nubra_data, "_wait_for_feed", lambda ready, seconds: ready())
    broker = nubra_data.BrokerData("token")
    monkeypatch.setattr(broker, "get_websocket", lambda force_new=False: SilentFeed())
    return broker


@pytest.mark.parametrize(
    ("symbol", "exchange", "ltp", "prev_close"),
    [
        ("NIFTY", "NSE_INDEX", 25465.20, 25562.55),
        ("SENSEX", "BSE_INDEX", 82831.56, 83277.82),
        # Refused under its feed name, answered under its option underlying.
        ("MIDCPNIFTY", "NSE_INDEX", 14295.55, 14424.40),
    ],
)
def test_an_index_keeps_its_last_value_when_the_feed_is_silent(
    data: nubra_data.BrokerData, symbol: str, exchange: str, ltp: float, prev_close: float
) -> None:
    result = data.get_quotes(symbol, exchange)

    assert result["ltp"] == ltp
    assert result["prev_close"] == prev_close


def test_a_batch_keeps_the_index_value_and_reads_one_chain_for_its_options(
    data: nubra_data.BrokerData, calls: list[str]
) -> None:
    rows = {r["symbol"]: r["data"] for r in data.get_multiquotes([NIFTY, CALL, PUT, FUTURE])}

    assert rows["NIFTY"]["ltp"] == 25465.20
    assert rows[CALL["symbol"]]["oi"] == 8662095
    assert rows[PUT["symbol"]]["oi"] == 10254985
    assert rows[FUTURE["symbol"]]["ltp"] == 25484.70
    assert calls.count(CHAIN) == 1


def test_the_chain_fills_a_zero_price_and_keeps_one_already_read(
    data: nubra_data.BrokerData,
) -> None:
    rows = {r["symbol"]: r["data"] for r in data.get_multiquotes([CALL, PUT])}

    assert rows[CALL["symbol"]]["ltp"] == 146.05
    assert rows[CALL["symbol"]]["volume"] == 900
    assert rows[PUT["symbol"]]["ltp"] == 158.70


def test_without_a_feed_connection_one_chain_still_serves_the_batch(
    data: nubra_data.BrokerData, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(data, "get_websocket", lambda force_new=False: None)

    rows = {r["symbol"]: r["data"] for r in data.get_multiquotes([CALL, PUT])}

    assert rows[CALL["symbol"]]["oi"] == 8662095
    assert rows[PUT["symbol"]]["oi"] == 10254985
    assert calls.count(CHAIN) == 1


def test_open_interest_the_feed_sent_is_not_read_again(
    data: nubra_data.BrokerData, calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A zero the feed sent is a contract nobody holds, not a missing value.
    feed = SilentFeed({101: {"ltp": 146.05, "oi": 0}, 102: {"ltp": 158.7, "oi": 55}})
    monkeypatch.setattr(data, "get_websocket", lambda force_new=False: feed)

    rows = {r["symbol"]: r["data"] for r in data.get_multiquotes([CALL, PUT])}

    assert rows[CALL["symbol"]]["oi"] == 0
    assert rows[PUT["symbol"]]["oi"] == 55
    assert calls == []


def test_a_single_option_quote_and_its_depth_carry_open_interest(
    data: nubra_data.BrokerData,
) -> None:
    assert data.get_quotes(CALL["symbol"], "NFO")["oi"] == 8662095
    assert data.get_depth(CALL["symbol"], "NFO")["oi"] == 8662095


def test_a_failed_chain_keeps_the_quotes_already_read(
    data: nubra_data.BrokerData, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(RESPONSES, CHAIN, {"error": "unavailable"})

    result = data.get_quotes(CALL["symbol"], "NFO")

    assert result["ltp"] == 146.05
    assert result["oi"] == 0


def test_an_expired_session_is_raised_and_not_answered_as_zero(
    data: nubra_data.BrokerData, monkeypatch: pytest.MonkeyPatch
) -> None:
    def expired(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise nubra_data.NubraSessionExpired

    monkeypatch.setattr(nubra_data, "get_api_response", expired)

    with pytest.raises(nubra_data.NubraSessionExpired):
        data.get_quotes("NIFTY", "NSE_INDEX")
    with pytest.raises(nubra_data.NubraSessionExpired):
        data.get_multiquotes([NIFTY])
