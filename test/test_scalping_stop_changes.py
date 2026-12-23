"""The trader changes a stop while, or after, it closes the position.

A stop saved while an exit is on its way is for the position that exit is
closing, so it arms nothing again: it goes with the exit, takes over for what
was refused, or needs the trader like the one before it. Only a stop saved
after the exit has ended fires in full. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

import random

import pytest
from scalping_desk import FREEZE, LEG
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


def test_a_close_ends_a_try_that_then_gets_no_clear_answer(desk) -> None:
    """Zerodha's plugin looks for the order for two seconds, and the Close goes in meanwhile."""
    exchange = desk.open(75, ["refused", "lost_before"])
    desk.breach(1)
    desk.clock.run(3)
    fire(desk, 0.5)
    assert len(exchange.asked) == 2
    body, code = desk.close_row(75)
    assert (body["status"], code) == ("success", 200)
    assert exchange.may_close() == 75
    assert not desk.stop_is_on()
    assert desk.monitor._exits == {}
    assert stored_exits() == 0
    (message,) = desk.errors
    assert "The stop was sending an order when you closed the position." in message
    assert "it may have been placed. Check the order book." in message


def stored_exits() -> int:
    with scalping_db.engine.connect() as connection:
        return connection.execute(text("SELECT COUNT(*) FROM scalping_stop_exit")).scalar_one()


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
    ("script", "status", "said"),
    [
        (["fill", "fill"], "warning", "Every order to close the position has gone out."),
        (["fill", "refused"], "error", "1 of 2 orders to close 3600 went out, for 1800."),
        (["fill", "lost"], "error", "1 got no clear answer from the broker, for 1800"),
    ],
)
def test_a_stop_removed_during_its_exit_says_what_went_out(desk, script, status, said) -> None:
    exchange = desk.open(3600, script)
    fire(desk, 0.05)
    desk.remove_stop()
    fall_on(desk)
    assert sizes(exchange) == [1800, 1800]
    assert not desk.stop_is_on()
    assert scalping_db.get_stop_exits("live") == []
    ((shown, message),) = desk.notices
    assert shown == status
    assert "The stop had already fired when you removed it." in message
    assert said in message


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
    on its way, with books up to two minutes late. Between exits they act only
    once the book has caught up, which is the limit of every release.
    """
    chance = random.Random(seed)
    script = [chance.choice(OUTCOMES) for _ in range(chance.randint(0, 10))]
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

    exits = 0
    for _ in range(6):
        for _ in range(chance.randint(1, 4)):
            desk.clock.at(chance.random() / 3, meddle)
        desk.breach(chance.randint(1, 30))
        exits += 1
        if chance.random() < 0.2:
            desk.start_app()
        if chance.random() < 0.3:
            desk.clock.run(exchange.position_lag + 4)
            for order in exchange.placed:
                waiting = order["quantity"] - sum(q for q, _when in order["fills"])
                if waiting:
                    exchange.fill(order)
            desk.clock.run(exchange.position_lag + 1)
            if exchange.left():
                desk.set_stop()
    assert exchange.may_close() <= exchange.opened
    assert exchange.opened % FREEZE in (0, 75)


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
