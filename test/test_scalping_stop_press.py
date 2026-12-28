"""What a press of Close does to the stop, and to the next press.

An accepted Close takes the stop with it before the next price can fire it. What
was closed, is on its way or has no clear answer is left out of the next one,
because the position book can be late. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from decimal import Decimal
from types import SimpleNamespace

import pytest
import test_gthread_sandbox_support as sandbox_support
from scalping_desk import (
    FREEZE,
    LEG,
    LOT,
    SECOND_LEG,
    Presses,
    ThreadsInTheClock,
    fall_on,
    once,
    once_answered,
)
from sqlalchemy.exc import OperationalError

import blueprints.scalping as scalping
import services.scalping_risk_monitor_service as monitor_module
from database import sandbox_db, scalping_db
from sandbox.execution_engine import ExecutionEngine
from sandbox.position_manager import PositionManager
from services import sandbox_service, scalping_exit
from services.scalping_exit import ExitAnswer, StopExit
from services.scalping_risk_monitor_service import (
    ALL_WENT_OUT,
    HEARD_SEC,
    PRESS_AGAIN,
    STOP_WAITS,
    UNCLEAR_CLOSE_SEC,
)
from utils.order_outcome import OrderOutcome, Outcome

pytest_plugins = ["scalping_desk"]

ROW, ALL = "close_row", "close_all"
KEY = f"NFO:{LEG['symbol']}:NRML"
#: The most the terminal takes in one order.
MOST_LOTS = scalping.MAX_LOTS * LOT
JUST_CLOSED = "This position was just closed, so your Close sent nothing."


def fall_at(desk, moment: float, seconds: float) -> None:
    """Ten ticks a second, which are beyond the stop from ``moment`` on."""
    for tenth in range(int(seconds * 10)):
        price = 90.0 if tenth / 10 >= moment else 99.0
        desk.clock.at(tenth / 10, lambda price=price: desk.tick(price))
    desk.clock.run(seconds)


def sizes(exchange) -> list[int]:
    return [quantity for quantity, _when in exchange.asked]


# ---------------------------------------------------------------- an accepted Close


@pytest.mark.parametrize("moment", [0.5, 0.9, 1.0, 1.1, 1.2, 1.5, 2.0, 3.9, 4.2, 9.0])
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("parts", [1, 3])
@pytest.mark.parametrize("lag", [0.0, 60.0])
def test_the_price_reaches_the_stop_around_an_accepted_close(
    desk, presses, press, parts, lag, moment
) -> None:
    exchange = desk.open(FREEZE * parts, [])
    exchange.position_lag = lag
    desk.clock.at(1, getattr(presses, press))
    fall_at(desk, moment, 40)
    assert exchange.may_close() == FREEZE * parts
    assert not desk.stop_is_on()


def test_a_level_saved_during_a_close_goes_with_it(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, ["fill@2"])
    exchange.position_lag = 60.0
    desk.clock.at(1, presses.close_row)
    desk.clock.at(2, lambda: desk.save_stop(distance=3.0))
    fall_at(desk, 2.5, 40)
    assert exchange.may_close() == FREEZE * 2
    assert not desk.stop_is_on()
    assert desk.notices[0] == (
        "warning",
        f"Your Close was under way when you changed the stop, so the new level went with it. "
        f"{ALL_WENT_OUT}",
    )


@pytest.mark.parametrize("lag", [0.0, 60.0])
@pytest.mark.parametrize("moment", [1.0, 1.1, 1.5, 9.0])
def test_a_part_refused_leaves_the_stop_on_for_exactly_that(desk, presses, moment, lag) -> None:
    exchange = desk.open(FREEZE * 3, ["fill", "refused", "fill"])
    exchange.position_lag = lag
    desk.clock.at(1, presses.close_row)
    fall_at(desk, moment, 40)
    ((body, _code),) = presses.answers
    assert f"{FREEZE} is still open, and the stop" in body["message"]
    assert sizes(exchange) == [FREEZE] * 4
    assert exchange.asked[3][1] - exchange.asked[2][1] >= 3
    assert not desk.stop_is_on()


def told_of(desk, leg: dict[str, str]) -> list[str]:
    """What went to the alert channels about a contract."""
    return [alert.text for alert in desk.alerts if alert.symbol == leg["symbol"]]


@pytest.mark.parametrize("press", [ROW, ALL])
def test_what_an_accepted_close_leaves_open_without_a_stop_is_told(desk, presses, press) -> None:
    """The trader has bought more, and neither the book nor the row shows it yet."""
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 1.0
    desk.clock.at(1, lambda: exchange.add(FREEZE))
    desk.clock.at(1.5, lambda: closes_again(presses, press))
    desk.clock.run(10)
    assert exchange.may_close() == FREEZE
    assert not desk.stop_is_on()
    assert f"still shows {FREEZE} open" in told_of(desk, LEG)[-1]
    assert "has no stop" in told_of(desk, LEG)[-1]


def test_close_all_says_at_once_what_was_added_after_the_press(desk, presses) -> None:
    """The broker takes ten seconds for the first contract, and the second read shows it."""
    desk.open(FREEZE, ["fill@10"])
    second = desk.open_second(FREEZE, [])
    desk.clock.at(0, presses.close_all)
    desk.clock.at(5, lambda: second.add(MOST_LOTS))
    desk.clock.run(12)
    assert second.may_close() == FREEZE
    assert second.leg["symbol"] not in str(desk.monitor._states)
    assert f"{MOST_LOTS} more is open now, and it has no stop." in told_of(desk, SECOND_LEG)[-1]
    desk.clock.run(10)
    assert len(told_of(desk, SECOND_LEG)) == 1


@pytest.mark.parametrize("closed_by", [ROW, "tick"])
def test_what_was_bought_while_the_orders_went_out_is_told_at_once(
    desk, presses, closed_by
) -> None:
    """The book shows the sale before it shows what was bought after it."""
    exchange = desk.open(FREEZE, ["fill@9"])
    exchange.position_lag = 8.0
    desk.clock.at(0, desk.tick if closed_by == "tick" else presses.close_row)
    desk.clock.at(8, lambda: presses.buy(MOST_LOTS))
    desk.clock.run(10)
    assert not desk.stop_is_on()
    assert exchange.may_close() == FREEZE
    assert f"{MOST_LOTS} more is open now, and it has no stop." in told_of(desk, LEG)[-1]


def test_what_the_row_did_not_ask_for_is_told_at_once(desk, presses) -> None:
    """The row still shows the size from before the last purchase."""
    exchange = desk.open(FREEZE, ["refused"])
    exchange.position_lag = 60.0
    desk.tick()
    desk.clock.at(1, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1.5, lambda: presses.close_row(FREEZE))
    desk.clock.run(2)
    assert exchange.may_close() == FREEZE
    assert not desk.stop_is_on()
    assert f"{MOST_LOTS} more is open now, and it has no stop." in told_of(desk, LEG)[-1]


@pytest.mark.parametrize("closed_by", [ROW, ALL, "tick"])
@pytest.mark.parametrize("asked_at", [0.5, 1.5])
def test_an_order_answered_after_the_stop_went_is_told_when_it_is_open(
    desk, presses, closed_by, asked_at
) -> None:
    """One that the stop or the Close has seen was closed with the rest."""
    exchange = desk.open(FREEZE, ["fill@1"])
    exchange.entry_takes = 8.0
    desk.clock.at(asked_at, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1, desk.tick if closed_by == "tick" else getattr(presses, closed_by))
    desk.clock.run(20)
    is_open = exchange.may_close() < exchange.opened
    assert is_open == (asked_at == 1.5)
    assert any("no stop" in text for text in told_of(desk, LEG)) == is_open
    assert not desk.stop_is_on()


def test_what_is_open_is_told_once(desk, presses) -> None:
    """The answer to an order that was under way brings a second look."""
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 1.0
    exchange.entry_takes = 8.0
    desk.clock.at(0.5, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(0.9, lambda: exchange.add(FREEZE))
    desk.clock.at(1, lambda: presses.close_row(FREEZE))
    desk.clock.run(20)
    (told,) = told_of(desk, LEG)
    assert f"still shows {FREEZE + MOST_LOTS} open" in told


def test_what_was_bought_between_two_tries_is_told_at_once(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, ["fill", "refused"])
    exchange.position_lag = 60.0
    desk.clock.at(1, lambda: presses.buy(MOST_LOTS))
    fall_on(desk, 5)
    assert exchange.may_close() == FREEZE * 2
    assert f"{MOST_LOTS} more is open now, and it has no stop." in told_of(desk, LEG)[-1]


def test_a_look_at_the_position_does_not_wait_for_the_broker_for_long(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])

    def close() -> None:
        presses.close_row()
        exchange.reads_hang_until = desk.clock.now + 200

    desk.clock.at(0, close)
    desk.clock.run(10)
    assert "The position could not be read after that." in desk.errors[-1]


def test_a_position_that_has_a_stop_again_is_not_called_open_without_one(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 60.0
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(2, desk.set_stop)
    desk.clock.run(20)
    assert desk.stop_is_on()
    assert not any("no stop" in message for message in desk.errors)


def test_what_is_open_is_told_when_the_last_close_is_over(desk, presses) -> None:
    exchange = desk.open(FREEZE, ["fill", "fill@9"])
    exchange.position_lag = 2.5
    desk.clock.at(1, lambda: exchange.add(FREEZE))
    desk.clock.at(1.5, lambda: presses.close_row(FREEZE))
    desk.clock.at(2, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(2.5, lambda: presses.close_row(FREEZE + MOST_LOTS))
    desk.clock.run(20)
    assert sizes(exchange) == [FREEZE, MOST_LOTS]
    (told,) = told_of(desk, LEG)
    assert f"still shows {FREEZE} open" in told


def test_a_stop_that_a_late_book_removes_is_told(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 8.0
    desk.clock.at(0, presses.close_row)
    desk.clock.run(20)
    desk.clock.at(0, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1, desk.set_stop)
    desk.clock.at(2, desk.tick)
    desk.clock.run(5)
    assert exchange.may_close() == FREEZE
    assert not desk.stop_is_on()
    assert f"You have opened {MOST_LOTS} here" in told_of(desk, LEG)[-1]


def press_key(desk, action: str, quantity: int) -> None:
    """The Buy or the Sell key of the terminal."""
    body, _code = desk.request(scalping.order, {**LEG, "action": action, "quantity": quantity})
    assert body["status"] == "success", body


def test_a_stop_of_a_position_closed_elsewhere_long_after_the_last_purchase(desk, presses) -> None:
    """The book has long shown what was bought, so nothing is open without a stop."""
    exchange = desk.open(FREEZE, [])
    desk.clock.at(0, lambda: presses.buy(MOST_LOTS))
    desk.clock.run(3600)
    exchange.new_position(0)
    fall_on(desk, 5)
    assert not desk.stop_is_on()
    assert told_of(desk, LEG) == []


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("more", [0, 5 * LOT])
def test_a_stop_of_a_position_closed_with_the_keys_goes_without_an_alarm(desk, side, more) -> None:
    exchange = desk.open(10 * LOT * side, [])
    into, out = ("BUY", "SELL") if side > 0 else ("SELL", "BUY")
    if more:
        desk.clock.at(1, lambda: press_key(desk, into, more))
    desk.clock.at(2, lambda: press_key(desk, out, 10 * LOT + more))
    desk.clock.at(3, lambda: desk.tick(100 - 10 * side))
    desk.clock.run(20)
    assert exchange.may_close() == 10 * LOT + more
    assert not desk.stop_is_on()
    assert told_of(desk, LEG) == []


def test_what_a_close_has_closed_is_not_called_open_later(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    desk.clock.at(1, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(2, presses.close_row)
    desk.clock.at(8, desk.save_stop)
    desk.clock.at(9, desk.tick)
    desk.clock.run(20)
    assert exchange.may_close() == FREEZE + MOST_LOTS
    assert not desk.stop_is_on()
    assert told_of(desk, LEG) == []


@pytest.mark.parametrize("side", [1, -1])
def test_what_was_opened_after_a_close_with_the_keys_is_told_in_full(desk, side) -> None:
    """The book shows the end of the old position, and the new one not yet."""
    exchange = desk.open(10 * LOT * side, [])
    exchange.position_lag = 8.0
    into, out = ("BUY", "SELL") if side > 0 else ("SELL", "BUY")
    desk.clock.at(1, lambda: press_key(desk, out, 10 * LOT))
    desk.clock.at(3, lambda: press_key(desk, into, MOST_LOTS))
    desk.clock.at(10, lambda: desk.tick(100 - 10 * side))
    desk.clock.run(20)
    assert not desk.stop_is_on()
    assert f"You have opened {MOST_LOTS} here" in told_of(desk, LEG)[-1]


@pytest.mark.parametrize("closed_by", [ROW, "tick"])
@pytest.mark.parametrize("entry_takes", [0.0, 0.5])
@pytest.mark.parametrize("lag", [0.0, 8.0])
def test_what_is_bought_later_does_not_hide_what_was_bought_before(
    desk, presses, closed_by, entry_takes, lag
) -> None:
    """A book that does not show the later orders yet says nothing about the earlier one."""
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = lag
    exchange.entry_takes = entry_takes
    desk.clock.at(1, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1.1, desk.tick if closed_by == "tick" else lambda: presses.close_row(FREEZE))
    for moment in (2, 3):
        desk.clock.at(moment, lambda: presses.buy(MOST_LOTS))
    desk.clock.run(20)
    assert not desk.stop_is_on()
    left_by_the_first = exchange.opened - exchange.may_close() - MOST_LOTS * 2
    assert any("no stop" in text for text in told_of(desk, LEG)) or not left_by_the_first


@pytest.mark.parametrize("lag", [0.0, 60.0])
@pytest.mark.parametrize("stop_of", [FREEZE * 2, FREEZE, -FREEZE])
@pytest.mark.parametrize("before", [["fill", "refused"], ["refused", "fill"]])
def test_a_stop_after_one_removed_during_a_close_covers_the_whole_position(
    desk, presses, before, stop_of, lag
) -> None:
    exchange = desk.open(FREEZE * 2, [*before, "fill@5"])
    exchange.position_lag = lag
    price = exchange.entry_price
    desk.tick()
    once_answered(desk, 2, presses.close_row)
    desk.clock.at(3, presses.remove)
    desk.clock.run(10)
    assert not desk.stop_is_on()
    exchange.new_position(stop_of)
    exchange.entry_price = price
    desk.set_stop()
    desk.breach(30)
    assert exchange.may_close() == abs(stop_of)


@pytest.mark.parametrize("press", [ROW, ALL])
def test_a_close_after_a_stop_removed_during_a_close_is_for_the_new_position(
    desk, presses, press
) -> None:
    exchange = desk.open(FREEZE * 2, ["fill", "refused", "fill@5"])
    desk.tick()
    once_answered(desk, 2, presses.close_row)
    desk.clock.at(3, presses.remove)
    desk.clock.run(10)
    exchange.new_position(FREEZE * 2)
    desk.clock.at(0, getattr(presses, press))
    desk.clock.run(5)
    assert exchange.may_close() == FREEZE * 2


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize(
    ("sent", "is_here"),
    [
        (["refused"], True),
        (["refused"], False),
        (["fill", "refused"], True),
        (["refused@4"], True),
        (["refused@4"], False),
    ],
)
def test_a_close_sends_what_was_added_to_a_stop_that_was_refused(
    desk, presses, press, sent, is_here
) -> None:
    """What is shown beyond what the stop set out to close was never sent."""
    exchange = desk.open(FREEZE * len(sent), list(sent))
    desk.tick()
    add = presses.buy if is_here else exchange.add
    desk.clock.at(2, lambda: add(MOST_LOTS))
    desk.clock.at(2.5, getattr(presses, press))
    desk.clock.run(3.5)
    assert exchange.may_close() >= MOST_LOTS
    fall_on(desk, 20)
    assert exchange.may_close() == exchange.opened
    assert not desk.stop_is_on()


def test_what_was_heard_of_an_order_does_not_count_for_the_next_position(desk, presses) -> None:
    """The first message about an order is what starts the wait for a second press."""
    exchange = desk.open(FREEZE, ["lost_resting"])
    desk.tick()
    desk.clock.run(10)
    desk.remove_stop()
    exchange.new_position(FREEZE * 2, ["lost", "fill@9"])
    exchange.position_lag = 60.0
    desk.set_stop()
    desk.clock.at(0, desk.tick)
    once_answered(desk, 1, lambda: desk.clock.at(1, presses.close_row))
    desk.clock.run(20)
    assert sizes(exchange) == [FREEZE] * 2
    assert f"{FREEZE} has no clear answer." in str(desk.notices)


class Sandbox:
    """The account of Analyze mode, with the sandbox's own order manager and tables."""

    USER = "scalping-sandbox"

    def __init__(self, desk, monkeypatch) -> None:
        contract = SimpleNamespace(
            **LEG,
            **{"name": "NIFTY", "instrumenttype": "CE", "expiry": "", "strike": 26000.0},
            **{"lotsize": LOT, "contract_value": 1.0},
        )
        for name in ("order_manager", "fund_manager", "execution_engine", "position_manager"):
            monkeypatch.setattr(f"sandbox.{name}.get_symbol_info", lambda *_args: contract)
        monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: self.USER)
        monkeypatch.setattr(
            "services.quotes_service.get_quotes", lambda **_kwargs: (False, {}, 500)
        )
        monkeypatch.setattr(ExecutionEngine, "_fetch_quote", self.quote)
        monkeypatch.setattr(PositionManager, "_update_positions_mtm", lambda *_args: None)
        for owner in ("services.place_order_service", "services.split_order_service"):
            monkeypatch.setattr(f"{owner}.get_analyze_mode", lambda: desk.mode == "analyze")

        def get_positionbook(**_auth: object) -> tuple:
            if desk.mode == "analyze":
                return sandbox_service.sandbox_get_positions("key", {})
            return desk.positionbook()

        monkeypatch.setattr("services.positionbook_service.get_positionbook", get_positionbook)
        sandbox_db.init_db()
        sandbox_support.set_charges(False)
        sandbox_support.reset_user(self.USER, Decimal("1000000000.00"))
        desk.mode = "analyze"

    @staticmethod
    def quote(*_args: object) -> dict:
        """The sandbox asks for the price of each order, and that takes a second."""
        time.sleep(1)
        return sandbox_support.quote(90)

    def open(self) -> int:
        rows = sandbox_db.SandboxPositions.query.filter_by(user_id=self.USER).all()
        return sum(row.quantity for row in rows)


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("moment", [0.5, 1.5, 2.5, 3.5, 4.5])
def test_a_close_beside_a_stop_in_the_sandbox_sells_each_part_once(
    desk, monkeypatch, press, moment
) -> None:
    sandbox = Sandbox(desk, monkeypatch)
    scalping_db.track_symbol(**LEG, mode="analyze")
    presses = Presses(desk)
    for _ in "123":
        desk.clock.at(0, lambda: presses.buy(MOST_LOTS))
        desk.clock.run(2)
    assert sandbox.open() == MOST_LOTS * 3
    desk.exchange.opened = MOST_LOTS * 3
    desk.set_stop()
    desk.clock.at(0, desk.tick)
    desk.clock.at(moment, getattr(presses, press))
    desk.clock.run(20)
    assert sandbox.open() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("answer", ["refused@1", "refused@9"])
