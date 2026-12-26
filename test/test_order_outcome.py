"""What became of an order, judged from the broker's own answer, for every plugin.

A plugin reports an answer it could not read as an ordinary error. These tests
drive each plugin's real ``place_order_api`` through the real shared client,
over a fake network, and check three things: a clear refusal is REFUSED, an
accepted order is ACCEPTED, and everything else is UNKNOWN with exactly one
order at the broker. No broker account and no network are involved.
"""

import ast
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from scalping_desk import (
    PLACED,
    fake_sleep_here,
    load_plugin,
    load_whole_plugin,
    use_network,
)
from test_position_read_failure import BROKERS, REQUEST_AWARE, SPECS

import database.auth_db as auth_db
import utils.httpx_client as httpx_client
from services import place_order_service, positionbook_service
from services.scalping_exit import Leg, read_open_quantity
from utils.broker_backpressure import BrokerBusyError
from utils.order_outcome import (
    OrderOutcome,
    Outcome,
    judge,
    send_order,
    watch_order_outcomes,
)

REPO = Path(__file__).resolve().parent.parent

TRY_LATER = {"status": "EC003", "message": "Something went wrong, please try after some time"}

#: These plugins send an order again by themselves after an unclear answer.
REPEATS_AN_UNCLEAR_ORDER = {
    ("paytm", "a 500"),
    ("paytm", "a 500 with the error envelope"),
    ("paytm", "a 502 page"),
    ("paytm", "a 503 page"),
    ("paytm", "a 504"),
    ("paytm", "a timeout"),
    ("paytm", "a dropped connection"),
    ("iiflcapital", "an error that says to try later"),
    ("coindcx", "a 403 page"),
    ("coindcx", "a 503 page"),
}

#: These repeat an order after HTTP 429, which says that it was not taken.
REPEATS_A_429 = {"coindcx", "definedge", "deltaexchange", "groww", "iiflcapital", "nubra", "sahi"}

QUANTITY = 1800
ORDER = {
    "apikey": "test-key",
    "strategy": "test",
    "symbol": "SBIN",
    "exchange": "NSE",
    "product": "MIS",
    "action": "SELL",
    "quantity": str(QUANTITY),
    "pricetype": "MARKET",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}


class Broker:
    """One plugin over a fake network that answers every write the same way."""

    def __init__(self, name: str, module: Any, answer: Callable[[httpx.Request], httpx.Response]):
        self.name = name
        self.module = module
        self.answer = answer
        self.writes: list[str] = []

    def respond(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404, json={"message": "not mocked"})
        self.writes.append(request.url.path)
        return self.answer(request)

    def place(self):
        with watch_order_outcomes() as sent:
            try:
                send_order(self.module, dict(ORDER), SPECS[self.name].auth)
            except Exception:  # noqa: BLE001 - the services turn any of them into an error
                pass
        (order,) = sent
        assert order.quantity == QUANTITY
        return order


@pytest.fixture
def plugin(monkeypatch):
    fake_sleep_here(monkeypatch, lambda _seconds: None)

    def build(name, answer):
        broker = Broker(name, load_plugin(monkeypatch, name), answer)
        use_network(monkeypatch, broker.respond)
        return broker

    return build


def _raise(error: httpx.TransportError) -> httpx.Response:
    raise error


def test_every_plugin_is_covered():
    assert set(PLACED) == set(BROKERS)


@pytest.mark.parametrize("name", BROKERS)
def test_an_accepted_order_is_accepted(plugin, name):
    broker = plugin(name, lambda _request: httpx.Response(200, json=PLACED[name]("1001")))

    assert broker.place().outcome is Outcome.ACCEPTED
    assert len(broker.writes) == 1


@pytest.mark.parametrize(
    ("name", "status"),
    # Sahi says that something failed with the HTTP status alone.
    [(name, 400) for name in BROKERS] + [(name, 200) for name in BROKERS if name != "sahi"],
)
def test_a_brokers_error_envelope_is_a_refusal(plugin, name, status):
    broker = plugin(name, lambda _request: httpx.Response(status, json=SPECS[name].error))

    order = broker.place()

    assert order.outcome is Outcome.REFUSED
    assert order.reason
    assert len(broker.writes) == 1


