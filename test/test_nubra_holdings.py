"""Nubra holdings show the quantity, price and day change Nubra sends."""

from typing import Any

import pytest

from broker.nubra.mapping import order_data

# Field names and units (paise, percent) as in Nubra's holdings documentation.
HOLDING: dict[str, Any] = {
    "refId": 73361,
    "symbol": "IDEA",
    "exchange": "NSE",
    "qty": 14,
    "pledgedQty": 13,
    "t1Qty": 0,
    "avgPrice": 1376,
    "prevClose": 1169,
    "ltp": 1178,
    "ltpChange": 0.7698888,
    "investedValue": 19264,
    "currentValue": 16492,
    "netPnl": -2772,
    "netPnlChg": -14.389535,
    "dayPnl": 126,
    "dayPnlChg": 0.7698888,
}


@pytest.fixture
def row(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(order_data, "get_oa_symbol", lambda symbol, exchange: symbol)
    mapped = order_data.map_portfolio_data({"portfolio": {"holdings": [HOLDING]}})
    rows: list[dict[str, Any]] = order_data.transform_holdings_data(mapped)
    assert len(rows) == 1
    return rows[0]


def test_quantity_and_last_price_are_the_ones_nubra_sends(row: dict[str, Any]) -> None:
    assert row["quantity"] == 14
    assert row["ltp"] == 11.78


def test_day_changes_are_percentages_of_the_day(row: dict[str, Any]) -> None:
    assert row["day_pnl_chg"] == 0.77
    assert row["ltp_chg"] == 0.77


def test_value_and_profit_are_in_rupees(row: dict[str, Any]) -> None:
    assert row["average_price"] == 13.76
    assert row["invested_value"] == 192.64
    assert row["current_value"] == 164.92
    assert row["pnl"] == -27.72
    assert row["pnlpercent"] == -14.39