@pytest.mark.parametrize("before", [["fill"], ["fill", "refused"]])
@pytest.mark.parametrize("press", [ROW, ALL])
def test_the_stop_goes_on_with_its_order_that_was_refused(
    desk, presses, press, before, answer
) -> None:
    """While the Close that left it out is under way, or after that. In the second case it was
    the last of the exit."""
    exchange = desk.open(FREEZE * 3, [*before, answer, "fill@5"])
    on_its_way = len(before) + 1
    once(desk, lambda: len(exchange.asked) == on_its_way, getattr(presses, press))
    fall_on(desk, 30)
    assert sizes(exchange) == [FREEZE] * (on_its_way + 2)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


@pytest.mark.parametrize("press", [ROW, ALL])
def test_a_stop_about_to_send_goes_by_what_the_close_has_closed(desk, presses, press) -> None:
    """It has read the position and waits for the Close, which is accepted in part."""
    exchange = desk.open(FREEZE * 2, ["fill", "refused"])
    exchange.position_lag = 60.0
    once(desk, lambda: bool(desk.monitor._exit_inflight), getattr(presses, press))
    fall_on(desk, 30)
    assert sizes(exchange) == [FREEZE] * 3
    assert exchange.left() == 0


def test_a_refused_try_does_not_forget_what_the_close_has_closed(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, ["fill", "refused", "refused", "refused"])
    exchange.position_lag = 60.0
    desk.clock.at(0, presses.close_row)
    fall_at(desk, 1, 40)
    assert sizes(exchange) == [FREEZE] * 5
    assert exchange.may_close() == FREEZE * 2


