"""A Zerodha modify to MARKET or SL-M carries Kite's market protection.

Kite refuses a MARKET or SL-M order sent through the API without
``market_protection`` ("Market orders without market protection are not
allowed via API"). New orders already send ``-1`` (Kite's automatic
protection); the modify PUT did not, so changing a pending order to MARKET or
SL-M was refused. LIMIT and SL orders must not carry the field at all.
"""

import urllib.parse
from types import SimpleNamespace

import pytest

import broker.zerodha.api.order_api as order_api
from broker.zerodha.mapping.transform_data import transform_modify_order_data

KITE_REFUSAL = "Market orders without market protection are not allowed via API"


@pytest.fixture(autouse=True)
def _no_master_contract(monkeypatch):
    monkeypatch.setattr(
        "broker.zerodha.mapping.mcx_contract_size._master_contract_lot_size",
        lambda s, e: None,
    )


@pytest.fixture
def kite(monkeypatch):
    """Stub Kite's PUT; record what reached the transport."""
    calls = []
    reply = {
        "status_code": 200,
        "body": {"status": "success", "data": {"order_id": "1"}},
    }

    def put(url, headers, content):
        calls.append({"url": url, "headers": headers, "content": content})
        return SimpleNamespace(status_code=reply["status_code"], json=lambda: reply["body"])

    monkeypatch.setattr(order_api, "get_httpx_client", lambda: SimpleNamespace(put=put))
    return SimpleNamespace(calls=calls, reply=reply)


def _modify(pricetype, **over):
    data = {
        "orderid": "250101000123456",
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "BUY",
        "product": "MIS",
        "pricetype": pricetype,
        "quantity": "10",
        "price": "0",
        "trigger_price": "0",
        "disclosed_quantity": "0",
    }
    data.update(over)
    return data


def _sent_body(kite):
    assert len(kite.calls) == 1
    return urllib.parse.parse_qs(kite.calls[0]["content"])


def test_modify_to_market_sends_market_protection(kite):
    result = order_api.modify_order(_modify("MARKET"), "token")

    body = _sent_body(kite)
    assert body["market_protection"] == ["-1"]
    assert body["order_type"] == ["MARKET"]
    assert kite.calls[0]["url"].endswith("/orders/regular/250101000123456")
    assert result == ({"status": "success", "orderid": "1"}, 200)


def test_modify_to_slm_sends_market_protection_and_trigger(kite):
    order_api.modify_order(_modify("SL-M", trigger_price="101.5"), "token")

    body = _sent_body(kite)
    assert body["market_protection"] == ["-1"]
    assert body["order_type"] == ["SL-M"]
    assert body["trigger_price"] == ["101.5"]


def test_slm_order_modified_as_slm_still_sends_market_protection(kite):
    """Moving the trigger of an SL-M order keeps it SL-M, so Kite still asks."""
    order_api.modify_order(_modify("SL-M", trigger_price="99.0", quantity="20"), "token")

    body = _sent_body(kite)
    assert body["market_protection"] == ["-1"]
    assert body["quantity"] == ["20"]


@pytest.mark.parametrize(
    "pricetype,over",
    [
        ("LIMIT", {"price": "100.5"}),
        ("SL", {"price": "100.5", "trigger_price": "100.0"}),
    ],
)
def test_limit_and_sl_modify_send_no_market_protection(kite, pricetype, over):
    order_api.modify_order(_modify(pricetype, **over), "token")

    body = _sent_body(kite)
    assert "market_protection" not in body
    assert body["order_type"] == [pricetype]


@pytest.mark.parametrize(
    "pricetype,expected",
    [
        ("MARKET", "-1"),
        ("SL-M", "-1"),
        ("LIMIT", None),
        ("SL", None),
    ],
)
def test_transform_adds_market_protection_only_for_market_types(pricetype, expected):
    out = transform_modify_order_data(_modify(pricetype, price="100", trigger_price="99"))

    assert out["order_type"] == pricetype
    assert out.get("market_protection") == expected
    if expected is None:
        assert "market_protection" not in out


def test_kite_refusal_is_returned_as_an_error(kite):
    kite.reply["status_code"] = 400
    kite.reply["body"] = {
        "status": "error",
        "message": KITE_REFUSAL,
        "error_type": "InputException",
    }

    result = order_api.modify_order(_modify("MARKET"), "token")

    assert result == ({"status": "error", "message": KITE_REFUSAL}, 400)
