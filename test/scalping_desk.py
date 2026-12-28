"""A trader with a stop, a broker account and a clock, for the scalping exit tests.

A tick beyond the stop runs the shipped path: the monitor, the exit, the split
and single order services, the broker's plugin and the shared HTTP client. The
network, the clock and the databases are fakes, and the exchange itself fails
the test when more is sold than is open.
"""

from __future__ import annotations

import importlib
import inspect
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from weakref import WeakKeyDictionary

import greenlet
import httpx
import pytest
from broker_queue_clock import BrokerQueueClock
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

import restx_api  # noqa: F401  loads the services in the order the app does

# isort: split

from test_position_read_failure import SPECS, TOKEN

import blueprints.scalping as scalping
import extensions
import services.scalping_risk_monitor_service as monitor_module
from database import scalping_db
from events.scalping_events import StopExitEvent
from services import (
    place_order_service,
    positionbook_service,
    scalping_exit,
    split_order_service,
)
from services.scalping_risk_monitor_service import ScalpingRiskMonitor
from utils import httpx_client, order_outcome
from utils.lazy import LazyInit

SYMBOL = "NIFTY30DEC2626000CE"
LEG = {"symbol": SYMBOL, "exchange": "NFO", "product": "NRML"}
SECOND_LEG = {**LEG, "symbol": "NIFTY30DEC2626000PE"}
FREEZE = 1800
LOT = 75

XTS = ("compositedge", "fivepaisaxts", "ibulls", "iifl", "jainamxts", "rmoney", "wisdom")
NOREN = ("flattrade", "shoonya", "zebu", "tradesmart")


def _xts(order_id: str | None) -> dict:
    return {
        "type": "success",
        "code": "s-orders-0001",
        "description": "Request sent",
        "result": {"AppOrderID": order_id},
    }


def _noren(order_id: str | None) -> dict:
    answer = {"request_time": "10:48:03 20-05-2026", "stat": "Ok"}
    return answer if order_id is None else {**answer, "norenordno": order_id}


#: broker -> the answer to an accepted order, given its order number.
PLACED: dict[str, Callable[[str | None], Any]] = {
    "aliceblue": lambda n: {"status": "Ok", "message": "Success", "result": [{"brokerOrderId": n}]},
    "angel": lambda n: {"status": True, "message": "SUCCESS", "data": {"orderid": n}},
    "arrow": lambda n: {"status": "success", "data": {"orderNo": n}},
    "coindcx": lambda n: {"orders": [{"id": n, "status": "open"}]},
    "definedge": lambda n: {"status": "SUCCESS", "order_id": n},
    "deltaexchange": lambda n: {"success": True, "result": {"id": n, "product_id": 27}},
    "dhan": lambda n: {"orderId": n, "orderStatus": "PENDING"},
    "dhan_sandbox": lambda n: {"orderId": n, "orderStatus": "PENDING"},
    "firstock": lambda n: {"status": "success", "data": {"orderNumber": n}},
    "fivepaisa": lambda n: {
        "head": {"status": "0", "statusDescription": "Success"},
        "body": {"BrokerOrderID": int(n or 0), "Message": "Success", "Status": 0},
    },
    "fyers": lambda n: {"s": "ok", "code": 1101, "message": "Order submitted", "id": n},
    "groww": lambda n: {
        "status": "SUCCESS",
        "payload": {"groww_order_id": n, "order_status": "OPEN", "remark": "Placed"},
    },
    "hdfcsecurities": lambda n: {"status": "success", "data": {"order_id": n}},
    "hdfcsky": lambda n: {"status": "success", "data": {"oms_order_id": n}},
    "iiflcapital": lambda n: {"status": "Ok", "result": [{"status": "Ok", "brokerOrderId": n}]},
    "indmoney": lambda n: {"status": "success", "data": {"order_id": n}},
    "kotak": lambda n: {"stat": "Ok", "stCode": 200, "nOrdNo": n},
    "motilal": lambda n: {"status": "SUCCESS", "message": "Order placed", "uniqueorderid": n},
    "mstock": lambda n: {"status": "true", "message": "SUCCESS", "data": {"orderid": n}},
    "nubra": lambda n: {"orders": [{"intentOrderId": n}]},
    "nuvama": lambda n: {"data": {"oid": n}, "msgID": "1", "srvTm": "1"},
    "paytm": lambda n: {"status": "success", "message": "Placed", "data": [{"order_no": n}]},
    "pocketful": lambda n: {"status": "success", "data": {"oms_order_id": n}},
    "rupeezy": lambda n: {"status": "success", "data": {"order_id": n}},
    "sahi": lambda n: {"order_ids": [n] if n else []},
    "samco": lambda n: {"status": "Success", "orderNumber": n},
    "tradejini": lambda n: {"s": "ok", "d": {"orderId": n, "msg": "Order placed"}},
    "upstox": lambda n: {"status": "success", "data": {"order_ids": [n] if n else []}},
    "zerodha": lambda n: {"status": "success", "data": {"order_id": n}},
    **dict.fromkeys(XTS, _xts),
    **dict.fromkeys(NOREN, _noren),
}