def test_a_close_that_waits_for_approval_leaves_a_stop_that_has_not_fired(
    desk, presses, monkeypatch
) -> None:
    desk.open(FREEZE, [])
    queued = {"status": "success", "pending_order_id": 7}
    monkeypatch.setattr(monitor_module, "send_exit", lambda *_: ExitAnswer((), queued, 200, True))
    desk.clock.at(0, presses.close_row)
    desk.clock.run(10)
    assert presses.answers[0][1] == 200
    assert desk.stop_is_on()


def test_a_close_all_takes_no_stop_of_a_position_it_did_not_close(desk, presses) -> None:
    first = desk.open(FREEZE, [])
    second = desk.open_second(FREEZE, ["refused"])
    desk.clock.at(0, presses.close_all)
    desk.clock.run(10)
    assert (first.may_close(), second.may_close()) == (FREEZE, 0)
    assert [state["symbol"] for state in desk.monitor._states.values()] == [SECOND_LEG["symbol"]]


# ---------------------------------------------------------------- the database and the feed


@pytest.mark.parametrize("press", [ROW, ALL])
def test_a_stop_that_cannot_be_deleted_is_off_all_the_same(
    desk, presses, monkeypatch, press
) -> None:
    """It is deleted once the database can be written again."""
    delete: Callable[..., bool] = scalping_db.delete_sl_state
    fails_until = desk.clock.now + 20

    def busy(*args: object, **more: object) -> bool:
        if time.monotonic() < fails_until:
            raise OperationalError("DELETE", {}, Exception("database is locked"))
        return delete(*args, **more)

    monkeypatch.setattr(scalping_db, "delete_sl_state", busy)
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 60.0
    desk.clock.at(0, getattr(presses, press))
    desk.clock.at(1, desk.monitor.sync)
    fall_at(desk, 1, 10)
    assert desk.stop_row() is None
    assert exchange.may_close() == FREEZE
    desk.clock.run(40)
    assert scalping_db.get_active_sl_states(mode="live") == []


