"""A stop loss limit order whose trigger was touched is a limit order from then on."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import Ledger, close_account, open_account
from sqlalchemy import event
from test_gthread_sandbox_support import quote, run_in_thread

USER = "sandbox_triggered_stop_loss"


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    open_account(monkeypatch, USER)
    yield Ledger(USER)
    close_account()


#: action, trigger, limit, market before the trigger, gap past the limit, price back
#: on the untriggered side of the trigger.
SIDES = [("BUY", 100, 101, 95, 102, 99), ("SELL", 100, 99, 105, 98, 101)]


@pytest.mark.parametrize(("action", "trigger", "limit", "before", "gap", "back"), SIDES)
def test_a_triggered_stop_fills_at_its_limit_after_the_price_comes_back(
    ledger: Ledger,
    action: str,
    trigger: float,
    limit: float,
    before: float,
    gap: float,
    back: float,
) -> None:
    stop = ledger.place(action, 10, limit, ltp=before, price_type="SL", trigger=trigger)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(gap, stop)
    assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == ("open", [])

    ledger.tick(back, stop)
    assert ledger.order(stop)["status"] == "complete"
    assert ledger.order(stop)["fills"] == [Decimal(limit)]


@pytest.mark.parametrize(("action", "trigger", "limit", "before", "gap", "back"), SIDES)
def test_a_stop_placed_past_its_trigger_fills_after_the_price_comes_back(
    ledger: Ledger,
    action: str,
    trigger: float,
    limit: float,
    before: float,
    gap: float,
    back: float,
) -> None:
    stop = ledger.place(action, 10, limit, ltp=gap, price_type="SL", trigger=trigger)
    assert ledger.order(stop)["status"] == "open"

    ledger.tick(back, stop)
    assert ledger.order(stop)["fills"] == [Decimal(limit)]


def _resting_past_trigger(ledger: Ledger) -> str:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.tick(102, stop)
    assert ledger.order(stop)["status"] == "open"
    return stop


def test_an_untouched_stop_does_not_fill_at_its_limit(ledger: Ledger) -> None:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.tick(96, stop)
    assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == ("trigger pending", [])


def test_a_triggered_stop_takes_a_new_price_and_fills_there(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    ok, response, _ = ledger.modify(stop, price=98, trigger_price=100.0012, quantity=20)
    assert ok, response

    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(97, stop)
    assert ledger.order(stop)["fills"] == [Decimal("98")]


def test_a_triggered_stop_refuses_a_new_trigger(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    ok, response, status = ledger.modify(stop, trigger_price=105)
    assert (ok, status) == (False, 400)
    assert "already triggered" in response["message"]
    assert ledger.order(stop)["trigger"] == Decimal("100")


def test_a_trigger_moved_while_it_was_being_checked_is_not_recorded_as_touched(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox import execution_engine

    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    real_update = execution_engine.update

    def modify_first(*args: Any) -> Any:
        monkeypatch.setattr(execution_engine, "update", real_update)
        ok, response, _ = ledger.modify(stop, trigger_price=110, price=111)
        assert ok, response
        return real_update(*args)

    monkeypatch.setattr(execution_engine, "update", modify_first)
    ledger.tick(102, stop)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == []


@pytest.mark.parametrize("fetched", [False, True])
def test_a_stale_quote_does_not_trigger_a_stop_at_placement(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, fetched: bool
) -> None:
    from sandbox.execution_engine import ExecutionEngine

    stale = {**quote(102), "high": 97.0, "low": 94.0}
    monkeypatch.setattr(ExecutionEngine, "_fetch_quote", lambda *_: stale)
    market = {"ltp": 0} if fetched else stale
    stop = ledger.place("BUY", 10, 101, ltp=102, price_type="SL", trigger=100, market=market)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(96, stop)
    assert ledger.order(stop)["fills"] == []


def test_a_stop_market_order_still_fills_at_the_market_when_touched(ledger: Ledger) -> None:
    stop = ledger.place("SELL", 10, 0, ltp=105, price_type="SL-M", trigger=100)
    ledger.tick(101, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(98, stop)
    assert ledger.order(stop)["fills"] == [Decimal("98")]


@pytest.mark.parametrize(
    ("action", "before", "untouched", "touched"), [("SELL", 105, 101, 99), ("BUY", 95, 99, 101)]
)
def test_an_open_stop_market_order_from_an_earlier_release_keeps_its_trigger(
    ledger: Ledger, action: str, before: float, untouched: float, touched: float
) -> None:
    stop = ledger.place(action, 10, 0, ltp=before, price_type="SL-M", trigger=100)
    ledger.edit_order(stop, order_status="open")
    ledger.tick(untouched, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(touched, stop)
    assert ledger.order(stop)["fills"] == [Decimal(touched)]


# ---------------------------------------------------------------------------
# Upgrading: "open" did not say that a stop's trigger had fired
# ---------------------------------------------------------------------------


@contextmanager
def _database_from_an_earlier_release() -> Iterator[None]:
    """This database has never started under this release; left as it was found."""
    from database.sandbox_db import STOPS_REQUEUED_KEY, SandboxConfig, db_session, set_config

    db_session.remove()
    SandboxConfig.query.filter_by(config_key=STOPS_REQUEUED_KEY).delete()
    db_session.commit()
    db_session.remove()
    try:
        yield
    finally:
        set_config(STOPS_REQUEUED_KEY, "1")
        db_session.remove()


def _start_up() -> None:
    from database.sandbox_db import init_db

    run_in_thread(init_db)


def test_a_trigger_moved_under_an_earlier_release_is_waited_for_after_the_upgrade(
    ledger: Ledger,
) -> None:
    """2.0.4.4 let the trigger of a fired stop move, and then waited for the new one."""
    stop = _resting_past_trigger(ledger)
    ledger.edit_order(stop, trigger_price=110, price=111)

    with _database_from_an_earlier_release():
        _start_up()
        ledger.tick(105, stop)
        assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == (
            "trigger pending",
            [],
        )
        ledger.tick(112, stop)
        ledger.tick(108, stop)
        assert ledger.order(stop)["fills"] == [Decimal("111")]


def test_only_open_stop_limit_orders_go_back_to_waiting(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    limit = ledger.place("BUY", 10, 90, ltp=95)
    market_stop = ledger.place("BUY", 10, 0, ltp=95, price_type="SL-M", trigger=100)
    ledger.edit_order(market_stop, order_status="open")
    done = ledger.place("BUY", 10, 101, ltp=100, price_type="SL", trigger=100)
    others = (limit, market_stop, done)
    before = [ledger.order(orderid) for orderid in others]

    with _database_from_an_earlier_release():
        _start_up()

    assert ledger.order(stop)["status"] == "trigger pending"
    assert [ledger.order(orderid) for orderid in others] == before
    assert [state["status"] for state in before] == ["open", "open", "complete"]


def test_an_order_returned_to_waiting_keeps_the_time_the_trader_last_touched_it(
    ledger: Ledger,
) -> None:
    from database.sandbox_db import SandboxOrders

    stop = _resting_past_trigger(ledger)
    touched = datetime(2026, 11, 2, 10, 15)
    ledger.edit_order(stop, update_timestamp=touched)

    with _database_from_an_earlier_release():
        _start_up()

    columns = (SandboxOrders.order_status, SandboxOrders.update_timestamp)
    row = run_in_thread(
        lambda: SandboxOrders.query.filter_by(orderid=stop).with_entities(*columns).one()
    )
    assert tuple(row) == ("trigger pending", touched)


def test_a_stop_opened_by_this_release_stays_open_across_restarts(ledger: Ledger) -> None:
    with _database_from_an_earlier_release():
        _start_up()
        stop = _resting_past_trigger(ledger)
        _start_up()
        assert ledger.order(stop)["status"] == "open"
        ledger.tick(99, stop)
        assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_an_upgrade_that_dies_midway_is_done_by_the_next_start(ledger: Ledger) -> None:
    from database.sandbox_db import STOPS_REQUEUED_KEY, engine, get_config

    def die(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("UPDATE sandbox_orders"):
            raise RuntimeError("the process died here")

    stop = _resting_past_trigger(ledger)
    with _database_from_an_earlier_release():
        event.listen(engine, "after_cursor_execute", die)
        try:
            _start_up()
        finally:
            event.remove(engine, "after_cursor_execute", die)
        assert ledger.order(stop)["status"] == "open"
        assert get_config(STOPS_REQUEUED_KEY) is None

        _start_up()
        assert ledger.order(stop)["status"] == "trigger pending"
        assert get_config(STOPS_REQUEUED_KEY) == "1"
