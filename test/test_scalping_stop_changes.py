"""The trader changes a stop while, or after, it closes the position.

A stop saved while an exit is on its way is for the position that exit is
closing, so it arms nothing again: it goes with the exit, takes over for what
was refused, or needs the trader like the one before it. So does a new level
saved between two tries. Any other stop saved after the exit has ended fires in
full. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

import random
import time

import pytest
from scalping_desk import FREEZE, LEG, SECOND_LEG, Presses
from sqlalchemy import text

import blueprints.scalping as scalping
from database import scalping_db

pytest_plugins = ["scalping_desk"]

#: Seconds into an exit of two orders: while the position is read, while the
#: first order is on its way, between the two, and while the second is.
MOMENTS = [0.01, 0.05, 0.1, 0.17]


def sizes(exchange) -> list[int]:
    return [quantity for quantity, _when in exchange.asked]


def fire(desk, seconds: float) -> None:
    """The price reaches the stop, and ``seconds`` pass."""
    desk.tick(94.0)
    desk.clock.run(seconds)


def fall_on(desk, seconds: int = 10, price: float = 91.0) -> None:
    """Ten ticks a second, beyond every stop of these tests."""
    for tenth in range(seconds * 10):
        desk.clock.at(tenth / 10, lambda: desk.tick(price))
    desk.clock.run(seconds)


# ---------------------------------------------------------------- while the exit is on its way


@pytest.mark.parametrize("lag", [0.1, 0.5, 2, 30, 120])
@pytest.mark.parametrize("moment", MOMENTS)
def test_a_stop_moved_while_its_exit_is_on_its_way_sells_once(desk, moment, lag) -> None:
    exchange = desk.open(3600, [])
    exchange.position_lag = float(lag)
    fire(desk, moment)
    desk.set_stop(distance=8.0)
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800]
    assert not desk.stop_is_on()
    ((status, message),) = desk.notices
    assert status == "warning"
    assert "The stop had already fired when you changed it" in message
    assert "the new level went with it" in message


@pytest.mark.parametrize("moment", MOMENTS)
def test_a_new_level_takes_over_for_what_was_refused(desk, moment) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    exchange.position_lag = 30.0
    fire(desk, moment)
    desk.set_stop(distance=8.0)
    desk.clock.run(2)
    row = desk.stop_row()
    assert row["current_sl"] == 92.0
    assert row["exit_state"] == "retrying"
    fall_on(desk, price=93.0)
    assert sizes(exchange) == [1800, 1800], "the price is not beyond the new level"
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.may_close() == 3600


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("moment", MOMENTS)
def test_an_unclear_order_needs_the_trader_for_the_new_level_too(desk, moment, restart) -> None:
    exchange = desk.open(3600, ["fill", "lost_resting"])
    exchange.position_lag = 60.0
    fire(desk, moment)
    desk.set_stop(distance=8.0)
    desk.clock.run(2)
    if restart:
        desk.start_app()
    fall_on(desk, 60)
    row = desk.stop_row()
    assert row["current_sl"] == 92.0
    assert row["exit_state"] == "needs_you"
    assert sizes(exchange) == [1800, 1800]


def save_slowly(monkeypatch, write: str, seconds: float) -> None:
    """The next ``write`` waits ``seconds`` for a busy database, and no later one."""
    run = getattr(scalping_db, write)
    waits = [seconds]

    def wait_then_write(*args, **kwargs):
        if waits:
            time.sleep(waits.pop())
        return run(*args, **kwargs)

    monkeypatch.setattr(scalping_db, write, wait_then_write)


@pytest.mark.parametrize("busy", [0.3, 0.6, 1.0, 5.0])
@pytest.mark.parametrize("script", [[], ["fill", "lost_resting"], ["fill", "refused"]])
def test_a_stop_that_fires_while_a_save_waits_for_the_database_sells_once(
    desk, monkeypatch, busy, script
) -> None:
    exchange = desk.open(3600, script)
    exchange.position_lag = 60.0
    save_slowly(monkeypatch, "upsert_sl_state", busy)
    desk.clock.at(0, lambda: desk.monitor.save_stop({**saved_by_hand(), "current_sl": 92.0}))
    desk.clock.at(0.05, lambda: desk.tick(94.0))
    desk.clock.run(busy + 1)
    fall_on(desk, 50)
    assert exchange.may_close() == 3600
    if script == ["fill", "lost_resting"]:
        assert desk.stop_row()["exit_state"] == "needs_you"
    else:
        assert not desk.stop_is_on()


def test_an_exit_does_not_wait_for_the_save_of_another_stop(desk, monkeypatch) -> None:
    exchange = desk.open(FREEZE, [])
    desk.open_second(FREEZE, [])
    save_slowly(monkeypatch, "upsert_sl_state", 20.0)
    second = {**saved_by_hand(), **SECOND_LEG, "current_sl": 92.0}
    desk.clock.at(0, lambda: desk.monitor.save_stop(second))
    desk.clock.at(0.05, lambda: desk.tick(94.0))
    desk.clock.run(1)
    assert sizes(exchange) == [FREEZE]
    fall_on(desk, 30)
    assert sizes(exchange) == [FREEZE]


@pytest.mark.parametrize("busy", [0.3, 0.6, 1.0])
def test_a_stop_removed_while_the_database_is_busy_is_not_armed_beside_its_exit(
    desk, monkeypatch, busy
) -> None:
    exchange = desk.open(3600, ["fill@2", "fill@2"])
    exchange.position_lag = 60.0
    save_slowly(monkeypatch, "delete_sl_state", busy)
    desk.clock.at(0, lambda: desk.monitor.remove_stop(scalping_leg(), "live"))
    desk.clock.at(0.05, lambda: desk.tick(94.0))
    desk.clock.run(busy + 0.1)
    desk.set_stop(distance=8.0)
    fall_on(desk, 50)
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


@pytest.mark.parametrize("closed_by", ["a stop", "Close"])
def test_an_exit_that_ends_while_its_stop_is_removed_leaves_no_record(
    desk, monkeypatch, closed_by
) -> None:
    """Else the next position, entered at the same price, would be closed only in part."""
    exchange = desk.open(3600, ["fill", "refused@1"])
    price = exchange.entry_price
    save_slowly(monkeypatch, "delete_sl_state", 5.0)
    fire(desk, 0.5)
    desk.clock.at(0, lambda: desk.monitor.remove_stop(scalping_leg(), "live"))
    desk.clock.run(6)
    assert not desk.stop_is_on()
    exchange.new_position(3600)
    exchange.entry_price = price
    if closed_by == "Close":
        desk.clock.at(0, Presses(desk).close_row)
    else:
        desk.set_stop()
    fall_on(desk, 30)
    assert exchange.may_close() == 3600


@pytest.mark.parametrize("lag", [0.5, 4, 60])
@pytest.mark.parametrize("script", [["fill", "refused"], ["fill", "refused", "refused"]])
@pytest.mark.parametrize("restart", [False, True])
def test_a_new_level_between_two_tries_keeps_what_was_sold(desk, lag, script, restart) -> None:
    exchange = desk.open(3600, script)
    exchange.position_lag = float(lag)
    fire(desk, 1)
    desk.set_stop(distance=8.0)
    row = desk.stop_row()
    assert row["current_sl"] == 92.0
    assert row["exit_state"] == "retrying"
    if restart:
        desk.start_app()
    fall_on(desk, 30)
    assert exchange.may_close() == 3600
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_record_that_cannot_be_written_back_leaves_the_stop_saved(desk, monkeypatch) -> None:
    def broken(*_args: object) -> None:
        raise OSError("disk I/O error")

    exchange = desk.open(1800, ["fill@12"])
    fire(desk, 1)
    desk.remove_stop()
    monkeypatch.setattr(scalping_db, "lock_wait", broken)
    monkeypatch.setattr(scalping_db.db_session, "rollback", broken)
    desk.set_stop(distance=8.0)
    assert desk.stop_row()["current_sl"] == 92.0
    fall_on(desk, 30)
    assert sizes(exchange) == [1800]


def test_a_new_level_saved_right_after_a_restart_keeps_what_was_sold(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    exchange.position_lag = 90.0
    fire(desk, 1)
    desk.start_app()
    desk.clock.run(30)
    desk.set_stop(distance=8.0)
    fall_on(desk, 30)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.may_close() == 3600


def test_a_stop_removed_and_saved_twice_during_an_exit_keeps_what_was_sold(desk) -> None:
    """The second save comes before the monitor watches the first."""
    exchange = desk.open(3600, ["fill", "refused"])
    exchange.position_lag = 60.0
    fire(desk, 0.05)
    stop = {**saved_by_hand(), "current_sl": 92.0}
    desk.clock.at(0, lambda: desk.monitor.remove_stop(scalping_leg(), "live"))
    desk.clock.at(0.01, lambda: desk.monitor.save_stop(stop))
    desk.clock.at(1, lambda: desk.monitor.save_stop(stop))
    desk.clock.run(1)
    desk.clock.at(0, desk.monitor.request_sync)
    fall_on(desk, 30)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.may_close() == 3600


@pytest.mark.parametrize("answer", ["fill@12", "lost@12"])
def test_a_stop_removed_and_saved_during_an_exit_does_not_sell_again_after_a_restart(
    desk, answer
) -> None:
    exchange = desk.open(1800, [answer])
    fire(desk, 1)
    desk.remove_stop()
    desk.set_stop(distance=8.0)
    desk.start_app()
    assert desk.stop_row()["exit_state"] == "needs_you"
    fall_on(desk, 30)
    assert sizes(exchange) == [1800]


def test_a_new_level_does_not_send_an_unclear_part_again(desk) -> None:
    exchange = desk.open(3600, ["lost_resting", "refused"])
    exchange.position_lag = 60.0
    fire(desk, 3)
    desk.set_stop(distance=8.0)
    fall_on(desk, 30)
    assert sizes(exchange) == [1800, 1800, 1800]
    assert exchange.may_close() == 3600
    assert desk.stop_row()["exit_state"] == "needs_you"


def test_a_new_level_does_not_wait_out_the_refusals_of_the_old_one(desk) -> None:
    exchange = desk.open(3600, ["fill"] + ["refused"] * 7)
    exchange.position_lag = 600.0
    desk.breach(100)
    tries = len(exchange.asked)
    exchange.script.clear()
    desk.set_stop(distance=8.0)
    fall_on(desk, 5)
    assert len(exchange.asked) == tries + 1
    assert exchange.may_close() == 3600


@pytest.mark.parametrize("change", [{"entry_price": 101.0}, {"side": "SELL", "current_sl": 80.0}])
def test_a_stop_for_another_position_between_two_tries_fires_in_full(desk, change) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    fire(desk, 1)
    exchange.new_position(-3600 if "side" in change else 3600)
    stop = {**saved_by_hand(), "current_sl": 92.0, **change}
    desk.clock.at(0, lambda: desk.monitor.save_stop(stop))
    desk.clock.run(0)
    assert desk.stop_row()["exit_state"] is None
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800]
    assert exchange.left() == 0


ADDED, REOPENED = "added to", "closed and opened again"


def change_position(exchange, change: str) -> None:
    """The trader ends up with more than what the stop still wants to sell, at the same price."""
    if change == ADDED:
        exchange.opened += 1800
        return
    price = exchange.entry_price
    exchange.new_position(7200)
    exchange.entry_price = price


@pytest.mark.parametrize("change", [ADDED, REOPENED])
@pytest.mark.parametrize("wait", [600, 3600])
@pytest.mark.parametrize("restart", [False, True])
def test_a_stop_saved_long_after_the_last_try_covers_all_that_is_open(
    desk, change, wait, restart
) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    fire(desk, 1)
    if restart:
        desk.start_app()
    desk.clock.run(wait)
    change_position(exchange, change)
    desk.set_stop(distance=8.0)
    assert desk.stop_row()["exit_state"] is None
    fall_on(desk, 30)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("change", [ADDED, REOPENED])
def test_the_phone_hears_what_a_stop_saved_soon_after_a_try_does_not_cover(desk, change) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    fire(desk, 1)
    desk.clock.run(30)
    change_position(exchange, change)
    desk.set_stop(distance=8.0)
    fall_on(desk, 30)
    assert exchange.left() == (1800 if change == ADDED else 5400)
    assert "that part has no stop" in desk.alerts[-1].text
    assert desk.alerts[-1].needs_trader


def test_a_stop_saved_while_the_trader_closes_does_not_fire_again(desk) -> None:
    exchange = desk.open(3600, ["refused"] * 4)
    exchange.position_lag = 60.0
    desk.breach(3)
    exchange.script.clear()
    desk.clock.at(0.05, lambda: desk.monitor.save_stop({**saved_by_hand(), "current_sl": 92.0}))
    body, code = desk.close_row(3600)
    assert (body["status"], code) == ("success", 200)
    fall_on(desk)
    assert exchange.may_close() == 3600
    assert not desk.stop_is_on()


def test_a_close_leaves_out_a_try_that_then_gets_no_clear_answer(desk) -> None:
    """Zerodha's plugin looks for the order for two seconds, and the Close goes in meanwhile."""
    exchange = desk.open(75, ["refused", "lost_before"])
    desk.breach(1)
    desk.clock.run(3)
    fire(desk, 0.5)
    assert len(exchange.asked) == 2
    body, code = desk.close_row(75)
    assert (body["status"], code) == ("success", 200)
    assert len(exchange.asked) == 2
    assert desk.stop_row()["exit_state"] == "needs_you"
    assert desk.notices[0][1].endswith("75 of the stop is still on its way.")
    body, code = desk.close_row(75)
    assert (body["status"], code) == ("success", 200)
    assert exchange.may_close() == 75
    assert not desk.stop_is_on()
    assert desk.monitor._exits == {}
    assert stored_exits() == 0
    assert "so 75 may have been closed twice." in desk.errors[-1]
    assert "Check the order book and the position." in desk.errors[-1]


