"""HDFC Sky order paths report a failure instead of an empty or finished result.

- An order book that could not be read (expired token, network error) is an
  error, not an empty book; one unreadable half still leaves the other.
- Close-all reports a position book it could not read, and every square-off
  HDFC Sky refused, instead of "All Open Positions SquaredOff".
- A modify to MARKET or SL-M is sent as the protected LIMIT or SL order that
  placement sends, since HDFC Sky refuses market-type orders from an API key.

The broker calls are replaced; nothing reaches the network.
"""

from types import SimpleNamespace

import pytest

from broker.hdfcsky.api import order_api
from broker.hdfcsky.mapping import transform_data

EXPIRED = {"error": "invalid credentials"}


def _order_book_replies(monkeypatch, replies):
    def fake_request(method, endpoint, auth, params=None, **kwargs):
        reply = replies[params["type"]]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(order_api, "_request", fake_request)


def _book(*orders):
    return {"status": "success", "data": {"orders": list(orders)}}


def test_order_book_is_an_error_when_the_token_has_expired(monkeypatch):
    _order_book_replies(monkeypatch, {"pending": EXPIRED, "completed": EXPIRED})

    book = order_api.get_order_book("token")

    assert book["status"] == "error"
    assert "invalid credentials" in book["message"]


def test_order_book_is_an_error_when_neither_half_answers(monkeypatch):
    down = ConnectionError("network unreachable")
    _order_book_replies(monkeypatch, {"pending": down, "completed": down})

    assert order_api.get_order_book("token")["status"] == "error"


def test_order_book_keeps_the_half_that_was_read(monkeypatch):
    _order_book_replies(
        monkeypatch,
        {"pending": EXPIRED, "completed": _book({"oms_order_id": "7"})},
    )

    book = order_api.get_order_book("token")

    assert book == {"status": "success", "data": {"orders": [{"oms_order_id": "7"}]}}


def test_an_empty_order_book_is_still_a_success(monkeypatch):
    _order_book_replies(monkeypatch, {"pending": _book(), "completed": _book()})

    assert order_api.get_order_book("token") == {"status": "success", "data": {"orders": []}}


def _position(symbol, net_quantity, exchange="NSE", product="MIS"):
    return {
        "trading_symbol": symbol,
        "exchange": exchange,
        "product": product,
        "net_quantity": net_quantity,
    }


class SquareOff:
    """Close-all with the position book and order placement replaced."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.placed: list[dict] = []
        self.outcomes: dict[str, object] = {}
        monkeypatch.setattr(order_api, "place_order_api", self.place)
        monkeypatch.setattr(order_api, "get_oa_symbol", lambda brsymbol, exchange: brsymbol)

    def place(self, payload, auth):
        self.placed.append(payload)
        outcome = self.outcomes.get(payload["symbol"], "ok")
        if isinstance(outcome, Exception):
            raise outcome
        if outcome == "ok":
            return SimpleNamespace(status=200), {"status": "success"}, "1001"
        return SimpleNamespace(status=400), {"status": "error", "message": outcome}, None

    def __call__(self, positions_reply, refused=None):
        self.outcomes.update(refused or {})
        self.monkeypatch.setattr(order_api, "get_positions", lambda auth: positions_reply)
        return order_api.close_all_positions("api-key", "token")


@pytest.fixture
def square_off(monkeypatch):
    return SquareOff(monkeypatch)


def test_close_all_refuses_when_the_position_book_cannot_be_read(square_off):
    body, status = square_off(EXPIRED)

    assert status != 200
    assert body["status"] == "error"
    assert "invalid credentials" in body["message"]
    assert square_off.placed == []


def test_close_all_reports_a_refused_square_off_as_still_open(square_off):
    positions = {"status": "success", "data": [_position("SBIN", 10), _position("INFY", -5)]}

    body, status = square_off(positions, refused={"INFY": "RMS: margin shortfall"})

    assert status == 500
    assert body["status"] == "error"
    assert "INFY" in body["message"] and "margin shortfall" in body["message"]
    assert "SBIN" not in body["message"]
    assert [p["symbol"] for p in square_off.placed] == ["SBIN", "INFY"]


def test_close_all_reports_a_square_off_that_raised(square_off):
    positions = {"status": "success", "data": [_position("SBIN", 10)]}

    body, status = square_off(positions, refused={"SBIN": ValueError("no token for SBIN")})

    assert status == 500
    assert "SBIN" in body["message"]


def test_close_all_succeeds_when_every_square_off_is_placed(square_off):
    positions = {"status": "success", "data": [_position("SBIN", 10), _position("TCS", 0)]}

    body, status = square_off(positions)

    assert (status, body["status"]) == (200, "success")
    assert [p["action"] for p in square_off.placed] == ["SELL"]


def test_close_all_with_an_empty_book_has_nothing_to_close(square_off):
    body, status = square_off({"status": "success", "data": []})

    assert status == 200
    assert body["message"] == "No Open Positions Found"


@pytest.fixture
def modify_payload(monkeypatch):
    monkeypatch.setattr(transform_data, "_resolve_token", lambda symbol, exchange: "3045")
    monkeypatch.setattr(transform_data, "get_client_id", lambda auth: "CLIENT")
    monkeypatch.setattr(
        transform_data, "get_symbol_info", lambda symbol, exchange: SimpleNamespace(tick_size=0.05)
    )
    monkeypatch.setattr(
        transform_data,
        "calculate_protected_price",
        lambda price, action, symbol, tick_size: price + 1 if action == "BUY" else price - 1,
    )
    from broker.hdfcsky.api import data as data_api

    monkeypatch.setattr(
        data_api.BrokerData, "get_quotes", lambda self, symbol, exchange: {"ltp": 100.0}
    )

    def build(**fields):
        order = {
            "orderid": "1001",
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "BUY",
            "product": "MIS",
            "quantity": "1",
            "price": "0",
            "trigger_price": "0",
            "disclosed_quantity": "0",
        }
        order.update(fields)
        return transform_data.transform_modify_order_data(order, "token")

    return build


def test_modify_to_market_is_sent_as_a_protected_limit(modify_payload):
    payload = modify_payload(pricetype="MARKET")

    assert payload["order_type"] == "LIMIT"
    assert payload["price"] == 101.0


def test_modify_to_sl_m_is_sent_as_a_protected_stop_limit(modify_payload):
    payload = modify_payload(pricetype="SL-M", action="SELL", trigger_price="90")

    assert payload["order_type"] == "SL"
    assert payload["price"] == 89.0
    assert payload["trigger_price"] == 90.0


def test_modify_to_limit_keeps_the_price_given(modify_payload):
    payload = modify_payload(pricetype="LIMIT", price="98.5")

    assert payload["order_type"] == "LIMIT"
    assert payload["price"] == 98.5
