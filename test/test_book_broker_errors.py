"""Broker failure responses on book endpoints must report errors, not blank or empty books.

Regression tests for #2937 covering Kotak, Zerodha, Upstox, Angel One and mStock:
- Failed broker answers (Not_Ok, status: false, status: "error", Upstox errors
  list, Kotak fault) must produce ``{"status": "error", "message": ...}`` with
  the broker's own message across orderbook, tradebook, positionbook and
  holdings services.
- Empty-book answers (Kotak Not_Ok with a "no data" / "no orders" message, or
  ``"data": null`` on a success payload) must return ``[]`` rather than ``{}``,
  so ``transform_order_data`` never emits a single blank order row.
"""

from __future__ import annotations

import httpx
import pytest

from broker.angel.mapping import order_data as angel_od
from broker.kotak.mapping import order_data as kotak_od
from broker.mstock.api import order_api as mstock_api
from broker.mstock.mapping import order_data as mstock_od
from broker.upstox.mapping import order_data as upstox_od
from broker.zerodha.mapping import order_data as zerodha_od
from services import (
    holdings_service,
    orderbook_service,
    positionbook_service,
    tradebook_service,
)
from services.broker_response import broker_error_message


def _stub_book_service(monkeypatch, service_mod, broker_name, api_key_name, payload):
    """Route a book service call through real broker mapping with a stubbed API fetch."""
    import importlib

    mapping_mod = importlib.import_module(f"broker.{broker_name}.mapping.order_data")

    monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)

    if service_mod is orderbook_service:
        funcs = {
            "get_order_book": lambda _token: payload,
            "map_order_data": mapping_mod.map_order_data,
            "calculate_order_statistics": mapping_mod.calculate_order_statistics,
            "transform_order_data": mapping_mod.transform_order_data,
        }
        monkeypatch.setattr(service_mod, "import_broker_module", lambda _b: funcs)
        return service_mod.get_orderbook_with_auth("tok", broker_name)

    if service_mod is tradebook_service:
        funcs = {
            "get_trade_book": lambda _token: payload,
            "map_trade_data": mapping_mod.map_trade_data,
            "transform_tradebook_data": mapping_mod.transform_tradebook_data,
        }
        monkeypatch.setattr(service_mod, "import_broker_module", lambda _b: funcs)
        return service_mod.get_tradebook_with_auth("tok", broker_name)

    if service_mod is positionbook_service:
        funcs = {
            "get_positions": lambda _token: payload,
            "map_position_data": mapping_mod.map_position_data,
            "transform_positions_data": mapping_mod.transform_positions_data,
        }
        monkeypatch.setattr(service_mod, "import_broker_module", lambda _b: funcs)
        return service_mod.get_positionbook_with_auth("tok", broker_name)

    funcs = {
        "get_holdings": lambda _token: payload,
        "map_portfolio_data": mapping_mod.map_portfolio_data,
        "calculate_portfolio_statistics": mapping_mod.calculate_portfolio_statistics,
        "transform_holdings_data": mapping_mod.transform_holdings_data,
    }
    monkeypatch.setattr(service_mod, "import_broker_module", lambda _b: funcs)
    return service_mod.get_holdings_with_auth("tok", broker_name)


BOOK_SERVICES = [
    pytest.param(orderbook_service, "orderbook", id="orderbook"),
    pytest.param(tradebook_service, "tradebook", id="tradebook"),
    pytest.param(positionbook_service, "positionbook", id="positionbook"),
    pytest.param(holdings_service, "holdings", id="holdings"),
]


@pytest.mark.parametrize(("service_mod", "book_name"), BOOK_SERVICES)
@pytest.mark.parametrize(
    ("broker_name", "payload", "expected_message"),
    [
        (
            "kotak",
            {"stat": "Not_Ok", "stCode": 424, "emsg": "Session Expired"},
            "Session Expired",
        ),
        (
            "kotak",
            {"stat": "Not_Ok", "stCode": 401, "errMsg": "Invalid Session"},
            "Invalid Session",
        ),
        (
            "kotak",
            {
                "fault": {
                    "code": 900901,
                    "message": "Invalid Credentials",
                    "description": "Access failure for API",
                }
            },
            "Access failure for API",
        ),
        (
            "angel",
            {
                "status": False,
                "message": "Invalid Token",
                "errorcode": "AG8001",
                "data": None,
            },
            "Invalid Token",
        ),
        (
            "mstock",
            {
                "status": False,
                "message": "Invalid Token",
                "errorcode": "AB1010",
                "data": None,
            },
            "Invalid Token",
        ),
        (
            "mstock",
            {
                "status": "false",
                "message": "Token expired",
                "data": None,
            },
            "Token expired",
        ),
        (
            "zerodha",
            {
                "status": "error",
                "message": "Incorrect `api_key` or `access_token`.",
                "error_type": "TokenException",
            },
            "Incorrect `api_key` or `access_token`.",
        ),
        (
            "upstox",
            {
                "status": "error",
                "errors": [{"errorCode": "UDAPI100050", "message": "Invalid token used"}],
            },
            "Invalid token used",
        ),
    ],
)
def test_book_services_report_broker_failures_as_errors(
    monkeypatch,
    service_mod,
    book_name,
    broker_name,
    payload,
    expected_message,
):
    ok, body, code = _stub_book_service(monkeypatch, service_mod, broker_name, book_name, payload)
    assert ok is False
    assert code == 500
    assert body == {"status": "error", "message": expected_message}