def test_a_close_beside_a_try_keeps_the_stop_from_sending_the_refused_part_again(desk) -> None:
    """The try is refused after the Close went out, and the Close got no clear answer."""
    exchange = desk.open(7200, ["fill", "fill", "refused", "refused"])
    exchange.position_lag = 60.0
    fire(desk, 1)
    exchange.script = ["refused@4"]
    desk.clock.run(3)
    fire(desk, 1)
    exchange.script = ["lost_resting"]
    body, _code = desk.close_row(3600)
    assert body["status"] == "error"
    fall_on(desk, 50)
    assert exchange.may_close() == 5400
    row = desk.stop_row()
    assert row["exit_state"] == "needs_you"
    assert "Your Close did not finish" in row["exit_message"]


def stored_exits() -> int:
    with scalping_db.engine.connect() as connection:
        return int(connection.scalar(text("SELECT COUNT(*) FROM scalping_stop_exit")))


def saved_by_hand() -> dict:
    return {**LEG, "mode": "live", "side": "BUY", "entry_price": 100.0, "is_active": True}


def test_a_stop_for_the_next_position_is_not_taken_by_a_read_of_the_last(desk) -> None:
    """The position was closed elsewhere, and a new one opened while the book was read."""
    exchange = desk.open(75, [])
    exchange.position_answer = lambda: (True, {"status": "success", "data": []}, 200)
    fire(desk, 0.01)
    exchange.new_position(150)
    desk.set_stop(distance=8.0)
    desk.clock.run(5)
    exchange.position_answer = None
    assert desk.stop_is_on()
    fall_on(desk)
    assert sizes(exchange) == [150]


