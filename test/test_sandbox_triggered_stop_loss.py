"""A stop loss limit order whose trigger was touched is a limit order from then on."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, closing, contextmanager
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import Ledger, close_account, open_account
from sqlalchemy import event, select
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
# The record that says a trigger was touched
# ---------------------------------------------------------------------------


def _touched() -> dict[str, Decimal]:
    """The trigger each recorded stop of this account was touched at."""
    from database.sandbox_db import SandboxOrders, SandboxStopTrigger, db_session

    db_session.remove()
    mine = db_session.query(SandboxOrders.orderid).filter_by(user_id=USER)
    rows = SandboxStopTrigger.query.filter(SandboxStopTrigger.orderid.in_(mine)).all()
    touched = {row.orderid: row.trigger_price for row in rows}
    db_session.remove()
    return touched


def _every_record() -> int:
    from database.sandbox_db import SandboxStopTrigger, db_session

    count = SandboxStopTrigger.query.count()
    db_session.remove()
    return count


@contextmanager
def _failing_at(statement_start: str) -> Iterator[None]:
    """The process dies right after this statement, before anything is committed."""
    from database.sandbox_db import engine

    def die(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith(statement_start):
            raise RuntimeError("the process died here")

    event.listen(engine, "after_cursor_execute", die)
    try:
        yield
    finally:
        event.remove(engine, "after_cursor_execute", die)


@pytest.mark.parametrize("placed_past_it", [False, True])
def test_a_touch_is_recorded_with_the_status_it_opens(ledger: Ledger, placed_past_it: bool) -> None:
    before = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    assert _touched() == {}

    if placed_past_it:
        stop = ledger.place("BUY", 10, 101, ltp=102, price_type="SL", trigger=100)
        assert _touched() == {stop: Decimal("100")}
    else:
        with _failing_at("INSERT INTO sandbox_stop_triggers"):
            ledger.tick(102, before)
        assert (ledger.order(before)["status"], _touched()) == ("trigger pending", {})
        ledger.tick(102, before)
        assert (ledger.order(before)["status"], _touched()) == ("open", {before: Decimal("100")})


def _fill(ledger: Ledger, stop: str) -> None:
    ledger.tick(99, stop)


def _cancel(ledger: Ledger, stop: str) -> None:
    assert ledger.cancel(stop)[0]


def _reject(_ledger: Ledger, stop: str) -> None:
    from database.sandbox_db import SandboxOrders
    from sandbox.execution_engine import ExecutionEngine

    def reject() -> None:
        order = SandboxOrders.query.filter_by(orderid=stop).one()
        ExecutionEngine()._reject_unfilled_order(order, "No position could be written")

    run_in_thread(reject)


def _complete_from_its_trade(ledger: Ledger, stop: str) -> None:
    from database.sandbox_db import SandboxTrades, db_session

    trade = SandboxTrades(
        tradeid=f"TRADE-{stop}",
        orderid=stop,
        user_id=USER,
        symbol="RELIANCE",
        exchange="NSE",
        action="BUY",
        quantity=10,
        price=Decimal("101"),
        product="MIS",
    )
    db_session.add(trade)
    db_session.commit()
    db_session.remove()
    ledger.tick(120, stop)


@pytest.mark.parametrize(
    ("end", "status"),
    [
        (_fill, "complete"),
        (_cancel, "cancelled"),
        (_reject, "rejected"),
        (_complete_from_its_trade, "complete"),
    ],
)
def test_an_order_that_ends_takes_its_record_with_it(
    ledger: Ledger, end: Callable[[Ledger, str], None], status: str
) -> None:
    total = _every_record()
    stop, other = _resting_past_trigger(ledger), _resting_past_trigger(ledger)

    end(ledger, stop)
    assert ledger.order(stop)["status"] == status
    assert _touched() == {other: Decimal("100")}
    assert _every_record() == total + 1


def test_a_reset_clears_the_records_of_that_account_only(ledger: Ledger) -> None:
    from blueprints.sandbox import _wipe_sandbox_account

    _resting_past_trigger(ledger)
    with _another_accounts_record() as others:
        run_in_thread(lambda: _wipe_sandbox_account(USER, "10000000.00"))
        assert _every_record() == others


@contextmanager
def _another_accounts_record() -> Iterator[int]:
    """One more account with a stop that fired. Gives the number of records without USER's."""
    from sandbox_ledger import rest_order

    from database.sandbox_db import SandboxOrders, SandboxStopTrigger, db_session

    mine = len(_touched())
    stop = rest_order(f"{USER}_2", "BUY", 10, Decimal("101"), price_type="SL", trigger_price=100)
    db_session.add(SandboxStopTrigger(orderid=stop, trigger_price=100))
    db_session.commit()
    try:
        yield _every_record() - mine
    finally:
        db_session.remove()
        SandboxStopTrigger.query.filter_by(orderid=stop).delete()
        SandboxOrders.query.filter_by(orderid=stop).delete()
        db_session.commit()
        db_session.remove()