def test_a_stop_saved_before_the_old_one_is_deleted_stays(desk, presses, monkeypatch) -> None:
    def busy(*_args: object, **_more: object) -> bool:
        raise OperationalError("DELETE", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr(scalping_db, "delete_sl_state", busy)
        exchange = desk.open(FREEZE, [])
        desk.clock.at(0, presses.close_row)
        desk.clock.run(1)
    exchange.new_position(FREEZE)
    desk.set_stop()
    desk.clock.run(60)
    assert desk.stop_is_on()
    fall_on(desk, 5)
    assert exchange.may_close() == FREEZE


def test_nothing_slow_comes_between_two_orders_of_close_all(desk, presses, monkeypatch) -> None:
    """The feed and the database each take twelve seconds."""
    first = desk.open(FREEZE, [])
    second = desk.open_second(FREEZE, [])
    delete: Callable[..., bool] = scalping_db.delete_sl_state

    def slowly(*args: object, **more: object) -> bool:
        time.sleep(12)
        return delete(*args, **more)

    monkeypatch.setattr(scalping_db, "delete_sl_state", slowly)
    desk.monitor._ws = SimpleNamespace(unsubscribe=slowly)
    desk.clock.at(0, presses.close_all)
    desk.clock.run(1)
    assert (first.may_close(), second.may_close()) == (FREEZE, FREEZE)
    assert presses.took[0] < 1
    fall_on(desk, 20)
    assert first.may_close() == FREEZE


def test_a_stop_that_could_not_be_removed_is_not_called_removed(desk, monkeypatch) -> None:
    def busy(*_args: object, **_more: object) -> bool:
        raise OperationalError("DELETE", {}, Exception("database is locked"))

    exchange = desk.open(FREEZE, [])
    with monkeypatch.context() as patch:
        patch.setattr(scalping_db, "_forget_stop_exit", busy)
        body, code = desk.press(scalping.delete_sl, dict(LEG), seconds=0)
    assert (body["status"], code) == ("error", 500)
    assert "so the stop is still on. Try it again." in body["message"]
    assert desk.stop_is_on()
    fall_on(desk, 5)
    assert exchange.may_close() == FREEZE


def test_removing_a_stop_that_is_not_there_is_no_error(desk) -> None:
    body, code = desk.press(scalping.delete_sl, dict(LEG), seconds=0)
    assert (body["status"], body["deleted"], code) == ("success", False, 200)


# ---------------------------------------------------------------- no clear answer


@pytest.mark.parametrize("answer", ["lost_before", "lost_resting", "gateway"])
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("moment", [0.0, 1.0, 15.0])
def test_a_stop_stays_armed_after_a_close_without_a_clear_answer(
    desk, presses, press, answer, moment
) -> None:
    """It gives the book 30 seconds, and then goes by what that shows open."""
    exchange = desk.open(FREEZE, [answer])
    desk.clock.at(0, getattr(presses, press))
    fall_at(desk, moment, 28)
    assert sizes(exchange) == [FREEZE]
    assert desk.stop_is_on()
    (alert,) = desk.alerts
    assert alert.needs_trader
    assert f"Your Close got no clear answer for {FREEZE}" in alert.text
    assert STOP_WAITS in alert.text
    ((body, _code),) = presses.answers
    assert STOP_WAITS in body["message"]
    if answer == "lost_resting":
        exchange.fill(exchange.placed[0])
    elif answer == "gateway":
        exchange.placed[0]["cancelled"] = True
    fall_on(desk, 20)
    assert exchange.left() == 0
    assert exchange.may_close() == FREEZE
    if answer == "lost_resting":
        assert not desk.stop_is_on()
        return
    waited = exchange.asked[1][1] - exchange.asked[0][1]
    assert UNCLEAR_CLOSE_SEC <= waited < UNCLEAR_CLOSE_SEC + 5


@pytest.mark.parametrize("lag", [0.0, 60.0])
def test_the_stop_then_sends_no_more_than_the_close_did_not_get_closed(desk, presses, lag) -> None:
    exchange = desk.open(FREEZE * 3, ["fill", "lost_before", "fill"])
    exchange.position_lag = lag
    desk.clock.at(0, presses.close_row)
    fall_at(desk, 1, 50)
    assert sizes(exchange) == [FREEZE] * 4
    assert exchange.left() == 0


def test_the_stop_then_sends_nothing_before_it_could_read(desk, presses) -> None:
    exchange = desk.open(FREEZE, ["lost_before"])
    desk.clock.at(0, presses.close_row)
    desk.clock.at(
        20,
        lambda: setattr(
            exchange, "position_answer", lambda: (False, {"status": "error", "message": "no"}, 500)
        ),
    )
    desk.clock.at(50, lambda: setattr(exchange, "position_answer", None))
    fall_at(desk, 1, 49)
    assert sizes(exchange) == [FREEZE]
    fall_on(desk, 10)
    assert exchange.left() == 0


def test_a_new_level_for_the_same_position_waits_as_well(desk, presses) -> None:
    exchange = desk.open(FREEZE, ["lost"])
    exchange.position_lag = 25.0
    desk.clock.at(0, presses.close_row)
    desk.clock.at(10, lambda: desk.save_stop(distance=4.0))
    fall_at(desk, 11, 60)
    assert exchange.may_close() == FREEZE
    assert not desk.stop_is_on()


@pytest.mark.parametrize("wait", [0.1, 1.0, HEARD_SEC - 0.2, HEARD_SEC + 0.2, 20.0])
@pytest.mark.parametrize("has_fired", [True, False])
def test_an_order_without_a_clear_answer_is_repeated_only_by_who_has_heard_of_it(
    desk, presses, wait, has_fired
) -> None:
    """Hearing of it again starts the time again."""
    exchange = desk.open(FREEZE, ["lost_before"])
    desk.clock.at(0, desk.tick if has_fired else presses.close_row)
    once(desk, lambda: bool(desk.alerts), lambda: desk.clock.at(wait, presses.close_row))
    desk.clock.run(27)
    if wait < HEARD_SEC:
        assert sizes(exchange) == [FREEZE]
        assert f"{FREEZE} has no clear answer. {PRESS_AGAIN}" in desk.notices[-1][1]
        for again in (0, HEARD_SEC - 0.1):
            desk.clock.at(again, presses.close_row)
        desk.clock.run(HEARD_SEC)
        assert sizes(exchange) == [FREEZE] * 2
    else:
        assert sizes(exchange) == [FREEZE] * 2
    desk.clock.run(5)
    assert not desk.stop_is_on()
    assert f"so {FREEZE} may have been closed twice." in desk.errors[-1]


def test_close_all_pressed_before_the_message_does_not_repeat_the_order(desk, presses) -> None:
    """The broker takes thirty seconds for the first contract. The stop of this one fires."""
    desk.open(FREEZE, ["fill@30"])
    second = desk.open_second(FREEZE, ["lost_resting"])
    second.position_lag = 60.0
    desk.clock.at(0, presses.close_all)
    desk.clock.at(5, lambda: desk.tick(90.0, SECOND_LEG))
    desk.clock.run(40)
    assert len(desk.alerts) == 1
    assert sizes(second) == [FREEZE]
    assert f"{FREEZE} has no clear answer. {PRESS_AGAIN}" in desk.notices[-1][1]


def test_hearing_of_it_again_starts_the_time_again(desk, presses) -> None:
    exchange = desk.open(FREEZE, ["lost_before"])
    desk.clock.at(0, presses.close_row)

    def keep_pressing() -> None:
        for _ in range(4):
            time.sleep(HEARD_SEC - 0.2)
            presses.close_row()
        assert sizes(exchange) == [FREEZE]
        time.sleep(HEARD_SEC)
        presses.close_row()

    once(desk, lambda: bool(desk.alerts), keep_pressing)
    desk.clock.run(30)
    assert sizes(exchange) == [FREEZE] * 2


@pytest.mark.parametrize(
    ("answer", "state"),
    [("fill@8", None), ("refused@8", "retrying"), ("lost_resting@8", "needs_you")],
)
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("lag", [0.0, 60.0])
def test_how_the_order_on_its_way_ends_decides_about_the_stop(
    desk, presses, press, answer, state, lag
) -> None:
    exchange = desk.open(FREEZE * 3, [answer])
    exchange.position_lag = lag
    desk.clock.at(0, desk.tick)
    desk.clock.at(1, getattr(presses, press))
    desk.clock.run(30)
    assert sizes(exchange) == [FREEZE] * 3
    row = desk.stop_row()
    assert (row and row["exit_state"]) == state
    if state == "retrying":
        fall_on(desk, 10)
        assert sizes(exchange) == [FREEZE] * 4
        assert not desk.stop_is_on()
    elif state == "needs_you":
        assert desk.alerts[-1].needs_trader
        fall_on(desk, 60)
        assert sizes(exchange) == [FREEZE] * 3


def test_two_closes_beside_one_order_leave_it_out_both_times(desk, presses) -> None:
    exchange = desk.open(FREEZE * 3, ["fill@20"])
    exchange.position_lag = 60.0
    desk.clock.at(0, desk.tick)
    desk.clock.at(1, presses.close_row)
    desk.clock.at(8, presses.close_all)
    fall_on(desk, 60)
    assert sizes(exchange) == [FREEZE] * 3
    assert not desk.stop_is_on()


# ---------------------------------------------------------------- pressed again


@pytest.mark.parametrize("wait", [0.1, 0.3, 1.0, 2.9])
@pytest.mark.parametrize("second", [ROW, ALL])
@pytest.mark.parametrize("first", [ROW, ALL])
@pytest.mark.parametrize("has_stop", [True, False])
def test_what_was_just_closed_is_not_closed_again(
    desk, presses, first, second, wait, has_stop
) -> None:
    exchange = desk.open(FREEZE * 2, [])
    if not has_stop:
        desk.remove_stop()
    exchange.position_lag = 60.0
    once_answered(desk, 2, lambda: desk.clock.at(wait, getattr(presses, second)))
    desk.clock.at(0, getattr(presses, first))
    desk.clock.run(20)
    assert sizes(exchange) == [FREEZE] * 2
    assert presses.answers[1][1] == 200
    (notice,) = [notice for notice in desk.shown if notice["id"] == f"close:{KEY}"]
    assert notice["message"].startswith(JUST_CLOSED)
    assert "Press Close again if it is still open in a few seconds." in notice["message"]


def test_the_next_press_sends_what_goes_beyond_what_was_just_closed(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 60.0
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, lambda: (exchange.add(FREEZE), presses.close_row(FREEZE * 2)))
    desk.clock.run(5)
    assert exchange.may_close() == FREEZE * 2


@pytest.mark.parametrize("lag", [0.0, 0.7, 60.0])
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("entry", [MOST_LOTS, MOST_LOTS * 2, MOST_LOTS * 3])
def test_who_enters_again_can_close_that_at_once(desk, presses, press, entry, lag) -> None:
    """The Scalping page has bought it, so what a late book shows is no more than that."""
    exchange = desk.open(FREEZE * 2, [])
    exchange.position_lag = lag
    desk.clock.at(0, presses.close_row)
    for _ in range(entry // MOST_LOTS):
        desk.clock.at(0.5, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1.5, lambda: closes_again(presses, press))
    desk.clock.run(6)
    expected = FREEZE * 2 + (entry if lag < 1 else min(entry, FREEZE * 2))
    assert exchange.may_close() == expected


def closes_again(presses, press) -> None:
    if press == ALL:
        presses.close_all()
    else:
        presses.close_row(abs(presses.desk.exchange.shown()))


def test_close_all_does_not_close_what_was_entered_after_the_press(desk, presses) -> None:
    """The broker takes ten seconds for the other contract. The stop closes this one meanwhile."""
    first = desk.open(FREEZE, [])
    second = desk.open_second(FREEZE, ["fill@10"])
    scalping_db.clear_tracked_symbols(mode="live")
    for leg in (SECOND_LEG, LEG):
        scalping_db.track_symbol(**leg, mode="live")
    desk.clock.at(0, presses.close_all)
    desk.clock.at(1, desk.tick)
    desk.clock.at(6, lambda: presses.buy(MOST_LOTS))
    desk.clock.run(30)
    assert second.may_close() == FREEZE
    assert first.may_close() == FREEZE
    assert first.left() == MOST_LOTS


# ---------------------------------------------------------------- Close all, one leg at a time


@pytest.mark.parametrize("lag", [0.0, 60.0])
@pytest.mark.parametrize("closed_by", ["stop", "row"])
@pytest.mark.parametrize("answer", ["slow", "fill@70"])
def test_a_broker_that_hangs_on_one_position_leaves_the_others_alone(
    desk, presses, closed_by, answer, lag
) -> None:
    first = desk.open(FREEZE, [answer])
    second = desk.open_second(FREEZE * 2, [])
    second.position_lag = lag
    start = desk.clock.now
    desk.clock.at(0, presses.close_all)
    if closed_by == "stop":
        desk.clock.at(5, lambda: desk.tick(90.0, SECOND_LEG))
    else:
        desk.clock.at(5, lambda: presses.close_row(leg=SECOND_LEG))
    desk.clock.run(100)
    assert [round(when - start) for _quantity, when in second.asked] == [5, 5]
    assert sizes(first) == [FREEZE]
    if closed_by == "row":
        assert presses.answers[0][1] == 200


def test_close_all_reads_again_before_a_position_it_reaches_late(desk, presses) -> None:
    """The trader closed that one in the broker's app meanwhile."""
    first = desk.open(FREEZE, ["fill@10"])
    second = desk.open_second(FREEZE, [])

    def close_in_the_app() -> None:
        fills = [(FREEZE, desk.clock.now)]
        second.placed.append({"quantity": FREEZE, "fills": fills, "cancelled": False})

    desk.clock.at(0, presses.close_all)
    desk.clock.at(5, close_in_the_app)
    desk.clock.run(20)
    assert sizes(first) == [FREEZE]
    assert sizes(second) == []


def test_close_all_says_which_position_another_close_has(desk, presses) -> None:
    """The row was pressed while Close all was busy with another contract."""
    desk.open(FREEZE, ["fill@3"])
    second = desk.open_second(FREEZE, ["fill@5"])
    desk.clock.at(0, presses.close_all)
    desk.clock.at(1, lambda: presses.close_row(leg=SECOND_LEG))
    desk.clock.run(20)
    body, code = presses.answers[0]
    assert code == 200
    assert body["left_out"] == [SECOND_LEG["symbol"]]
    assert body["message"].startswith("Closed 1 scalping position(s). Left out,")
    assert sizes(second) == [FREEZE]


def test_a_position_for_which_nothing_was_sent_does_not_count_as_closed(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    exchange.position_lag = 60.0
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, presses.close_all)
    desk.clock.run(5)
    assert presses.answers[1][0]["message"] == "Closed 0 scalping position(s)"


@pytest.mark.parametrize("press", [ROW, ALL])
def test_a_read_that_shows_nothing_open_ends_the_exit(desk, presses, press) -> None:
    """The rest was closed in the broker's app, and the stop's order takes six seconds."""
    exchange = desk.open(FREEZE * 3, ["fill@6"])

    def close() -> None:
        exchange.placed.append(
            {"quantity": FREEZE * 2, "fills": [(FREEZE * 2, desk.clock.now)], "cancelled": False}
        )
        getattr(presses, press)()

    once(desk, lambda: bool(exchange.asked), lambda: desk.clock.at(1, close))
    fall_on(desk, 30)
    assert sizes(exchange) == [FREEZE]
    assert not desk.stop_is_on()


def test_a_close_all_that_cannot_read_does_not_end_the_exit(desk, presses) -> None:
    exchange = desk.open(FREEZE * 3, ["fill@6"])

    def close() -> None:
        exchange.position_answer = lambda: (False, {"status": "error", "message": "timeout"}, 500)
        presses.close_all()
        exchange.position_answer = None

    once(desk, lambda: bool(exchange.asked), lambda: desk.clock.at(1, close))
    desk.tick(94.0)
    desk.clock.run(30)
    assert sizes(exchange) == [FREEZE] * 3


def test_an_empty_book_of_the_other_mode_does_not_end_the_exit(desk, presses) -> None:
    """The mode changes while Close all reads, and is back before the stop's next order."""
    exchange = desk.open(FREEZE * 3, ["fill@6"])

    def read_the_other_book() -> tuple[bool, dict, int]:
        desk.mode = "analyze"
        return True, {"status": "success", "data": []}, 200

    def close() -> None:
        exchange.position_answer = read_the_other_book
        presses.close_all()
        exchange.position_answer = None
        desk.mode = "live"

    once(desk, lambda: bool(exchange.asked), lambda: desk.clock.at(1, close))
    desk.tick(94.0)
    desk.clock.run(30)
    assert sizes(exchange) == [FREEZE] * 3


def test_a_late_book_that_shows_nothing_yet_does_not_take_the_stop(desk, presses) -> None:
    """The position is so new that the book does not show it. What is left is sent later."""
    exchange = desk.open(FREEZE * 2, [])

    def close() -> None:
        exchange.position_answer = lambda: (True, {"status": "success", "data": []}, 200)
        presses.close_all()
        exchange.position_answer = None

    once_answered(desk, 1, close)
    fall_on(desk, 20)
    assert exchange.left() == 0
    assert not desk.stop_is_on()


def test_a_quantity_that_is_no_number_is_not_taken_for_flat(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, [])
    rows = [{**LEG, "quantity": "n/a"}]

    def close() -> None:
        exchange.position_answer = lambda: (True, {"status": "success", "data": rows}, 200)
        presses.close_all()
        exchange.position_answer = None

    once_answered(desk, 1, close)
    fall_on(desk, 20)
    ((body, code),) = presses.answers
    assert (body["status"], code) == ("error", 502)
    assert f"the broker gave no quantity for {LEG['symbol']}" in body["message"]
    assert sizes(exchange) == [FREEZE] * 2


# ---------------------------------------------------------------- Live and Analyze


@pytest.mark.parametrize("modes", [("live", "analyze"), ("analyze", "live")])
@pytest.mark.parametrize("answered", [0, 1])
def test_a_stop_that_waited_for_a_close_sends_nothing_in_the_other_mode(
    desk, presses, modes, answered
) -> None:
    """The Close is refused after OpenAlgo was switched. Then the stop is still on for its mode."""
    desk.mode, other = modes
    scalping_db.track_symbol(**LEG, mode=desk.mode)
    exchange = desk.open(FREEZE * 2, [])
    desk.monitor.sync()

    def close() -> None:
        exchange.script = ["refused@4", "refused"]
        desk.clock.at(2, lambda: setattr(desk, "mode", other))
        presses.close_row()

    once_answered(desk, answered, close)
    fall_on(desk, 20)
    assert len(exchange.asked) == answered + 1
    saved = scalping_db.get_stop_exits(modes[0])
    assert len(saved) == answered
    assert scalping_db.get_stop_exits(other) == []
    assert [stop["mode"] for stop in scalping_db.get_active_sl_states()] == [modes[0]]
    desk.mode = modes[0]
    fall_on(desk, 20)
    assert exchange.left() == 0
    assert exchange.may_close() == FREEZE * 2


@pytest.mark.parametrize("modes", [("live", "analyze"), ("analyze", "live")])
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("sent", [0, 1])
def test_a_close_sends_nothing_in_the_other_mode(
    desk, presses, monkeypatch, modes, press, sent
) -> None:
    desk.mode, other = modes
    scalping_db.track_symbol(**LEG, mode=desk.mode)
    exchange = desk.exchange
    exchange.opened = FREEZE * 2
    exchange.script = ["fill@2"]

    find_out = desk.monitor._left_to_close

    def switched_meanwhile(*args: object) -> object:
        desk.mode = other
        return find_out(*args)

    if sent:
        desk.clock.at(1, lambda: setattr(desk, "mode", other))
    else:
        monkeypatch.setattr(desk.monitor, "_left_to_close", switched_meanwhile)
    desk.clock.at(0, getattr(presses, press))
    desk.clock.run(20)
    assert len(exchange.asked) == sent
    ((body, code),) = presses.answers
    assert code == (502 if sent or press == ALL else 409)
    assert "OpenAlgo was switched between Live and Analyze mode" in body["message"]


@pytest.mark.parametrize("modes", [("live", "analyze"), ("analyze", "live")])
def test_an_order_counts_for_the_mode_that_carried_it_out(desk, monkeypatch, modes) -> None:
    """OpenAlgo is switched while the order of the page waits for its answer."""
    Sandbox(desk, monkeypatch)
    desk.mode, other = modes
    exchange = desk.exchange
    exchange.opened, exchange.entry_takes = LOT, 1.0
    desk.clock.at(0, lambda: press_key(desk, "BUY", MOST_LOTS))
    desk.clock.at(0.5, lambda: setattr(desk, "mode", other))
    desk.clock.run(5)
    assert exchange.opened == LOT + (MOST_LOTS if modes[0] == "live" else 0)
    assert [row["symbol"] for row in scalping_db.get_tracked_symbols(modes[0])] == [LEG["symbol"]]
    assert scalping_db.get_tracked_symbols(other) == []
    assert [mode for _key, mode in desk.monitor._entries] == [modes[0]]


def test_a_live_order_without_a_number_is_listed_live_after_a_switch(desk, monkeypatch) -> None:
    def place_order(**_order: object) -> tuple:
        desk.mode = "analyze"
        return True, {"status": "success", "orderid": None}, 200

    monkeypatch.setattr("services.place_order_service.place_order", place_order)
    press_key(desk, "BUY", MOST_LOTS)
    assert [row["mode"] for row in scalping_db.get_tracked_symbols()] == ["live"]


@pytest.mark.parametrize("mode", ["live", "analyze"])
def test_an_order_held_for_approval_counts_for_the_mode_it_was_pressed_in(
    desk, monkeypatch, mode
) -> None:
    desk.mode = mode
    held = {"status": "success", "mode": "semi_auto", "pending_order_id": 7}
    monkeypatch.setattr(
        "services.order_router_service.hold_for_approval", lambda *_a, **_k: (True, held, 200)
    )
    press_key(desk, "BUY", MOST_LOTS)
    assert [row["mode"] for row in scalping_db.get_tracked_symbols()] == [mode]
    assert desk.monitor._entries == {}


def test_close_all_does_not_take_the_empty_book_of_the_other_mode_for_flat(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])

    def read_the_other_book() -> tuple[bool, dict, int]:
        desk.mode = "analyze"
        return True, {"status": "success", "data": []}, 200

    exchange.position_answer = read_the_other_book
    desk.clock.at(0, presses.close_all)
    desk.clock.run(5)
    ((body, code),) = presses.answers
    assert (body["status"], code) == ("error", 502)
    assert "OpenAlgo was switched between Live and Analyze mode" in body["message"]
    assert exchange.asked == []


@pytest.mark.parametrize("press", [ROW, ALL])
def test_what_the_sandbox_bought_is_not_sold_live(desk, presses, monkeypatch, press) -> None:
    """The live position is closed, and the live book is late when Close is pressed again."""
    Sandbox(desk, monkeypatch)
    desk.mode = "live"
    exchange = desk.open(MOST_LOTS, [])
    exchange.position_lag = 60.0
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, lambda: setattr(desk, "mode", "analyze"))
    desk.clock.at(1.1, lambda: presses.buy(MOST_LOTS))
    desk.clock.at(1.5, lambda: setattr(desk, "mode", "live"))
    desk.clock.at(3, getattr(presses, press))
    desk.clock.run(20)
    assert sizes(exchange) == [MOST_LOTS]