def test_a_stop_for_a_position_turned_round_is_not_taken_by_the_exit_before_it(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(1)
    exchange.new_position(-1500)
    desk.clock.run(5)
    fire(desk, 0.01)
    desk.set_stop(distance=8.0)
    desk.clock.run(5)
    assert desk.stop_row()["exit_state"] is None
    assert scalping_db.get_stop_exits("live") == []
    desk.breach(5)
    assert sizes(exchange) == [1500]


# ---------------------------------------------------------------- the stop is removed


def test_a_stop_removed_before_the_first_order_sends_nothing(desk) -> None:
    exchange = desk.open(3600, [])
    fire(desk, 0.01)
    desk.remove_stop()
    fall_on(desk)
    assert exchange.asked == []
    assert desk.notices == []


def test_a_stop_removed_and_saved_before_the_first_order_still_closes_once(desk) -> None:
    exchange = desk.open(3600, [])
    exchange.position_lag = 30.0
    fire(desk, 0.01)
    desk.remove_stop()
    desk.set_stop(distance=8.0)
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ("fill", "The broker confirmed 1 of 2 orders to close 3600, for 1800. 1 not sent"),
        ("lost", "1 got no clear answer, for 1800, and may have been placed. 1 not sent"),
    ],
)
def test_a_stop_removed_during_its_exit_says_what_went_out(desk, answer, said) -> None:
    exchange = desk.open(3600, [answer])
    fire(desk, 0.05)
    desk.remove_stop()
    fall_on(desk)
    assert sizes(exchange) == [1800]
    assert not desk.stop_is_on()
    assert scalping_db.get_stop_exits("live") == []
    ((status, message),) = desk.notices
    assert status == "error"
    assert "The stop had already fired when you removed it." in message
    assert said in message
    assert "1800 is still open and has no stop." in message


