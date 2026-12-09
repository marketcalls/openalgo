"""An order a broker plugin cannot map is refused with the reason, and nothing is sent.

A plugin that did not recognise an order type sent the order as MARKET, so a
stop-loss filled at once with its trigger dropped (#2389, #689). Now the plugin
refuses, and every order service answers 400 with a sentence naming the broker
and the field. Many plugins catch every exception and return a generic error,
so the services also read the refusal the plugin recorded.
"""

from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

# Imported first: place_order_service imports restx_api, whose __init__ imports
# options_multiorder_service, which imports place_order_service back.
import restx_api  # noqa: F401, I001
from utils.order_fields import OrderField, map_or_refuse

ORDER = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "SELL",
    "pricetype": "SL-M",
    "product": "MIS",
    "quantity": "10",
    "price": "0",
    "trigger_price": "790",
}
# A broker without SL-M orders.
ORDER_TYPES = {"MARKET": "MKT", "LIMIT": "L", "SL": "SL"}
REFUSAL = (
    "Zerodha does not support the order type SL-M for this order, so nothing "
    "was sent. Use MARKET, LIMIT or SL."
)


def _transform(data):
    return {"order_type": map_or_refuse(ORDER_TYPES, data["pricetype"], OrderField.PRICE_TYPE)}


class FakeBroker:
    """A plugin whose transform refuses; ``catches`` swallows it as many plugins do."""

    def __init__(self, catches):
        self.catches = catches
        self.sent = []

    def _send(self, data):
        try:
            payload = _transform(data)
        except Exception as e:  # noqa: BLE001
            if not self.catches:
                raise
            return {"status": "error", "message": f"General error: {e}"}
        self.sent.append(payload)
        return {"status": "success", "orderid": "1", "trigger_id": "1"}

    def place_order_api(self, data, auth):
        body = self._send(data)
        ok = body["status"] == "success"
        return SimpleNamespace(status=200 if ok else 500), body, body.get("orderid")

    place_smartorder_api = place_order_api

    def modify_order(self, data, auth):
        body = self._send(data)
        return body, 200 if body["status"] == "success" else 500

    def place_gtt_order(self, data, auth):
        body = self._send(data)
        ok = body["status"] == "success"
        return SimpleNamespace(status=200 if ok else 500), body, body.get("trigger_id")

    modify_gtt_order = modify_order


@pytest.fixture(params=[False, True], ids=["plugin_raises", "plugin_catches"])
def broker(request):
    return FakeBroker(catches=request.param)


def _serving(service, broker, importer="import_broker_module"):
    return (
        patch.object(service, "get_analyze_mode", return_value=False),
        patch.object(service, importer, return_value=broker),
        patch.object(service.bus, "publish"),
    )


def test_place_order_is_refused(broker):
    from services import place_order_service as svc

    analyze, module, publish = _serving(svc, broker)
    with analyze, module, publish as published:
        result = svc.place_order_with_auth(
            dict(ORDER), "token", "zerodha", {"apikey": "k", **ORDER}
        )

    assert result == (False, {"status": "error", "message": REFUSAL}, 400)
    assert broker.sent == []
    assert published.call_args.args[0].error_message == REFUSAL


def test_smart_order_is_refused(broker):
    from services import place_smart_order_service as svc

    order = {**ORDER, "apikey": "k", "strategy": "s", "position_size": "0"}
    analyze, module, publish = _serving(svc, broker)
    with analyze, module, publish:
        result = svc.place_smart_order_with_auth(order, "token", "zerodha", dict(order))

    assert result == (False, {"status": "error", "message": REFUSAL}, 400)
    assert broker.sent == []


def test_modify_order_is_refused(broker):
    from services import modify_order_service as svc

    order = {**ORDER, "orderid": "1"}
    analyze, module, publish = _serving(svc, broker)
    with analyze, module, publish:
        result = svc.modify_order_with_auth(order, "token", "zerodha", {"apikey": "k", **order})

    assert result == (False, {"status": "error", "message": REFUSAL}, 400)
    assert broker.sent == []