def test_an_exit_that_ends_leaves_the_stop_of_the_other_mode(desk) -> None:
    exchange = desk.open(FREEZE, ["fill@5"])
    desk.clock.at(0, desk.tick)
    desk.clock.run(1)
    desk.mode = "analyze"
    desk.set_stop()
    desk.monitor.sync()
    desk.clock.run(20)
    assert exchange.may_close() == FREEZE
    assert [stop["mode"] for stop in desk.monitor._states.values()] == ["analyze"]
    assert [stop["mode"] for stop in scalping_db.get_active_sl_states()] == ["analyze"]


def test_an_exit_of_the_other_mode_does_not_count_for_a_close(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, ["fill@30"])
    desk.clock.at(0, desk.tick)
    desk.clock.run(1)
    desk.mode = "analyze"
    desk.clock.at(0, presses.close_row)
    desk.clock.run(5)
    assert sizes(exchange) == [FREEZE, FREEZE, FREEZE]
    exchange.faults.clear()


# ---------------------------------------------------------------- threads and waits


class _Timeout(BaseException):
    """What a wait raises under eventlet, where a timeout is no Exception."""


@pytest.mark.parametrize("press", [ROW, ALL])
def test_a_wait_that_raises_counts_as_a_failed_read(desk, presses, monkeypatch, press) -> None:
    exchange = desk.open(FREEZE * 2, [])
    threads = ThreadsInTheClock(desk.clock)

    class Event(ThreadsInTheClock.Event):
        def wait(self, _timeout: float) -> bool:
            raise _Timeout

    threads.Event = Event
    monkeypatch.setitem(
        scalping_exit.sys.modules, "eventlet.timeout", SimpleNamespace(Timeout=_Timeout)
    )

    def close() -> None:
        with monkeypatch.context() as patch:
            patch.setattr(scalping_exit, "threading", threads)
            getattr(presses, press)()

    once_answered(desk, 1, close)
    fall_on(desk, 10)
    ((body, _code),) = presses.answers
    assert body["status"] == ("success" if press == ROW else "error")
    assert sizes(exchange) == [FREEZE] * 2
    assert not desk.stop_is_on()