#: Answers after which the order may be at the broker.
UNCLEAR: dict[str, Callable[[str], httpx.Response]] = {
    "an empty 200": lambda _name: httpx.Response(200, content=b""),
    "a web page": lambda _name: httpx.Response(200, text="<html>Bad Gateway</html>"),
    "a success without an order id": lambda name: httpx.Response(200, json=PLACED[name](None)),
    "an empty object": lambda _name: httpx.Response(200, json={}),
    "a 500": lambda _name: httpx.Response(500, json={"message": "Internal Server Error"}),
    "a 500 with the error envelope": lambda name: httpx.Response(500, json=SPECS[name].error),
    "a 502 page": lambda _name: httpx.Response(502, text="<html>Bad Gateway</html>"),
    "a 503 page": lambda _name: httpx.Response(503, text="<html>Service Unavailable</html>"),
    "a 504": lambda _name: httpx.Response(504, content=b""),
    "a 429 for an order that may exist": lambda _name: httpx.Response(429, json=TRY_LATER),
    "a 403 page": lambda _name: httpx.Response(403, text="<html>Forbidden</html>"),
    "a 408": lambda _name: httpx.Response(408, json={"message": "Request timeout"}),
    "a timeout": lambda _name: _raise(httpx.ReadTimeout("timed out")),
    "a dropped connection": lambda _name: _raise(httpx.RemoteProtocolError("disconnected")),
    "an error that says to try later": lambda _name: httpx.Response(200, json=TRY_LATER),
}


@pytest.mark.parametrize("answer", UNCLEAR)
@pytest.mark.parametrize("name", BROKERS)
def test_an_unclear_answer_is_unknown_and_sent_once(plugin, request, name, answer):
    if (name, answer) in REPEATS_AN_UNCLEAR_ORDER:
        request.applymarker(
            pytest.mark.xfail(strict=False, reason="The plugin repeats the order by itself")
        )
    broker = plugin(name, lambda _request: UNCLEAR[answer](name))

    assert broker.place().outcome is Outcome.UNKNOWN
    if not (answer == "a 429 for an order that may exist" and name in REPEATS_A_429):
        assert len(broker.writes) == 1


#: The ways brokers say that too much was asked of them. None of them took the order.
RATE_LIMITS: dict[str, Callable[[], httpx.Response]] = {
    "a page": lambda: httpx.Response(429, text="<html><h1>429 Too Many Requests</h1></html>"),
    "plain text": lambda: httpx.Response(429, text="Please try again after some time"),
    "nothing but the status": lambda: httpx.Response(429, content=b""),
    "json": lambda: httpx.Response(429, json={"status": "error", "message": "Try again later"}),
    "Angel's 403": lambda: httpx.Response(
        403, text="Access denied because of exceeding access rate"
    ),
}


@pytest.mark.parametrize("form", RATE_LIMITS)
@pytest.mark.parametrize("name", BROKERS)
def test_a_rate_limit_is_a_refusal_whatever_its_form(plugin, name, form):
    order = plugin(name, lambda _request: RATE_LIMITS[form]()).place()

    assert order.outcome is Outcome.REFUSED
    assert order.reason and "<" not in order.reason


#: These read a price with a POST before they place a market order.
READS_A_PRICE_WITH_A_POST = {
    "firstock",
    "fivepaisa",
    "flattrade",
    "motilal",
    "shoonya",
    "tradesmart",
    "zebu",
}
#: These place no market order without a price.
NEEDS_A_PRICE = {"pocketful", "samco"}

NO_PRICE: dict[str, Callable[[], httpx.Response]] = {
    "a 502 page": lambda: httpx.Response(502, text="<html>Bad Gateway</html>"),
    "a timeout": lambda: _raise(httpx.ReadTimeout("timed out")),
    "an empty 200": lambda: httpx.Response(200, content=b""),
    "an empty object": lambda: httpx.Response(200, json={}),
}