def test_a_stop_removed_during_its_last_order_says_that_it_closed_the_position(desk) -> None:
    exchange = desk.open(3600, [])
    fire(desk, 0.17)
    desk.remove_stop()
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800]
    assert desk.notices == [
        (
            "warning",
            "The stop had already fired when you removed it. Every order to close the position "
            "has gone out.",
        )
    ]


# ---------------------------------------------------------------- after the exit has ended


@pytest.mark.parametrize("script", [["fill"], ["refused"], ["lost_before"]])
def test_no_stop_fires_within_three_seconds_of_an_exit(desk, script) -> None:
    """The time a position book needs to show the orders of the last one."""
    exchange = desk.open(75, script)
    exchange.position_lag = 2.5
    fire(desk, 0.1)
    while desk.monitor._exit_inflight:
        desk.clock.run(0.1)
    ended = desk.clock.now
    desk.set_stop(distance=8.0)
    fall_on(desk)
    assert exchange.left() == 0
    assert exchange.may_close() == 75
    assert all(when - ended > 2.8 for _quantity, when in exchange.asked[1:])
    assert len(exchange.asked) == (1 if script == ["fill"] else 2)


def test_the_wait_is_for_one_contract_and_product(desk) -> None:
    exchange = desk.open(75, [])
    fire(desk, 0.1)
    assert exchange.left() == 0
    other = {**saved_by_hand(), "symbol": "NIFTY30DEC2625000PE", "current_sl": 95.0}
    scalping_db.upsert_sl_state(other)
    desk.clock.at(0, desk.monitor.sync)
    desk.clock.run(0)
    waits = desk.monitor._last_exit_attempt
    assert list(waits) == [f"NFO:{LEG['symbol']}:NRML"]