class _Payload(dict):
    """A broker's order payload: whatever field a plugin reads is there."""

    def __missing__(self, key: str) -> str:
        return "1"


class _MasterContract:
    """A master contract that has one row for every symbol."""

    def __enter__(self) -> _MasterContract:
        return self

    def __exit__(self, *_error: object) -> None:
        return None

    def __getattr__(self, _name: str) -> Callable[..., _MasterContract]:
        return lambda *_args, **_kwargs: self

    def first(self) -> SimpleNamespace:
        return SimpleNamespace(brsymbol="SBIN", token=TOKEN, lotsize=1, exchange="NSE")

    def count(self) -> int:
        return 1


def load_plugin(monkeypatch: pytest.MonkeyPatch, name: str) -> Any:
    """A plugin's order module, with its symbol and account lookups answered."""
    import database.auth_db as auth_db
    import database.token_db as token_db

    is_dhan = name.startswith("dhan")
    monkeypatch.setenv("BROKER_API_KEY", "ID:::KEY" if is_dhan else "USER01:::CLIENT01:::CODE01")
    monkeypatch.setenv("BROKER_API_SECRET", "SECRET01")
    module = importlib.import_module(f"broker.{name}.api.order_api")
    lookups = {
        "get_br_symbol": lambda *_args: "SBIN-EQ",
        "get_token": lambda *_args: TOKEN,
        "get_oa_symbol": lambda *_args: "SBIN",
        "transform_data": lambda data, *_args, **_kwargs: _Payload(quantity=data["quantity"]),
        "resolve_instrument": lambda *_args: SimpleNamespace(
            instrumenttype="SPOT", brsymbol="B-SBIN", lotsize=1
        ),
        "_resolve_lotsize": lambda *_args: (1, None),
        "resolve_uid": lambda *_args: "USER01",
        "get_user_id": lambda *_args: "USER01",
        "verify_api_key": lambda *_args: "user",
    }
    for lookup, fake in lookups.items():
        for owner in (module, token_db, auth_db):
            if hasattr(owner, lookup):
                monkeypatch.setattr(owner, lookup, fake)
    # A plugin's own pacing outlives a test: it counts in module state.
    for pacer in ("consume", "apply_rate_limit"):
        if hasattr(module, pacer):
            monkeypatch.setattr(module, pacer, lambda *_args, **_kwargs: None)
    if name == "coindcx":
        import broker.coindcx.api.client as coindcx_client

        monkeypatch.setattr(coindcx_client, "consume", lambda *_args: None)
        monkeypatch.setattr(coindcx_client, "penalize", lambda *_args: 1.0)
    if name == "groww":
        import broker.groww.database.master_contract_db as master

        monkeypatch.setattr(master, "db_session", _MasterContract)
    return module


