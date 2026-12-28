"""Check the actual GTT payloads without contacting a broker."""

import json
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs

import pytest


@pytest.mark.parametrize("broker", ["zerodha", "angel", "fyers"])
@pytest.mark.parametrize("operation", ["place", "modify"])
@pytest.mark.parametrize(("action", "trigger"), [("SELL", 90), ("BUY", 110)])
def test_market_limit_follows_single_trigger(monkeypatch, broker, operation, action, trigger):
    api = import_module(f"broker.{broker}.api.gtt_api")
    mapping = import_module(f"broker.{broker}.mapping.gtt_data")
    bfo = broker == "fyers"
    info = SimpleNamespace(tick_size=0.05, instrumenttype="CE" if bfo else "EQ")
    monkeypatch.setattr(api, "get_symbol_info", lambda *_: info)
    monkeypatch.setattr(mapping, "get_br_symbol", lambda symbol, exchange: symbol)
    data = {
        "symbol": "SENSEX25DEC2685000CE" if bfo else "SBIN",
        "exchange": "BFO" if bfo else "NSE",
        "product": "NRML" if bfo else "CNC",
        "quantity": 1,
        "action": action,
        "trigger_type": "SINGLE",
        "pricetype": "MARKET",
        "trigger_price" if operation == "place" else "triggerprice_sl": trigger,
    }
    if broker == "zerodha" or operation == "place":
        data["last_price"] = 100
    if operation == "modify":
        data["trigger_id"] = "123"

    response = Mock(status_code=200, text="ok")
    send = Mock(return_value=response)
    if broker == "zerodha":
        response.json.return_value = {"status": "success", "data": {"trigger_id": 123}}
        client = SimpleNamespace(post=send, put=send)
        monkeypatch.setattr(api, "get_httpx_client", lambda: client)
    elif broker == "angel":
        monkeypatch.setattr(api, "_resolve_token", lambda _: "42")
        send.return_value = {"status": True, "data": {"id": "123"}}
        monkeypatch.setattr(api, "_gtt_request", send)
    else:
        response.json.return_value = {"s": "ok", "id": "123"}
        monkeypatch.setattr(api, "_request", send)

    getattr(api, f"{operation}_gtt_order")(data, "mock")
    send.assert_called_once()
    if broker == "zerodha":
        form = parse_qs(send.call_args.kwargs["content"])
        condition = json.loads(form["condition"][0])
        assert condition["last_price"] == 100
        assert condition["trigger_values"] == [trigger]
        price = json.loads(form["orders"][0])[0]["price"]
    elif broker == "angel":
        rule = send.call_args.args[2]
        assert float(rule["triggerprice"]) == trigger
        price = float(rule["price"])
    else:
        leg = send.call_args.args[3]["orderInfo"]["leg1"]
        assert leg["type"] == 1 and leg["triggerPrice"] == trigger
        price = leg["price"]

    # The trigger also selects the protection slab. A price of 90 is in
    # a different slab from the last traded price of 100.
    expected = {"SELL": 87.30, "BUY": 112.20} if bfo else {"SELL": 88.20, "BUY": 111.10}
    assert price == expected[action]
