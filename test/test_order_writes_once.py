"""An order, a change or a cancel whose answer is unclear goes to the broker once.

Every plugin under ``broker/`` is picked up by itself. Each one's real module
runs over the real shared client and a fake network that gives an answer from
which nobody can tell whether the broker took the request. Sent again, a second
order can fill, so the broker must get exactly one, under the default worker and
under gthread. No broker account and no network are involved.

Two ways to send twice stay unseen: a second request through ``requests`` or
another client of a plugin's own, and one from a thread that starts after the
plugin has answered. Delta Exchange's cancel all, which is not run here, cancels
order by order when the bulk cancel gets no clear answer. That repeat is
harmless: an order can be cancelled only once.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, NamedTuple

import httpx
import pytest
from broker_plugins import TOKEN, _Payload, fake_sleep_here, load_plugin, use_network
from test_position_read_failure import SPECS

from utils import runtime

BROKER_DIR = Path(__file__).resolve().parent.parent / "broker"
BROKERS = sorted(plugin.parent.name for plugin in BROKER_DIR.glob("*/plugin.json"))

ORDER = {
    "apikey": "test-key",
    "strategy": "test",
    "symbol": "SBIN",
    "exchange": "NSE",
    "product": "MIS",
    "action": "SELL",
    "quantity": "10",
    "pricetype": "LIMIT",
    "price": "100",
    "trigger_price": "0",
    "disclosed_quantity": "0",
    "orderid": "1001",
}
GTT = {
    **ORDER,
    "trigger_type": "SINGLE",
    "triggerprice_sl": "90",
    "triggerprice_tg": "0",
    "stoploss": "89",
    "target": "0",
    "trigger_id": "1001",
    "last_price": "100",
}


class Write(NamedTuple):
    part: str
    send: Callable[[ModuleType, str], Any]


WRITES = {
    "place": Write("order_api", lambda api, auth: api.place_order_api(dict(ORDER), auth)),
    "modify": Write("order_api", lambda api, auth: api.modify_order(dict(ORDER), auth)),
    "cancel": Write("order_api", lambda api, auth: api.cancel_order("1001", auth)),
    "place GTT": Write("gtt_api", lambda api, auth: api.place_gtt_order(dict(GTT), auth)),
    "modify GTT": Write("gtt_api", lambda api, auth: api.modify_gtt_order(dict(GTT), auth)),
    "cancel GTT": Write("gtt_api", lambda api, auth: api.cancel_gtt_order("1001", auth)),
}

PAYTM_ORDER = {
    "order_no": "1001",
    "status": "Pending",
    "txn_type": "BUY",
    "exchange": "NSE",
    "segment": "E",
    "product": "I",
    "security_id": "1",
    "quantity": "1",
    "validity": "DAY",
    "order_type": "LMT",
    "price": "1",
    "off_mkt_flag": "N",
    "mkt_type": "N",
    "serial_no": "1",
    "group_id": "1",
}
FIVEPAISA_ORDER = {"ExchOrderID": "1001", "BrokerOrderId": "1001", "OrderStatus": "Pending"}
POCKETFUL_GTT = {
    "id": "1001",
    "status": "active",
    "action_type": "single_order",
    "expiry_time": "2027-01-01",
    "order": {"instrument_token": TOKEN, "order_side": "SELL", "exchange": "NSE"},
}


def _payload(*_args: Any, **_kwargs: Any) -> _Payload:
    return _Payload(quantity="10")


#: What a plugin looks up before it sends the write, answered so that it gets there.
LOOKUPS: dict[tuple[str, str], dict[str, Callable[..., Any]]] = {
    ("angel", "gtt_api"): {
        "_lookup_rule": lambda *_args: {"symboltoken": TOKEN, "exchange": "NSE"},
    },
    ("coindcx", "order_api"): {"is_spot_order_id": lambda *_args: False},
    ("fivepaisa", "order_api"): {
        "get_order_book": lambda *_args: {"body": {"OrderBookDetail": [dict(FIVEPAISA_ORDER)]}},
    },
    ("firstock", "gtt_api"): {"build_oco_order": _payload},
    ("indmoney", "gtt_api"): {
        "_find_order": lambda *_args: {"id": "GTT-1001", "order_type": "TRIGGER"},
        "transform_place_gtt": _payload,
        "transform_modify_gtt": _payload,
    },
    ("motilal", "order_api"): {
        "_fetch_order_details": lambda *_args: (
            {"lastmodifiedtime": "23-Dec-2026 10:00:00", "qtytradedtoday": 0},
            None,
        ),
    },
    ("nuvama", "order_api"): {
        "_find_order": lambda *_args: ({"ordID": "1001", "sts": "open"}, None),
        "transform_cancel_order_data": _payload,
    },
    ("paytm", "order_api"): {
        "get_order_book": lambda *_args: {"status": "success", "data": [dict(PAYTM_ORDER)]},
    },
    ("pocketful", "gtt_api"): {
        "build_gtt_order": lambda *_args: (
            _Payload(instrument_token=TOKEN, order_side="SELL", exchange="NSE"),
            SimpleNamespace(token=TOKEN, expiry=""),
        ),
        "expiry_date": lambda *_args: "2027-01-01",
        "_read_rules": lambda *_args: ([dict(POCKETFUL_GTT)], None),
    },
    ("rupeezy", "order_api"): {
        "_latest_order_state": lambda *_args: {"traded_quantity": 0},
        "resolve_instrument": lambda *_args: ("SBIN", "NSE_EQ", 1),
    },
    ("rupeezy", "gtt_api"): {
        "_fetch_raw_book": lambda *_args: {"status": "success", "data": [{"id": "1001"}]},
        "transform_place_gtt": _payload,
        "transform_modify_gtt": _payload,
    },
}

#: A cancel that goes out twice finds the order already cancelled the second time.
CANCELS_THAT_MAY_REPEAT = {
    # Groww cancels per segment: without the order's own one it tries both.
    "groww",
    # Definedge cancels with a GET, which the shared client sends again after a
    # dropped connection.
    "definedge",
}


def _raise(error: httpx.TransportError) -> httpx.Response:
    raise error


TRY_LATER = "Something went wrong, please try after some time"
PAGE = "<html><body>Unavailable</body></html>"

UNCLEAR: dict[str, Callable[[], httpx.Response]] = {
    "a timeout after sending": lambda: _raise(httpx.ReadTimeout("no answer")),
    "a dropped connection": lambda: _raise(httpx.RemoteProtocolError("server disconnected")),
    "an HTTP/2 answer that cannot be read": lambda: _raise(
        httpx.LocalProtocolError("Invalid input ConnectionInputs.RECV_HEADERS")
    ),
    "a 307": lambda: httpx.Response(307, headers={"location": "https://broker.example/elsewhere"}),
    "a 408 page": lambda: httpx.Response(408, text=PAGE),
    "a 500": lambda: httpx.Response(500, json={"message": "Internal Server Error"}),
    "a 502 page": lambda: httpx.Response(502, text=PAGE),
    "a 503 page": lambda: httpx.Response(503, text=PAGE),
    "a 504 page": lambda: httpx.Response(504, text=PAGE),
    "a 403 page": lambda: httpx.Response(403, text=PAGE),
    "an empty 200": lambda: httpx.Response(200),
    "an unreadable 200": lambda: httpx.Response(200, text=PAGE),
    "a 200 without an order id": lambda: httpx.Response(200, json={"status": "success"}),
    "EC003 with a 200": lambda: httpx.Response(200, json={"status": "EC003", "message": TRY_LATER}),
    "EC003 with a 400": lambda: httpx.Response(400, json={"status": "EC003", "message": TRY_LATER}),
    "try later with a 500": lambda: httpx.Response(
        500, json={"status": "error", "message": TRY_LATER}
    ),
}

#: Raised while no connection was made, so the broker never saw the request.
NEVER_LEFT = [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]

CASES = [
    (name, write)
    for name in BROKERS
    for write, (part, _send) in WRITES.items()
    if (BROKER_DIR / name / "api" / f"{part}.py").exists()
]


def _is_write(request: httpx.Request) -> bool:
    return request.method != "GET" or "/cancel/" in request.url.path


class Broker:
    """Drives one write of a plugin and keeps what reached the broker."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.writes: list[str] = []

    def run(self, name: str, write: str, answer: Callable[[], httpx.Response]) -> Any:
        patch = self._monkeypatch.setattr
        fake_sleep_here(self._monkeypatch, lambda _seconds: None)
        part, call = WRITES[write]
        api = load_plugin(self._monkeypatch, name, part)
        if hasattr(api, "transform_modify_order_data"):
            patch(api, "transform_modify_order_data", _payload)
        for lookup, fake in LOOKUPS.get((name, part), {}).items():
            patch(api, lookup, fake)

        def respond(request: httpx.Request) -> httpx.Response:
            if _is_write(request):
                self.writes.append(f"{request.method} {request.url.path}")
            return answer()

        use_network(self._monkeypatch, respond)
        return call(api, SPECS[name].auth if name in SPECS else "token")


