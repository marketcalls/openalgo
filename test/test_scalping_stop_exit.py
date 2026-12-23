"""A stop closes its position once: nothing is sold twice, and nothing is forgotten.

Each part of an exit goes out once. A part the broker refused may go again. A
part without a clear answer never does: the stop stays, says so, and leaves the
rest to the trader. A stop the trader saves always fires, whatever an earlier
exit left behind. The harness is in ``scalping_desk``. What the trader does while
an exit is on its way is in ``test_scalping_stop_changes``, and how they hear of
one that needs them in ``test_scalping_stop_alerts``.
"""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest
from scalping_desk import FREEZE, LEG, use_database
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError

import blueprints.scalping as scalping
import database
from broker.flattrade.api import order_api as flattrade
from broker.flattrade.mapping import order_data as flattrade_mapping
from database import scalping_db
from services import positionbook_service
from services import scalping_risk_monitor_service as monitor_module

pytest_plugins = ["scalping_desk"]

CLEAR = ["refused", "refused_200", "no_route"]
UNCLEAR = ["lost", "lost_resting", "lost_before", "gateway", "empty", "page", "no_id"]


def sizes(exchange) -> list[int]:
    return [quantity for quantity, _when in exchange.asked]


def waits(exchange) -> list[float]:
    asked = [when for _quantity, when in exchange.asked]
    return [round(later - earlier) for earlier, later in zip(asked, asked[1:], strict=False)]


# ---------------------------------------------------------------- nothing goes wrong


@pytest.mark.parametrize(
    ("opened", "expected"),
    [(3600, [1800, 1800]), (-3600, [1800, 1800]), (75, [75]), (4125, [1800, 1800, 525])],
)
def test_a_stop_closes_the_position_and_goes(desk, opened, expected) -> None:
    exchange = desk.open(opened, [])
    desk.breach(5)
    assert sizes(exchange) == expected
    assert exchange.left() == 0
    assert not desk.stop_is_on()
    assert desk.notices == []


def test_an_ordinary_exit_costs_one_read_and_its_orders(desk) -> None:
    exchange = desk.open(3600, [])
    desk.breach(1)
    first, second = (when for _quantity, when in exchange.asked)
    assert exchange.reads == 1
    # 0.02 s for the position read and 0.02 s until the order arrives, in the fake.
    assert first - (desk.clock.now - 1) == pytest.approx(0.04, abs=0.005)
    assert second - first == pytest.approx(0.14, abs=0.005)


def test_an_exit_waiting_for_approval_takes_the_stop_with_it(desk, monkeypatch) -> None:
    held = {"status": "success", "mode": "semi_auto", "pending_order_id": 7}
    monkeypatch.setattr(
        "services.order_router_service.hold_for_approval", lambda *_a, **_k: (True, held, 200)
    )
    exchange = desk.open(3600, [])
    desk.breach(5)
    assert exchange.asked == []
    assert not desk.stop_is_on()


@pytest.mark.parametrize("opened", [3600, 75], ids=["split", "one order"])
def test_a_stop_in_sandbox_mode_follows_the_same_rule(desk, monkeypatch, opened) -> None:
    def sandbox_place_order(order, *_args, **_kwargs) -> tuple:
        answer = desk.exchange.place(order["action"], int(order["quantity"]))
        if answer.status_code == 200:
            return True, {"status": "success", "orderid": "SB1"}, 200
        return False, {"status": "error", "message": "Insufficient funds"}, 400

    monkeypatch.setattr("services.sandbox_service.sandbox_place_order", sandbox_place_order)
    monkeypatch.setattr("services.quotes_service.get_quotes", lambda **_kwargs: (False, {}, 500))
    for owner in ("services.place_order_service", "services.split_order_service"):
        monkeypatch.setattr(f"{owner}.get_analyze_mode", lambda: True)
    monkeypatch.setattr(scalping, "_current_mode", lambda: "analyze")
    monkeypatch.setattr(desk.monitor, "_mode", lambda: "analyze")

    exchange = desk.open(opened, ["refused"])
    desk.breach(2)
    row = desk.stop_row()
    assert row["exit_state"] == "retrying"
    assert "Insufficient funds" in row["exit_message"]
    desk.breach(10)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


