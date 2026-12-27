"""Exercise live-mode service decisions using only a fake broker and event bus."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import restx_api  # noqa: F401, I001
from events import OrderFailedEvent, OrderPlacedEvent
from services import basket_order_service, place_order_service, split_order_service


@pytest.mark.parametrize("route", ["single", "basket", "split"])
@pytest.mark.parametrize(
    "http, body, order_id, expected, reason",
    [
        (200, {"stat": "Not_Ok", "message": "No funds"}, None, 400, "No funds"),
        (200, {"stat": "Not_Ok", "emsg": "Invalid lot"}, "", 400, "Invalid lot"),
        (200, {"status": "error", "error": "Closed"}, None, 400, "Closed"),
        (200, {"status": "success", "message": "Accepted"}, None, 502, "Check the order book"),
        (200, {}, "  ", 502, "Check the order book"),
        (None, None, None, 502, "Check the order book"),
        (200, {"status": False, "message": "Rejected"}, "123", 400, "Rejected"),
        (200, {"status": "success"}, 123, 200, None),
        (200, {"stat": "Ok", "emsg": "Accepted"}, None, 502, "Check the order book"),
        (403, {"message": "Denied"}, None, 403, "Denied"),
        (200, {"stat": "Ok"}, "123", 200, None),
    ],
)
def test_order_reply(monkeypatch, route, http, body, order_id, expected, reason):
    response = SimpleNamespace(status=http) if http else None
    submit = Mock(return_value=(response, body, order_id))
    broker = SimpleNamespace(place_order_api=submit)
    publish = Mock()
    monkeypatch.setattr(place_order_service.bus, "publish", publish)
    order = {
        "symbol": "DEMO",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": "1",
        "product": "MIS",
        "pricetype": "MARKET",
    }
    if route == "single":
        monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(place_order_service, "import_broker_module", lambda _: broker)
        ok, result, status = place_order_service.place_order_with_auth(
            order, "token", "fake", {"apikey": "fake", **order}
        )
        assert status == expected
        assert ok == (reason is None)
        publish.assert_called_once()
        assert isinstance(publish.call_args.args[0], OrderPlacedEvent if ok else OrderFailedEvent)
    else:
        service = basket_order_service if route == "basket" else split_order_service
        result = service.place_single_order(order, broker, "token", 1, 1)
        publish.assert_not_called()
    submit.assert_called_once()
    if reason is None:
        assert result["status"] == "success"
        assert result["orderid"] == order_id
    else:
        assert result["status"] == "error"
        assert reason in result["message"]
        assert "orderid" not in result
