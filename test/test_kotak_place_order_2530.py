"""Kotak place_order_api never returns None as its response (#2530).

On 30 Nov 2026 a Kotak order was filled while /api/v1/placeorder answered HTTP
500 with no order id: the HTTP/2 connection was terminated before Kotak's reply
arrived, place_order_api caught the error and returned ``(None, data, None)``,
and place_order_service crashed on ``res.status``. An order Kotak's payload
builder refuses (an SL-M with no trigger) took the same path.

Only the network, the token lookup and the order book read are replaced; the
real place_order_api and place_order_with_auth run.
"""

import json
import urllib.parse
from functools import partial
from unittest.mock import patch

import httpx
import pytest

import restx_api  # noqa: F401, I001  (import order, as in test_unanswered_order_writes)
from broker.kotak.api import order_api as kotak
from utils.httpx_client import UNANSWERED_ORDER_MESSAGE, _BrokerTransport

AUTH = "session:::sid:::https://e22.kotaksecurities.com:::access"
TERMINATED = "<ConnectionTerminated error_code:0, last_stream_id:1999, additional_data:None>"

MCX_SELL = {
    "symbol": "CRUDEOILM16DEC267700PE",
    "exchange": "MCX",
    "action": "SELL",
    "pricetype": "MARKET",
    "product": "NRML",
    "quantity": "10",
    "price": "0",
    "trigger_price": "0",
}

SLM_NO_TRIGGER = {
    "symbol": "IDEA",
    "exchange": "NSE",
    "action": "BUY",
    "pricetype": "SL-M",
    "product": "MIS",
    "quantity": "1",
}


class FakeKotak:
    """The network under the shared client: records each POST and how it fails."""

    def __init__(self, reply=None):
        self.reply = reply  # None: the connection is terminated before a reply
        self.posts = []

    def handle_request(self, request):
        if request.method == "POST":
            body = urllib.parse.parse_qs(request.content.decode())["jData"][0]
            self.posts.append(json.loads(body))
        if self.reply is None:
            raise httpx.RemoteProtocolError(TERMINATED, request=request)
        return self.reply

    @property
    def tag(self):
        return self.posts[-1]["ig"]


@pytest.fixture
def kotak_net(monkeypatch):
    def install(reply=None, order_book=None):
        fake = FakeKotak(reply)
        monkeypatch.setattr(
            httpx.HTTPTransport,
            "handle_request",
            lambda self, request: fake.handle_request(request),
        )
        client = httpx.Client(transport=_BrokerTransport())
        monkeypatch.setattr(kotak, "get_httpx_client", lambda: client)
        monkeypatch.setattr(kotak, "get_token", lambda symbol, exchange: "448591")
        monkeypatch.setattr(
            kotak,
            "get_order_book",
            lambda auth: order_book(fake) if order_book else {"stat": "Ok", "data": []},
        )
        # Look once; the 2 s wait is not what these tests are about.
        monkeypatch.setattr(
            kotak,
            "_recover_order_by_tag",
            partial(kotak._recover_order_by_tag, timeout_seconds=0),
        )
        return fake

    return install


def place(order):
    from services import place_order_service

    with (
        patch.object(place_order_service, "get_analyze_mode", return_value=False),
        patch.object(place_order_service, "import_broker_module", return_value=kotak),
        patch.object(place_order_service.bus, "publish"),
    ):
        return place_order_service.place_order_with_auth(
            dict(order), AUTH, "kotak", {"apikey": "k", **order}
        )


def test_lost_reply_says_the_order_may_have_been_placed(kotak_net):
    fake = kotak_net()

    ok, body, status = place(MCX_SELL)

    assert (ok, status) == (False, 502)
    assert body == {"status": "error", "message": UNANSWERED_ORDER_MESSAGE}
    assert len(fake.posts) == 1, "the order must never be sent twice"


def test_lost_reply_recovers_the_order_by_its_tag(kotak_net):
    def order_book(fake):
        return {
            "stat": "Ok",
            "data": [
                {"nOrdNo": "111", "GuiOrdId": "openalgo-other"},
                {"nOrdNo": "251130000703864", "GuiOrdId": fake.tag},
            ],
        }

    fake = kotak_net(order_book=order_book)

    ok, body, status = place(MCX_SELL)

    assert (ok, body, status) == (True, {"status": "success", "orderid": "251130000703864"}, 200)
    assert len(fake.posts) == 1


def test_another_orders_tag_is_not_taken_for_this_one(kotak_net):
    fake = kotak_net(
        order_book=lambda fake: {"stat": "Ok", "data": [{"nOrdNo": "111", "GuiOrdId": "x"}]}
    )

    ok, _, status = place(MCX_SELL)

    assert (ok, status) == (False, 502)
    assert len(fake.posts) == 1


def test_an_unreadable_order_book_still_reports_the_lost_reply(kotak_net):
    def order_book(fake):
        raise httpx.ReadError("order book unreachable")

    fake = kotak_net(order_book=order_book)

    ok, body, status = place(MCX_SELL)

    assert (ok, status) == (False, 502)
    assert body["message"] == UNANSWERED_ORDER_MESSAGE
    assert len(fake.posts) == 1


def test_order_that_cannot_be_built_is_refused_with_its_reason(kotak_net):
    fake = kotak_net()

    ok, body, status = place(SLM_NO_TRIGGER)

    assert (ok, status) == (False, 400)
    assert body == {
        "status": "error",
        "message": "Trigger price is required and must be positive for SL-M orders",
    }
    assert fake.posts == [], "nothing is sent to Kotak"


def test_reply_that_is_not_json_is_a_failure_not_a_crash(kotak_net):
    fake = kotak_net(reply=httpx.Response(502, text="<html>Bad Gateway</html>"))

    ok, body, status = place(MCX_SELL)

    assert (ok, status) == (False, 502)
    assert "order book" in body["message"]
    assert len(fake.posts) == 1


def test_accepted_order_is_unchanged(kotak_net):
    fake = kotak_net(reply=httpx.Response(200, json={"stat": "Ok", "nOrdNo": "251202000000001"}))

    ok, body, status = place(MCX_SELL)

    assert (ok, body, status) == (True, {"status": "success", "orderid": "251202000000001"}, 200)
    assert len(fake.posts) == 1


def test_adapter_never_returns_none(kotak_net):
    kotak_net()
    res, _, _ = kotak.place_order_api(dict(SLM_NO_TRIGGER), AUTH)
    assert res is not None and res.status == 400


def test_square_off_continues_after_a_lost_reply(kotak_net, monkeypatch):
    fake = kotak_net()
    positions = {
        "stat": "Ok",
        "data": [
            {
                "tok": "1",
                "exSeg": "mcx_fo",
                "prod": "NRML",
                "flBuyQty": "10",
                "flSellQty": "0",
                "cfBuyQty": "0",
                "cfSellQty": "0",
            },
            {
                "tok": "2",
                "exSeg": "nse_cm",
                "prod": "MIS",
                "flBuyQty": "0",
                "flSellQty": "5",
                "cfBuyQty": "0",
                "cfSellQty": "0",
            },
        ],
    }
    monkeypatch.setattr(kotak, "get_positions", lambda auth: positions)
    monkeypatch.setattr(kotak, "get_symbol", lambda token, exchange: f"SYM{token}")

    body, status = kotak.close_all_positions("k", AUTH)

    assert status == 500
    assert body["status"] == "error"
    assert len(fake.posts) == 2, "each position is sent once, the second despite the first failing"