# ---------------------------------------------------------------- a refused part


@pytest.mark.parametrize("refusal", CLEAR)
def test_only_the_refused_part_is_sent_again(desk, refusal) -> None:
    exchange = desk.open(3600, ["fill", refusal])
    desk.breach(3)
    row = desk.stop_row()
    assert row["exit_state"] == "retrying"
    assert "The broker confirmed 1 of 2 orders to close 3600, for 1800." in row["exit_message"]
    desk.breach(30)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.left() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("refusal", CLEAR)
@pytest.mark.parametrize("opened", [3600, 75], ids=["split", "one order"])
def test_a_stop_is_tried_as_long_as_everything_is_refused(desk, opened, refusal) -> None:
    exchange = desk.open(opened, [refusal] * 2000)
    desk.breach(3600)
    assert exchange.placed == []
    assert desk.stop_is_on()
    assert len(desk.errors) == 1
    exchange.script.clear()
    desk.breach(65)
    assert exchange.left() == 0
    assert not desk.stop_is_on()
    assert [status for status, _message in desk.notices] == ["error", "success"]


def test_the_waits_grow_to_a_minute_and_stay_there(desk) -> None:
    exchange = desk.open(75, ["refused"] * 200)
    desk.breach(400)
    expected = [3, 6, 12, 24, 48, 60, 60, 60, 60]
    assert all(
        least <= wait <= least + 2 for least, wait in zip(expected, waits(exchange), strict=False)
    )
    assert len(exchange.asked) <= 10


def test_the_trader_hears_of_refusals_after_a_minute_and_a_half(desk) -> None:
    desk.open(75, ["refused"] * 200)
    desk.breach(85)
    assert desk.notices == []
    desk.breach(20)
    (message,) = desk.errors
    assert "The order to close 75 was refused" in message
    assert "tried again while the price is beyond the stop" in message
    assert desk.stop_row()["exit_state"] == "retrying"


def test_after_a_quiet_time_the_waits_start_small_again(desk) -> None:
    exchange = desk.open(75, ["refused"] * 200)
    desk.breach(200)
    desk.clock.run(600)
    exchange.asked.clear()
    desk.breach(20)
    assert len(exchange.asked) >= 3


def test_nothing_is_sent_when_the_price_comes_back(desk) -> None:
    exchange = desk.open(75, ["refused"] * 200)
    desk.breach(2)
    desk.clock.run(300)
    assert len(exchange.asked) == 1


def test_the_position_may_lower_what_is_sent_again(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(2)
    exchange.opened -= 900
    desk.breach(20)
    assert sizes(exchange) == [1800, 1800, 900]
    assert exchange.left() == 0


def test_a_position_closed_by_hand_ends_the_tries(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(2)
    exchange.opened = 1800
    desk.breach(20)
    assert len(exchange.asked) == 2
    assert not desk.stop_is_on()


def test_while_nothing_is_at_the_broker_a_try_starts_over(desk) -> None:
    exchange = desk.open(3600, ["refused", "refused"])
    desk.breach(2)
    exchange.opened = 5400
    desk.breach(20)
    assert sizes(exchange)[2:] == [1800, 1800, 1800]
    assert exchange.left() == 0


# ---------------------------------------------------------------- the position changes


def test_what_was_added_after_a_part_went_out_is_told_and_not_sold(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(2)
    exchange.opened += 750
    desk.breach(20)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.left() == 750
    assert not desk.stop_is_on()
    status, message = desk.notices[-1]
    assert status == "error"
    assert "The position book still shows 750 open; it may be late." in message
    assert "that part has no stop" in message
    assert desk.alerts[-1].text == message


def test_a_large_addition_is_told_while_the_exit_is_still_tried(desk) -> None:
    exchange = desk.open(3600, ["fill"] + ["refused"] * 50)
    desk.breach(2)
    exchange.opened += 4500
    desk.breach(20)
    assert "The position has grown by 2700 since then" in desk.errors[-1]
    assert set(sizes(exchange)) == {FREEZE}


@pytest.mark.parametrize("script", [["fill", "refused"], ["refused", "refused"]])
def test_a_reversed_position_ends_the_exit(desk, script) -> None:
    exchange = desk.open(3600, script)
    desk.breach(2)
    exchange.new_position(-1500)
    desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0}})
    desk.clock.run(5)
    desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0}})
    desk.clock.run(60)
    assert exchange.asked == []
    assert not desk.stop_is_on()
    assert "The position is now on the other side" in desk.errors[-1]


