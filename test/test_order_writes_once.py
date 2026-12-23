"""An order, a change or a cancel whose answer is unclear goes to the broker once.

Every plugin under ``broker/`` is picked up by itself. Each one's real module
runs over the real shared client and a fake network that gives an answer from
which nobody can tell whether the broker took the request. Sent again, a second
order can fill, so the broker must get exactly one. No broker account and no
network are involved.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, NamedTuple

import httpx
import pytest
from broker_plugins import TOKEN, _Payload, load_plugin, use_network

from test.test_position_read_failure import SPECS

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
    "no connection": lambda: _raise(httpx.ConnectTimeout("no connection")),
    "a timeout after sending": lambda: _raise(httpx.ReadTimeout("no answer")),
    "a dropped connection": lambda: _raise(httpx.RemoteProtocolError("server disconnected")),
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
        patch(time, "sleep", lambda _seconds: None)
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
        for name in ("paytm", "coindcx")
        for answer in (
            "a timeout after sending",
            "a dropped connection",
            "a 500",
            "a 502 page",
            "a 503 page",
            "a 504 page",
            "an empty 200",
            "an unreadable 200",
        )
    ],
    ("coindcx", "a 403 page"),
    ("iiflcapital", "EC003 with a 200"),
    ("iiflcapital", "EC003 with a 400"),
    ("iiflcapital", "try later with a 500"),
]


@pytest.mark.parametrize("write", ["place", "modify", "cancel"])
@pytest.mark.parametrize(("name", "answer"), TOLD_TO_CHECK)
def test_the_trader_is_told_to_check_the_order_book(plugin_answer, name, answer, write):
    reply = plugin_answer(name, write, UNCLEAR[answer])
    body, status = (reply[1], reply[0].status) if write == "place" else reply
    assert status != 200
    assert body["status"] == "error"
    assert "may have been" in body["message"] or "may already" in body["message"]
    assert "order book" in body["message"]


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
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    api = load_plugin(monkeypatch, name)
    reads: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        reads.append(request.url.path)
        return UNCLEAR[answer]()

    use_network(monkeypatch, respond)
    api.get_order_book(SPECS[name].auth)
    assert len(reads) > len(set(reads))