@pytest.mark.parametrize("failure", NO_PRICE)
@pytest.mark.parametrize("is_refused", [True, False], ids=["order refused", "order unanswered"])
@pytest.mark.parametrize("name", BROKERS)
def test_a_price_that_cannot_be_read_says_nothing_about_the_order(
    monkeypatch, name, is_refused, failure
):
    """Every request before the order fails. A plugin that starts to read a price fails here."""
    fake_sleep_here(monkeypatch, lambda _seconds: None)
    before_the_order = 1 if name in READS_A_PRICE_WITH_A_POST else 0
    writes: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return NO_PRICE[failure]()
        writes.append(request.url.path)
        if len(writes) <= before_the_order:
            return NO_PRICE[failure]()
        if is_refused:
            return httpx.Response(400, json=SPECS[name].error)
        return httpx.Response(502, text="<html>Bad Gateway</html>")

    broker = Broker(name, load_whole_plugin(monkeypatch, name), answer)
    use_network(monkeypatch, answer)
    order = broker.place()

    if name in NEEDS_A_PRICE:
        assert order.outcome is Outcome.REFUSED
        assert writes == []
        return
    assert order.outcome is (Outcome.REFUSED if is_refused else Outcome.UNKNOWN)
    if is_refused:
        assert len(writes) == before_the_order + 1


@pytest.mark.parametrize("name", BROKERS)
def test_an_order_that_never_left_is_refused(plugin, name):
    broker = plugin(name, lambda _request: _raise(httpx.ConnectError("connection refused")))

    assert broker.place().outcome is Outcome.REFUSED