# ---------------------------------------------------------------- no clear answer


@pytest.mark.parametrize("outcome", UNCLEAR)
@pytest.mark.parametrize("opened", [3600, 75], ids=["split", "one order"])
def test_an_order_without_a_clear_answer_is_never_sent_again(desk, opened, outcome) -> None:
    exchange = desk.open(opened, [outcome] * 2)
    exchange.position_lag = 2000.0
    orders = 2 if opened == 3600 else 1
    desk.breach(1800)
    assert len(exchange.asked) == orders
    row = desk.stop_row()
    assert row["exit_state"] == "needs_you"
    assert "may have been placed" in row["exit_message"]
    assert "Check the order book, then press Close or Arm again." in row["exit_message"]
    assert "Arm again closes the position at once" in row["exit_message"]
    assert row["exit_message"] in desk.errors[0]


def test_an_unclear_order_that_filled_takes_the_stop_with_it(desk) -> None:
    exchange = desk.open(75, ["lost"])
    desk.breach(10)
    assert exchange.left() == 0
    assert not desk.stop_is_on()
    assert [status for status, _message in desk.notices] == ["error", "success"]


def test_the_refused_part_goes_again_and_the_unclear_part_does_not(desk) -> None:
    exchange = desk.open(5400, ["fill", "lost_before", "refused"])
    desk.breach(60)
    assert sizes(exchange) == [1800] * 4
    assert exchange.left() == 1800
    assert desk.stop_row()["exit_state"] == "needs_you"
    assert "The broker confirmed 2 of 3 orders to close 5400, for 3600." in desk.errors[-1]
    assert "1 got no clear answer, for 1800" in desk.errors[-1]


@pytest.mark.parametrize("lag", [0, 5, 20, 40, 60, 120])
@pytest.mark.parametrize(
    "script", [["fill", "refused"], ["refused", "fill"], ["lost", "refused"], ["fill", "lost"]]
)
def test_a_late_position_book_does_not_sell_twice(desk, lag, script) -> None:
    exchange = desk.open(3600, [*script, "refused", "refused"])
    exchange.position_lag = float(lag)
    desk.breach(300)
    assert exchange.may_close() == 3600