# ---------------------------------------------------------------------------
# Upgrading: "open" did not say that a stop's trigger had fired
# ---------------------------------------------------------------------------


@contextmanager
def _database_from_2_0_4_4() -> Iterator[None]:
    """No start of this release yet: nothing says which open stops were touched."""
    from database.sandbox_db import (
        STOPS_REQUEUED_KEY,
        SandboxConfig,
        SandboxStopTrigger,
        db_session,
    )

    db_session.remove()
    SandboxConfig.query.filter_by(config_key=STOPS_REQUEUED_KEY).delete()
    SandboxStopTrigger.query.delete()
    db_session.commit()
    db_session.remove()
    yield


@contextmanager
def _database_that_sent_untouched_stops_back() -> Iterator[None]:
    """From the build whose one-time reset left "open" to the stops that fired."""
    from database.sandbox_db import STOPS_REQUEUED_KEY, SandboxConfig, db_session, set_config

    with _database_from_2_0_4_4():
        set_config(STOPS_REQUEUED_KEY, "1")
        try:
            yield
        finally:
            db_session.remove()
            SandboxConfig.query.filter_by(config_key=STOPS_REQUEUED_KEY).delete()
            db_session.commit()
            db_session.remove()


def _start_up() -> None:
    from database.sandbox_db import init_db

    run_in_thread(init_db)


