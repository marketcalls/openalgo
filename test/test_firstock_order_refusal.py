"""An order Firstock refuses reaches the trader with Firstock's own reason."""

from types import SimpleNamespace
from typing import Any

import pytest

import broker.firstock.api.order_api as order_api

ORDER = {"symbol": "NHPC", "exchange": "NSE", "action": "BUY", "quantity": "1"}


def _place(monkeypatch, http_status: int, reply: dict[str, Any]):
    response = SimpleNamespace(status_code=http_status, json=lambda: reply)
    client = SimpleNamespace(request=lambda *_, **__: response)
    monkeypatch.setenv("BROKER_API_KEY", "AB1234_API")
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: client)
    monkeypatch.setattr(order_api, "get_token", lambda *_: "1")
    monkeypatch.setattr(order_api, "transform_data", lambda *_: {"quantity": "1"})
    return order_api.place_order_api(ORDER, "jkey")


@pytest.mark.parametrize(("http_status", "shown"), [(403, 403), (400, 400), (200, 400)])
def test_a_refused_order_carries_the_reason_and_is_never_a_success(monkeypatch, http_status, shown):
    reply = {"status": "failed", "error": {"field": "ip", "message": "IP address not allowed"}}
    response, data, orderid = _place(monkeypatch, http_status, reply)
    assert (response.status, data["message"], orderid) == (shown, "IP address not allowed", None)


def test_an_accepted_order_returns_its_number(monkeypatch):
    reply = {"status": "success", "message": "Order placed", "data": {"orderNumber": "77"}}
    response, data, orderid = _place(monkeypatch, 200, reply)
    assert (response.status, data["message"], orderid) == (200, "Order placed", "77")