def test_a_stop_saved_after_the_exit_sells_again_while_the_book_is_late(desk) -> None:
    """The limit, as in every release: nothing tells this stop from one for a new position."""
    exchange = desk.open(75, [])
    exchange.position_lag = 20.0
    exchange.opened, exchange.shown = 150, lambda: 75
    fire(desk, 1)
    desk.set_stop(distance=8.0)
    fall_on(desk)
    assert sizes(exchange) == [75, 75]


# ---------------------------------------------------------------- arming a stop again


@pytest.mark.parametrize("restart", [False, True])
def test_arm_again_closes_what_the_unclear_order_did_not(desk, restart) -> None:
    exchange = desk.open(75, ["lost_before"])
    desk.breach(20)
    if restart:
        desk.start_app()
    before = desk.stop_row()
    assert before["exit_state"] == "needs_you"
    body, code = desk.arm_again()
    assert (body["status"], code) == ("success", 200)
    after = desk.stop_row()
    assert after == {**before, "exit_state": None, "exit_message": None}
    assert scalping_db.get_stop_exits("live") == []
    desk.breach(5)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_second_press_of_arm_again_sells_nothing_more(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    exchange.position_lag = 30.0
    desk.breach(20)
    assert desk.arm_again()[1] == 200
    desk.breach(1)
    body, code = desk.arm_again()
    assert (body["status"], code) == ("error", 409)
    desk.breach(60)
    assert exchange.may_close() == 75


@pytest.mark.parametrize("script", [["refused"] * 9, ["refused", "lost_before"] + ["refused"] * 9])
def test_a_stop_that_is_tried_again_cannot_be_armed_again(desk, script) -> None:
    desk.open(3600, script)
    desk.breach(5)
    state = desk.stop_row()["exit_state"]
    assert desk.arm_again()[1] == 409
    assert desk.stop_row()["exit_state"] == state


def test_a_stop_cannot_be_armed_again_while_the_trader_closes(desk) -> None:
    exchange = desk.open(75, ["lost_before"])
    exchange.position_lag = 60.0
    desk.breach(10)
    assert desk.stop_row()["exit_state"] == "needs_you"
    exchange.script = ["fill@5"]
    armed = []
    leg = scalping_leg()
    desk.clock.at(2, lambda: armed.append(desk.monitor.arm_again(leg, "live")))
    body, code = desk.close_row(75)
    assert (body["status"], code) == ("success", 200)
    assert armed == [False]
    fall_on(desk, 30)
    assert exchange.may_close() == 75
    assert not desk.stop_is_on()


def test_arm_again_after_a_close_without_a_clear_answer(desk) -> None:
    exchange = desk.open(3600, ["fill", "refused"])
    desk.breach(1)
    exchange.script = ["lost_before"]
    desk.close_row(1800)
    assert desk.stop_row()["exit_state"] == "needs_you"
    assert desk.arm_again()[1] == 200
    desk.breach(5)
    assert exchange.left() == 0


# ---------------------------------------------------------------- whatever the trader does


OUTCOMES = ["fill", "fill", "refused", "refused_200", "no_route", "lost", "lost_before", "gateway"]


@pytest.mark.parametrize("seed", range(300))
def test_changing_the_stop_at_any_moment_of_an_exit_never_sells_twice(desk, seed) -> None:
    """The exchange itself fails the test when more is sent than is open.

    The trader moves, removes and saves the stop at any moment while an exit is
    on its way, and moves it between two tries, with books up to two minutes
    late. After that they act only once the book has caught up, which is the
    limit of every release. Some answers take twelve seconds, and whoever hears
    that there is none yet hears how it ended.
    """
    chance = random.Random(seed)
    script = [
        chance.choice(OUTCOMES) + chance.choice(["", "", "", "@12"])
        for _ in range(chance.randint(0, 10))
    ]
    exchange = desk.open(chance.choice([75, 1800, 3600, 5400]), script)
    exchange.position_lag = float(chance.choice([0, 0.3, 1, 4, 20, 60, 120]))
    changes = [
        lambda: desk.monitor.save_stop({**saved_by_hand(), "current_sl": 92.0}),
        lambda: desk.monitor.save_stop({**saved_by_hand(), "current_sl": 93.0}),
        lambda: desk.monitor.remove_stop(scalping_leg(), "live"),
    ]

    def meddle() -> None:
        if desk.monitor._exit_inflight:
            chance.choice(changes)()
        elif any(not unfinished.stopped for unfinished in desk.monitor._exits.values()):
            chance.choice(changes[:2])()
        else:
            return
        if chance.random() < 0.7:
            desk.monitor.request_sync()

    exits = 0
    for _ in range(6):
        for _ in range(chance.randint(1, 4)):
            desk.clock.at(chance.random() / 3, meddle)
        desk.breach(chance.randint(1, 30))
        exits += 1
        if chance.random() < 0.2:
            desk.start_app()
            desk.notices.clear()
        if chance.random() < 0.3:
            let_the_book_catch_up(desk, exchange)
            if exchange.left():
                desk.set_stop()
    assert exchange.may_close() <= exchange.opened
    assert exchange.opened % FREEZE in (0, 75)
    desk.clock.run(60)
    assert not desk.notices or not desk.notices[-1][1].startswith("No answer from the broker yet")


def let_the_book_catch_up(desk, exchange) -> None:
    while desk.monitor._exit_inflight:
        desk.clock.run(1)
    desk.clock.run(exchange.position_lag + 4)
    for order in exchange.placed:
        if order["quantity"] > sum(q for q, _when in order["fills"]):
            exchange.fill(order)
    desk.clock.run(exchange.position_lag + 1)


def scalping_leg():
    from services.scalping_exit import Leg

    return Leg(**LEG)


def test_the_routes_change_the_stop_the_monitor_watches(desk) -> None:
    """The random runs call the monitor. The terminal gets there through these."""
    desk.open(75, [])
    desk.set_stop(distance=8.0)
    assert desk.monitor._states[f"NFO:{LEG['symbol']}:NRML"]["current_sl"] == 92.0
    body, _code = desk.press(scalping.delete_sl, dict(LEG), seconds=0)
    assert body == {"status": "success", "deleted": True}
    assert desk.monitor._states == {}
