"""A cancelled order can have executions. Preserve those facts on both read APIs."""

from copy import deepcopy
from unittest.mock import Mock, patch

import pytest
from flask import Flask
from flask_restx import Api

from utils.order_execution import average_from_fills, order_execution_fields


@pytest.fixture
def client():
    from restx_api.orderbook import api as book
    from restx_api.orderstatus import api as status

    app = Flask(__name__)
    app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    api = Api(app)
    api.add_namespace(book, path="/api/v1/orderbook")
    api.add_namespace(status, path="/api/v1/orderstatus")
    return app.test_client()


def native_order(broker):
    order = {
        "quantity": 100,
        "filled_quantity": 40,
        "exchange": "NSE",
        "product": "MIS",
        "transaction_type": "BUY",
        "order_type": "LIMIT",
    }
    if broker == "zerodha":
        return dict(
            order,
            order_id="TEST",
            tradingsymbol="SBIN",
            status="CANCELLED",
            cancelled_quantity=60,
            average_price=251.5125,
        )
    return dict(
        order,
        groww_order_id="TEST",
        trading_symbol="SBIN",
        order_status="CANCELLED",
        remaining_quantity=60,
        average_fill_price=251.5125,
    )


@pytest.mark.parametrize("broker", ["zerodha", "groww"])
def test_partial_cancellation_on_both_http_routes(client, monkeypatch, broker):
    order = native_order(broker)

    def getter(token):
        return {"data": [deepcopy(order)]}

    monkeypatch.setattr(f"broker.{broker}.api.order_api.get_order_book", getter)
    monkeypatch.setattr("broker.zerodha.mapping.order_data.get_oa_symbol", lambda **kwargs: "SBIN")
    monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)
    monkeypatch.setattr("services.orderstatus_service.get_analyze_mode", lambda: False)
    for service in ("orderbook", "orderstatus"):
        monkeypatch.setattr(
            f"services.{service}_service.get_auth_token_broker", lambda key: ("fixture", broker)
        )
    monkeypatch.setattr("services.orderstatus_service.log_executor.submit", Mock())
    tradebook = Mock(
        side_effect=AssertionError("Don't fetch trades when the native price is available")
    )
    monkeypatch.setattr("services.orderstatus_service.get_tradebook", tradebook)
    body = {"apikey": "fixture"}
    orderbook = client.post("/api/v1/orderbook", json=body)
    status = client.post(
        "/api/v1/orderstatus", json={**body, "orderid": "TEST", "strategy": "regression"}
    )
    assert orderbook.status_code == status.status_code == 200
    (row,) = orderbook.json["data"]["orders"]
    for result in (row, status.json["data"]):
        assert result["quantity"] == 100 and result["order_status"] == "cancelled"
        assert result["filled_quantity"] == 40
        assert result["average_price"] == 251.5125
        assert result.get("cancelled_quantity") == (60 if broker == "zerodha" else None)
    tradebook.assert_not_called()


@pytest.mark.parametrize("status", ["CANCELLED", "COMPLETE", "OPEN"])
def test_fallback_weights_all_and_only_confirmed_fills_in_either_order(status):
    from services.orderstatus_service import get_order_status_with_auth

    book = {
        "orderid": "TEST",
        "quantity": 100,
        "filled_quantity": 40,
        "order_status": status.lower(),
    }
    rows = [
        {"orderid": "TEST", "tradeid": "one", "quantity": 10, "average_price": 250},
        {"orderid": "OTHER", "quantity": 40, "average_price": 999},
        {"orderid": "TEST", "tradeid": "two", "quantity": 30, "average_price": 252},
    ]
    with (
        patch("services.orderstatus_service.get_analyze_mode", return_value=False),
        patch(
            "services.orderbook_service.get_orderbook",
            return_value=(True, {"status": "success", "data": {"orders": [book]}}, 200),
        ),
        patch("services.orderstatus_service.get_tradebook") as tradebook,
        patch("services.orderstatus_service.log_executor.submit"),
    ):
        for trades, expected in ((rows, 251.5), (rows[::-1], 251.5), (rows[:2], None)):
            book.pop("average_price", None)
            tradebook.return_value = (True, {"status": "success", "data": trades}, 200)
            ok, response, code = get_order_status_with_auth(
                {"orderid": "TEST"}, "fixture", "zerodha", {}
            )
            assert ok and code == 200
            assert response["data"]["average_price"] == expected