def test_a_stop_does_not_go_while_a_part_is_open_and_unsent(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused"])
    desk.breach(2)
    exchange.fill(exchange.placed[0], 600)
    assert desk.stop_is_on()
    desk.breach(20)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.may_close() == 3600


EIGHT = ["angel", "tradejini", "kotak", "upstox", "pocketful", "zerodha", "dhan", "fyers"]


@pytest.mark.parametrize("outcome", ["empty", "page", "no_id", "gateway", "lost_resting"])
@pytest.mark.parametrize("broker", EIGHT)
def test_an_unclear_answer_from_a_real_plugin_places_one_order(make_desk, broker, outcome) -> None:
    desk = make_desk(broker)
    exchange = desk.open(75, [outcome])
    exchange.position_lag = 30.0
    desk.breach(120)
    assert len(exchange.asked) == 1
    assert desk.stop_row()["exit_state"] == "needs_you"


@pytest.mark.parametrize("broker", EIGHT)
def test_a_refusal_from_a_real_plugin_is_tried_again(make_desk, broker) -> None:
    desk = make_desk(broker)
    exchange = desk.open(3600, ["fill", "refused", "refused"])
    desk.breach(30)
    assert sizes(exchange) == [1800] * 4
    assert exchange.left() == 0
    assert not desk.stop_is_on()


# ---------------------------------------------------------------- a new stop always fires


UNFINISHED = {
    "part refused": ["fill", "refused"] + ["refused"] * 50,
    "all refused": ["refused"] * 100,
    "part unclear": ["fill", "lost_before"],
    "all unclear": ["lost_before", "gateway"],
    "refused and unclear": ["refused", "lost_before"] + ["refused"] * 50,
}


@pytest.mark.parametrize("left_by", UNFINISHED)
@pytest.mark.parametrize("seconds", [5, 10, 200])
def test_a_new_stop_fires_in_full_after_an_unfinished_exit(desk, left_by, seconds) -> None:
    exchange = desk.open(3600, UNFINISHED[left_by])
    desk.breach(seconds)
    exchange.new_position(5400)
    desk.set_stop()
    row = desk.stop_row()
    assert row["exit_state"] is None and row["exit_message"] is None
    desk.breach(5)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.left() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("left_by", UNFINISHED)
def test_a_new_stop_fires_in_full_after_a_restart(desk, left_by) -> None:
    exchange = desk.open(3600, UNFINISHED[left_by])
    desk.breach(5)
    exchange.new_position(1800)
    desk.set_stop()
    desk.start_app()
    desk.breach(2)
    assert sizes(exchange) == [1800]


def set_saved_time(when: str) -> None:
    """The database's own clock has seconds only, and a test takes less."""
    with scalping_db.engine.begin() as connection:
        connection.execute(text("UPDATE scalping_sl_state SET updated_at = :at"), {"at": when})


def test_trailing_the_stop_does_not_clear_the_mark(desk) -> None:
    desk.open(75, [])
    set_saved_time("2026-12-01 09:20:00")
    desk.exchange.script = ["lost_before"]
    desk.breach(10)
    scalping_db.upsert_sl_state({**LEG, "mode": "live", "current_sl": 96.0, "highest_price": 101.0})
    desk.start_app()
    assert desk.stop_row()["exit_state"] == "needs_you"


@pytest.mark.parametrize(
    ("levels", "when"),
    [
        ({"entry_price": 200.0, "initial_sl": 190.0, "current_sl": 190.0}, "2026-12-01 09:20:00"),
        ({}, "2026-12-01 11:45:00"),
    ],
    ids=["other levels", "the same levels, later"],
)
def test_a_record_is_not_for_a_stop_that_an_older_release_saved(desk, levels, when) -> None:
    """OpenAlgo 2.0.4.4 ran in between: it saves stops and does not know of the record."""
    desk.open(75, [])
    set_saved_time("2026-12-01 09:20:00")
    desk.exchange.script = ["lost_before"]
    desk.breach(10)
    assert len(scalping_db.get_stop_exits("live")) == 1
    exchange = desk.exchange
    exchange.new_position(150)
    if levels:
        columns = ", ".join(f"{name} = :{name}" for name in levels)
        with scalping_db.engine.begin() as connection:
            connection.execute(text(f"UPDATE scalping_sl_state SET {columns}"), levels)
    set_saved_time(when)

    desk.start_app()
    assert desk.stop_row()["exit_state"] is None
    desk.breach(5)
    assert sizes(exchange) == [150]


@pytest.mark.parametrize("closes_meanwhile", [False, True])
def test_a_record_that_cannot_be_read_at_the_start_is_read_later(
    desk, monkeypatch, closes_meanwhile
) -> None:
    """Without it the stop would sell all that a late book shows. A Close since then is newer."""
    exchange = desk.open(FREEZE * 3, ["fill", "refused", "refused"])
    exchange.position_lag = 120.0
    desk.breach(1)
    fails = [True] * 3
    read = scalping_db.get_stop_exits

    def read_later(mode: str) -> list[dict]:
        if fails:
            fails.pop()
            raise OperationalError("SELECT", {}, Exception("database is locked"))
        return read(mode)

    monkeypatch.setattr(scalping_db, "get_stop_exits", read_later)
    desk.start_app()
    if closes_meanwhile:
        exchange.script = ["fill", "refused"]
        desk.press(scalping.close_leg, {**LEG, "action": "SELL", "quantity": FREEZE * 2}, seconds=1)
    desk.clock.run(3 * monitor_module.LOAD_AGAIN_SEC + 1)
    assert desk.stop_row()["exit_state"] == (None if closes_meanwhile else "retrying")
    desk.breach(10)
    assert exchange.may_close() == FREEZE * 3
    assert not desk.stop_is_on()


def test_a_record_whose_stop_an_older_release_removed_is_left_out(desk) -> None:
    desk.open(75, ["lost_before"])
    desk.breach(10)
    with scalping_db.engine.begin() as connection:
        connection.execute(text("DELETE FROM scalping_sl_state"))
    assert scalping_db.get_stop_exits("live") == []


def test_removing_the_stop_removes_what_its_exit_left(desk) -> None:
    desk.open(75, ["lost_before"])
    desk.breach(10)
    desk.press(scalping.delete_sl, dict(LEG), seconds=0)
    assert not desk.stop_is_on()
    assert scalping_db.get_stop_exits("live") == []


# ---------------------------------------------------------------- restarts and the database


@pytest.mark.parametrize("moment", [n / 100 for n in range(0, 60, 2)])
@pytest.mark.parametrize("lag", [0.0, 60.0])
def test_a_restart_at_any_moment_does_not_sell_twice(desk, moment, lag) -> None:
    exchange = desk.open(5400, ["fill", "refused", "fill"])
    exchange.position_lag = lag
    desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0}})
    desk.clock.run(moment)
    desk.start_app()
    desk.breach(180)
    assert exchange.may_close() <= 5400
    if exchange.may_close() < 5400:
        assert desk.stop_row()["exit_state"] == "needs_you"
        assert desk.errors


