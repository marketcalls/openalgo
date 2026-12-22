"""A stop keeps protecting its position until all of it is closed, and never sells more.

A tick below the stop runs the shipped path: the monitor, the exit route, the
split and single order services, the Flattrade plugin and the shared HTTP
client's own transport. The clock, the broker and the databases are fakes.
"""

from __future__ import annotations

import inspect
import json
import random
import threading
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from broker_queue_clock import BrokerQueueClock
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool
from test_flattrade_order_delay import (  # noqa: F401
    ORDER,
    OVER_LIMIT,
    QUOTE,
    broker,
    clock,
)

import blueprints.scalping as scalping
import extensions
import services.scalping_risk_monitor_service as mod
from broker.flattrade.api import data as flattrade_data
from broker.flattrade.api import order_api
from broker.flattrade.mapping import order_data as mapping
from database import scalping_db
from services import (
    orderbook_service,
    place_order_service,
    positionbook_service,
    split_order_service,
)
from services.scalping_risk_monitor_service import ScalpingRiskMonitor
from utils import httpx_client, runtime

SYMBOL = ORDER["symbol"]
FREEZE = 1800
LEG = {"symbol": SYMBOL, "exchange": "NFO", "product": "NRML"}
KEY = mod._slkey(SYMBOL, "NFO", "NRML")


