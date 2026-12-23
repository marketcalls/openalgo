"""A GTT placed before a restart fires when its price is reached, in all three evaluators.

An engine that saw the GTT placed watches it from memory. After a restart the
only way to it is the query for every active leg, so these tests start each
evaluator after the GTT is in the database.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from sandbox_ledger import COIN, FUTURE, Ledger, close_account, open_account
from test_gthread_sandbox_support import quote, run_in_thread

USER = "sandbox_gtt_restart"
Tick = Callable[[float], None]


@dataclass(frozen=True)
class Market:
    """An instrument at ``last``, with a trigger on each side and the price just short of it."""

    symbol: str
    exchange: str
    product: str
    quantity: int
    last: float
    low: float
    above_low: float
    high: float
    below_high: float


MARKETS = [
    Market("RELIANCE", "NSE", "CNC", 10, 100, 95, 95.05, 110, 109.95),
    Market(FUTURE, "NFO", "NRML", 10, 100, 95, 95.05, 110, 109.95),
    Market(COIN, "CRYPTO", "NRML", 5000, 0.09, 0.0849, 0.08495, 0.0951, 0.09505),
]


@pytest.fixture(params=MARKETS, ids=lambda market: market.exchange)
def market(request: pytest.FixtureRequest) -> Market:
    chosen: Market = request.param
    return chosen


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    """An account in a database where nothing rests but what the test places."""
    from database.sandbox_db import SandboxOrders, db_session
    from sandbox import websocket_execution_engine as wse
    from sandbox.resting_orders import PENDING_ORDER_STATUSES

    open_account(monkeypatch, USER)
    SandboxOrders.query.filter(SandboxOrders.order_status.in_(PENDING_ORDER_STATUSES)).delete()
    db_session.commit()
    db_session.remove()
    monkeypatch.setattr(wse, "_websocket_execution_engine", None)
    yield Ledger(USER)
    close_account()


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    """The GTT and trigger of each leg the evaluator last got from the real list."""
    from sandbox import gtt_manager

    legs: list[tuple[str, float]] = []
    read = gtt_manager.get_active_legs

    def record() -> list[Any]:
        rows = read()
        legs[:] = [(g.gtt_id, float(leg.trigger_price)) for leg, g in rows if g.user_id == USER]
        return rows

    monkeypatch.setattr(gtt_manager, "get_active_legs", record)
    return legs


@pytest.fixture(params=["polling", "websocket", "catch-up"])
def restart(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, market: Market
) -> Callable[[], Tick]:
    """Start this evaluator anew; what it returns shows it a price."""
    from sandbox.execution_engine import ExecutionEngine

    seen = {"ltp": market.last}
    here = (market.symbol, market.exchange)
    monkeypatch.setattr(ExecutionEngine, "_fetch_quote", lambda *_: quote(seen["ltp"]))
    monkeypatch.setattr(
        ExecutionEngine,
        "_fetch_quotes_batch",
        lambda _self, wanted: {here: quote(seen["ltp"])} if here in wanted else {},
    )

    def start_websocket() -> Callable[[dict[str, Any]], None]:
        from sandbox.websocket_execution_engine import WebSocketExecutionEngine

        callbacks: list[Callable[[dict[str, Any]], None]] = []
        engine = WebSocketExecutionEngine()
        feed = SimpleNamespace(subscribe_critical=lambda callback, **_: callbacks.append(callback))
        monkeypatch.setattr(engine, "market_data_service", feed)
        monkeypatch.setattr(engine, "_subscribe_ws_symbols", lambda *_: None)
        monkeypatch.setattr(engine, "_unsubscribe_ws_symbols", lambda *_: None)
        monkeypatch.setattr(engine, "_start_health_monitor", lambda: None)
        run_in_thread(engine.start)
        return callbacks[0]

    def start() -> Tick:
        from sandbox.catch_up_processor import catch_up_gtts

        if request.param == "websocket":
            deliver = start_websocket()
        elif request.param == "polling":
            engine = ExecutionEngine()

        def tick(ltp: float) -> None:
            seen["ltp"] = ltp
            data = {"symbol": market.symbol, "exchange": market.exchange, "data": {"ltp": ltp}}
            if request.param == "websocket":
                run_in_thread(lambda: deliver(data))
            elif request.param == "polling":
                run_in_thread(engine.check_and_execute_pending_orders)
            else:
                run_in_thread(catch_up_gtts)

        return tick

    return start


def _place(market: Market, **triggers: Any) -> str:
    from sandbox.gtt_manager import GTTManager

    order = {
        "symbol": market.symbol,
        "exchange": market.exchange,
        "action": "BUY",
        "product": market.product,
        "quantity": market.quantity,
        "pricetype": "LIMIT",
        **triggers,
    }
    ok, response, _ = run_in_thread(lambda: GTTManager(USER).place_gtt(order, market.last))
    assert ok, response
    trigger_id: str = response["trigger_id"]
    return trigger_id


def _state(trigger_id: str) -> tuple[str, bool, list[str]]:
    """The GTT's status, whether it holds margin, and the status of each leg."""
    from database.sandbox_db import SandboxGTT

    def read() -> tuple[str, bool, list[str]]:
        gtt = SandboxGTT.query.filter_by(gtt_id=trigger_id).one()
        return gtt.gtt_status, gtt.margin_blocked > 0, [leg.leg_status for leg in gtt.legs]

    state: tuple[str, bool, list[str]] = run_in_thread(read)
    return state


def _assert_bought(ledger: Ledger, market: Market) -> None:
    quantity, margin = ledger.position(market.symbol)
    assert quantity == market.quantity
    assert margin == ledger.funds()["used"] > 0


def test_a_single_gtt_fires_after_a_restart(
    ledger: Ledger, market: Market, listed: list[tuple[str, float]], restart: Callable[[], Tick]
) -> None:
    gtt = _place(market, trigger_type="SINGLE", price=market.low, triggerprice_sl=market.low)
    tick = restart()
    tick(market.above_low)
    assert listed == [(gtt, market.low)]
    assert _state(gtt) == ("active", True, ["pending"])
    tick(market.low)
    assert _state(gtt) == ("triggered", False, ["triggered"])
    _assert_bought(ledger, market)


@pytest.mark.parametrize("fires", ["stoploss", "target"])
def test_a_two_leg_gtt_fires_one_leg_after_a_restart(
    ledger: Ledger,
    market: Market,
    listed: list[tuple[str, float]],
    restart: Callable[[], Tick],
    fires: str,
) -> None:
    gtt = _place(
        market,
        trigger_type="OCO",
        price=market.last,
        triggerprice_sl=market.low,
        stoploss=market.low,
        triggerprice_tg=market.high,
        target=market.high,
    )
    tick = restart()
    tick(market.above_low)
    tick(market.below_high)
    assert sorted(listed) == [(gtt, market.low), (gtt, market.high)]
    assert _state(gtt) == ("active", True, ["pending", "pending"])
    first, second = market.low, market.high
    legs = ["triggered", "cancelled"]
    if fires == "target":
        first, second = second, first
        legs.reverse()
    tick(first)
    tick(second)
    assert _state(gtt) == ("triggered", False, legs)
    _assert_bought(ledger, market)