def test_a_restart_remembers_which_part_was_refused(desk) -> None:
    exchange = desk.open(3600, ["rest", "refused", "refused"])
    desk.breach(2)
    desk.start_app()
    assert desk.stop_row()["exit_state"] == "retrying"
    desk.breach(30)
    assert sizes(exchange) == [1800] * 4
    assert exchange.may_close() == 3600


def test_a_restart_does_not_turn_an_unclear_part_into_a_fresh_start(desk) -> None:
    exchange = desk.open(3600, ["lost_resting", "refused"] + ["refused"] * 50)
    desk.breach(2)
    desk.start_app()
    exchange.opened += 7200
    desk.breach(60)
    assert max(sizes(exchange)) == 1800
    assert exchange.may_close() == 1800


def test_a_record_that_cannot_be_read_holds_the_stop(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(1)
    scalping_db.save_stop_exit(LEG["symbol"], "NFO", "NRML", "live", "{")
    desk.start_app()
    desk.breach(60)
    assert len(exchange.asked) == 2
    assert desk.stop_row()["exit_state"] == "needs_you"


def test_an_exit_that_cannot_be_recorded_is_still_sent_once(desk, monkeypatch) -> None:
    monkeypatch.setattr(scalping_db, "save_stop_exit", lambda *_args: False)
    exchange = desk.open(3600, ["rest", "refused", "rest"])
    desk.breach(60)
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


def database_file(tmp_path: Path, with_exits: bool) -> Path:
    path = tmp_path / "openalgo.db"
    engine = create_engine(f"sqlite:///{path}")
    tables = [scalping_db.ScalpingSLState.__table__, scalping_db.ScalpingTrackedSymbol.__table__]
    if with_exits:
        tables.append(scalping_db.ScalpingStopExit.__table__)
    scalping_db.Base.metadata.create_all(engine, tables=tables)
    engine.dispose()
    return path


def test_a_database_from_before_this_release_still_takes_and_fires_stops(
    desk, monkeypatch, tmp_path
) -> None:
    engine = create_engine(f"sqlite:///{database_file(tmp_path, with_exits=False)}")
    session = use_database(monkeypatch, engine)
    try:
        exchange = desk.open(3600, ["fill", "refused"])
        desk.breach(20)
        assert sizes(exchange) == [1800] * 3
        assert not desk.stop_is_on()
    finally:
        session.remove()
        engine.dispose()


def test_starting_creates_the_missing_table_and_keeps_the_stops(
    desk, monkeypatch, tmp_path
) -> None:
    engine = create_engine(f"sqlite:///{database_file(tmp_path, with_exits=False)}")
    session = use_database(monkeypatch, engine)
    try:
        desk.open(3600, ["lost_before", "lost_before"])
        scalping_db.init_db()
        scalping_db.init_db()
        desk.breach(10)
        desk.start_app()
        assert desk.stop_row()["exit_state"] == "needs_you"
    finally:
        session.remove()
        engine.dispose()


def test_starting_adds_the_column_an_earlier_table_lacks(desk, monkeypatch, tmp_path) -> None:
    path = database_file(tmp_path, with_exits=True)
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE scalping_stop_exit DROP COLUMN stop")
        connection.execute(
            "INSERT INTO scalping_stop_exit (symbol, exchange, product, mode, sent)"
            " VALUES ('OTHER', 'NFO', 'NRML', 'live', '{}')"
        )
    connection.close()
    engine = create_engine(f"sqlite:///{path}")
    session = use_database(monkeypatch, engine)
    try:
        scalping_db.init_db()
        scalping_db.init_db()
        with engine.connect() as rows:
            saved = rows.execute(text("SELECT symbol, stop FROM scalping_stop_exit"))
            assert [(row.symbol, row.stop) for row in saved] == [("OTHER", "")]
        exchange = desk.open(3600, ["fill", "lost_resting"])
        desk.breach(10)
        desk.start_app()
        desk.breach(10)
        assert desk.stop_row()["exit_state"] == "needs_you"
        assert sizes(exchange) == [1800] * 2
    finally:
        session.remove()
        engine.dispose()


@pytest.mark.parametrize("with_exits", [True, False], ids=["new", "old"])
def test_a_read_only_database_does_not_stop_a_stop(desk, monkeypatch, tmp_path, with_exits) -> None:
    path = database_file(tmp_path, with_exits)
    engine = create_engine(f"sqlite:///{path}")
    session = use_database(monkeypatch, engine)
    exchange = desk.open(3600, ["rest", "refused"])
    session.remove()
    engine.dispose()

    engine = create_engine(f"sqlite:///file:{path.as_posix()}?mode=ro&uri=true")
    session = use_database(monkeypatch, engine)
    try:
        desk.start_app()
        desk.breach(60)
        assert sizes(exchange) == [1800] * 3
        assert exchange.may_close() == 3600
    finally:
        session.remove()
        engine.dispose()


def test_a_busy_database_does_not_hold_the_exit_back(desk, monkeypatch, tmp_path) -> None:
    """Any other write would wait a minute here."""
    monkeypatch.setattr(database, "LOCK_RETRY_BUDGET_S", 60.0)
    path = database_file(tmp_path, with_exits=True)
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def wait_in_python_only(connection, _record) -> None:
        """SQLite's own wait is real time, and an imported migration script makes it 15 s."""
        connection.execute("PRAGMA busy_timeout=0")

    session = use_database(monkeypatch, engine)
    exchange = desk.open(3600, [])
    writer = sqlite3.connect(path, isolation_level=None)
    try:
        started = desk.clock.now
        writer.execute("BEGIN IMMEDIATE")
        desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0}})
        desk.clock.run(3)
        assert exchange.asked, "the exit waits for the database"
        assert exchange.asked[0][1] - started < 1.0
        writer.execute("COMMIT")
        desk.clock.run(20)
        assert exchange.left() == 0
        assert not desk.stop_is_on()
    finally:
        writer.close()
        session.remove()
        engine.dispose()


