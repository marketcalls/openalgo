"""Dhan close-all with the position book and exit orders replaced."""

from types import SimpleNamespace

import pytest

from broker.dhan.api import order_api


@pytest.fixture
def book(monkeypatch):
    positions: list[dict[str, str | int]] = []
    monkeypatch.setattr(order_api, "get_positions", lambda auth: positions)
    monkeypatch.setattr(order_api, "get_symbol", lambda security_id, exchange: security_id)
    monkeypatch.setattr(order_api, "place_order_api", lambda *args: pytest.fail("Unexpected order"))
    return positions


def position(symbol, quantity):
    return {
        "securityId": symbol,
        "netQty": quantity,
        "exchangeSegment": "NSE_EQ",
        "productType": "INTRADAY",
    }


@pytest.mark.parametrize("reply", [None, {"errorType": "ConnectionError"}, {"status": "failed"}])
def test_failed_read_cannot_report_an_empty_book(book, monkeypatch, reply):
    monkeypatch.setattr(order_api, "get_positions", lambda auth: reply)
    result, status = order_api.close_all_positions("key", "token")
    assert status >= 400
    assert result["status"] == "error"


def test_empty_book_is_still_a_success(book):
    result, status = order_api.close_all_positions("key", "token")
    assert status == 200
    assert result["message"] == "No Open Positions Found"


@pytest.mark.parametrize("outcome", ["rejected", "rejected_id", "no_id", "timeout", "accepted"])
def test_close_reports_unconfirmed_exits_and_continues(book, monkeypatch, outcome):
    book.extend([position("SBIN", 5), position("FLAT", 0), position("ITC", -2)])
    placed = []

    def place(payload, auth):
        placed.append((payload["symbol"], payload["action"], payload["quantity"]))
        if payload["symbol"] == "SBIN":
            if outcome == "timeout":
                raise TimeoutError()
            if outcome == "rejected":
                return SimpleNamespace(status_code=400), {"errorMessage": "Rejected"}, None
            if outcome == "rejected_id":
                return SimpleNamespace(status_code=200), {"orderStatus": "REJECTED"}, "456"
            if outcome == "no_id":
                return SimpleNamespace(status_code=200), {}, None
        return SimpleNamespace(status_code=201), {"orderId": "123"}, "123"

    monkeypatch.setattr(order_api, "place_order_api", place)
    result, status = order_api.close_all_positions("key", "token")
    assert placed == [("SBIN", "SELL", "5"), ("ITC", "BUY", "2")]
    if outcome == "accepted":
        assert status == 200
        assert result["status"] == "success"
    else:
        assert status >= 400
        assert result["status"] == "error"
        assert "SBIN" in result["message"]
        assert "ITC" not in result["message"]