def load_whole_plugin(monkeypatch: pytest.MonkeyPatch, name: str) -> Any:
    """:func:`load_plugin` with the plugin's own order payload, for which some read a price."""
    mapping = importlib.import_module(f"broker.{name}.mapping.transform_data")
    data = importlib.import_module(f"broker.{name}.api.data")
    transform_data = getattr(mapping, "transform_data", None)
    module = load_plugin(monkeypatch, name)
    if hasattr(module, "transform_data"):
        monkeypatch.setattr(module, "transform_data", transform_data)
    contract = SimpleNamespace(
        **{"symbol": "SBIN", "brsymbol": "SBIN-EQ", "name": "SBIN", "token": TOKEN},
        **{"exchange": "NSE", "brexchange": "NSE", "instrumenttype": "EQ", "expiry": ""},
        **{"tick_size": 0.05, "lotsize": 1, "strike": 0},
    )
    lookups = {
        "get_br_symbol": lambda *_args: "SBIN-EQ",
        "get_token": lambda *_args: TOKEN,
        "get_symbol_info": lambda *_args: contract,
        "get_brexchange": lambda *_args: "NSE",
        "get_auth_token": lambda *_args: SPECS[name].auth,
        "get_feed_token": lambda *_args: "feed",
    }
    for owner in (module, mapping, data):
        for lookup, fake in lookups.items():
            if hasattr(owner, lookup):
                monkeypatch.setattr(owner, lookup, fake)
    return module


def fake_sleep_here(monkeypatch: pytest.MonkeyPatch, fake: Callable[[float], object]) -> None:
    """Fake ``time.sleep`` for the calling thread; threads of other tests keep the real one."""
    here, real = threading.get_ident(), time.sleep

    def sleep(seconds: float) -> None:
        (fake if threading.get_ident() == here else real)(seconds)

    monkeypatch.setattr(time, "sleep", sleep)