# ---------------------------------------------------------------- the position cannot be read


def failed_read(status: int = 500):
    return lambda: (False, {"status": "error", "message": "Session expired"}, status)


def unreadable_quantity():
    return True, {"status": "success", "data": [{**LEG, "quantity": "?"}]}, 200


@pytest.mark.parametrize("answer", [failed_read(), unreadable_quantity], ids=["error", "row"])
def test_a_position_that_cannot_be_read_is_not_flat(desk, answer) -> None:
    exchange = desk.open(75, [])
    exchange.position_answer = answer
    desk.breach(60)
    assert exchange.asked == []
    assert desk.stop_is_on()
    assert desk.notices == []

    exchange.position_answer = None
    desk.breach(5)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


REAL_POSITIONBOOK = positionbook_service.get_positionbook


@pytest.mark.parametrize(
    ("answer", "is_flat"),
    [
        ({"stat": "Not_Ok", "emsg": "no data"}, True),
        ({"stat": "Not_Ok", "emsg": "Session Expired :  Invalid Session Key"}, False),
        ({"stat": "Not_Ok", "emsg": "Server Timeout :  "}, False),
    ],
)
def test_flattrades_failed_read_is_not_flat(make_desk, monkeypatch, answer, is_flat) -> None:
    desk = make_desk("flattrade")
    exchange = desk.open(75, [])
    monkeypatch.setattr(positionbook_service, "get_positionbook", REAL_POSITIONBOOK)
    monkeypatch.setattr(flattrade, "get_positions", lambda _auth: answer)
    monkeypatch.setattr(flattrade_mapping, "get_symbol", lambda *_args: LEG["symbol"])
    desk.breach(5)
    assert exchange.asked == []
    assert desk.stop_is_on() is not is_flat