def test_a_stop_whose_thread_cannot_start_fires_at_the_next_price(desk, monkeypatch) -> None:
    exchange = desk.open(FREEZE, [])

    def no_thread() -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        nothing = SimpleNamespace(start=no_thread)
        patch.setattr(monitor_module.threading, "Thread", lambda **_thread: nothing)
        desk.tick()
    assert exchange.asked == []
    desk.tick()
    desk.clock.run(5)
    assert sizes(exchange) == [FREEZE]


# ---------------------------------------------------------------- what is told


def test_a_warning_about_a_close_does_not_replace_the_notice_of_the_stop(desk, presses) -> None:
    """And a refused Close shows that notice again."""
    exchange = desk.open(FREEZE, ["lost_before"])
    desk.clock.at(0, desk.tick)
    once(desk, lambda: bool(desk.alerts), presses.close_row)
    desk.clock.run(10)
    ids = [notice["id"] for notice in desk.shown]
    assert ids == [f"stop-exit:{KEY}", f"close:{KEY}"]
    exchange.script = ["refused"]
    desk.clock.at(0, presses.close_row)
    desk.clock.run(1)
    again = desk.shown[-1]
    assert again["id"] == f"stop-exit:{KEY}"
    assert again["stays"]
    assert again["message"] == desk.shown[0]["message"]
    assert len(desk.alerts) == 1


