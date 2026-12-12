"""ICICI Direct order, cancel, book, position and funds behaviour, against a scripted Breeze.

Every test records the calls the plugin would send. A read that fails must be
refused, never shown as an empty book, a flat position or a zero balance.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from broker.icicidirect.api import funds, margin_api, order_api
from broker.icicidirect.api.errors import (
    ORDER_NOT_TODAY,
    ORDER_NUMBER_MISSING,
    UNREACHABLE,
    BreezeError,
)
from broker.icicidirect.mapping.instrument import Instrument
from utils.position_read import PositionReadError

IST = timezone(timedelta(hours=5, minutes=30))
EQUITY = Instrument("ALFALAVAL", "NSE", "ALFLAV", "EQ", "", None, 0.05, 1)
CALL = Instrument("BANKNIFTY29DEC2669400CE", "NFO", "CNXBAN", "CE", "29-DEC-26", 69400.0, 5.0, 30)
INSTRUMENTS = {("ALFALAVAL", "NSE"): EQUITY, ("BANKNIFTY29DEC2669400CE", "NFO"): CALL}
BOOK_NAMES = {"ALFLAV": "ALFALAVAL", "CNXBAN": "BANKNIFTY29DEC2669400CE"}


def today_label() -> str:
    return datetime.now(IST).strftime("%d-%b-%Y")


def unique_auth() -> str:
    """A session token no other test uses, so the position cache is never shared."""
    return f"session-{uuid.uuid4().hex}"


class FakeBreeze:
    """Stands in for ``signed_request``: each (method, endpoint) answers with a reply, an error, or a function of the body."""

    def __init__(self) -> None:
        self.replies: dict[tuple[str, str], Any] = {}
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(
        self,
        method: str,
        endpoint: str,
        session_token: str,
        body: Any = None,
        *,
        kind: str = "data",
    ) -> dict[str, Any]:
        self.calls.append((method, endpoint, body))
        outcome = self.replies.get((method, endpoint))
        if outcome is None:
            raise AssertionError(f"unexpected Breeze call {method} {endpoint}")
        if isinstance(outcome, Exception):
            raise outcome
        if callable(outcome):
            return outcome(body)
        return outcome

    def sent(self, method: str, endpoint: str) -> list[Any]:
        return [body for m, e, body in self.calls if m == method and e == endpoint]


@pytest.fixture
def breeze(monkeypatch) -> FakeBreeze:
    fake = FakeBreeze()
    monkeypatch.setattr(order_api, "signed_request", fake)
    monkeypatch.setattr(order_api, "read_quote", lambda token, instrument: {"ltp": 100.0})
    monkeypatch.setattr(
        order_api, "resolve_instrument", lambda symbol, exchange: _instrument(symbol, exchange)
    )
    monkeypatch.setattr(
        order_api,
        "symbol_for_row",
        lambda stock_code, exchange, expiry, strike, kind: BOOK_NAMES.get(stock_code, stock_code),
    )
    monkeypatch.setattr(funds, "signed_request", fake)
    monkeypatch.setattr(margin_api, "signed_request", fake)
    monkeypatch.setattr(
        margin_api, "resolve_instrument", lambda symbol, exchange: _instrument(symbol, exchange)
    )
    return fake


def _instrument(symbol: str, exchange: str) -> Instrument:
    try:
        return INSTRUMENTS[(symbol, exchange)]
    except KeyError as missing:
        raise BreezeError(f"{symbol} was not found on {exchange}.") from missing


def _order_reply(rows_for_exchange: dict[str, list[dict[str, Any]]]):
    return lambda body: {
        "Status": 200,
        "Error": None,
        "Success": rows_for_exchange.get(body["exchange_code"], []),
    }


def test_market_buy_is_sent_as_a_protected_limit(breeze):
    breeze.replies[("POST", "order")] = {
        "Status": 200,
        "Error": None,
        "Success": {"order_id": "1001"},
    }
    response, data, order_id = order_api.place_order_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": "10",
            "product": "CNC",
            "pricetype": "MARKET",
        },
        unique_auth(),
    )
    assert response.status == 200
    assert order_id == "1001"
    assert data["status"] == "success"
    (body,) = breeze.sent("POST", "order")
    assert body["order_type"] == "limit"
    assert body["price"] == "101.00"
    assert body["product"] == "cash"
    assert body["action"] == "buy"
    assert body["stock_code"] == "ALFLAV"
    assert body["exchange_code"] == "NSE"
    assert body["quantity"] == "10"


def test_sl_m_sell_is_sent_as_a_stop_limit_below_the_trigger(breeze):
    breeze.replies[("POST", "order")] = {
        "Status": 200,
        "Error": None,
        "Success": {"order_id": "1002"},
    }
    order_api.place_order_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "action": "SELL",
            "quantity": "5",
            "product": "MIS",
            "pricetype": "SL-M",
            "trigger_price": 100.0,
        },
        unique_auth(),
    )
    (body,) = breeze.sent("POST", "order")
    assert body["order_type"] == "stoploss"
    assert body["price"] == "99.00"
    assert body["stoploss"] == "100.00"


def test_nrml_on_an_equity_is_refused_before_anything_is_sent(breeze):
    response, data, order_id = order_api.place_order_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": "1",
            "product": "NRML",
            "pricetype": "LIMIT",
            "price": 100,
        },
        unique_auth(),
    )
    assert order_id is None
    assert response.status == 400
    assert "CNC or MIS" in data["message"]
    assert breeze.sent("POST", "order") == []


def test_a_placed_order_without_an_order_number_is_not_reported_as_placed(breeze):
    breeze.replies[("POST", "order")] = {"Status": 200, "Error": None, "Success": {}}
    response, data, order_id = order_api.place_order_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": "1",
            "product": "CNC",
            "pricetype": "LIMIT",
            "price": 100,
        },
        unique_auth(),
    )
    assert order_id is None
    assert response.status == 400
    assert data["message"] == ORDER_NUMBER_MISSING


def test_a_placement_that_timed_out_says_the_order_may_have_reached_the_broker(breeze):
    breeze.replies[("POST", "order")] = BreezeError(UNREACHABLE)
    _, data, order_id = order_api.place_order_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "action": "BUY",
            "quantity": "1",
            "product": "CNC",
            "pricetype": "LIMIT",
            "price": 100,
        },
        unique_auth(),
    )
    assert order_id is None
    assert data["message"].startswith(UNREACHABLE)
    assert "check the order book" in data["message"]


def test_cancel_uses_the_exchange_recorded_at_placement_without_reading_the_book(breeze):
    breeze.replies[("POST", "order")] = {
        "Status": 200,
        "Error": None,
        "Success": {"order_id": "CANCEL-ME-1"},
    }
    breeze.replies[("DELETE", "order")] = {
        "Status": 200,
        "Error": None,
        "Success": {"order_id": "CANCEL-ME-1"},
    }
    auth = unique_auth()
    order_api.place_order_api(
        {
            "symbol": "BANKNIFTY29DEC2669400CE",
            "exchange": "NFO",
            "action": "BUY",
            "quantity": "30",
            "product": "NRML",
            "pricetype": "LIMIT",
            "price": 100,
        },
        auth,
    )
    result, status = order_api.cancel_order("CANCEL-ME-1", auth)
    assert status == 200
    assert result == {"status": "success", "orderid": "CANCEL-ME-1"}
    assert breeze.sent("DELETE", "order") == [{"order_id": "CANCEL-ME-1", "exchange_code": "NFO"}]
    assert breeze.sent("GET", "order") == []


def test_cancel_of_an_order_not_in_todays_book_is_refused(breeze):
    breeze.replies[("GET", "order")] = {"Status": 200, "Error": None, "Success": []}
    result, status = order_api.cancel_order("NOT-TODAY-" + uuid.uuid4().hex, unique_auth())
    assert status == 400
    assert result["message"] == ORDER_NOT_TODAY
    assert breeze.sent("DELETE", "order") == []


def test_cancel_all_refuses_when_the_order_book_cannot_be_read(breeze):
    breeze.replies[("GET", "order")] = BreezeError(UNREACHABLE)
    with pytest.raises(BreezeError):
        order_api.cancel_all_orders_api({}, unique_auth())
    assert breeze.sent("DELETE", "order") == []


def test_cancel_all_cancels_only_the_open_orders_on_the_book(breeze):
    open_id = "OPEN-" + uuid.uuid4().hex
    done_id = "DONE-" + uuid.uuid4().hex
    rows = {
        "NSE": [
            {
                "order_id": open_id,
                "exchange_code": "NSE",
                "stock_code": "ALFLAV",
                "action": "Buy",
                "quantity": "1",
                "order_type": "limit",
                "status": "Ordered",
                "order_datetime": f"{today_label()} 09:30:00",
            },
            {
                "order_id": done_id,
                "exchange_code": "NSE",
                "stock_code": "ALFLAV",
                "action": "Buy",
                "quantity": "1",
                "order_type": "limit",
                "status": "Executed",
                "order_datetime": f"{today_label()} 09:31:00",
            },
        ],
    }
    breeze.replies[("GET", "order")] = _order_reply(rows)
    breeze.replies[("DELETE", "order")] = {"Status": 200, "Error": None, "Success": {}}
    canceled, failed = order_api.cancel_all_orders_api({}, unique_auth())
    assert canceled == [open_id]
    assert failed == []
    assert breeze.sent("DELETE", "order") == [{"order_id": open_id, "exchange_code": "NSE"}]


def test_positions_with_no_direction_are_refused_not_shown_as_flat(breeze):
    breeze.replies[("GET", "portfoliopositions")] = {
        "Status": 200,
        "Error": None,
        "Success": [
            {
                "stock_code": "ALFLAV",
                "exchange_code": "NSE",
                "quantity": "5",
                "action": "NA",
                "product_type": "cash",
            }
        ],
    }
    result = order_api.get_positions(unique_auth())
    assert result["status"] == "error"
    assert "position list is not shown" in result["message"]


def test_a_failed_position_read_is_an_error_not_an_empty_book(breeze):
    breeze.replies[("GET", "portfoliopositions")] = BreezeError(UNREACHABLE)
    assert order_api.get_positions(unique_auth())["status"] == "error"


def test_close_all_does_not_report_no_positions_when_the_book_is_unreadable(breeze):
    breeze.replies[("GET", "portfoliopositions")] = BreezeError(UNREACHABLE)
    result, status = order_api.close_all_positions("key", unique_auth())
    assert status == 400
    assert result["status"] == "error"
    assert result.get("message") != "No Open Positions Found"
    assert breeze.sent("POST", "order") == []


def test_close_all_names_the_positions_it_could_not_square_off(breeze):
    breeze.replies[("GET", "portfoliopositions")] = {
        "Status": 200,
        "Error": None,
        "Success": [
            {
                "stock_code": "ALFLAV",
                "exchange_code": "NSE",
                "quantity": "10",
                "action": "Buy",
                "product_type": "cash",
            }
        ],
    }
    breeze.replies[("POST", "order")] = {"Status": 200, "Error": None, "Success": {}}
    result, status = order_api.close_all_positions("key", unique_auth())
    assert status == 500
    assert "ALFALAVAL" in result["message"]
    assert "1 of 1" in result["message"]


def test_open_position_read_failure_raises_so_a_smart_order_is_not_sized_against_flat(breeze):
    breeze.replies[("GET", "portfoliopositions")] = BreezeError(UNREACHABLE)
    with pytest.raises(PositionReadError):
        order_api.get_open_position("ALFALAVAL", "NSE", "CNC", unique_auth())


def test_smart_order_refused_when_the_position_cannot_be_read(breeze):
    breeze.replies[("GET", "portfoliopositions")] = BreezeError(UNREACHABLE)
    response, data, order_id = order_api.place_smartorder_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "product": "CNC",
            "action": "BUY",
            "quantity": "3",
            "position_size": "8",
            "pricetype": "MARKET",
        },
        unique_auth(),
    )
    assert response is None
    assert order_id is None
    assert data["status"] == "error"
    assert breeze.sent("POST", "order") == []


def test_smart_order_places_only_the_difference_to_the_target(breeze):
    breeze.replies[("GET", "portfoliopositions")] = {
        "Status": 200,
        "Error": None,
        "Success": [
            {
                "stock_code": "ALFLAV",
                "exchange_code": "NSE",
                "quantity": "5",
                "action": "Buy",
                "product_type": "cash",
            }
        ],
    }
    breeze.replies[("POST", "order")] = {
        "Status": 200,
        "Error": None,
        "Success": {"order_id": "SMART-1"},
    }
    _, _, order_id = order_api.place_smartorder_api(
        {
            "symbol": "ALFALAVAL",
            "exchange": "NSE",
            "product": "CNC",
            "quantity": "0",
            "position_size": "8",
            "pricetype": "MARKET",
        },
        unique_auth(),
    )
    assert order_id == "SMART-1"
    (body,) = breeze.sent("POST", "order")
    assert body["action"] == "buy"
    assert body["quantity"] == "3"


def test_funds_refuse_a_missing_balance_rather_than_report_zero(breeze):
    breeze.replies[("GET", "funds")] = {
        "Status": 200,
        "Error": None,
        "Success": {"block_by_trade_balance": "10"},
    }
    with pytest.raises(BreezeError):
        funds.get_margin_data(unique_auth())


def test_funds_report_the_available_and_blocked_cash(breeze):
    breeze.replies[("GET", "funds")] = {
        "Status": 200,
        "Error": None,
        "Success": {"unallocated_balance": "1234.5", "block_by_trade_balance": "250"},
    }
    assert funds.get_margin_data(unique_auth()) == {
        "availablecash": "1234.50",
        "utiliseddebits": "250.00",
    }


def test_margin_refuses_an_equity_leg_because_the_calculator_covers_fo(breeze):
    response, data = margin_api.calculate_margin_api(
        [
            {
                "symbol": "ALFALAVAL",
                "exchange": "NSE",
                "action": "BUY",
                "quantity": "1",
                "price": "100",
            }
        ],
        unique_auth(),
    )
    assert response.status_code == 400
    assert "F&O" in data["message"]


def test_margin_for_an_option_sums_span_and_exposure(breeze):
    breeze.replies[("POST", "margincalculator")] = {
        "Status": 200,
        "Error": None,
        "Success": [{"span_margin_required": "1000", "non_span_margin_required": "200"}],
    }
    response, data = margin_api.calculate_margin_api(
        [
            {
                "symbol": "BANKNIFTY29DEC2669400CE",
                "exchange": "NFO",
                "action": "SELL",
                "quantity": "30",
                "price": "120",
            }
        ],
        unique_auth(),
    )
    assert response.status_code == 200
    assert data["data"] == {
        "total_margin_required": 1200.0,
        "span_margin": 1000.0,
        "exposure_margin": 200.0,
    }
    (body,) = breeze.sent("POST", "margincalculator")
    (leg,) = body["list_of_positions"]
    assert leg["action"] == "sell"
    assert leg["right"] == "call"
    assert leg["strike_price"] == "69400"
    assert leg["quantity"] == "30"


def test_margin_refuses_a_leg_without_a_price(breeze):
    response, data = margin_api.calculate_margin_api(
        [
            {
                "symbol": "BANKNIFTY29DEC2669400CE",
                "exchange": "NFO",
                "action": "SELL",
                "quantity": "30",
            }
        ],
        unique_auth(),
    )
    assert response.status_code == 400
    assert "price" in data["message"]


def test_margin_refuses_a_reply_without_the_span_figure(breeze):
    breeze.replies[("POST", "margincalculator")] = {
        "Status": 200,
        "Error": None,
        "Success": [{"non_span_margin_required": "200"}],
    }
    response, data = margin_api.calculate_margin_api(
        [
            {
                "symbol": "BANKNIFTY29DEC2669400CE",
                "exchange": "NFO",
                "action": "SELL",
                "quantity": "30",
                "price": "120",
            }
        ],
        unique_auth(),
    )
    assert response.status_code == 400
    assert data["status"] == "error"
