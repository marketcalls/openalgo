"""TradeSmart rejections reach the caller as failures, not as a placed order or a zero margin.

- Noren answers a rejected order (invalid input, the per-second order cap)
  with HTTP 200 and stat Not_Ok. The place-order service keys off res.status,
  so the rejection was reported as placed with orderid None and an
  OrderPlacedEvent was published.
- GetOrderMargin answering Ok with a missing, empty or non-numeric margin was
  reported as a successful 0 required margin.

The broker calls are replaced; nothing reaches the network.
"""

from types import SimpleNamespace

import pytest

import restx_api  # noqa: F401 - imported first, as the app does, to settle its import cycle
import services.place_order_service as place_order_service
from broker.tradesmart.api import margin_api, order_api
from broker.tradesmart.mapping.margin_data import parse_order_margin

ORDER = {
    "apikey": "api-key",
    "strategy": "test",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "LIMIT",
    "product": "MIS",
    "price": "800",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}


def _noren_reply(body, status_code=200):
    return SimpleNamespace(status_code=status_code, json=lambda: dict(body))


@pytest.fixture
def place_with_reply(monkeypatch):
    monkeypatch.setattr(order_api, "get_token", lambda symbol, exchange: "3045")
    monkeypatch.setattr(order_api, "resolve_uid", lambda auth=None: "CLIENT")
    monkeypatch.setattr(
        order_api, "transform_data", lambda data, token, **kwargs: {"tsym": "SBIN-EQ"}
    )

    def place(body):
        monkeypatch.setattr(order_api, "post", lambda endpoint, payload, auth: _noren_reply(body))
        return order_api.place_order_api(dict(ORDER), "token")

    return place


def test_a_not_ok_reply_with_http_200_is_a_rejection(place_with_reply):
    res, response_data, orderid = place_with_reply(
        {"stat": "Not_Ok", "emsg": "Session Expired :  Invalid Session Key"}
    )

    assert orderid is None
    assert res.status != 200
    assert response_data["message"] == "Session Expired :  Invalid Session Key"


def test_an_ok_reply_is_still_a_placed_order(place_with_reply):
    res, _response_data, orderid = place_with_reply({"stat": "Ok", "norenordno": "24120700001"})

    assert res.status == 200
    assert orderid == "24120700001"


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(type(event).__name__)


def test_the_service_reports_the_rejection_and_publishes_no_placed_event(
    place_with_reply, monkeypatch
):
    bus = Bus()
    monkeypatch.setattr(place_order_service, "bus", bus)
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(
        order_api,
        "post",
        lambda endpoint, payload, auth: _noren_reply({"stat": "Not_Ok", "emsg": "RMS: Blocked"}),
    )

    success, response, status = place_order_service.place_order_with_auth(
        dict(ORDER), "token", "tradesmart", dict(ORDER)
    )

    assert success is False
    assert status != 200
    assert response == {"status": "error", "message": "RMS: Blocked"}
    assert "OrderPlacedEvent" not in bus.events


@pytest.mark.parametrize(
    "reply",
    [
        {"stat": "Ok"},
        {"stat": "Ok", "ordermargin": ""},
        {"stat": "Ok", "ordermargin": "", "marginused": ""},
        {"stat": "Ok", "ordermargin": "n/a"},
        {"stat": "Ok", "marginused": "--"},
    ],
)
def test_an_ok_margin_reply_without_a_number_is_not_a_zero_margin(reply):
    assert parse_order_margin(reply) is None


@pytest.mark.parametrize(
    ("reply", "margin"),
    [
        ({"stat": "Ok", "ordermargin": "12345.50"}, 12345.5),
        ({"stat": "Ok", "ordermargin": "0.00"}, 0.0),
        ({"stat": "Ok", "marginused": "250"}, 250.0),
    ],
)
def test_a_numeric_margin_is_read(reply, margin):
    assert parse_order_margin(reply) == margin


def test_margin_api_reports_an_ok_reply_without_a_margin_as_an_error(monkeypatch):
    monkeypatch.setattr(margin_api, "resolve_uid", lambda auth=None: "CLIENT")
    monkeypatch.setattr(
        margin_api, "build_order_margin_payload", lambda position, uid="": {"uid": uid}
    )
    monkeypatch.setattr(
        margin_api, "post", lambda endpoint, payload, auth: _noren_reply({"stat": "Ok"})
    )

    response, data = margin_api.calculate_margin_api([dict(ORDER)], "token")

    assert response.status != 200
    assert data["status"] == "error"
