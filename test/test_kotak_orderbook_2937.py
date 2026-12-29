"""Regression tests for Kotak order book failure handling (#2937).

When Kotak returns ``{"stat": "Not_Ok", ...}`` (for example on an expired
session), OpenAlgo must surface ``{"status": "error", "message": ...}``
instead of returning ``status: "success"`` with a single blank order row.
``map_order_data`` must also return ``[]`` (not ``{}``) when no rows are
present so ``transform_order_data`` never fabricates a blank order dict.
"""

import pytest

import broker.kotak.api.order_api as order_api
import broker.kotak.mapping.order_data as order_data


def test_get_order_book_surfaces_not_ok_as_error(monkeypatch):
    monkeypatch.setattr(
        order_api,
        "get_api_response",
        lambda endpoint, auth_token: {
            "stat": "Not_Ok",
            "emsg": "Invalid Session",
            "stCode": 1009,
        },
    )

    result = order_api.get_order_book("tok:::sid:::https://gw-napi.kotaksecurities.com:::key")

    assert result == {"status": "error", "message": "Invalid Session"}


@pytest.mark.parametrize(
    "payload",
    [
        {"stCode": 5203, "errMsg": "No Data", "desc": "data not found", "stat": "Not_Ok"},
        {"stCode": "5203", "errMsg": "No Data", "stat": "not_ok"},
    ],
)
def test_get_order_book_treats_stcode_5203_as_empty_book(monkeypatch, payload):
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: payload)

    result = order_api.get_order_book("tok:::sid:::https://gw-napi.kotaksecurities.com:::key")

    assert result == {"stat": "Ok", "data": []}
    mapped = order_data.map_order_data(result)
    assert mapped == []
    assert order_data.transform_order_data(mapped) == []


@pytest.mark.parametrize(
    ("payload", "expected_message"),
    [
        ({"stat": "Not_Ok", "errMsg": "Session expired"}, "Session expired"),
        ({"stat": "not_ok", "message": "Rate limit exceeded"}, "Rate limit exceeded"),
        ({"stat": "Not_Ok", "errMsg": "No Data", "stCode": 5204}, "No Data"),
        ({"stat": "Not_Ok"}, "Error fetching order data from Kotak"),
    ],
)
def test_get_order_book_error_message_fallbacks(monkeypatch, payload, expected_message):
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: payload)

    result = order_api.get_order_book("tok:::sid:::https://gw-napi.kotaksecurities.com:::key")

    assert result == {"status": "error", "message": expected_message}


def test_get_order_book_passes_through_ok_response(monkeypatch):
    ok_payload = {"stat": "Ok", "data": []}
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: ok_payload)

    assert (
        order_api.get_order_book("tok:::sid:::https://gw-napi.kotaksecurities.com:::key")
        is ok_payload
    )


def test_map_order_data_returns_empty_list_on_not_ok():
    mapped = order_data.map_order_data({"stat": "Not_Ok", "emsg": "Invalid Session"})

    assert mapped == []
    assert order_data.transform_order_data(mapped) == []


def test_map_order_data_returns_empty_list_on_null_data():
    mapped = order_data.map_order_data({"stat": "Ok", "data": None})

    assert mapped == []
    assert order_data.transform_order_data(mapped) == []
