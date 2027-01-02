"""Regression tests for Kotak order book failure handling (#2937).

Kotak's order book endpoint does not always signal failures with
``stat == "Not_Ok"``: for example, an invalid session token returns
``{"stCode": 100010, "errMsg": "invalid session token", "stat": "invalid session token"}``,
and an empty order book returns ``stCode: 5203`` with ``stat: "Not_Ok"``.
``get_order_book`` must normalize ``stCode == 5203`` to an empty ``Ok`` book,
surface every other non-``Ok`` (or malformed) response as an error with the
real broker reason, and ``map_order_data`` must return ``[]`` for any
non-``Ok`` or missing-data payload.
"""

import pytest

import broker.kotak.api.order_api as order_api
import broker.kotak.mapping.order_data as order_data

_AUTH_TOKEN = "tok:::sid:::https://gw-napi.kotaksecurities.com:::key"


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

    assert order_api.get_order_book(_AUTH_TOKEN) == {
        "status": "error",
        "message": "Invalid Session",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"stCode": 5203, "errMsg": "No Data", "desc": "data not found", "stat": "Not_Ok"},
        {"stCode": "5203", "errMsg": "No Data", "stat": "not_ok"},
        {"stCode": " 5203 ", "stat": "error"},
    ],
)
def test_get_order_book_treats_stcode_5203_as_empty_book(monkeypatch, payload):
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: payload)

    result = order_api.get_order_book(_AUTH_TOKEN)

    assert result == {"stat": "Ok", "data": []}
    mapped = order_data.map_order_data(result)
    assert mapped == []
    assert order_data.transform_order_data(mapped) == []


@pytest.mark.parametrize(
    ("payload", "expected_message"),
    [
        (
            {
                "stCode": 100010,
                "errMsg": "invalid session token",
                "stat": "invalid session token",
            },
            "invalid session token",
        ),
        ({"stCode": 100010, "stat": "invalid session token"}, "invalid session token"),
        ({"stat": "Not_Ok", "errMsg": "Session expired"}, "Session expired"),
        ({"stat": "not_ok", "message": "Rate limit exceeded"}, "Rate limit exceeded"),
        ({"stat": "Not_Ok", "errMsg": "   ", "emsg": "Token expired"}, "Token expired"),
        ({"stat": "Not_Ok", "desc": "gateway timeout"}, "gateway timeout"),
        ({"emsg": "Unauthorized"}, "Unauthorized"),
        ({"stat": "Not_Ok", "errMsg": "No Data", "stCode": 5204}, "No Data"),
        ({"stat": "Not_Ok", "errMsg": "Other", "stCode": 52030}, "Other"),
        ({"stat": "Not_Ok"}, "Error fetching order data from Kotak"),
        ({}, "Error fetching order data from Kotak"),
        (None, "Invalid order book response from Kotak"),
        ([], "Invalid order book response from Kotak"),
    ],
)
def test_get_order_book_error_message_fallbacks(monkeypatch, payload, expected_message):
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: payload)

    assert order_api.get_order_book(_AUTH_TOKEN) == {
        "status": "error",
        "message": expected_message,
    }


@pytest.mark.parametrize("stat", ["Ok", "ok", " Ok "])
def test_get_order_book_passes_through_ok_response(monkeypatch, stat):
    ok_payload = {"stat": stat, "data": []}
    monkeypatch.setattr(order_api, "get_api_response", lambda endpoint, auth_token: ok_payload)

    assert order_api.get_order_book(_AUTH_TOKEN) is ok_payload


@pytest.mark.parametrize(
    "payload",
    [
        {"stat": "Not_Ok", "emsg": "Invalid Session"},
        {"stat": "not_ok", "emsg": "Invalid Session"},
        {"stCode": 100010, "errMsg": "invalid session token", "stat": "invalid session token"},
        {"emsg": "missing stat"},
        {"stat": "Ok", "data": None},
        {"stat": "Ok"},
        None,
        [],
    ],
)
def test_map_order_data_returns_empty_list_for_empty_or_invalid_payload(payload):
    mapped = order_data.map_order_data(payload)

    assert mapped == []
    assert order_data.transform_order_data(mapped) == []
