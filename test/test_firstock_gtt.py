"""Firstock OCO orders behind the GTT endpoints."""

from types import SimpleNamespace

import httpx
import pytest

import broker.firstock.api.gtt_api as gtt_api
import broker.firstock.mapping.gtt_data as gtt_data

ORDER = {
    "trigger_type": "OCO",
    "exchange": "NSE",
    "symbol": "VIKASECO",
    "action": "SELL",
    "product": "CNC",
    "quantity": 1,
    "pricetype": "LIMIT",
    "price": 0,
    "triggerprice_sl": 0.95,
    "stoploss": 0.94,
    "triggerprice_tg": 1.10,
    "target": 1.11,
}


class Reply:
    def __init__(self, body, status_code=200):
        self.body = body
        self.status_code = status_code

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def firstock(monkeypatch):
    """Records what is sent; set ``reply`` to choose the answer."""
    state = SimpleNamespace(sent=[], reply=Reply({"status": "success", "data": {"OCOid": "26"}}))

    def request(method, url, json, headers, timeout):
        state.sent.append((url.rsplit("/", 1)[1], json))
        if isinstance(state.reply, Exception):
            raise state.reply
        return state.reply

    monkeypatch.setenv("BROKER_API_KEY", "AB1234_API")
    monkeypatch.setattr(gtt_api, "get_httpx_client", lambda: SimpleNamespace(request=request))
    monkeypatch.setattr(gtt_data, "get_br_symbol", lambda symbol, exchange: f"{symbol}-EQ")
    monkeypatch.setattr(
        gtt_data, "get_symbol_info", lambda symbol, exchange: SimpleNamespace(tick_size=0.01)
    )
    return state


def test_place_sends_the_documented_body(firstock):
    response, _, trigger_id = gtt_api.place_gtt_order(dict(ORDER), "jkey")
    assert (response.status, trigger_id) == (200, "26")
    leg = {
        "transactionType": "S",
        "priceType": "LMT",
        "product": "C",
        "retention": "DAY",
        "quantity": "1",
    }
    assert firstock.sent == [
        (
            "placeOcoOrder",
            {
                "userId": "AB1234",
                "jKey": "jkey",
                "exchange": "NSE",
                "tradingSymbol": "VIKASECO-EQ",
                "validity": "GTT",
                "OrderParamsLeg1": {**leg, "triggerPrice": "0.95", "price": "0.94"},
                "OrderParamsLeg2": {**leg, "triggerPrice": "1.1", "targetPrice": "1.11"},
            },
        )
    ]


def test_modify_names_the_order_and_replaces_both_legs(firstock):
    reply, status = gtt_api.modify_gtt_order({**ORDER, "trigger_id": "26", "target": 1.2}, "jkey")
    assert (reply, status) == ({"status": "success", "trigger_id": "26"}, 200)
    endpoint, body = firstock.sent[0]
    assert (endpoint, body["OCOid"]) == ("modifyOcoOrder", "26")
    assert body["OrderParamsLeg2"]["targetPrice"] == "1.2"


def test_cancel_sends_the_order_id(firstock):
    assert gtt_api.cancel_gtt_order("26", "jkey") == (
        {"status": "success", "trigger_id": "26"},
        200,
    )
    assert firstock.sent == [
        ("cancelOcoOrder", {"userId": "AB1234", "jKey": "jkey", "OCOid": "26"})
    ]


def test_a_single_trigger_is_refused_before_anything_is_sent(firstock):
    response, reply, trigger_id = gtt_api.place_gtt_order(
        {**ORDER, "trigger_type": "SINGLE"}, "jkey"
    )
    assert (response.status, trigger_id, firstock.sent) == (400, None, [])
    assert "only OCO" in reply["message"]


def test_market_legs_become_limits_past_their_own_trigger(firstock):
    order = {**ORDER, "pricetype": "MARKET", "triggerprice_sl": 100, "triggerprice_tg": 200}
    gtt_api.place_gtt_order(order, "jkey")
    body = firstock.sent[0][1]
    assert 90 < float(body["OrderParamsLeg1"]["price"]) < 100
    assert 190 < float(body["OrderParamsLeg2"]["targetPrice"]) < 200


def test_a_market_oco_without_a_tick_size_is_refused(firstock, monkeypatch):
    monkeypatch.setattr(gtt_data, "get_symbol_info", lambda symbol, exchange: None)
    response, reply, _ = gtt_api.place_gtt_order({**ORDER, "pricetype": "MARKET"}, "jkey")
    assert (response.status, firstock.sent) == (400, [])
    assert "tick size" in reply["message"]


def test_an_unknown_symbol_is_refused(firstock, monkeypatch):
    monkeypatch.setattr(gtt_data, "get_br_symbol", lambda symbol, exchange: None)
    response, _, _ = gtt_api.place_gtt_order(dict(ORDER), "jkey")
    assert (response.status, firstock.sent) == (400, [])


def test_firstocks_reason_reaches_the_trader(firstock):
    message = "One leg trigger price must be above LTP and the other below LTP"
    firstock.reply = Reply(
        {"status": "failed", "error": {"field": "triggerPrice", "message": message}}, 400
    )
    response, reply, trigger_id = gtt_api.place_gtt_order(dict(ORDER), "jkey")
    assert (response.status, trigger_id) == (400, None)
    assert message in reply["message"]


def test_a_failure_sent_as_http_200_is_not_a_success(firstock):
    firstock.reply = Reply({"status": "failed", "error": {"message": "no"}}, 200)
    assert gtt_api.cancel_gtt_order("26", "jkey")[1] == 400


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ReadTimeout("slow"),
        Reply(ValueError("not JSON"), 200),
        Reply(["unexpected"], 200),
        Reply({"status": "failed", "error": {"message": "boom"}}, 500),
        Reply({"status": "success", "data": {}}, 200),
    ],
)
def test_an_unclear_answer_is_sent_once_and_says_to_check(firstock, answer):
    firstock.reply = answer
    response, reply, trigger_id = gtt_api.place_gtt_order(dict(ORDER), "jkey")
    assert (response.status, trigger_id, len(firstock.sent)) == (502, None, 1)
    assert "may or may not have been placed" in reply["message"]


def test_the_book_says_it_is_unavailable_rather_than_empty():
    reply, status = gtt_api.get_gtt_book("jkey", include_history=True)
    assert (reply["status"], status) == ("error", 501)
    assert "data" not in reply