def test_a_stop_open_in_2_0_4_4_waits_for_its_trigger_after_the_upgrade(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    with _database_from_2_0_4_4():
        _start_up()
        assert _touched() == {}
        ledger.tick(90, stop)
        assert ledger.order(stop)["fills"] == []
        ledger.tick(102, stop)
        ledger.tick(99, stop)
        assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_a_trigger_moved_under_an_earlier_release_is_waited_for_after_the_upgrade(
    ledger: Ledger,
) -> None:
    """2.0.4.4 let the trigger of a fired stop move, and then waited for the new one."""
    stop = _resting_past_trigger(ledger)
    ledger.edit_order(stop, trigger_price=110, price=111)

    with _database_from_2_0_4_4():
        _start_up()
        ledger.tick(105, stop)
        assert ledger.order(stop)["fills"] == []
        ledger.tick(112, stop)
        ledger.tick(108, stop)
        assert ledger.order(stop)["fills"] == [Decimal("111")]


def test_going_back_moving_the_trigger_and_upgrading_again_does_not_fill_early(
    ledger: Ledger,
) -> None:
    stop = _resting_past_trigger(ledger)
    assert _touched() == {stop: Decimal("100")}

    ledger.edit_order(stop, trigger_price=110, price=111)
    _start_up()
    ledger.tick(105, stop)
    assert ledger.order(stop)["fills"] == []

    ok, response, _ = ledger.modify(stop, trigger_price=100, price=101)
    assert ok, response
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [], "the touch from before must not count"
    ledger.tick(102, stop)
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_the_trigger_of_a_stop_that_never_fired_can_be_changed_after_the_upgrade(
    ledger: Ledger,
) -> None:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.edit_order(stop, order_status="open")
    with _database_from_2_0_4_4():
        _start_up()
        ok, response, _ = ledger.modify(stop, trigger_price=110, price=111)
        assert ok, response
        ledger.tick(105, stop)
        assert ledger.order(stop)["fills"] == []


@pytest.mark.parametrize(
    "database", [_database_from_2_0_4_4, _database_that_sent_untouched_stops_back]
)
def test_the_upgrade_changes_no_order(
    ledger: Ledger, database: Callable[[], AbstractContextManager[None]]
) -> None:
    from database.sandbox_db import SandboxOrders, db_session

    _resting_past_trigger(ledger)
    ledger.place("BUY", 10, 90, ltp=95)
    market_stop = ledger.place("BUY", 10, 0, ltp=95, price_type="SL-M", trigger=100)
    ledger.edit_order(market_stop, order_status="open")
    ledger.place("BUY", 10, 101, ltp=100, price_type="SL", trigger=100)

    def rows() -> list[Any]:
        every_column = select(SandboxOrders.__table__).order_by(SandboxOrders.id)
        return run_in_thread(lambda: [tuple(row) for row in db_session.execute(every_column)])

    before = rows()
    with database():
        _start_up()
        _start_up()
        assert rows() == before


def test_the_stops_an_earlier_build_left_open_stay_fired(ledger: Ledger) -> None:
    from database.sandbox_db import STOPS_REQUEUED_KEY, get_config

    stop, waiting = _resting_past_trigger(ledger), _resting_past_trigger(ledger)
    ledger.edit_order(waiting, order_status="trigger pending")
    market_stop = ledger.place("BUY", 10, 0, ltp=95, price_type="SL-M", trigger=100)
    ledger.edit_order(market_stop, order_status="open")
    with _database_that_sent_untouched_stops_back():
        _start_up()
        assert (_touched(), get_config(STOPS_REQUEUED_KEY)) == ({stop: Decimal("100")}, None)
        ledger.tick(99, stop, waiting)
        assert ledger.order(stop)["fills"] == [Decimal("101")]
        assert ledger.order(waiting)["fills"] == []


@pytest.mark.parametrize(
    "dies_after", ["DELETE FROM sandbox_config", "INSERT INTO sandbox_stop_triggers"]
)
def test_an_upgrade_that_dies_midway_is_done_by_the_next_start(
    ledger: Ledger, dies_after: str
) -> None:
    from database.sandbox_db import STOPS_REQUEUED_KEY, get_config

    stop = _resting_past_trigger(ledger)
    with _database_that_sent_untouched_stops_back():
        with _failing_at(dies_after):
            _start_up()
        assert (_touched(), get_config(STOPS_REQUEUED_KEY)) == ({}, "1")
        ok, response, _ = ledger.modify(stop, trigger_price=110)
        assert not ok
        assert "already triggered" in response["message"]

        _start_up()
        assert (_touched(), get_config(STOPS_REQUEUED_KEY)) == ({stop: Decimal("100")}, None)
        ledger.tick(99, stop)
        assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_two_programs_that_start_together_record_each_stop_once(ledger: Ledger) -> None:
    from database.sandbox_db import engine, record_fired_stops

    stops = {_resting_past_trigger(ledger) for _ in range(3)}
    with _database_that_sent_untouched_stops_back():
        ready = threading.Barrier(4)

        def start(_: int) -> int:
            ready.wait()
            return record_fired_stops(engine)

        with ThreadPoolExecutor(4) as pool:
            recorded = sorted(pool.map(start, range(4)))
        assert recorded[:3] == [0, 0, 0]
        assert recorded[3] >= len(stops)
        assert set(_touched()) == stops


def test_a_stop_opened_by_this_release_stays_open_across_restarts(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    _start_up()
    _start_up()
    assert ledger.order(stop)["status"] == "open"
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_a_record_left_by_an_order_that_ended_in_an_earlier_release_is_dropped(
    ledger: Ledger,
) -> None:
    ended, stop = _resting_past_trigger(ledger), _resting_past_trigger(ledger)
    ledger.edit_order(ended, order_status="cancelled")
    _start_up()
    assert set(_touched()) == {stop}


@contextmanager
def _write_lock_held_elsewhere() -> Iterator[None]:
    """Another program is writing to the sandbox database and does not finish."""
    from database.sandbox_db import engine

    with closing(sqlite3.connect(str(engine.url.database), isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        yield
        other.execute("ROLLBACK")


@contextmanager
def _sqlite_waits_for_a_lock(milliseconds: int) -> Iterator[None]:
    """The app sets 100. A process that has also loaded an upgrade script has 15000."""
    from database.sandbox_db import engine

    def set_wait(connection: Any, _record: Any) -> None:
        connection.execute(f"PRAGMA busy_timeout={milliseconds}")

    event.listen(engine, "connect", set_wait)
    try:
        yield
    finally:
        event.remove(engine, "connect", set_wait)


def test_a_first_start_that_found_the_database_busy_neither_fills_early_nor_misses_a_touch(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    import database

    stop = _resting_past_trigger(ledger)
    with _database_from_2_0_4_4():
        with _write_lock_held_elsewhere():
            with monkeypatch.context() as patch, _sqlite_waits_for_a_lock(100):
                patch.setattr(database, "LOCK_RETRY_BUDGET_S", 0.2)
                _start_up()
            began = time.monotonic()
            with _sqlite_waits_for_a_lock(15000):
                ledger.tick(90, stop)
            assert time.monotonic() - began < 5, "every other order waited for this one"
            assert ledger.order(stop)["fills"] == []

        ledger.tick(105, stop)
        ledger.tick(99, stop)
        assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_a_price_that_moves_no_stop_does_not_wait_for_a_busy_database(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database.sandbox_db import SandboxStopTrigger, engine
    from sandbox import stop_triggers

    fired = _resting_past_trigger(ledger)
    waiting = ledger.place("BUY", 10, 111, ltp=95, price_type="SL", trigger=110)
    opened_untouched = ledger.place("BUY", 10, 111, ltp=95, price_type="SL", trigger=110)
    ledger.edit_order(opened_untouched, order_status="open")

    monkeypatch.setattr("database.LOCK_RETRY_BUDGET_S", 0.2)

    def seconds_to_look_at(*stops: str) -> float:
        began = time.monotonic()
        with _write_lock_held_elsewhere(), _sqlite_waits_for_a_lock(7000):
            ledger.tick(105, *stops)
        return time.monotonic() - began

    assert seconds_to_look_at(fired, waiting, opened_untouched) < 5
    monkeypatch.setattr(stop_triggers, "_table_seen", False)
    SandboxStopTrigger.__table__.drop(engine)
    try:
        assert seconds_to_look_at(waiting, opened_untouched) < 5
    finally:
        SandboxStopTrigger.__table__.create(engine)


@pytest.mark.parametrize("table_there", [True, False])
def test_a_touch_and_a_fill_take_the_write_lock_with_the_order_itself(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, table_there: bool
) -> None:
    """So a stop's record is written under a lock already held, and never waits for one."""
    from database.sandbox_db import SandboxStopTrigger, engine
    from sandbox import stop_triggers

    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    if not table_there:
        monkeypatch.setattr(stop_triggers, "_table_seen", False)
        SandboxStopTrigger.__table__.drop(engine)

    for ltp, status in ((102, "open"), (99, "complete")):
        writes: list[str] = []

        def note(_conn: Any, _cursor: Any, statement: str, *_: Any, to: list[str] = writes) -> None:
            if not statement.startswith(("SELECT", "PRAGMA")):
                to.append(statement)

        event.listen(engine, "before_cursor_execute", note)
        ledger.tick(ltp, stop)
        event.remove(engine, "before_cursor_execute", note)
        assert ledger.order(stop)["status"] == status
        assert writes[0].startswith("UPDATE sandbox_orders")
        assert any("sandbox_stop_triggers" in statement for statement in writes)


def test_a_start_that_could_not_create_the_table_still_records_a_touch(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database.sandbox_db import SandboxStopTrigger, engine
    from sandbox import stop_triggers

    monkeypatch.setattr(stop_triggers, "_table_seen", False)
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.edit_order(stop, order_status="open")
    SandboxStopTrigger.__table__.drop(engine)

    ledger.tick(90, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(102, stop)
    assert _touched() == {stop: Decimal("100")}
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("101")]


@contextmanager
def _database_that_skipped_the_trigger_pending_upgrade() -> Iterator[None]:
    """sandbox_orders as releases before 2.0.1.6 created it, then the database as it was."""
    from database.sandbox_db import db_session, engine

    db_session.remove()
    with (
        closing(sqlite3.connect(str(engine.url.database))) as live,
        closing(sqlite3.connect(":memory:")) as saved,
    ):
        live.backup(saved)
        (table,) = live.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'sandbox_orders'"
        ).fetchone()
        narrower = table.replace("'trigger pending', ", "")
        assert narrower != table
        live.executescript(f"""
            DELETE FROM sandbox_orders WHERE order_status = 'trigger pending';
            ALTER TABLE sandbox_orders RENAME TO orders_as_they_were;
            {narrower};
            INSERT INTO sandbox_orders SELECT * FROM orders_as_they_were;
            DROP TABLE orders_as_they_were;
        """)
        try:
            yield
        finally:
            db_session.remove()
            saved.backup(live)


def test_a_database_that_skipped_an_upgrade_tells_new_stops_from_old_ones(
    ledger: Ledger,
) -> None:
    old = _resting_past_trigger(ledger)
    with _database_from_2_0_4_4(), _database_that_skipped_the_trigger_pending_upgrade():
        _start_up()
        new = ledger.place("BUY", 10, 101, ltp=102, price_type="SL", trigger=100)
        ledger.tick(90, old, new)
        assert ledger.order(old)["fills"] == []
        assert ledger.order(new)["fills"] == [Decimal("101")]

        ledger.tick(102, old)
        ledger.tick(99, old)
        assert ledger.order(old)["fills"] == [Decimal("101")]