class Exchange:
    """A Flattrade account with one open position, which fills orders as told.

    ``script`` says what happens to each order in turn: it can ``fill``, ``rest``
    in the book, be ``refused``, or be ``refused_200`` (the same refusal with
    HTTP 200). The other words name an order whose answer never came: ``lost``
    filled, ``lost_resting`` rests, ``lost_before`` never reached the exchange,
    and ``gateway`` rests while a gateway answered HTTP 502. After the script
    every order fills.
    """

    def __init__(
        self,
        clock: BrokerQueueClock,  # noqa: F811
        opened: int,
        script: list[str],
    ) -> None:
        self.clock = clock
        self.opened = opened
        self.script = list(script)
        self.position_lag = 0.0
        self.order_book: list | dict | None = None
        self.position_answer: httpx.Response | None = None
        self.placed: list[dict] = []
        self.asked: list[tuple[int, float]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        time.sleep(0.04)
        if endpoint == "GetQuotes":
            return httpx.Response(200, json=QUOTE)
        if endpoint == "PositionBook" and self.position_answer:
            return self.position_answer
        if endpoint == "PositionBook":
            row = {"stat": "Ok", "tsym": SYMBOL, "exch": "NFO", "prd": "M", "token": "1"}
            return httpx.Response(200, json=[{**row, "netqty": str(self.shown())}])
        if endpoint == "OrderBook":
            rows = self.order_book if self.order_book is not None else self.rows()
            return httpx.Response(200, json=rows or {"stat": "Not_Ok", "emsg": "no data"})
        assert endpoint == "PlaceOrder"
        return self.place(json.loads(parse_qs(request.content.decode())["jData"][0]))

    def place(self, order: dict) -> httpx.Response:
        assert order["trantype"] == ("S" if self.opened > 0 else "B"), "the wrong side"
        quantity = int(order["qty"])
        self.asked.append((quantity, self.clock.now))
        outcome = self.script.pop(0) if self.script else "fill"
        if outcome in ("refused", "refused_200"):
            status = 200 if outcome == "refused_200" else 400
            return httpx.Response(status, json={"stat": "Not_Ok", "emsg": "RED:Margin"})
        if outcome != "lost_before":
            filled = quantity if outcome in ("fill", "lost") else 0
            self.placed.append(
                {
                    "id": str(len(self.placed) + 1),
                    "quantity": quantity,
                    "fills": [(filled, self.clock.now)],
                    "status": "COMPLETE" if filled else "OPEN",
                }
            )
            assert self.may_close() <= abs(self.opened), "more sold than is open"
        if outcome.startswith("lost"):
            raise httpx.ReadTimeout("no answer")
        if outcome == "gateway":
            return httpx.Response(502, text="<html>502 Bad Gateway</html>")
        return httpx.Response(200, json={"stat": "Ok", "norenordno": self.placed[-1]["id"]})

    def rows(self) -> list[dict]:
        return [
            {
                "token": "1",
                "exch": "NFO",
                "tsym": SYMBOL,
                "prd": "M",
                "prctyp": "LMT",
                "prc": "100",
                "trantype": "S" if self.opened > 0 else "B",
                "norenordno": order["id"],
                "qty": str(order["quantity"]),
                "status": order["status"],
                "fillshares": str(filled(order)),
            }
            for order in self.placed
        ]

    def may_close(self) -> int:
        """What the orders at the exchange have closed or still can."""
        return sum(filled(o) if o["status"] == "CANCELED" else o["quantity"] for o in self.placed)

    def left(self) -> int:
        """What is truly open, without a sign."""
        return abs(self.opened) - sum(filled(o) for o in self.placed)

    def shown(self) -> int:
        """What the position book shows, which can be late."""
        seen = sum(
            quantity
            for order in self.placed
            for quantity, when in order["fills"]
            if when + self.position_lag <= self.clock.now
        )
        return (abs(self.opened) - seen) * (1 if self.opened > 0 else -1)

    def fill(self, order: dict, quantity: int | None = None) -> None:
        """Fill a resting order, all of it unless told how much."""
        quantity = quantity or order["quantity"] - filled(order)
        order["fills"].append((quantity, self.clock.now))
        if filled(order) == order["quantity"]:
            order["status"] = "COMPLETE"


def filled(order: dict) -> int:
    return sum(quantity for quantity, _when in order["fills"])


class Desk:
    """A trader with an open position and a stop on it."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        clock: BrokerQueueClock,  # noqa: F811
    ) -> None:
        self.clock = clock
        self.monitor = ScalpingRiskMonitor()
        self.notices: list[str] = []
        self.exchange: Exchange
        self._monkeypatch = monkeypatch
        self.start_app()

    def start_app(self) -> None:
        """What a restart leaves: the database, and a monitor that knows nothing."""
        for name in (
            "_states",
            "_last_exit_attempt",
            "_failed_exits",
            "_exit_records",
            "_finished_since",
            "_last_notice",
            "_last_persist",
            "_last_emit",
            "_cleared",
        ):
            self._monkeypatch.setattr(self.monitor, name, {}, raising=False)
        self._monkeypatch.setattr(self.monitor, "_exit_inflight", set())
        self.monitor.sync()

    def open(self, quantity: int, script: list[str]) -> Exchange:
        self.exchange = Exchange(self.clock, quantity, script)
        self.set_stop()
        return self.exchange

    def set_stop(self) -> None:
        self.is_long = self.exchange.opened > 0
        side = "BUY" if self.is_long else "SELL"
        scalping_db.upsert_sl_state(
            {
                **LEG,
                "side": side,
                "entry_price": 100.0,
                "initial_sl": 95.0 if side == "BUY" else 105.0,
                "current_sl": 95.0 if side == "BUY" else 105.0,
                "mode": "live",
            }
        )
        self.monitor.sync()

    def breach(self, seconds: int) -> None:
        """The price stays beyond the stop for ``seconds``, a tick every second."""
        price = 90.0 if self.is_long else 110.0
        tick = {**LEG, "type": "market_data", "data": {"ltp": price}}
        for second in range(seconds):
            self.clock.at(second, lambda: self.monitor._on_tick(tick))
        self.clock.run(seconds)

    def stop_is_on(self) -> bool:
        stored = bool(scalping_db.get_active_sl_states(mode="live"))
        assert stored == (KEY in self.monitor._states)
        return stored


@pytest.fixture
def desk(
    monkeypatch: pytest.MonkeyPatch,
    clock: BrokerQueueClock,  # noqa: F811
    broker: object,  # noqa: F811
) -> Iterator[Desk]:
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    scalping_db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(bind=engine))
    monkeypatch.setattr(scalping_db, "db_session", session)
    symbols: Any = SimpleNamespace(
        filter=lambda *_a: symbols, first=lambda: SimpleNamespace(lotsize=75)
    )
    monkeypatch.setattr(
        "database.symbol.db_session",
        SimpleNamespace(query=lambda *_a: symbols, remove=lambda: None),
    )
    monkeypatch.setattr(
        "database.qty_freeze_db.get_freeze_qty_for_option", lambda *_a, **_k: FREEZE
    )
    monkeypatch.setattr("services.order_router_service.hold_for_approval", lambda *_a, **_k: None)
    monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)
    for service in (
        orderbook_service,
        place_order_service,
        positionbook_service,
        split_order_service,
    ):
        monkeypatch.setattr(
            service, "get_auth_token_broker", lambda *_a, **_k: ("token", "flattrade")
        )
        for name, value in (
            ("get_analyze_mode", lambda: False),
            ("bus", SimpleNamespace(publish=lambda _event: None)),
        ):
            if hasattr(service, name):
                monkeypatch.setattr(service, name, value)
    for name in ("get_oa_symbol", "get_symbol"):
        monkeypatch.setattr(mapping, name, lambda *_a: SYMBOL)

    monitor = ScalpingRiskMonitor()
    monkeypatch.setattr(monitor, "_mode", lambda: "live")
    monkeypatch.setattr(monitor, "_resolve_auth", lambda: ("key", None, None))
    monkeypatch.setattr(monitor, "_resolve_api_key", lambda: None)
    monkeypatch.setattr(monitor, "_ws", None)
    monkeypatch.setattr(monitor, "_subscribed", set())
    monkeypatch.setattr(
        mod, "threading", SimpleNamespace(Thread=_caller_of(clock), Lock=threading.Lock)
    )
    desk = Desk(monkeypatch, clock)

    def emit(event: str, data: dict) -> None:
        if event == "order_notification":
            desk.notices.append(data["message"])

    monkeypatch.setattr(extensions.socketio, "emit", emit)

    def answer(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        return desk.exchange(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", answer)
    client = httpx_client._create_http_client()
    for module in (order_api, flattrade_data):
        monkeypatch.setattr(module, "get_httpx_client", lambda: client)
    yield desk
    session.remove()
    engine.dispose()


def _caller_of(clock: BrokerQueueClock) -> Callable[..., SimpleNamespace]:  # noqa: F811
    """A stand-in for threading.Thread whose work runs in the clock's time."""

    def thread(target: Callable, args: tuple = (), **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(start=lambda: clock.at(0, lambda: target(*args)))

    return thread


# ---------------------------------------------------------------- the whole split


@pytest.mark.parametrize("opened", [3600, -3600, 75], ids=["long", "short", "one order"])
def test_a_stop_closes_the_position_and_goes(desk, opened) -> None:
    exchange = desk.open(opened, [])
    desk.breach(5)
    assert exchange.left() == 0
    assert not desk.stop_is_on()
    assert desk.notices == []


@pytest.mark.parametrize("refusal", ["refused", "refused_200"])
@pytest.mark.parametrize("opened", [3600, 75], ids=["split", "one order"])
def test_a_stop_whose_orders_are_all_refused_stays_and_tries_again(desk, opened, refusal) -> None:
    exchange = desk.open(opened, [refusal] * 200)
    desk.breach(120)
    assert exchange.placed == []
    assert desk.stop_is_on()
    assert len(desk.notices) == 1

    exchange.script.clear()
    desk.breach(20)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_broker_that_keeps_refusing_is_not_asked_in_a_fast_loop(desk) -> None:
    exchange = desk.open(75, ["refused"] * 200)
    desk.breach(120)
    asked = [when for _quantity, when in exchange.asked]
    waits = [later - earlier for earlier, later in zip(asked, asked[1:], strict=False)]
    assert all(
        least <= wait < least + 2 for least, wait in zip([3, 6, 12, 15, 15], waits, strict=False)
    )
    assert len(asked) <= 11


# --------------------------------------------------------------- part of the split


def test_only_the_refused_part_is_sent_again(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(3)
    assert desk.stop_is_on()
    assert "1 of 2 exit orders" in desk.notices[0]
    assert "for 1800 of 3600" in desk.notices[0]
    desk.breach(30)
    assert [quantity for quantity, _when in exchange.asked] == [1800, 1800, 1800]
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_an_accepted_order_that_has_not_filled_is_not_sold_twice(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused", "rest"])
    desk.breach(60)
    assert [quantity for quantity, _when in exchange.asked] == [1800, 1800, 1800]
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


def test_a_position_book_that_is_late_does_not_sell_twice(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused", "refused"])
    exchange.position_lag = 10.0
    desk.breach(60)
    assert exchange.left() == 0
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


def test_what_a_cancelled_order_left_open_is_sold(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused", "refused"])
    desk.breach(2)
    exchange.fill(exchange.placed[0], 600)
    exchange.placed[0]["status"] = "CANCELED"
    desk.breach(90)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_an_order_rejected_after_it_was_accepted_is_sold_again(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused", "refused"])
    desk.breach(2)
    exchange.placed.pop()["status"] = "REJECTED"
    exchange.order_book = [
        {
            "token": "1",
            "exch": "NFO",
            "tsym": SYMBOL,
            "prd": "M",
            "prctyp": "LMT",
            "trantype": "S",
            "norenordno": "1",
            "qty": "1800",
            "status": "REJECTED",
        }
    ]
    desk.breach(20)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_restart_remembers_what_was_sent(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused", "refused"])
    desk.breach(2)
    desk.start_app()
    desk.breach(60)
    assert exchange.may_close() == 3600


def test_nothing_is_sent_while_the_order_book_cannot_be_read(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused"])
    exchange.order_book = {"stat": "Not_Ok", "emsg": "Server Timeout"}
    desk.breach(60)
    assert len(exchange.asked) == 2
    assert desk.stop_is_on()
    assert "close what is left yourself" in desk.notices[-1]


def test_a_record_that_cannot_be_stored_is_still_used(desk, monkeypatch) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(scalping_db, "save_exit_record", fail)
    exchange = desk.open(3600, ["rest", "refused", "rest"])
    desk.breach(60)
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


# --------------------------------------------------------------- an answer was lost


@pytest.mark.parametrize("opened", [3600, 75], ids=["split", "one order"])
@pytest.mark.parametrize("outcome", ["lost_resting", "lost_before", "gateway"])
def test_an_order_whose_answer_was_lost_is_not_sent_again(desk, opened, outcome) -> None:
    exchange = desk.open(opened, [outcome])
    desk.breach(300)
    orders = 1 if opened == 75 else 2
    assert len(exchange.asked) == orders
    assert desk.stop_is_on()
    assert "its answer was lost" in desk.notices[-1]
    assert len(desk.notices) == 2

    exchange.opened -= exchange.left()
    desk.breach(20)
    assert len(exchange.asked) == orders
    assert not desk.stop_is_on()


@pytest.mark.parametrize("script", [["fill", "lost"], ["lost", "lost"]])
def test_a_retry_after_everything_filled_sends_nothing(desk, script) -> None:
    exchange = desk.open(3600, script)
    desk.breach(10)
    assert len(exchange.asked) == 2
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_stop_the_trader_sets_again_starts_afresh(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(30)
    assert len(exchange.asked) == 1
    scalping_db.delete_sl_state(**LEG, mode="live")
    desk.monitor.sync()
    desk.set_stop()
    desk.breach(5)
    assert exchange.left() == 0


def test_a_lost_answer_holds_the_exit_back_for_the_whole_session(desk) -> None:
    """The clock starts at 13:30 IST; commodities trade until late in the evening."""
    exchange = desk.open(75, ["lost_resting"])
    desk.breach(2)
    desk.clock.run(10 * 3600)
    desk.breach(30)
    assert len(exchange.asked) == 1
    assert desk.stop_is_on()


def test_the_next_session_starts_afresh(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused", "refused"])
    desk.breach(2)
    desk.clock.run(18 * 3600)
    exchange.order_book = {"stat": "Not_Ok", "emsg": "no data"}
    desk.breach(5)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


# --------------------------------------------------------------- whatever happens


@pytest.mark.parametrize("seed", range(60))
def test_whatever_the_broker_does_a_stop_never_sells_more_than_is_open(desk, seed) -> None:
    """The exchange itself fails the test when more could be sold than is open."""
    chance = random.Random(seed)
    outcomes = ["fill", "rest", "refused", "refused_200"]
    if seed % 2:
        outcomes += ["lost", "lost_resting", "lost_before", "gateway"]
    script = [chance.choice(outcomes) for _ in range(chance.randint(1, 12))]
    exchange = desk.open(chance.choice([75, 1800, 3600, 5400, -5400, 4125]), script)
    exchange.position_lag = chance.choice([0.0, 2.0, 8.0])
    for _ in range(12):
        desk.breach(chance.randint(1, 25))
        for order in exchange.placed:
            if order["status"] != "OPEN":
                continue
            if chance.random() < 0.6:
                exchange.fill(order, chance.choice([None, 75]))
            elif chance.random() < 0.3:
                order["status"] = "CANCELED"
        if chance.random() < 0.2:
            desk.start_app()
    if seed % 2 == 0 and desk.stop_is_on():
        for order in exchange.placed:
            if order["status"] == "OPEN":
                exchange.fill(order)
        exchange.script.clear()
        desk.breach(90)
        assert exchange.left() == 0
        assert not desk.stop_is_on()


# ---------------------------------------------------- the position cannot be read


def not_ok(emsg: str) -> dict:
    return {"json": {"stat": "Not_Ok", "emsg": emsg}}


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, not_ok("Session Expired :  Invalid Session Key")),
        (200, not_ok("Server Timeout :  ")),
        (502, {"text": "<html>502 Bad Gateway</html>"}),
        (200, {"json": OVER_LIMIT}),
        (200, {"json": [{"stat": "Ok", "tsym": SYMBOL, "exch": "NFO", "prd": "M", "netqty": "?"}]}),
    ],
    ids=["session expired", "server timeout", "html 502", "over limit", "not a number"],
)
def test_a_position_that_cannot_be_read_is_not_taken_for_flat(desk, status, body) -> None:
    exchange = desk.open(75, [])
    exchange.position_answer = httpx.Response(status, **body)
    desk.breach(60)
    assert exchange.asked == []
    assert desk.stop_is_on()

    exchange.position_answer = None
    desk.breach(20)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_position_read_without_a_turn_is_not_taken_for_flat(desk, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: True)
    exchange = desk.open(75, [])
    full = [desk.clock.now] * 110
    order_api.DATA_LIMITER._sent.every[:] = full
    order_api.DATA_LIMITER._sent.orders[:] = full
    desk.breach(40)
    assert exchange.asked == []
    assert desk.stop_is_on()

    desk.breach(40)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("emsg", ["no data", 'Error Occurred : 5 "no data"'])
def test_a_stop_without_a_position_goes(desk, emsg) -> None:
    exchange = desk.open(75, [])
    exchange.position_answer = httpx.Response(200, **not_ok(emsg))
    desk.breach(5)
    assert exchange.asked == []
    assert not desk.stop_is_on()


@pytest.mark.parametrize(
    ("emsg", "answer"),
    [
        ("no data", (True, {"status": "success", "data": []}, 200)),
        (
            "Session Expired",
            (
                False,
                {
                    "status": "error",
                    "message": "Your Flattrade positions could not be read: Session Expired",
                },
                500,
            ),
        ),
    ],
    ids=["empty", "failed"],
)
def test_the_positions_page_tells_an_empty_book_from_a_failed_read(
    desk, monkeypatch, emsg, answer
) -> None:
    monkeypatch.setattr(order_api, "get_positions", lambda _auth: not_ok(emsg)["json"])
    assert positionbook_service.get_positionbook(api_key="key") == answer


# ----------------------------------------------------------------- what a click says


def press(desk: Desk, monkeypatch: pytest.MonkeyPatch, route: Callable, body: dict) -> tuple:
    """Answer a scalping route as its caller sees it."""
    monkeypatch.setattr(
        scalping, "_resolve_session_auth", lambda: ("token", "flattrade", "key", None, None)
    )
    monkeypatch.setattr(scalping, "_current_mode", lambda: "live")
    app = Flask(__name__)
    answers = []

    def click() -> None:
        with app.test_request_context(json=body):
            response = app.make_response(inspect.unwrap(route)())
            answers.append((response.get_json(), response.status_code))

    desk.clock.at(0, click)
    desk.clock.run(60)
    return answers[0]


CLOSE = {**LEG, "action": "SELL", "quantity": 3600}


@pytest.mark.parametrize(
    ("script", "said"),
    [
        (["refused"] * 2, "None of the 2 exit orders"),
        (["fill", "refused"], "1 of 2 exit orders"),
        (["fill", "refused_200"], "1 of 2 exit orders"),
    ],
)
def test_closing_a_row_reports_what_went_out(desk, monkeypatch, script, said) -> None:
    desk.open(3600, script)
    body, code = press(desk, monkeypatch, scalping.close_leg, CLOSE)
    assert (body["status"], code) == ("error", 502)
    assert said in body["message"]


def test_closing_a_row_in_full_is_a_success(desk, monkeypatch) -> None:
    exchange = desk.open(3600, [])
    body, code = press(desk, monkeypatch, scalping.close_leg, CLOSE)
    assert (body["status"], code) == ("success", 200)
    assert exchange.left() == 0


def test_close_all_reports_a_position_it_could_not_close(desk, monkeypatch) -> None:
    scalping_db.track_symbol(**LEG, mode="live")
    desk.open(3600, ["fill", "refused"])
    body, code = press(desk, monkeypatch, scalping.close_all, {})
    assert (body["status"], code) == ("error", 502)
    assert "0 of 1 scalping positions were closed" in body["message"]
    assert "for 1800 of 3600" in body["message"]


def test_close_all_reports_a_success_when_everything_went_out(desk, monkeypatch) -> None:
    scalping_db.track_symbol(**LEG, mode="live")
    exchange = desk.open(3600, [])
    body, code = press(desk, monkeypatch, scalping.close_all, {})
    assert (body["status"], code) == ("success", 200)
    assert exchange.left() == 0


@pytest.mark.parametrize("quantity", [3600, 75], ids=["split", "one order"])
def test_an_exit_waiting_for_approval_is_answered_as_before(desk, monkeypatch, quantity) -> None:
    held = {"status": "success", "mode": "semi_auto", "pending_order_id": 7}
    monkeypatch.setattr(
        "services.order_router_service.hold_for_approval", lambda *_a, **_k: (True, held, 200)
    )
    exchange = desk.open(3600, [])
    answer = scalping._reducing_exit(SYMBOL, "NFO", "NRML", "SELL", quantity, None, None, "key")
    assert answer == (True, held, 200)
    assert exchange.asked == []