def test_no_order_plugin_opens_its_own_client():
    """The answers are read in the shared client, so an order must go through it."""
    own = []
    for name in BROKERS:
        for path in (REPO / "broker" / name / "api").glob("order_api.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                called = ast.unparse(node.func)
                if called.startswith("requests.") or called in (
                    "httpx.Client",
                    "httpx.post",
                    "httpx.request",
                    "http.client.HTTPSConnection",
                ):
                    own.append(f"{path}:{node.lineno}")
    assert own == []


def _answers(status: int, payload: Any) -> list[httpx_client.BrokerAnswer]:
    return [httpx_client.BrokerAnswer(True, "/orders", status, json.dumps(payload).encode())]


#: Refusals as the ten most used brokers send them.
REAL_REFUSALS = [
    (
        "zerodha",
        400,
        {
            "status": "error",
            "error_type": "MarginException",
            "message": "Insufficient funds. Required margin is 228365.92 but available margin "
            "is 228358.50.",
        },
    ),
    ("angel", 200, {"message": "Invalid Product Type", "errorcode": "AB1012", "status": False}),
    (
        "angel",
        200,
        {
            "message": "The order cannot be processed as the token is categorized under "
            "cautionary listings by the exchange.",
            "errorcode": "AB4036",
            "status": False,
            "data": None,
        },
    ),
    (
        "upstox",
        400,
        {
            "status": "error",
            "errors": [
                {
                    "errorCode": "UDAPI100500",
                    "message": "Market orders are not allowed on stock options. "
                    "Place a limit order instead.",
                    "propertyPath": None,
                    "invalidValue": None,
                }
            ],
        },
    ),
    (
        "upstox",
        400,
        {
            "status": "error",
            "errors": [
                {
                    "errorCode": "UDAPI100074",
                    "message": "The Place order API is accessible from 5:30 AM to 12:00 AM IST "
                    "daily",
                }
            ],
        },
    ),
    (
        "fyers",
        200,
        {
            "s": "error",
            "code": -99,
            "message": "RED:Margin Shortfall:INR 19867.68 Available:INR 109596.67",
            "id": "25012000002697",
        },
    ),
    (
        "dhan",
        400,
        {
            "errorType": "Order_Error",
            "errorCode": "DH-906",
            "errorMessage": "Basic Order Validation has Failed",
        },
    ),
    (
        "kotak",
        400,
        {"stat": "Not_Ok", "emsg": "RMS:Margin Exceeds, Insufficient Funds", "stCode": 1005},
    ),
    (
        "groww",
        400,
        {
            "status": "FAILURE",
            "error": {"code": "GA001", "message": "Invalid trading symbol.", "metadata": None},
        },
    ),
    (
        "groww",
        200,
        {
            "status": "SUCCESS",
            "payload": {
                "groww_order_id": "GMK1",
                "order_status": "REJECTED",
                "remark": "Insufficient margin",
            },
        },
    ),
    (
        "flattrade",
        200,
        {
            "stat": "Not_Ok",
            "emsg": "Invalid Input : Order Recieved 11 in a current second exceeds Limit 10 "
            "for user",
        },
    ),
    ("shoonya", 200, {"stat": "Not_Ok", "emsg": 'Error Occurred : 2 "invalid input"'}),
    ("any", 400, {"status": "error", "message": "Invalid order type. Please try again."}),
    ("any", 400, {"status": "error", "message": "Check the order quantity"}),
    ("iiflcapital", 200, {"status": "EC954", "message": "Invalid quantity for the lot size"}),
    ("iifl", 400, {"type": "error", "code": "e-orders-0005", "description": "Invalid quantity"}),
    ("aliceblue", 200, {"status": "Not_Ok", "message": "EC912"}),
    (
        "fivepaisa",
        200,
        {
            "head": {"status": "0", "statusDescription": "Success"},
            "body": {"BrokerOrderID": 0, "Status": 1, "Message": "Insufficient margin"},
        },
    ),
]

#: Errors brokers have sent for an order that was, or may have been, placed.
REAL_UNCLEAR = [
    (
        "upstox",
        400,
        {
            "status": "error",
            "errors": [
                {
                    "errorCode": "UDAPI100500",
                    "message": "Something went wrong... please contact us",
                }
            ],
        },
    ),
    ("fyers", 200, {"s": "error", "code": -99, "message": " ", "id": "25012000002697"}),
    (
        "angel",
        200,
        {
            "status": False,
            "message": "Something Went Wrong, Please Try After Sometime",
            "errorcode": "AB1004",
        },
    ),
    (
        "iiflcapital",
        200,
        {"status": "EC003", "message": "Something went wrong, please try after some time"},
    ),
    ("aliceblue", 200, {"status": "Not_Ok", "message": "EC003"}),
    (
        "kotak",
        400,
        {
            "stCode": 32,
            "errMsg": "error from core",
            "stat": "Put Order Response : PlaceOrderResponse Failed :Client Order Id Error "
            "Client OrderID already exists Data: 0",
        },
    ),
    (
        "groww",
        400,
        {
            "status": "FAILURE",
            "error": {"code": "GA007", "message": "Duplicate order reference id"},
        },
    ),
    (
        "groww",
        400,
        {
            "status": "FAILURE",
            "error": {"code": "GA003", "message": "Unable to serve request currently"},
        },
    ),
    (
        "indmoney",
        200,
        {"status": "failure", "error": {"msg": "no order number in RS response"}},
    ),
    (
        "zerodha",
        400,
        {
            "status": "error",
            "error_type": "NetworkException",
            "message": "Gateway timed out",
        },
    ),
    (
        "angel",
        200,
        {"status": False, "message": "Error not specified", "errorcode": "AB2000", "data": None},
    ),
    (
        "dhan",
        400,
        {"errorType": "Others", "errorCode": "DH-910", "errorMessage": "Unknown error"},
    ),
    *[
        ("any", 400, {"status": "error", "message": message})
        for message in (
            "Unable to process your request. Please try again.",
            "Order status not known, please check the order book",
            "Please verify your orderbook before placing it again",
            "Check order status",
            "See the trade book",
            "Your order is being processed",
            "Connection reset by OMS",
            "OMS is not reachable",
            "Server error",
            "Rate limit reached, check the order book",
        )
    ],
]


@pytest.mark.parametrize(("name", "status", "payload"), REAL_REFUSALS)
def test_a_real_refusal_is_definite(name, status, payload):
    outcome, reason = judge(_answers(status, payload), accepted=status == 200)
    assert outcome is Outcome.REFUSED
    assert reason


@pytest.mark.parametrize(("name", "status", "payload"), REAL_UNCLEAR)
def test_a_real_unclear_error_is_unknown(name, status, payload):
    order_id = bool(payload.get("id"))
    outcome, _reason = judge(_answers(status, payload), accepted=True, has_order_id=order_id)
    assert outcome is Outcome.UNKNOWN


def test_a_refusal_after_an_unclear_answer_is_unknown():
    """The refusal may be about a repeat, with the first order at the broker."""
    lost = httpx_client.BrokerAnswer(True, "/orders", None)
    refused = _answers(400, {"status": "error", "message": "Insufficient funds"})
    assert judge([lost, *refused])[0] is Outcome.UNKNOWN


def test_an_order_found_again_after_a_lost_answer_is_accepted():
    lost = httpx_client.BrokerAnswer(True, "/orders", None)
    assert judge([lost], accepted=True, has_order_id=True)[0] is Outcome.ACCEPTED


def test_an_order_openalgo_held_back_is_refused():
    assert judge([], busy=True)[0] is Outcome.REFUSED


def test_an_order_held_back_after_an_unclear_one_is_unknown():
    lost = httpx_client.BrokerAnswer(True, "/orders", None)
    assert judge([lost], busy=True)[0] is Outcome.UNKNOWN


def test_a_quantity_is_read_only_for_a_watch(monkeypatch):
    """An options leg can send a text, and hears what the sandbox makes of it."""
    refusal = {"status": "error", "message": "Quantity must be a whole number"}
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(
        "services.sandbox_service.sandbox_place_order", lambda *_a, **_kw: (False, refusal, 400)
    )

    def place(quantity):
        order = {**ORDER, "quantity": quantity}
        return place_order_service.place_order_with_auth(
            order, "token", "zerodha", {**order, "apikey": "key"}, emit_event=False
        )

    assert place("75.0") == (False, refusal, 400)
    with watch_order_outcomes() as sent:
        place("75")
    assert sent == [OrderOutcome(75, Outcome.REFUSED, "Quantity must be a whole number")]


def test_only_what_a_plugin_marks_is_a_price_read():
    price = httpx_client.BrokerAnswer(True, "/orders", None, is_price_read=True)
    refused = _answers(400, {"status": "error", "message": "Insufficient funds"})
    lost = httpx_client.BrokerAnswer(True, "/orders", None)
    assert judge([price, *refused])[0] is Outcome.REFUSED
    assert judge([price], busy=True)[0] is Outcome.REFUSED
    assert judge([price, lost])[0] is Outcome.UNKNOWN


def test_a_plugin_that_refuses_to_send_is_refused_with_its_reason():
    def busy(_data, _auth):
        raise BrokerBusyError("Too many requests are waiting.")

    module = SimpleNamespace(place_order_api=busy)
    with watch_order_outcomes() as sent, pytest.raises(BrokerBusyError):
        send_order(module, dict(ORDER), "token")
    assert [(order.outcome, order.reason) for order in sent] == [
        (Outcome.REFUSED, "Too many requests are waiting.")
    ]


def test_outside_a_watch_nothing_is_judged():
    answer = (SimpleNamespace(status=200), {"status": "success"}, "1")
    module = SimpleNamespace(place_order_api=lambda _data, _auth: answer)
    assert send_order(module, dict(ORDER), "token") is answer


@pytest.fixture
def position(monkeypatch):
    """Reads a leg through the position service and a broker's real plugin."""

    def read(name, answer):
        spec = SPECS[name]
        module = load_plugin(monkeypatch, name)
        for attribute, fake in spec.patches.items():
            monkeypatch.setattr(module, attribute, fake)
        fake_sleep_here(monkeypatch, lambda _seconds: None)
        monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)
        for owner in (positionbook_service, auth_db):
            monkeypatch.setattr(owner, "get_auth_token_broker", lambda _key: (spec.auth, name))
        use_network(monkeypatch, answer)
        return read_open_quantity(Leg("SBIN", "NSE", "MIS"), ("key", None, None))

    return read


