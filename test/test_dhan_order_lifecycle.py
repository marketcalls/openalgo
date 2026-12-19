"""Unit tests for Dhan order lifecycle: modify_order, cancel_order, cancel_all_orders_api."""

import json
from unittest.mock import Mock

import pytest

from broker.dhan.api import order_api


def _make_response(status_code: int, payload) -> Mock:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return Mock(status_code=status_code, text=text)


# ---------------------------------------------------------------------------
# modify_order
# ---------------------------------------------------------------------------


def test_modify_order_splits_broker_api_key_and_sends_client_id_header(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "1100123456:::real-api-key")
    put_mock = Mock(
        return_value=_make_response(200, {"orderId": "ORD-99", "orderStatus": "PENDING"})
    )
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(put=put_mock))

    request = {
        "apikey": "openalgo-user-key",
        "orderid": "ORD-99",
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "action": "BUY",
        "pricetype": "LIMIT",
        "quantity": "10",
        "price": "2500.5",
    }
    response, status = order_api.modify_order(request, "dhan-access-token")

    assert status == 200
    assert response == {"status": "success", "orderid": "ORD-99"}
    assert request["apikey"] == "openalgo-user-key"

    put_mock.assert_called_once()
    url = put_mock.call_args.args[0]
    headers = put_mock.call_args.kwargs["headers"]
    body = json.loads(put_mock.call_args.kwargs["content"])

    assert url.endswith("/v2/orders/ORD-99")
    assert headers["client-id"] == "1100123456"
    assert headers["access-token"] == "dhan-access-token"
    assert body["dhanClientId"] == "1100123456"
    assert ":::" not in body["dhanClientId"]


def test_modify_order_falls_back_to_db_client_id_when_no_separator(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "plain-broker-key")
    monkeypatch.setattr(order_api, "verify_api_key", lambda k: "user-1" if k == "oa-key" else None)
    monkeypatch.setattr(order_api, "get_user_id", lambda u: "1100999888" if u == "user-1" else None)
    put_mock = Mock(
        return_value=_make_response(202, {"orderId": "ORD-100", "orderStatus": "TRANSIT"})
    )
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(put=put_mock))

    response, status = order_api.modify_order(
        {
            "apikey": "oa-key",
            "orderid": "ORD-100",
            "symbol": "SBIN",
            "exchange": "NSE",
            "action": "SELL",
            "pricetype": "LIMIT",
            "quantity": "5",
            "price": "800",
        },
        "dhan-access-token",
    )

    assert status == 200
    assert response == {"status": "success", "orderid": "ORD-100"}
    headers = put_mock.call_args.kwargs["headers"]
    body = json.loads(put_mock.call_args.kwargs["content"])
    assert headers["client-id"] == "1100999888"
    assert body["dhanClientId"] == "1100999888"


@pytest.mark.parametrize(
    "http_status,payload,expected_status,expected_msg",
    [
        (
            400,
            {
                "errorType": "Order_Error",
                "errorCode": "DH-906",
                "errorMessage": "Trigger Price should be greater than Price",
            },
            400,
            "Trigger Price should be greater than Price",
        ),
        (
            500,
            {
                "internalErrorCode": "RS-9005",
                "internalErrorMessage": "Order already traded",
            },
            500,
            "Order already traded",
        ),
        (
            200,
            {
                "errorType": "Order_Error",
                "errorCode": "DH-905",
                "errorMessage": "Order cannot be modified",
            },
            400,
            "Order cannot be modified",
        ),
        (
            200,
            {},
            400,
            "Failed to modify order",
        ),
        (
            502,
            "<html>502 Bad Gateway</html>",
            502,
            "Invalid JSON response from broker",
        ),
    ],
)
def test_modify_order_returns_non_200_error_without_keyerror(
    monkeypatch, http_status, payload, expected_status, expected_msg
):
    monkeypatch.setenv("BROKER_API_KEY", "1100123456:::real-api-key")
    put_mock = Mock(return_value=_make_response(http_status, payload))
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(put=put_mock))

    response, status = order_api.modify_order(
        {
            "apikey": "oa-key",
            "orderid": "ORD-ERR",
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "action": "BUY",
            "pricetype": "LIMIT",
            "quantity": "1",
            "price": "100",
        },
        "dhan-access-token",
    )

    assert status == expected_status
    assert response["status"] == "error"
    assert response["message"] == expected_msg


def test_modify_order_debug_logs_never_leak_access_token(monkeypatch, caplog):
    secret = "SECRET-DHAN-MODIFY-TOKEN"
    monkeypatch.setenv("BROKER_API_KEY", "1100123456:::real-api-key")
    put_mock = Mock(return_value=_make_response(200, {"orderId": "ORD-1"}))
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(put=put_mock))

    with caplog.at_level("DEBUG"):
        response, status = order_api.modify_order(
            {
                "apikey": "oa-key",
                "orderid": "ORD-1",
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "action": "BUY",
                "pricetype": "LIMIT",
                "quantity": "1",
                "price": "100",
            },
            secret,
        )

    assert status == 200
    assert response["orderid"] == "ORD-1"
    assert secret not in caplog.text


