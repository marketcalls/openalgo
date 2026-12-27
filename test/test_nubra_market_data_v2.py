"""Nubra quotes and depth come from Market Data V2, with open interest read separately."""

from typing import Any

import httpx
import pandas as pd
import pytest

import broker.nubra.api.data as nubra_data
from broker.nubra.api import market_data_v2 as v2
from broker.nubra.database import master_contract_db
from database.token_db import SymbolData

CALL, PUT, FUTURE = "NIFTY29DEC2625500CE", "NIFTY29DEC2625500PE", "NIFTY29DEC26FUT"
TOKENS = {
    ("RELIANCE", "NSE"): "71878",
    (CALL, "NFO"): "101",
    (PUT, "NFO"): "102",
    (FUTURE, "NFO"): "103",
    ("M&M29DEC263000CE", "NFO"): "104",
    ("GONE", "NSE"): "999",
    ("NIFTY", "NSE_INDEX"): "NIFTY",
    ("MCXBULLDEX", "MCX_INDEX"): "MCXBULLDEX",
    # A symbol table from an earlier version: the token is the old feed name.
    ("NIFTYMFG", "NSE_INDEX"): "NIFTY INDIA MFG",
}

# Shapes and values as Nubra answered them on 23 December 2026.
RELIANCE: dict[str, Any] = {
    "ticker": "RELIANCE",
    "exchange": "NSE",
    "assetType": "STOCKS",
    "refId": 71878,
    "lastTradedPrice": 122380,
    "prevClosePrice": 123500,
    "dayCandle": {
        "openPrice": 123500,
        "highPrice": 123580,
        "lowPrice": 122340,
        "closePrice": 122380,
        "bucketVolumeQuantity": 1482226,
    },
    "bids": [{"price": 122380, "quantity": 997, "orders": 9}, {"price": 122370, "quantity": 5}],
    "asks": [{"price": 122390, "quantity": 1, "orders": 1}],
    "lastTradedQuantity": 30,
    "totalBuyQuantity": 473714,
    "totalSellQuantity": 558755,
}
NIFTY: dict[str, Any] = {
    "ticker": "NIFTY",
    "exchange": "NSE",
    "assetType": "INDEX",
    "lastTradedPrice": 2533260,
    "prevClosePrice": 2546520,
    "dayCandle": {
        "openPrice": 2540960,
        "highPrice": 2547195,
        "lowPrice": 2531250,
        "closePrice": 2533220,
    },
}


def contract(ref_id: int, asset_type: str = "INDEX_FO") -> dict[str, Any]:
    return {
        "refId": ref_id,
        "exchange": "NSE",
        "assetType": asset_type,
        "lastTradedPrice": 100 * ref_id,
    }