@pytest.mark.parametrize("value", [None, False, -1, 41, 0.5, "invalid"])
def test_bad_cancelled_quantities_are_absent_before_mcx_conversion(value):
    from broker.zerodha.mapping.order_data import map_order_data, transform_order_data

    order = dict(
        native_order("zerodha"),
        exchange="MCX",
        tradingsymbol="CRUDEOIL26NOVFUT",
        quantity=4,
        filled_quantity=2,
        cancelled_quantity=value,
    )
    with patch(
        "broker.zerodha.mapping.order_data.get_oa_symbol", return_value=order["tradingsymbol"]
    ):
        (row,) = transform_order_data(map_order_data({"data": [order]}))
    assert (row["quantity"], row["filled_quantity"]) == (400, 200)
    assert "cancelled_quantity" not in row


def test_confirmed_mcx_cancellation_uses_position_units_once():
    from broker.zerodha.mapping.order_data import map_order_data, transform_order_data

    order = dict(
        native_order("zerodha"),
        exchange="MCX",
        tradingsymbol="CRUDEOIL26NOVFUT",
        quantity=4,
        filled_quantity=2,
        cancelled_quantity=2,
    )
    with patch(
        "broker.zerodha.mapping.order_data.get_oa_symbol", return_value=order["tradingsymbol"]
    ):
        (row,) = transform_order_data(map_order_data({"data": [order]}))
    assert (row["quantity"], row["filled_quantity"], row["cancelled_quantity"]) == (400, 200, 200)


@pytest.mark.parametrize(
    "bad_fill",
    [
        {"quantity": 0},
        {"quantity": True},
        {"quantity": -3},
        {"quantity": 1.5},
        {"quantity": float("nan")},
        {"average_price": 0},
        {"average_price": float("inf")},
        {"average_price": None},
    ],
)
def test_one_unusable_matching_trade_invalidates_price(bad_fill):
    trade = {"orderid": "TEST", "tradeid": "one", "average_price": 100, "quantity": 10}
    assert average_from_fills([trade, {**trade, "tradeid": "two", **bad_fill}], "TEST", 20) is None


def test_fills_require_unique_trade_ids_and_exact_coverage():
    trade = {"orderid": "TEST", "tradeid": "fill1", "average_price": 100, "quantity": 10}
    assert average_from_fills([trade, trade], "TEST", 20) is None
    assert average_from_fills([trade], "TEST", 5) is None


def test_groww_remaining_and_zero_have_different_meanings():
    from broker.groww.mapping.order_data import map_order_data, transform_order_data

    order = native_order("groww")
    del order["filled_quantity"], order["average_fill_price"]
    (row,) = transform_order_data(map_order_data([order]))
    assert not {"filled_quantity", "cancelled_quantity", "average_price"} & row.keys()
    (row,) = transform_order_data(
        map_order_data([{**order, "filled_quantity": 0, "average_fill_price": 123}])
    )
    assert row["filled_quantity"] == 0 and "average_price" not in row
    assert "cancelled_quantity" not in row
    assert "cancelled_quantity" not in order_execution_fields(
        {"quantity": 10, "filled_quantity": 7, "cancelled_quantity": 5}
    )