def test_kotak_not_ok_without_message_still_fails_closed(monkeypatch):
    ok, body, code = _stub_book_service(
        monkeypatch,
        orderbook_service,
        "kotak",
        "orderbook",
        {"stat": "Not_Ok", "stCode": 424},
    )
    assert ok is False
    assert code == 500
    assert body["status"] == "error"
    assert body["message"]


@pytest.mark.parametrize(
    "empty_payload",
    [
        {"stat": "Not_Ok", "stCode": 5203, "emsg": "No Data"},
        {"stat": "Not_Ok", "stCode": 5203, "errMsg": "No orders found"},
        {"stat": "Ok", "stCode": 200, "data": None},
    ],
)
def test_kotak_empty_orderbook_returns_empty_list_not_blank_row(monkeypatch, empty_payload):
    ok, body, code = _stub_book_service(
        monkeypatch,
        orderbook_service,
        "kotak",
        "orderbook",
        empty_payload,
    )
    assert ok is True
    assert code == 200
    assert body["status"] == "success"
    assert body["data"]["orders"] == []


@pytest.mark.parametrize(
    ("broker_name", "empty_payload"),
    [
        ("zerodha", {"status": "success", "data": None}),
        ("upstox", {"status": "success", "data": None}),
        ("angel", {"status": True, "message": "SUCCESS", "errorcode": "", "data": None}),
        ("mstock", {"status": True, "message": "SUCCESS", "data": None}),
    ],
)
def test_other_brokers_null_data_returns_empty_list_not_blank_row(
    monkeypatch,
    broker_name,
    empty_payload,
):
    ok, body, code = _stub_book_service(
        monkeypatch,
        orderbook_service,
        broker_name,
        "orderbook",
        empty_payload,
    )
    assert ok is True
    assert code == 200
    assert body["status"] == "success"
    assert body["data"]["orders"] == []


def test_mapping_functions_return_lists_for_empty_responses():
    assert kotak_od.map_order_data({"stat": "Not_Ok", "emsg": "No Data"}) == []
    assert kotak_od.map_order_data({"stat": "Ok", "data": None}) == []
    assert kotak_od.map_trade_data({"stat": "Not_Ok", "emsg": "No Data"}) == []
    assert kotak_od.map_trade_data({"stat": "Ok", "data": None}) == []
    assert kotak_od.map_portfolio_data({"stat": "Ok", "data": None}) == []
    assert zerodha_od.map_order_data({"status": "success", "data": None}) == []
    assert zerodha_od.map_position_data({"status": "success", "data": {"net": None}}) == []
    assert upstox_od.map_order_data({"status": "success", "data": None}) == []
    assert upstox_od.map_portfolio_data({"status": "success", "data": None}) == []

    for mod in (kotak_od, zerodha_od, upstox_od, angel_od, mstock_od):
        assert mod.transform_order_data({}) == []


def test_mstock_empty_or_invalid_json_returns_error_envelope(monkeypatch):
    monkeypatch.setenv("BROKER_API_SECRET", "test-secret")

    def _make_client(status_code: int, body: str) -> httpx.Client:
        transport = httpx.MockTransport(lambda _request: httpx.Response(status_code, text=body))
        return httpx.Client(transport=transport)

    monkeypatch.setattr(mstock_api, "get_httpx_client", lambda: _make_client(401, ""))
    empty_resp = mstock_api.get_order_book("tok")
    assert empty_resp["status"] == "error"
    assert "401" in empty_resp["message"]

    monkeypatch.setattr(
        mstock_api,
        "get_httpx_client",
        lambda: _make_client(502, "<html>Bad Gateway</html>"),
    )
    bad_json_resp = mstock_api.get_order_book("tok")
    assert bad_json_resp["status"] == "error"
    assert "502" in bad_json_resp["message"]


def test_broker_error_message_leaves_bare_list_and_success_alone():
    assert broker_error_message([], "fallback") is None
    assert broker_error_message([{"orderid": "1"}], "fallback") is None
    assert broker_error_message({"stat": "Ok", "data": []}, "fallback") is None
    assert broker_error_message({"status": True, "data": []}, "fallback") is None
    assert broker_error_message({"status": "success", "data": []}, "fallback") is None
    assert broker_error_message(None, "fallback") == "fallback"