def test_a_position_that_stays_unreadable_is_told_once(desk) -> None:
    exchange = desk.open(75, [])
    exchange.position_answer = failed_read()
    desk.breach(600)
    (message,) = desk.errors
    assert "The position could not be read, so nothing was sent." in message
    assert desk.stop_row()["exit_state"] == "retrying"
    reads = exchange.reads
    desk.breach(30)
    assert exchange.reads - reads >= 7, "it is read every 3 s, so it fires as soon as it can"


def test_a_part_is_not_sent_again_while_the_position_cannot_be_read(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(2)
    exchange.position_answer = failed_read()
    desk.breach(300)
    assert len(exchange.asked) == 2
    exchange.position_answer = None
    desk.breach(65)
    assert exchange.left() == 0


def test_a_flat_position_takes_the_stop_with_it(desk) -> None:
    exchange = desk.open(75, [])
    exchange.opened = 0
    desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0}})
    desk.clock.run(5)
    assert exchange.asked == []
    assert not desk.stop_is_on()


# ---------------------------------------------------------------- what the trader presses


@pytest.mark.parametrize(
    ("script", "said"),
    [
        (
            ["refused", "refused"],
            "The broker confirmed none of the 2 orders to close 3600. 2 refused",
        ),
        (
            ["fill", "refused"],
            "The broker confirmed 1 of 2 orders to close 3600, for 1800. 1 refused",
        ),
        (["fill", "lost"], "1 got no clear answer, for 1800"),
    ],
)
def test_close_reports_what_went_out(desk, script, said) -> None:
    desk.open(3600, script)
    body, code = desk.close_row(3600)
    assert (body["status"], code) == ("error", 502)
    assert said in body["message"]


def test_close_reports_a_single_order_without_a_number(desk) -> None:
    desk.open(75, ["no_id"])
    body, code = desk.close_row(75)
    assert body["status"] == "error"
    assert "may have been placed" in body["message"]
    assert code >= 400


def test_close_in_full_is_a_success(desk) -> None:
    exchange = desk.open(3600, [])
    body, code = desk.close_row(3600)
    assert (body["status"], code) == ("success", 200)
    assert exchange.left() == 0


@pytest.mark.parametrize("press", ["close_row", "close_all"])
def test_a_close_in_full_ends_an_unfinished_exit(desk, press) -> None:
    exchange = desk.open(3600, ["fill"] + ["refused"] * 3)
    desk.breach(12)
    exchange.script.clear()
    body, code = desk.close_row(1800) if press == "close_row" else desk.close_all()
    assert (body["status"], code) == ("success", 200)
    assert not desk.stop_is_on()
    desk.breach(120)
    assert exchange.may_close() == 3600


def test_the_stop_sends_nothing_while_the_trader_closes(desk) -> None:
    """The next try is due, and the price falls on while the orders of the Close go out."""
    exchange = desk.open(3600, ["refused", "refused"])
    desk.breach(1)
    desk.clock.run(10)
    exchange.position_lag = 60.0
    for hundredth in range(1, 30):
        desk.clock.at(hundredth / 100, lambda: desk.tick(91.0))
    body, code = desk.close_row(3600)
    desk.clock.run(10)
    assert (body["status"], code) == ("success", 200)
    assert [quantity for quantity, _when in exchange.asked] == [1800] * 4
    assert exchange.may_close() == 3600


@pytest.mark.parametrize("outcome", ["lost_resting", "gateway"])
def test_a_close_without_a_clear_answer_ends_the_tries(desk, outcome) -> None:
    exchange = desk.open(3600, ["fill", "refused", outcome])
    desk.breach(1)
    exchange.script = [outcome]
    body, _code = desk.close_row(1800)
    assert body["status"] == "error"
    desk.breach(300)
    assert exchange.may_close() == 3600
    row = desk.stop_row()
    assert row["exit_state"] == "needs_you"
    assert "may have been placed" in row["exit_message"]