@pytest.fixture(params=["default", "gthread"])
def worker(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Run the test as under each kind of worker."""
    started = {"worker_class": "gthread", "threads": 64, "pid": os.getpid()}
    is_gthread = request.param == "gthread"
    monkeypatch.setattr(runtime, "_registered", started if is_gthread else None)
    assert runtime.gthread_active() == is_gthread
    return request.param


@pytest.fixture
def plugin_answer(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Send one write of a plugin; what the plugin hands to the order service."""
    return Broker(monkeypatch).run


@pytest.fixture
def send(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Send one write of a plugin; what the broker got of it."""
    broker = Broker(monkeypatch)

    def run(name: str, write: str, answer: Callable[[], httpx.Response]) -> list[str]:
        # The order services catch what a plugin raises over an unreadable answer.
        with contextlib.suppress(Exception):
            broker.run(name, write, answer)
        return broker.writes

    return run


@pytest.mark.usefixtures("worker")
@pytest.mark.parametrize("answer", UNCLEAR)
@pytest.mark.parametrize(("name", "write"), CASES)
def test_a_write_with_an_unclear_answer_goes_out_once(send, name, write, answer):
    writes = send(name, write, UNCLEAR[answer])
    assert writes, "the request never reached the broker: add what it looks up first to LOOKUPS"
    if write == "cancel" and name in CANCELS_THAT_MAY_REPEAT:
        assert len(writes) <= 2
        return
    assert len(writes) == 1, f"sent {len(writes)} times: {writes}"


TOLD_TO_CHECK = [
    *[
        (name, answer)
        for name in ("paytm", "coindcx", "iiflcapital")
        for answer in (
            "a timeout after sending",
            "a dropped connection",
            "an HTTP/2 answer that cannot be read",
            "a 307",
            "a 403 page",
            "a 408 page",
            "a 500",
            "a 502 page",
            "a 503 page",
            "a 504 page",
            "an empty 200",
            "an unreadable 200",
        )
    ],
    ("iiflcapital", "EC003 with a 200"),
    ("iiflcapital", "EC003 with a 400"),
    ("iiflcapital", "try later with a 500"),
]


def _status_and_body(write: str, reply: Any) -> tuple[int, dict]:
    return (reply[0].status, reply[1]) if write == "place" else (reply[1], reply[0])


def _tells_to_check(message: str) -> bool:
    return ("may have been" in message or "may already" in message) and "order book" in message


@pytest.mark.usefixtures("worker")
@pytest.mark.parametrize("write", ["place", "modify", "cancel"])
@pytest.mark.parametrize(("name", "answer"), TOLD_TO_CHECK)
def test_the_trader_is_told_to_check_the_order_book(plugin_answer, name, answer, write):
    status, body = _status_and_body(write, plugin_answer(name, write, UNCLEAR[answer]))
    assert status >= 400
    assert body["status"] == "error"
    assert _tells_to_check(body["message"])
    assert "<" not in body["message"]


@pytest.mark.parametrize("name", ["paytm", "iiflcapital", "coindcx"])
def test_a_408_in_the_brokers_words_is_no_refusal(plugin_answer, name):
    said = httpx.Response(408, json={"status": "error", "message": "Request Timeout"})
    _res, body, orderid = plugin_answer(name, "place", lambda: said)
    assert orderid is None
    assert _tells_to_check(body["message"])


def test_an_order_that_iifl_took_without_naming_it_is_to_be_checked(plugin_answer):
    _res, body, orderid = plugin_answer(
        "iiflcapital", "place", UNCLEAR["a 200 without an order id"]
    )
    assert orderid is None
    assert _tells_to_check(body["message"])


@pytest.mark.parametrize("write", ["place", "modify", "cancel"])
@pytest.mark.parametrize("name", ["paytm", "iiflcapital"])
def test_a_429_page_is_a_refusal_in_plain_words(plugin_answer, name, write):
    page = httpx.Response(429, text=PAGE)
    status, body = _status_and_body(write, plugin_answer(name, write, lambda: page))
    assert status >= 400
    assert "refused this request because too many were sent" in body["message"]


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """Send one Paytm write over answers given in turn; the answer, the writes and the waits."""
    broker = Broker(monkeypatch)

    def run(write: str, *answers: Any) -> tuple[int, dict, int, list[float]]:
        waited: list[float] = []
        turns = iter(answers)

        def answer() -> httpx.Response:
            fake_sleep_here(monkeypatch, waited.append)
            turn = next(turns)
            return _raise(turn("")) if isinstance(turn, type) else turn

        status, body = _status_and_body(write, broker.run("paytm", write, answer))
        return status, body, len(broker.writes), waited

    return run


@pytest.mark.parametrize("write", ["place", "modify", "cancel"])
@pytest.mark.parametrize("error", NEVER_LEFT)
def test_paytm_tries_again_while_there_is_no_connection(pauses, error, write):
    status, body, tries, waited = pauses(write, error, error, error)
    assert (tries, waited) == (3, [2, 2])
    assert status >= 400
    assert body["message"] == "Paytm could not be reached, so nothing was sent. Try again."


def test_a_paytm_order_does_not_wait_long_for_a_connection(monkeypatch):
    api = load_plugin(monkeypatch, "paytm")
    waits: list[dict[str, float]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        waits.append(request.extensions["timeout"])
        return httpx.Response(200, json={"status": "success"})

    use_network(monkeypatch, respond)
    api.get_api_response("/orders/v1/place/regular", "token", method="POST", payload="{}")
    assert (waits[0]["connect"], waits[0]["pool"], waits[0]["read"]) == (5.0, 5.0, 30.0)


def test_a_paytm_order_goes_out_once_the_connection_is_back(pauses):
    placed = httpx.Response(200, json={"status": "success", "data": [{"order_no": "7"}]})
    status, body, tries, _waited = pauses("place", httpx.ConnectError, placed)
    assert (status, tries) == (200, 2)
    assert body["data"][0]["order_no"] == "7"


@pytest.mark.parametrize("lost", [httpx.ReadTimeout, httpx.LocalProtocolError])
def test_a_paytm_order_that_left_ends_the_tries(pauses, lost):
    _status, body, tries, _waited = pauses("place", httpx.ConnectError, lost)
    assert tries == 2
    assert _tells_to_check(body["message"])


@pytest.mark.parametrize("write", ["place", "modify", "cancel"])
@pytest.mark.parametrize("error", NEVER_LEFT)
def test_iifl_says_that_nothing_was_sent(plugin_answer, error, write):
    reply = plugin_answer("iiflcapital", write, lambda: _raise(error("")))
    status, body = _status_and_body(write, reply)
    assert status >= 400
    assert "nothing was sent" in body["message"]


def _page() -> httpx.Response:
    return httpx.Response(502, text=PAGE)


def _placed() -> httpx.Response:
    return httpx.Response(
        200, json={"status": "Ok", "result": [{"status": "Success", "brokerOrderId": "7"}]}
    )


def _no_answer() -> httpx.Response:
    return _raise(httpx.ReadTimeout("no answer"))


def _no_connection() -> httpx.Response:
    return _raise(httpx.ConnectError("no connection"))


@pytest.mark.parametrize(
    ("answers", "failed", "is_unclear", "is_stopped"),
    [
        ([_no_answer], 1, True, True),
        ([_page, _page, _page], 3, True, False),
        ([_page, _no_connection], 2, True, True),
        ([_placed, _no_connection], 1, False, True),
    ],
)
def test_close_all_at_iifl_says_what_to_check(monkeypatch, answers, failed, is_unclear, is_stopped):
    """It ends at an order without an answer: the quantities were read before the first one."""
    api = load_plugin(monkeypatch, "iiflcapital")
    held = [{"instrumentId": str(n), "exchange": "NSEEQ", "netQuantity": 5} for n in range(3)]
    closed_before = {"instrumentId": "9", "exchange": "NSEEQ", "netQuantity": 0}
    turns = iter(answers)

    def respond(request: httpx.Request) -> httpx.Response:
        if not _is_write(request):
            return httpx.Response(200, json={"status": "Ok", "result": [*held, closed_before]})
        return next(turns)()

    use_network(monkeypatch, respond)
    body, status = api.close_all_positions("key", "token")
    message = body["message"]
    assert next(turns, None) is None
    assert status == 207
    assert message.startswith(f"Closed positions attempted: {len(answers)}, failed: {failed}.")
    assert _tells_to_check(message) == is_unclear
    assert ("Check your open positions" in message) == is_stopped
    left = len(held) - len(answers)
    assert (f"did not try {left} more" in message) == (is_stopped and left > 0)
    assert "nothing was sent" not in message


@pytest.mark.parametrize(
    ("answers", "status", "said", "is_unclear"),
    [
        (["placed", "placed"], 200, "Successfully closed all 2", False),
        (["placed", "no answer"], 207, "Closed 1 positions, failed to close 1", True),
        (["placed", "refused"], 207, "Closed 1 positions, failed to close 1", False),
        (["no answer", "no answer"], 500, "Failed to close all 2", True),
    ],
)
def test_close_all_at_paytm_is_done_only_when_all_are_closed(
    monkeypatch, answers, status, said, is_unclear
):
    """The close position service reads any 200 as every position closed."""
    api = load_plugin(monkeypatch, "paytm")
    held = [{"security_id": str(n), "exchange": "NSE", "net_qty": 5, "product": "I"} for n in "12"]
    monkeypatch.setattr(api, "get_positions", lambda auth: {"status": "success", "data": held})
    replies = {
        "placed": lambda: httpx.Response(200, json={"status": "success", "data": [{}]}),
        "refused": lambda: httpx.Response(400, json={"status": "error", "message": "No margin"}),
        "no answer": _no_answer,
    }
    turns = iter(answers)
    use_network(monkeypatch, lambda request: replies[next(turns)]())
    body, code = api.close_all_positions("key", "token")
    assert next(turns, None) is None
    assert code == status
    assert body["message"].startswith(said)
    assert _tells_to_check(body["message"]) == is_unclear


@pytest.mark.parametrize("name", ["paytm", "iiflcapital"])
@pytest.mark.parametrize(
    ("answer", "is_read"),
    [
        (
            lambda: httpx.Response(401, json={"status": "error", "message": "Session expired"}),
            False,
        ),
        (lambda: httpx.Response(200, json={"status": "error", "message": "Try later"}), False),
        (lambda: httpx.Response(200, text=PAGE), False),
        (lambda: httpx.Response(200, text=""), False),
        (lambda: httpx.Response(200, json={"status": "success", "data": [], "result": []}), True),
        (lambda: httpx.Response(200, json={"status": "error", "message": "No positions"}), True),
    ],
    ids=[
        "logged out",
        "refused",
        "web page",
        "empty body",
        "nothing open",
        "nothing open, in words",
    ],
)
def test_close_all_never_takes_an_unread_book_for_an_empty_one(monkeypatch, name, answer, is_read):
    api = load_plugin(monkeypatch, name)
    writes = []

    def respond(request: httpx.Request) -> httpx.Response:
        if _is_write(request):
            writes.append(request)
        return answer()

    use_network(monkeypatch, respond)
    body, status = api.close_all_positions("key", "token")
    assert not writes
    assert (status == 200) == is_read
    assert ("could not read your open position" in body["message"]) == (not is_read)


@pytest.mark.parametrize("name", ["paytm", "iiflcapital", "coindcx"])
def test_a_refusal_keeps_the_brokers_words(plugin_answer, name):
    _res, body, orderid = plugin_answer(
        name,
        "place",
        lambda: httpx.Response(400, json={"status": "error", "message": "Insufficient funds"}),
    )
    assert orderid is None
    assert body["message"] == "Insufficient funds"


@pytest.mark.parametrize("name", ["iiflcapital", "coindcx"])
def test_an_order_refused_for_the_rate_is_sent_again(send, name):
    answers = iter(
        [
            httpx.Response(429, json={"message": "Too many requests"}),
            httpx.Response(400, json={"status": "error", "message": "Insufficient funds"}),
        ]
    )
    assert len(send(name, "place", lambda: next(answers))) == 2


def test_a_429_that_carries_iifls_unclear_error_is_not_sent_again(send):
    unclear = {"status": "EC003", "message": TRY_LATER}
    assert len(send("iiflcapital", "place", lambda: httpx.Response(429, json=unclear))) == 1


@pytest.mark.parametrize(
    ("name", "answer"),
    [("paytm", "a 500"), ("iiflcapital", "EC003 with a 200"), ("coindcx", "a 403 page")],
)
def test_a_read_is_still_repeated(monkeypatch, name, answer):
    fake_sleep_here(monkeypatch, lambda _seconds: None)
    api = load_plugin(monkeypatch, name)
    reads: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        reads.append(request.url.path)
        return UNCLEAR[answer]()

    use_network(monkeypatch, respond)
    api.get_order_book(SPECS[name].auth)
    assert len(reads) > len(set(reads))