def use_network(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Answer every request of the shared client, below its own transport and hooks."""

    def respond(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        response = answer(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    client = LazyInit(httpx_client._create_http_client, name="fake")
    monkeypatch.setattr(httpx_client, "_client", client)


class Exchange:
    """A broker account with one position, which treats each order as ``script`` says.

    These orders are at the exchange afterwards:
        ``fill`` closes its quantity at once, ``rest`` waits in the book.
        ``lost`` fills and ``lost_resting`` waits, but the answer times out.
        ``gateway`` waits, and a gateway answers HTTP 502.
        ``slow`` fills, and the answer takes 30 seconds to time out.
        ``empty``, ``page`` and ``no_id`` fill, and the answer is an HTTP 200
        with nothing in it, a web page, or a success without an order number.
    These are not:
        ``refused`` and ``refused_200``, the broker's rejection with HTTP 400 or 200.
        ``lost_before``, which timed out on its way, and ``no_route``, which
        never left this machine.

    ``refused@5`` answers after five seconds, and so for each of them.

    After the script every order fills. ``faults`` holds what no exit may do. The
    desk's fixture fails the test for it: an error raised in here would end up in
    the plugin that sent the order. An order that opens more fills at once, and
    ``entry_takes`` is how many seconds its answer takes.
    """

    FILLS = ("fill", "lost", "slow", "empty", "page", "no_id")
    ABSENT = ("refused", "refused_200", "lost_before", "no_route")

    def __init__(
        self,
        clock: BrokerQueueClock,
        broker: str,
        opened: int,
        script: list[str],
        leg: dict[str, str] = LEG,
    ):
        self.leg = leg
        self.clock = clock
        self.broker = broker
        self.opened = opened
        self.entry_price = 100.0
        self.script = list(script)
        self.position_lag = 0.0
        self.entry_takes = 0.0
        self.position_answer: Callable[[], tuple] | None = None
        self.reads_hang_until = 0.0
        self.reads = 0
        self.placed: list[dict[str, Any]] = []
        self.asked: list[tuple[int, float]] = []
        self.added: list[tuple[int, float]] = []
        self.faults: list[str] = []
        self._orders_under_way: dict[object, dict] = {}

    # ------------------------------------------------------------- the network
    @contextmanager
    def order_under_way(self, order: dict) -> Iterator[None]:
        """Remember what this greenlet orders: every broker's payload differs."""
        self._orders_under_way[greenlet.getcurrent()] = order
        try:
            yield
        finally:
            self._orders_under_way.pop(greenlet.getcurrent(), None)

    def answer(self, request: httpx.Request) -> httpx.Response:
        time.sleep(0.02)
        if request.method == "GET":
            return httpx.Response(503, text="Service Unavailable")
        order = self._orders_under_way[greenlet.getcurrent()]
        response = self.place(order["action"], int(order["quantity"]))
        time.sleep(0.02)
        return response

    @property
    def orders_here(self) -> bool:
        """Whether the caller is sending an order for this position."""
        return greenlet.getcurrent() in self._orders_under_way

    def place(self, action: str, quantity: int) -> httpx.Response:
        if action != ("SELL" if self.opened > 0 else "BUY"):
            self.add(quantity if action == "BUY" else -quantity)
            time.sleep(self.entry_takes)
            return httpx.Response(200, json=PLACED[self.broker]("entry"))
        self.asked.append((quantity, self.clock.now))
        outcome, _at, delay = (self.script.pop(0) if self.script else "fill").partition("@")
        if outcome not in self.ABSENT:
            order: dict[str, Any] = {"quantity": quantity, "fills": [], "cancelled": False}
            if outcome in self.FILLS:
                order["fills"].append((quantity, self.clock.now))
            self.placed.append(order)
            if self.may_close() > abs(self.opened):
                self.faults.append(f"{self.may_close()} sent with {abs(self.opened)} open")
        if outcome == "slow" or delay:
            time.sleep(float(delay or 30))
        if outcome.startswith("lost") or outcome == "slow":
            raise httpx.ReadTimeout("no answer")
        if outcome == "no_route":
            raise httpx.ConnectError("no route to host")
        order_id = str(len(self.placed))
        return {
            "refused": lambda: httpx.Response(400, json=SPECS[self.broker].error),
            "refused_200": lambda: httpx.Response(200, json=SPECS[self.broker].error),
            "gateway": lambda: httpx.Response(502, text="<html>502 Bad Gateway</html>"),
            "empty": lambda: httpx.Response(200, content=b""),
            "page": lambda: httpx.Response(200, text="<html>Please wait</html>"),
            "no_id": lambda: httpx.Response(200, json=PLACED[self.broker](None)),
        }.get(outcome, lambda: httpx.Response(200, json=PLACED[self.broker](order_id)))()

    def positionbook(self) -> tuple[bool, dict, int]:
        time.sleep(max(0.02, self.reads_hang_until - self.clock.now))
        self.reads += 1
        if self.position_answer:
            return self.position_answer()
        shown = self.shown()
        rows = [{**self.leg, "quantity": str(shown)}] if shown else []
        return True, {"status": "success", "data": rows}, 200

    @property
    def is_busy(self) -> bool:
        """Whether an order is on its way."""
        return bool(self._orders_under_way)

    # ------------------------------------------------------------- the account
    def may_close(self) -> int:
        """What the orders at the exchange have closed or still can."""
        return sum(filled(o) if o["cancelled"] else o["quantity"] for o in self.placed)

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
        unseen = sum(abs(q) for q, when in self.added if when + self.position_lag > self.clock.now)
        return (abs(self.opened) - unseen - seen) * (1 if self.opened > 0 else -1)

    def fill(self, order: dict, quantity: int | None = None) -> None:
        """Fill a resting order, all of it unless told how much."""
        order["fills"].append((quantity or order["quantity"] - filled(order), self.clock.now))

    def add(self, quantity: int) -> None:
        """The trader opens more, which the position book shows as late as the rest."""
        self.opened += quantity
        self.added.append((quantity, self.clock.now))

    def new_position(self, opened: int, script: list[str] | None = None) -> None:
        """Everything before is settled, and the trader holds a new position."""
        self.opened = opened
        self.entry_price += 0.5
        self.placed = []
        self.asked = []
        self.script = list(script or [])


def filled(order: dict) -> int:
    return sum(quantity for quantity, _when in order["fills"])


class Desk:
    """The trader's side: the terminal's routes, and what it shows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, clock: BrokerQueueClock, broker: str):
        self.clock = clock
        self.broker = broker
        self.exchange = Exchange(clock, broker, 0, [])
        self.second = Exchange(clock, broker, 0, [], SECOND_LEG)
        self.mode = "live"
        self.notices: list[tuple[str, str]] = []
        self.shown: list[dict] = []
        self.alerts: list[StopExitEvent] = []
        self._monkeypatch = monkeypatch
        self._app = Flask(__name__)
        self._killed: list = []
        self.monitor: ScalpingRiskMonitor
        self.start_app()

    @property
    def errors(self) -> list[str]:
        return [message for status, message in self.notices if status == "error"]

    def start_app(self) -> None:
        """What a restart leaves: the database. Whatever was running is gone."""
        self._killed += self.clock._due
        self.clock._due.clear()
        self._monkeypatch.setattr(ScalpingRiskMonitor, "_instance", None)
        self.monitor = ScalpingRiskMonitor()
        for name, value in (
            ("_mode", lambda: self.mode),
            ("_resolve_auth", lambda: ("key", None, None)),
            ("_resolve_api_key", lambda: None),
            ("_what_is_left", lambda token: None),
            ("_username", lambda: "trader"),
        ):
            self._monkeypatch.setattr(self.monitor, name, value)
        self._monkeypatch.setattr(monitor_module, "scalping_risk_monitor", self.monitor)
        self._monkeypatch.setattr(extensions, "connect_listeners", [])
        self.clock.at(0, self.monitor.start)
        self.clock.run(0)

    def open_browser(self) -> list[dict]:
        """What a browser is shown when it connects."""
        before = len(self.shown)
        for listener in extensions.connect_listeners:
            listener("browser")
        return self.shown[before:]

    def open(self, quantity: int, script: list[str]) -> Exchange:
        """Hold ``quantity`` with a stop on it."""
        faults = self.exchange.faults
        self.exchange = Exchange(self.clock, self.broker, quantity, script)
        self.exchange.faults = faults
        self.set_stop()
        return self.exchange

    def open_second(self, quantity: int, script: list[str]) -> Exchange:
        """Hold another contract too, with a stop on it."""
        self.second = Exchange(self.clock, self.broker, quantity, script, SECOND_LEG)
        self.set_stop(exchange=self.second)
        scalping_db.track_symbol(**SECOND_LEG, mode=self.mode)
        return self.second

    def exchange_of(self, symbol: str) -> Exchange:
        return self.second if symbol == self.second.leg["symbol"] else self.exchange

    def answer(self, request: httpx.Request) -> httpx.Response:
        return (self.second if self.second.orders_here else self.exchange).answer(request)

    def positionbook(self) -> tuple[bool, dict, int]:
        """The book of the account. How it fails is up to the first contract."""
        ok, body, code = self.exchange.positionbook()
        shown = self.second.shown()
        if ok and shown:
            row = {**self.second.leg, "quantity": str(shown)}
            body = {**body, "data": [*body["data"], row]}
        return ok, body, code

    # ------------------------------------------------------------- what they press
    def press(self, route: Callable, body: dict | None = None, seconds: float = 60) -> tuple:
        """Call a route as the terminal does. Returns the answer and its HTTP status."""
        answers = []
        self.clock.at(0, lambda: answers.append(self.request(route, body)))
        self.clock.run(seconds)
        return answers[0]

    def request(self, route: Callable, body: dict | None = None) -> tuple:
        """:meth:`press` for a caller of the clock: it waits for the answer in the clock's time."""
        with self._app.test_request_context(json=body or {}):
            response = self._app.make_response(inspect.unwrap(route)())
            return response.get_json(), response.status_code

    def set_stop(self, distance: float = 5.0, exchange: Exchange | None = None) -> None:
        """Save a stop ``distance`` away from 100."""
        self.clock.at(0, lambda: self.save_stop(distance, exchange))
        self.clock.run(0)

    def save_stop(self, distance: float = 5.0, exchange: Exchange | None = None) -> None:
        """:meth:`set_stop` for a caller of the clock."""
        exchange = exchange or self.exchange
        is_long = exchange.opened > 0
        price = 100.0 - distance if is_long else 100.0 + distance
        body, _code = self.request(
            scalping.upsert_sl,
            {
                **exchange.leg,
                "side": "BUY" if is_long else "SELL",
                "entry_price": exchange.entry_price,
                "initial_sl": price,
                "current_sl": price,
                "is_active": True,
            },
        )
        assert body["status"] == "success", body

    def remove_stop(self) -> None:
        self.press(scalping.delete_sl, dict(LEG), seconds=0)

    def arm_again(self) -> tuple:
        return self.press(scalping.arm_sl_again, dict(LEG), seconds=0)

    def close_row(self, quantity: int) -> tuple:
        action = "SELL" if self.exchange.opened > 0 else "BUY"
        return self.press(scalping.close_leg, {**LEG, "action": action, "quantity": quantity})

    def close_all(self) -> tuple:
        scalping_db.track_symbol(**LEG, mode="live")
        return self.press(scalping.close_all)

    # ------------------------------------------------------------- what happens
    def tick(self, price: float = 90.0, leg: dict[str, str] = LEG) -> None:
        self.monitor._on_tick({**leg, "type": "market_data", "data": {"ltp": price}})

    def breach(self, seconds: int) -> None:
        """The price stays beyond the stop for ``seconds``, a tick every second."""
        price = 90.0 if self.exchange.opened > 0 else 110.0
        for second in range(seconds):
            self.clock.at(second, lambda: self.tick(price))
        self.clock.run(seconds)

    def stop_row(self) -> dict | None:
        """The stop as the terminal reads it, or None when there is none."""
        body, _code = self.press(scalping.get_sl_states, seconds=0)
        rows = body["data"]
        assert len(rows) <= 1
        return rows[0] if rows else None

    def stop_is_on(self) -> bool:
        stored = self.stop_row() is not None
        assert stored == bool(self.monitor._states)
        return stored


class Presses:
    """The trader's clicks, made in the clock's time beside a stop that sells."""

    def __init__(self, desk: Desk) -> None:
        self.desk = desk
        self.answers: list[tuple] = []
        self.took: list[float] = []

    def close_row(self, quantity: int | None = None, leg: dict[str, str] = LEG) -> None:
        """Close from the row, which still shows what was open when the stop fired."""
        exchange = self.desk.exchange_of(leg["symbol"])
        action = "SELL" if exchange.opened > 0 else "BUY"
        quantity = quantity or abs(exchange.opened)
        self._press(scalping.close_leg, {**leg, "action": action, "quantity": quantity})

    def close_all(self) -> None:
        self._press(scalping.close_all)

    def buy(self, quantity: int) -> None:
        """Enter again with the Buy key."""
        body, _code = self.desk.request(
            scalping.order, {**LEG, "action": "BUY", "quantity": quantity}
        )
        assert body["status"] == "success", body

    def remove(self) -> None:
        self._press(scalping.delete_sl, dict(LEG))

    def _press(self, route: Callable, body: dict | None = None) -> None:
        start = time.monotonic()
        self.answers.append(self.desk.request(route, body))
        self.took.append(time.monotonic() - start)


def once(desk: Desk, condition: Callable[[], bool], act: Callable[[], object]) -> None:
    """Do ``act`` in the moment ``condition`` comes true."""

    def wait() -> None:
        while not condition():
            time.sleep(0.001)
        act()

    desk.clock.at(0, wait)


def once_answered(desk: Desk, orders: int, act: Callable[[], object]) -> None:
    """Do ``act`` right after the answer to the stop's order number ``orders``."""
    exchange = desk.exchange
    once(desk, lambda: len(exchange.asked) == orders and not exchange.is_busy, act)


def fall_on(desk: Desk, seconds: float) -> None:
    """The price stays beyond the stop, ten ticks a second."""
    for tenth in range(int(seconds * 10)):
        desk.clock.at(tenth / 10, lambda: desk.tick(90.0))
    desk.clock.run(seconds)


def use_database(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> Any:
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(scalping_db, "db_session", session)
    monkeypatch.setattr(scalping_db, "engine", engine)
    return session


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> BrokerQueueClock:
    return BrokerQueueClock(monkeypatch)


@pytest.fixture
def make_desk(monkeypatch: pytest.MonkeyPatch, clock: BrokerQueueClock) -> Iterator[Callable]:
    """Builds a :class:`Desk` whose orders go through one broker's real plugin."""
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    scalping_db.Base.metadata.create_all(engine)
    session = use_database(monkeypatch, engine)
    contract: Any = SimpleNamespace(
        filter=lambda *_args: contract, first=lambda: SimpleNamespace(lotsize=LOT)
    )
    monkeypatch.setattr(
        "database.symbol.db_session",
        SimpleNamespace(query=lambda *_args: contract, remove=lambda: None),
    )
    monkeypatch.setattr(
        "database.qty_freeze_db.get_freeze_qty_for_option", lambda *_args, **_kwargs: FREEZE
    )
    monkeypatch.setattr(
        "services.order_router_service.hold_for_approval", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)
    monkeypatch.setattr(scalping, "_resolve_session_auth", lambda: (None, None, "key", None, None))
    for module in (monitor_module, scalping_exit):
        monkeypatch.setattr(module, "threading", ThreadsInTheClock(clock))
    for module in (httpx_client, order_outcome):
        monkeypatch.setattr(module, "_watch", _LocalToCaller())

    desks: list[Desk] = []

    def make(broker: str = "zerodha") -> Desk:
        module = load_plugin(monkeypatch, broker)
        for service in (place_order_service, positionbook_service, split_order_service):
            monkeypatch.setattr(
                service, "get_auth_token_broker", lambda *_a, **_k: (SPECS[broker].auth, broker)
            )
            for name, value in (
                ("get_analyze_mode", lambda: False),
                ("bus", SimpleNamespace(publish=lambda _event: None)),
            ):
                if hasattr(service, name):
                    monkeypatch.setattr(service, name, value)
        desk = Desk(monkeypatch, clock, broker)
        desks.append(desk)
        monkeypatch.setattr(scalping, "_current_mode", lambda: desk.mode)
        send = module.place_order_api

        def place_order_api(order: dict, auth: str) -> tuple:
            with desk.exchange_of(order["symbol"]).order_under_way(dict(order)):
                return send(order, auth)

        monkeypatch.setattr(module, "place_order_api", place_order_api)
        monkeypatch.setattr(
            positionbook_service, "get_positionbook", lambda **_auth: desk.positionbook()
        )
        use_network(monkeypatch, desk.answer)

        def emit(event: str, data: dict, **to: str) -> None:
            if event == "order_notification":
                desk.shown.append(data)
                if not to:
                    desk.notices.append((data["status"], data["message"]))

        monkeypatch.setattr(extensions.socketio, "emit", emit)
        monkeypatch.setattr(monitor_module, "bus", SimpleNamespace(publish=desk.alerts.append))
        return desk

    yield make
    session.remove()
    engine.dispose()
    assert [fault for desk in desks for fault in desk.exchange.faults + desk.second.faults] == []


@pytest.fixture
def desk(make_desk: Callable[..., Desk]) -> Desk:
    return make_desk()


@pytest.fixture
def presses(desk: Desk) -> Presses:
    scalping_db.track_symbol(**LEG, mode="live")
    return Presses(desk)


class _LocalToCaller:
    """``threading.local`` for the callers of a clock, who share one real thread."""

    def __init__(self) -> None:
        self.__dict__["_values"] = WeakKeyDictionary()

    def __getattr__(self, name: str) -> Any:
        try:
            return self._values[greenlet.getcurrent()][name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name: str, value: object) -> None:
        self._values.setdefault(greenlet.getcurrent(), {})[name] = value


class _ClockLock:
    """A lock that waits in the clock's time. Every caller is in one real thread."""

    def __init__(self) -> None:
        self._is_taken = False

    def acquire(self, timeout: float = 600.0) -> bool:
        deadline = time.monotonic() + timeout
        while self._is_taken:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        self._is_taken = True
        return True

    def release(self) -> None:
        self._is_taken = False

    def __enter__(self) -> None:
        assert self.acquire(), "a lock was not given back"

    def __exit__(self, *_error: object) -> None:
        self.release()


class _ClockEvent:
    """An event that is waited for in the clock's time."""

    def __init__(self) -> None:
        self._is_set = False

    def set(self) -> None:
        self._is_set = True

    def clear(self) -> None:
        self._is_set = False

    def wait(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while not self._is_set and time.monotonic() < deadline:
            time.sleep(0.01)
        return self._is_set


class ThreadsInTheClock:
    """The threading module, whose threads, locks and events run in the clock's time."""

    Lock = _ClockLock
    Event = _ClockEvent

    def __init__(self, clock: BrokerQueueClock) -> None:
        self._clock = clock

    def __getattr__(self, name: str) -> Any:
        return getattr(importlib.import_module("threading"), name)

    def Thread(  # noqa: N802 - it stands in for threading.Thread
        self, target: Callable, args: tuple = (), **_kwargs: object
    ) -> SimpleNamespace:
        return SimpleNamespace(
            start=lambda: self._clock.at(0, lambda: target(*args)), is_alive=lambda: False
        )