class Nubra:
    """Answers V2 requests from a fixed market and records each one."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.failing: set[str] = set()
        self.known: dict[Any, dict[str, Any]] = {
            71878: RELIANCE,
            101: contract(101),
            102: contract(102),
            103: contract(103),
            104: contract(104, "STOCK_FO"),
            "NIFTY": NIFTY,
            "NIFTYMFG": {**NIFTY, "ticker": "NIFTYMFG", "lastTradedPrice": 1500000},
            "MCXBULLDEX": {**NIFTY, "ticker": "MCXBULLDEX", "exchange": "MCX"},
        }

    def paths(self) -> list[str]:
        return [endpoint.split("?")[0] for endpoint, _ in self.requests]

    def respond(self, endpoint: str, auth: str, method: str, body: dict[str, Any]) -> Any:
        assert method == "POST"
        self.requests.append((endpoint, body))
        path = endpoint.split("?")[0]
        if any(path.startswith(prefix) for prefix in self.failing):
            return {"error": "service unavailable", "nubra_error_code": ""}
        if path == v2.QUOTES_ENDPOINT:
            asked = body["refIds"] + [t["ticker"] for t in body["tickers"]]
            assert len(asked) <= v2.QUOTES_MAX_ENTRIES
            # Reversed, because Nubra promises no order.
            return {"quotes": [self.known.get(a, {"invalid": True}) for a in reversed(asked)]}
        if path == v2.TIMESERIES_ENDPOINT:
            assert len(body["refIds"]) <= v2.TIMESERIES_MAX_ENTRIES
            values = [[1, 11896235], [2, 11697595], [3, None]]
            return {"series": [{"refId": r, "values": values} for r in body["refIds"]]}
        # Nubra leaves a zero out, so the put nobody holds has no openInterest.
        return {"strikes": [{"CE": {"refId": 101, "openInterest": 15563080}, "PE": {"refId": 102}}]}


@pytest.fixture
def nubra(monkeypatch: pytest.MonkeyPatch) -> Nubra:
    def symbol_info(symbol: str, exchange: str) -> SymbolData:
        return SymbolData(
            symbol=symbol,
            brsymbol=symbol,
            name="M&M" if symbol.startswith("M&M") else "NIFTY",
            exchange=exchange,
            brexchange="NSE",
            token=TOKENS[(symbol, exchange)],
            expiry="29-DEC-26",
            instrumenttype=symbol[-2:] if symbol[-2:] in ("CE", "PE") else "FUT",
        )

    fake = Nubra()
    monkeypatch.setattr(nubra_data, "get_api_response", fake.respond)
    monkeypatch.setattr(v2, "get_token", lambda s, e: TOKENS.get((s, e)))
    monkeypatch.setattr(v2, "get_symbol_info", symbol_info)
    v2._open_interest.clear()
    return fake


@pytest.fixture
def data(nubra: Nubra) -> nubra_data.BrokerData:
    return nubra_data.BrokerData("token")


def ask(*names: tuple[str, str]) -> list[dict[str, str]]:
    return [{"symbol": symbol, "exchange": exchange} for symbol, exchange in names]


def test_a_stock_quote_is_in_rupees(data: nubra_data.BrokerData, nubra: Nubra) -> None:
    assert data.get_quotes("RELIANCE", "NSE") == {
        "bid": 1223.80,
        "ask": 1223.90,
        "open": 1235.0,
        "high": 1235.80,
        "low": 1223.40,
        "ltp": 1223.80,
        "prev_close": 1235.0,
        "volume": 1482226,
        "oi": 0,
    }
    assert nubra.paths() == [v2.QUOTES_ENDPOINT]


def test_depth_has_five_levels_a_side(data: nubra_data.BrokerData) -> None:
    depth = data.get_depth("RELIANCE", "NSE")

    empty = {"price": 0, "quantity": 0}
    assert depth["bids"] == [
        {"price": 1223.80, "quantity": 997},
        {"price": 1223.70, "quantity": 5},
        empty,
        empty,
        empty,
    ]
    assert depth["asks"] == [{"price": 1223.90, "quantity": 1}, empty, empty, empty, empty]
    assert (depth["totalbuyqty"], depth["totalsellqty"], depth["ltq"]) == (473714, 558755, 30)


def test_an_index_has_its_day_prices_and_an_empty_book(data: nubra_data.BrokerData) -> None:
    depth = data.get_depth("NIFTY", "NSE_INDEX")

    assert (depth["open"], depth["high"], depth["low"]) == (25409.60, 25471.95, 25312.50)
    assert (depth["ltp"], depth["prev_close"]) == (25332.60, 25465.20)
    assert [level["price"] for level in depth["bids"]] == [0, 0, 0, 0, 0]


def test_an_index_is_found_with_a_symbol_table_from_an_earlier_version(
    data: nubra_data.BrokerData,
) -> None:
    assert data.get_quotes("NIFTYMFG", "NSE_INDEX")["ltp"] == 15000.0


def test_an_mcx_index_is_asked_for_as_a_commodity_index(
    data: nubra_data.BrokerData, nubra: Nubra
) -> None:
    data.get_quotes("MCXBULLDEX", "MCX_INDEX")

    assert nubra.requests[0][1]["tickers"] == [
        {"ticker": "MCXBULLDEX", "exchange": "MCX", "assetType": "COM_INDEX"}
    ]


def test_a_batch_keeps_its_order_and_reads_one_chain(
    data: nubra_data.BrokerData, nubra: Nubra
) -> None:
    rows = data.get_multiquotes(
        ask(("NIFTY", "NSE_INDEX"), (CALL, "NFO"), (PUT, "NFO"), (FUTURE, "NFO"))
    )

    assert [r["symbol"] for r in rows] == ["NIFTY", CALL, PUT, FUTURE]
    assert [r["data"]["ltp"] for r in rows] == [25332.60, 101.0, 102.0, 103.0]
    # The future's last candle has no value yet, so the one before it counts.
    assert [r["data"]["oi"] for r in rows] == [0, 15563080, 0, 11697595]
    assert nubra.paths() == [
        v2.QUOTES_ENDPOINT,
        f"{v2.OPTION_CHAIN_ENDPOINT}/NIFTY",
        v2.TIMESERIES_ENDPOINT,
    ]
    assert nubra.requests[1][0].endswith("?exchange=NSE&assetType=INDEX_FO&expiry=20261229")


def test_open_interest_is_not_read_again_while_it_is_fresh(
    data: nubra_data.BrokerData, nubra: Nubra
) -> None:
    first = data.get_quotes(FUTURE, "NFO")
    second = data.get_depth(FUTURE, "NFO")
    data.get_quotes(PUT, "NFO")
    data.get_quotes(PUT, "NFO")

    assert first["oi"] == second["oi"] == 11697595
    assert nubra.paths().count(v2.TIMESERIES_ENDPOINT) == 1
    # A zero is an answer too, and is held like any other.
    assert nubra.paths().count(f"{v2.OPTION_CHAIN_ENDPOINT}/NIFTY") == 1


def test_an_asset_name_is_escaped_in_the_address(data: nubra_data.BrokerData, nubra: Nubra) -> None:
    data.get_quotes("M&M29DEC263000CE", "NFO")

    assert nubra.paths()[1] == f"{v2.OPTION_CHAIN_ENDPOINT}/M%26M"


def test_a_failed_open_interest_read_keeps_the_price(
    data: nubra_data.BrokerData, nubra: Nubra
) -> None:
    nubra.failing = {v2.OPTION_CHAIN_ENDPOINT}

    rows = data.get_multiquotes(ask((CALL, "NFO"), (FUTURE, "NFO")))

    assert [r["data"]["ltp"] for r in rows] == [101.0, 103.0]
    assert [r["data"]["oi"] for r in rows] == [0, 11697595]


def test_an_unknown_symbol_is_an_error_and_not_a_zero_price(data: nubra_data.BrokerData) -> None:
    rows = data.get_multiquotes(ask(("GONE", "NSE"), ("NOTLISTED", "NSE"), ("RELIANCE", "NSE")))

    assert "no market data for GONE" in rows[0]["error"]
    assert "NOTLISTED on NSE is not in the symbol list" in rows[1]["error"]
    assert "data" not in rows[0]
    assert rows[2]["data"]["ltp"] == 1223.80
    with pytest.raises(v2.NubraMarketDataError, match="no market data for GONE"):
        data.get_quotes("GONE", "NSE")
    with pytest.raises(v2.NubraMarketDataError, match="not in the symbol list"):
        data.get_depth("NOTLISTED", "NSE")


def test_a_refused_request_is_an_error(data: nubra_data.BrokerData, nubra: Nubra) -> None:
    nubra.failing = {v2.QUOTES_ENDPOINT}

    with pytest.raises(v2.NubraMarketDataError, match="service unavailable"):
        data.get_multiquotes(ask(("RELIANCE", "NSE")))


@pytest.mark.parametrize(("count", "requests"), [(0, 0), (1, 1), (500, 1), (501, 2)])
def test_a_request_holds_at_most_500_entries(nubra: Nubra, count: int, requests: int) -> None:
    nubra.known.update({n: {**RELIANCE, "refId": n} for n in range(1, count + 1)})
    asked = [v2.Instrument(f"S{n}", "NSE", n) for n in range(1, count + 1)]

    found = v2.read_items(lambda e, b: nubra.respond(e, "", "POST", b), asked, levels=1)

    assert len(found) == count
    assert len(nubra.requests) == requests


@pytest.mark.parametrize("status", [401, 440])
def test_an_ended_session_asks_for_a_new_login(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(status, json={"error": "x"}))
    )
    monkeypatch.setattr(nubra_data, "get_httpx_client", lambda: client)
    monkeypatch.setattr(v2, "get_token", lambda s, e: TOKENS.get((s, e)))

    with pytest.raises(nubra_data.NubraSessionExpired):
        nubra_data.BrokerData("token").get_multiquotes(ask(("RELIANCE", "NSE")))


def test_a_symbol_nubra_refuses_on_its_own_is_named_in_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refusal = {"error": "none of the requested tickers or refIds is valid"}
    client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(400, json=refusal))
    )
    monkeypatch.setattr(nubra_data, "get_httpx_client", lambda: client)
    monkeypatch.setattr(v2, "get_token", lambda s, e: TOKENS.get((s, e)))
    broker = nubra_data.BrokerData("token")

    with pytest.raises(v2.NubraMarketDataError, match="no market data for GONE on NSE"):
        broker.get_quotes("GONE", "NSE")
    assert "no market data for GONE" in broker.get_multiquotes(ask(("GONE", "NSE")))[0]["error"]


@pytest.mark.parametrize(("lost", "answered"), [(1, True), (2, False)])
def test_a_read_whose_answer_is_lost_is_sent_once_more(
    monkeypatch: pytest.MonkeyPatch, lost: int, answered: bool
) -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        if len(sent) <= lost:
            raise httpx.ReadError("[WinError 10035]")
        return httpx.Response(200, json={"quotes": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(nubra_data, "get_httpx_client", lambda: client)

    if answered:
        assert nubra_data.get_api_response("/x", "token", "POST", {"a": 1}) == {"quotes": []}
    else:
        with pytest.raises(httpx.ReadError):
            nubra_data.get_api_response("/x", "token", "POST", {"a": 1})
    assert sent == [b'{"a": 1}'] * 2


def test_an_index_token_is_the_name_nubra_lists_and_not_the_renamed_symbol(tmp_path: Any) -> None:
    listing = tmp_path / "indexes.csv"
    pd.DataFrame(
        {
            "EXCHANGE": ["NSE"],
            "INDEX_SYMBOL": ["NIFTYMIDCAP"],
            "ZANSKAR_INDEX_SYMBOL": ["NIFTY MIDCAP 100"],
            "INDEX_NAME": ["NIFTY Midcap 100"],
        }
    ).to_csv(listing, index=False)

    row = master_contract_db.process_nubra_indexes(str(listing)).iloc[0]

    assert (row["symbol"], row["token"]) == ("NIFTYMIDCAP100", "NIFTYMIDCAP")
    assert row["brsymbol"] == "NIFTY MIDCAP 100"