@pytest.mark.parametrize("script", [["refused"] * 40, ["lost_before"] + ["refused"] * 40])
def test_while_it_is_tried_again_the_trader_is_told_to_remove_the_stop_first(desk, script) -> None:
    """On the row and on every alert channel: a late book does not show a close made elsewhere."""
    desk.open(3600, script)
    desk.breach(200)
    said = "If you close it in your broker's app, remove the stop here first."
    assert said in desk.stop_row()["exit_message"]
    assert desk.alerts
    assert all(said in alert.text for alert in desk.alerts)
    assert all(said in message for message in desk.errors)


def test_a_close_refused_in_part_leaves_the_stop_on_for_the_rest(desk) -> None:
    exchange = desk.open(3600, ["refused", "refused"])
    desk.breach(1)
    exchange.script = ["fill", "refused", "refused"]
    body, code = desk.close_row(3600)
    assert (body["status"], code) == ("error", 502)
    assert "The broker confirmed 1 of 2 orders to close 3600, for 1800." in body["message"]
    assert "1800 is still open, and the stop goes on trying to close it." in body["message"]
    assert desk.stop_row()["exit_state"] == "retrying"
    desk.breach(30)
    assert exchange.left() == 0
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


def test_a_close_refused_in_part_says_that_no_stop_is_left(desk) -> None:
    desk.open(3600, ["fill", "refused"])
    desk.remove_stop()
    body, _code = desk.close_row(3600)
    assert "1800 is still open, without a stop." in body["message"]


def test_a_refused_close_leaves_the_tries_going(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused", "refused"])
    desk.breach(1)
    body, _code = desk.close_row(1800)
    assert body["status"] == "error"
    desk.breach(60)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_close_all_reports_a_position_it_could_not_close(desk) -> None:
    desk.open(3600, ["fill", "refused"])
    body, code = desk.close_all()
    assert (body["status"], code) == ("error", 502)
    assert "0 of 1 scalping positions were closed" in body["message"]
    assert "The broker confirmed 1 of 2 orders to close 3600, for 1800." in body["message"]


def test_close_all_does_not_take_a_failed_read_for_flat(desk) -> None:
    desk.open(3600, []).position_answer = failed_read()
    body, code = desk.close_all()
    assert (body["status"], code) == ("error", 502)
    assert "Could not fetch positions to close: Session expired" in body["message"]


def test_close_all_in_full_is_a_success(desk) -> None:
    exchange = desk.open(3600, [])
    body, code = desk.close_all()
    assert (body["status"], code) == ("success", 200)
    assert exchange.left() == 0


# ---------------------------------------------------------------- whatever happens


@pytest.mark.parametrize("seed", range(200))
def test_whatever_happens_no_more_is_sent_than_was_open(desk, seed) -> None:
    """The exchange itself fails the test when more could be sold than is open."""
    chance = random.Random(seed)
    outcomes = ["fill", "rest", *CLEAR] + (UNCLEAR if seed % 2 else [])
    script = [chance.choice(outcomes) for _ in range(chance.randint(1, 12))]
    exchange = desk.open(chance.choice([75, 1800, 3600, 5400, -5400, 4125]), script)
    exchange.position_lag = float(chance.choice([0, 2, 8, 40, 120]))
    restarts = 0
    for _ in range(12):
        desk.breach(chance.randint(1, 40))
        if not desk.stop_is_on():
            break
        for order in exchange.placed:
            waiting = order["quantity"] - sum(quantity for quantity, _when in order["fills"])
            if waiting and not order["cancelled"] and chance.random() < 0.6:
                exchange.fill(order, chance.choice([None, min(75, waiting)]))
            elif waiting and chance.random() < 0.3:
                order["cancelled"] = True
        if chance.random() < 0.2:
            restarts += 1
            desk.monitor._on_tick({**LEG, "data": {"ltp": 90.0 if exchange.opened > 0 else 110.0}})
            desk.clock.run(chance.random() / 2)
            desk.start_app()
    if seed % 2 == 0 and not restarts:
        exchange.script.clear()
        desk.breach(180)
        assert exchange.may_close() == abs(exchange.opened) or any(
            order["cancelled"] for order in exchange.placed
        )
        assert not desk.stop_is_on()