@pytest.mark.parametrize(
    ("answer", "is_shown"),
    [
        ({"mode": "analyze", "status": "error", "message": "no funds"}, True),
        ({"status": "error", "message": "quantity must be a whole number of lots (75)"}, False),
        # A split order counts as placed there, whatever became of its parts.
        ({"mode": "analyze", "status": "success", "results": []}, False),
    ],
)
@pytest.mark.parametrize("press", [ROW, ALL])
def test_the_page_knows_which_refusal_analyze_mode_shows_itself(
    desk, presses, monkeypatch, press, answer, is_shown
) -> None:
    desk.exchange.opened = FREEZE
    refused = ExitAnswer((OrderOutcome(FREEZE, Outcome.REFUSED, "no"),), answer, 400)
    monkeypatch.setattr(monitor_module, "send_exit", lambda *_: refused)
    desk.clock.at(0, getattr(presses, press))
    desk.clock.run(5)
    ((body, _code),) = presses.answers
    assert body["status"] == "error"
    assert body["is_shown"] is is_shown


def test_a_book_that_could_not_be_read_is_said_in_analyze_mode_too(desk, presses) -> None:
    desk.open(FREEZE, [])
    desk.exchange.position_answer = lambda: (False, {"status": "error", "message": "no"}, 500)
    desk.clock.at(0, presses.close_all)
    desk.clock.run(5)
    assert presses.answers[0][0]["is_shown"] is False