def test_fallback_receives_fill_prices_before_display_rounding():
    from services.orderstatus_service import get_order_status_with_auth

    order = native_order("zerodha")
    del order["average_price"]
    trades = [
        dict(order, quantity=10, trade_id="one", average_price=250.1234),
        dict(order, quantity=30, trade_id="two", average_price=252.5678),
    ]
    with (
        patch("services.orderstatus_service.get_analyze_mode", return_value=False),
        patch("database.settings_db.get_analyze_mode", return_value=False),
        patch("broker.zerodha.api.order_api.get_order_book", return_value={"data": [order]}),
        patch("broker.zerodha.api.order_api.get_trade_book", return_value={"data": trades}),
        patch("broker.zerodha.mapping.order_data.get_oa_symbol", return_value="SBIN"),
        patch("services.orderstatus_service.log_executor.submit"),
    ):
        ok, response, rc = get_order_status_with_auth({"orderid": "TEST"}, "fixture", "zerodha", {})
    assert ok and rc == 200 and response["data"]["average_price"] == 251.9567


@pytest.mark.parametrize("filled,expected", [(0, 0.0), (None, None)])
def test_no_tradebook_request_without_confirmed_positive_execution(filled, expected):
    from services.orderstatus_service import get_order_status_with_auth

    order = {
        "orderid": "TEST",
        "quantity": 100,
        "order_status": "cancelled",
        "filled_quantity": filled,
    }
    with (
        patch("services.orderstatus_service.get_analyze_mode", return_value=False),
        patch(
            "services.orderbook_service.get_orderbook",
            return_value=(True, {"status": "success", "data": [order]}, 200),
        ),
        patch("services.orderstatus_service.get_tradebook") as tradebook,
        patch("services.orderstatus_service.log_executor.submit"),
    ):
        ok, response, code = get_order_status_with_auth({"orderid": "TEST"}, "fixture", "groww", {})
    tradebook.assert_not_called()
    assert ok and code == 200 and response["data"]["average_price"] == expected


@pytest.mark.parametrize("missing_id", [None, "", "   ", False, 0, {}, []])
def test_repeated_anonymous_fills_cannot_establish_coverage(missing_id):
    row = {"orderid": "TEST", "tradeid": missing_id, "quantity": 20, "average_price": 250}
    assert average_from_fills([row, row], "TEST", 40) is None


@pytest.mark.parametrize(
    "case, expected",
    [
        ("full", 251.5),
        ("reverse", 251.5),
        ("incomplete", None),
        ("duplicate", None),
        ("missing", None),
    ],
)
def test_groww_native_trade_ids_and_fill_prices_reach_orderstatus(case, expected):
    from services.orderstatus_service import get_order_status_with_auth

    order = {**native_order("groww"), "segment": "CASH"}
    del order["average_fill_price"]
    base = {
        "groww_order_id": "TEST",
        "trading_symbol": "SBIN",
        "exchange": "NSE",
        "segment": "CASH",
    }
    trades = [
        {**base, "groww_trade_id": "one", "quantity": 10, "price": 250},
        {**base, "groww_trade_id": "two", "quantity": 30, "price": 252},
        {**base, "groww_order_id": "OTHER", "quantity": 30, "price": 900},
    ]
    if case == "reverse":
        trades.reverse()
    elif case == "incomplete":
        trades.pop(1)
    elif case == "duplicate":
        trades[1]["groww_trade_id"] = "one"
    elif case == "missing":
        del trades[1]["groww_trade_id"]
    response = Mock(status_code=200)
    response.json.return_value = {"status": "SUCCESS", "payload": {"trade_list": trades}}
    with (
        patch("services.orderstatus_service.get_analyze_mode", return_value=False),
        patch("database.settings_db.get_analyze_mode", return_value=False),
        patch("broker.groww.api.order_api.get_order_book", return_value={"data": [order]}),
        patch("broker.groww.api.order_api.get_oa_symbol", return_value="SBIN"),
        patch("broker.groww.api.order_api.get_httpx_client"),
        patch("broker.groww.api.order_api.groww_request", return_value=response) as broker_http,
        patch("services.orderstatus_service.log_executor.submit"),
    ):
        ok, data, code = get_order_status_with_auth({"orderid": "TEST"}, "fixture", "groww", {})
    broker_http.assert_called_once()
    assert broker_http.call_args.args[1:3] == ("GET", "https://api.groww.in/v1/order/trades/TEST")
    assert ok and code == 200 and data["data"]["average_price"] == expected