@pytest.mark.parametrize("name", BROKERS)
def test_an_empty_position_book_is_flat(position, name):
    book = SPECS[name].book

    def answer(request):
        empty = book(request, None) if name in REQUEST_AWARE else book(None)
        return httpx.Response(200, json=empty)

    assert position(name, answer) == 0


FAILED_READS: dict[str, Callable[[str], httpx.Response]] = {
    "the error envelope": lambda name: httpx.Response(200, json=SPECS[name].error),
    "the error envelope with a 401": lambda name: httpx.Response(401, json=SPECS[name].error),
    "an empty 200": lambda _name: httpx.Response(200, content=b""),
    "a web page": lambda _name: httpx.Response(200, text="<html>Bad Gateway</html>"),
    "a 500": lambda _name: httpx.Response(500, json={"message": "Internal Server Error"}),
    "a 502 page": lambda _name: httpx.Response(502, text="<html>Bad Gateway</html>"),
    "a timeout": lambda _name: _raise(httpx.ReadTimeout("timed out")),
    "no connection": lambda _name: _raise(httpx.ConnectError("connection refused")),
}


@pytest.mark.parametrize("failure", FAILED_READS)
@pytest.mark.parametrize("name", BROKERS)
def test_a_position_book_that_was_not_read_is_not_flat(position, name, failure):
    """Several plugins show a book they could not read as an empty one."""
    assert position(name, lambda _request: FAILED_READS[failure](name)) is None