def test_basket_and_split_legs_are_refused(broker):
    from services import basket_order_service, split_order_service

    leg = basket_order_service.place_single_order(dict(ORDER), broker, "token", 1, 0, "zerodha")
    assert (leg["status"], leg["message"]) == ("error", REFUSAL)

    leg = split_order_service.place_single_order(dict(ORDER), broker, "token", 1, 1, "zerodha")
    assert (leg["status"], leg["message"]) == ("error", REFUSAL)
    assert broker.sent == []


def test_gtt_place_and_modify_are_refused(broker):
    from services import modify_gtt_order_service, place_gtt_order_service

    order = {**ORDER, "trigger_type": "SINGLE", "trigger_id": "1"}
    for svc, call in (
        (place_gtt_order_service, "place_gtt_order_with_auth"),
        (modify_gtt_order_service, "modify_gtt_order_with_auth"),
    ):
        analyze, module, publish = _serving(svc, broker, "import_broker_gtt_module")
        with analyze, module, publish:
            result = getattr(svc, call)(dict(order), "token", "zerodha", {"apikey": "k", **order})
        assert result == (False, {"status": "error", "message": REFUSAL}, 400), call
    assert broker.sent == []


def test_a_known_order_type_still_goes_out(broker):
    from services import place_order_service as svc

    order = {**ORDER, "pricetype": "SL"}
    analyze, module, publish = _serving(svc, broker)
    with analyze, module, publish:
        ok, body, status = svc.place_order_with_auth(order, "token", "zerodha", dict(order))

    assert (ok, status) == (True, 200)
    assert broker.sent == [{"order_type": "SL"}]


# --- real plugins ---------------------------------------------------------------


class RecordingClient:
    def __init__(self):
        self.sent = []

    def _answer(self, method, url, **kwargs):
        self.sent.append((method, url))
        return httpx.Response(
            200,
            json={"status": "success", "data": {"order_id": "1"}},
            request=httpx.Request(method, url),
        )

    def post(self, url, **kwargs):
        return self._answer("POST", url, **kwargs)

    def request(self, method, url, **kwargs):
        return self._answer(method, url, **kwargs)


def _place_through(broker_name, patches):
    from services import place_order_service as svc

    client = RecordingClient()
    with (
        patch.object(svc, "get_analyze_mode", return_value=False),
        patch.object(svc.bus, "publish"),
        patch(f"broker.{broker_name}.api.order_api.get_httpx_client", return_value=client),
    ):
        for target, value in patches.items():
            patch(target, return_value=value).start()
        try:
            order = {**ORDER, "pricetype": "STOPLOSS"}
            result = svc.place_order_with_auth(order, "token", broker_name, dict(order))
        finally:
            patch.stopall()
    return result, client.sent


def test_zerodha_refuses_instead_of_sending():
    (ok, body, status), sent = _place_through(
        "zerodha", {"broker.zerodha.mapping.transform_data.get_br_symbol": "SBIN"}
    )
    assert sent == []
    assert (ok, status) == (False, 400)
    assert body["message"] == (
        "Zerodha does not support the order type STOPLOSS for this order, so nothing "
        "was sent. Use MARKET, LIMIT, SL or SL-M."
    )


def test_alice_blue_refuses_instead_of_sending_a_market_order():
    (ok, body, status), sent = _place_through(
        "aliceblue",
        {
            "broker.aliceblue.mapping.transform_data.get_br_symbol": "SBIN-EQ",
            "broker.aliceblue.mapping.transform_data.get_token": "3045",
        },
    )
    assert sent == [], "the order went out, as a market order"
    assert (ok, status) == (False, 400)
    assert body["message"].startswith("Alice Blue does not support the order type STOPLOSS")