def test_more_sold_than_was_open_is_told(desk, presses) -> None:
    """The order without a clear answer went through after all, and the Close repeated it."""
    exchange = desk.open(FREEZE, ["lost_resting"])
    desk.clock.at(0, desk.tick)
    once(desk, lambda: bool(desk.alerts), lambda: desk.clock.at(5, presses.close_row))
    desk.clock.at(9, lambda: exchange.fill(exchange.placed[0]))
    desk.clock.run(30)
    exchange.faults.clear()
    assert f"so {FREEZE} may have been closed twice." in desk.errors[-2]
    assert f"The position book shows {FREEZE} open on the other side" in desk.errors[-1]
    assert f"so {FREEZE} may have been closed twice." in desk.errors[-1]
    assert desk.alerts[-1].needs_trader


def test_the_other_side_is_told_while_an_exit_waits_for_the_trader(desk) -> None:
    """They closed it in the broker's app, and the order without a clear answer was filled too."""
    exchange = desk.open(FREEZE, ["lost_resting"])
    desk.clock.at(0, desk.tick)

    def close_in_the_app() -> None:
        exchange.placed.append(
            {"quantity": FREEZE, "fills": [(FREEZE, desk.clock.now)], "cancelled": False}
        )
        exchange.fill(exchange.placed[0])

    once(desk, lambda: bool(desk.alerts), close_in_the_app)
    desk.clock.run(20)
    exchange.faults.clear()
    assert f"the position book shows {FREEZE} open on the other side" in desk.errors[-1].lower()
    assert desk.alerts[-1].needs_trader


def test_a_read_after_a_close_that_fails_is_told(desk, presses) -> None:
    exchange = desk.open(FREEZE, [])
    fails = lambda: (False, {"status": "error", "message": "no"}, 500)  # noqa: E731
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, lambda: setattr(exchange, "position_answer", fails))
    desk.clock.run(10)
    assert "The position could not be read after that." in desk.errors[-1]
    assert desk.alerts == []


# ---------------------------------------------------------------- the record


def test_an_exit_that_sent_nothing_leaves_no_record(desk, presses) -> None:
    """It was about to send when a Close came. Then OpenAlgo was switched to Analyze mode."""
    desk.open(FREEZE, ["refused@4"])
    once(desk, lambda: bool(desk.monitor._exit_inflight), presses.close_row)
    desk.clock.at(2, lambda: setattr(desk, "mode", "analyze"))
    fall_on(desk, 10)
    assert scalping_db.get_stop_exits("live") == []
    desk.mode = "live"
    desk.start_app()
    assert desk.stop_row()["exit_state"] is None


def test_a_level_saved_during_a_close_keeps_the_close_on_file(desk, presses) -> None:
    """OpenAlgo stops in the middle of it, so the trader has to look."""
    exchange = desk.open(FREEZE * 2, ["fill", "refused"])
    exchange.position_lag = 60.0
    desk.clock.at(0, desk.tick)
    desk.clock.run(1)
    exchange.script = ["fill@9"]
    desk.clock.at(0, presses.close_row)
    desk.clock.at(1, lambda: desk.save_stop(distance=4.0))
    desk.clock.run(2)
    desk.start_app()
    fall_on(desk, 30)
    assert exchange.may_close() == FREEZE * 2
    assert "OpenAlgo stopped while your Close was under way." in desk.stop_row()["exit_message"]


def stop_that_sent(*orders: OrderOutcome) -> StopExit:
    quantities = [order.quantity for order in orders]
    return StopExit("SELL").start(quantities).settle(orders, 0.0)


ACCEPTED = OrderOutcome(FREEZE, Outcome.ACCEPTED)
REFUSED = OrderOutcome(FREEZE, Outcome.REFUSED)
UNKNOWN = OrderOutcome(FREEZE, Outcome.UNKNOWN)


@pytest.mark.parametrize(
    ("sent", "fresh", "close", "gone", "left", "repeated", "state"),
    [
        ([ACCEPTED, REFUSED], FREEZE, [ACCEPTED], 2, 0, 0, ""),
        ([ACCEPTED, REFUSED, REFUSED], FREEZE * 2, [ACCEPTED, REFUSED], 2, 1, 0, "retrying"),
        ([UNKNOWN, REFUSED], FREEZE, [ACCEPTED], 2, 0, 0, "needs_you"),
        ([UNKNOWN, REFUSED], FREEZE, [ACCEPTED, ACCEPTED], 2, 0, 1, ""),
        ([UNKNOWN, REFUSED], FREEZE, [ACCEPTED, REFUSED], 2, 0, 0, "needs_you"),
        ([UNKNOWN], 0, [UNKNOWN], 1, 0, 1, "needs_you"),
        ([ACCEPTED, REFUSED], FREEZE, [ACCEPTED, ACCEPTED], 3, 0, 1, ""),
    ],
)
def test_what_a_close_leaves_on_record(sent, fresh, close, gone, left, repeated, state) -> None:
    """No part has two senders, and what may be closed twice is what was repeated."""
    after = stop_that_sent(*sent).after_close(tuple(close), fresh, 1.0)
    assert sum(order.quantity for order in after.gone) == FREEZE * gone
    assert sum(order.quantity for order in after.refused) == FREEZE * left
    assert after.repeated == FREEZE * repeated
    assert after.state == state
    assert StopExit.after_restart(after.to_json()).repeated == after.repeated


def test_a_record_of_the_release_before_is_read(desk) -> None:
    text = stop_that_sent(ACCEPTED, REFUSED).to_json().replace('"repeated"', '"closed_by_hand"')
    assert StopExit.after_restart(text).state == "retrying"