# ---------------------------------------------------------------------------
# cancel_order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("http_status", [200, 202])
def test_cancel_order_succeeds_on_200_or_202_cancelled_payload(monkeypatch, http_status):
    delete_mock = Mock(
        return_value=_make_response(http_status, {"orderId": "ORD-42", "orderStatus": "CANCELLED"})
    )
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(delete=delete_mock))

    response, status = order_api.cancel_order("ORD-42", "dhan-access-token")

    assert status == 200
    assert response == {"status": "success", "orderid": "ORD-42"}


@pytest.mark.parametrize(
    "http_status,payload,expected_status,expected_msg",
    [
        (
            400,
            {
                "errorType": "Order_Error",
                "errorCode": "DH-906",
                "errorMessage": "Order already executed",
            },
            400,
            "Order already executed",
        ),
        (
            500,
            {
                "errorType": "Internal_Error",
                "errorCode": "DH-900",
                "errorMessage": "Internal server error",
            },
            500,
            "Internal server error",
        ),
        (
            200,
            {
                "errorType": "Order_Error",
                "errorCode": "DH-905",
                "errorMessage": "Invalid orderId",
            },
            400,
            "Invalid orderId",
        ),
        (
            200,
            {"status": "failed", "data": {"808": "Authentication Failed"}},
            400,
            "Authentication Failed",
        ),
        (
            200,
            {"orderId": "ORD-42", "orderStatus": "REJECTED", "errorMessage": "Cannot cancel"},
            400,
            "Cannot cancel",
        ),
        (
            200,
            {},
            400,
            "Failed to cancel order",
        ),
        (
            503,
            "Service Unavailable",
            503,
            "Invalid JSON response from broker",
        ),
    ],
)
def test_cancel_order_rejects_error_payloads_with_non_200(
    monkeypatch, http_status, payload, expected_status, expected_msg
):
    delete_mock = Mock(return_value=_make_response(http_status, payload))
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: Mock(delete=delete_mock))

    response, status = order_api.cancel_order("ORD-42", "dhan-access-token")

    assert status == expected_status
    assert response["status"] == "error"
    assert response["message"] == expected_msg


# ---------------------------------------------------------------------------
# cancel_all_orders_api
# ---------------------------------------------------------------------------


def test_cancel_all_orders_cancels_pending_and_transit_and_tracks_failures(monkeypatch):
    order_book = [
        {"orderId": "ORD-PENDING", "orderStatus": "PENDING"},
        {"orderId": "ORD-TRANSIT", "orderStatus": "TRANSIT"},
        {"orderId": "ORD-PART", "orderStatus": "PART_TRADED"},
        {"orderId": "ORD-TRADED", "orderStatus": "TRADED"},
        {"orderId": "ORD-CANCELLED", "orderStatus": "CANCELLED"},
        {"orderId": "ORD-REJECTED", "orderStatus": "REJECTED"},
    ]
    monkeypatch.setattr(order_api, "get_order_book", lambda _auth: order_book)

    def fake_cancel(orderid, _auth):
        if orderid == "ORD-PART":
            return {"status": "error", "message": "already filled"}, 400
        return {"status": "success", "orderid": orderid}, 200

    monkeypatch.setattr(order_api, "cancel_order", fake_cancel)

    canceled, failed = order_api.cancel_all_orders_api({}, "dhan-access-token")

    assert canceled == ["ORD-PENDING", "ORD-TRANSIT"]
    assert failed == ["ORD-PART"]


def test_cancel_all_orders_returns_empty_lists_for_empty_orderbook(monkeypatch):
    monkeypatch.setattr(order_api, "get_order_book", lambda _auth: [])
    cancel_mock = Mock()
    monkeypatch.setattr(order_api, "cancel_order", cancel_mock)

    canceled, failed = order_api.cancel_all_orders_api({}, "dhan-access-token")

    assert canceled == []
    assert failed == []
    cancel_mock.assert_not_called()


@pytest.mark.parametrize(
    "bad_envelope,expected_fragment",
    [
        (None, "Failed to retrieve Dhan order book"),
        ({"errorType": "ConnectionError", "errorMessage": "timeout"}, "timeout"),
        ({"status": "failed", "data": {"808": "Token expired"}}, "Token expired"),
    ],
)
def test_cancel_all_orders_raises_when_orderbook_cannot_be_read(
    monkeypatch, bad_envelope, expected_fragment
):
    monkeypatch.setattr(order_api, "get_order_book", lambda _auth: bad_envelope)
    cancel_mock = Mock()
    monkeypatch.setattr(order_api, "cancel_order", cancel_mock)

    with pytest.raises(RuntimeError, match=expected_fragment):
        order_api.cancel_all_orders_api({}, "dhan-access-token")

    cancel_mock.assert_not_called()
