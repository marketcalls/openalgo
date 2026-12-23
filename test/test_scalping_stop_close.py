"""The trader closes a position, or removes its stop, while the stop sells it.

An exit of several orders asks before each one whether they have. The rest is
then held back, and a Close leaves out what the stop has closed already. One
order can be on its way when they press, and that one can close a part twice
when the position book is late. The harness is in ``scalping_desk``.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import NamedTuple

import greenlet
import pytest
from scalping_desk import FREEZE, LEG

import blueprints.scalping as scalping
import extensions
import services.scalping_risk_monitor_service as monitor_module
from database import scalping_db
from services import scalping_exit, split_order_service
from services.scalping_exit import CLOSE_READ_SEC, ExitAnswer, Leg
from services.scalping_risk_monitor_service import CLOSE_UNDER_WAY
from subscribers.socketio_subscriber import on_split_completed
from utils.order_outcome import OrderOutcome, Outcome

pytest_plugins = ["scalping_desk"]
LEG_OF_STOP = Leg(**LEG)

ROW, ALL = "close_row", "close_all"


class Presses:
    """The trader's clicks, made in the clock's time beside a stop that sells."""

    def __init__(self, desk) -> None:
        self.desk = desk
        self.answers: list[tuple] = []
        self.took: list[float] = []

    def close_row(self, quantity: int | None = None) -> None:
        """Close from the row, which still shows what was open when the stop fired."""
        exchange = self.desk.exchange
        action = "SELL" if exchange.opened > 0 else "BUY"
        quantity = quantity or abs(exchange.opened)
        self._press(scalping.close_leg, {**LEG, "action": action, "quantity": quantity})

    def close_all(self) -> None:
        self._press(scalping.close_all)

    def remove(self) -> None:
        self._press(scalping.delete_sl, dict(LEG))

    def _press(self, route: Callable, body: dict | None = None) -> None:
        start = time.monotonic()
        self.answers.append(self.desk.request(route, body))
        self.took.append(time.monotonic() - start)


@pytest.fixture
def presses(desk) -> Presses:
    scalping_db.track_symbol(**LEG, mode="live")
    return Presses(desk)


def once(desk, condition: Callable[[], bool], act: Callable[[], object]) -> None:
    """Do ``act`` in the moment ``condition`` comes true."""

    def wait() -> None:
        while not condition():
            time.sleep(0.001)
        act()

    desk.clock.at(0, wait)


def once_answered(desk, orders: int, act: Callable[[], object]) -> None:
    """Do ``act`` right after the answer to the stop's order number ``orders``."""
    exchange = desk.exchange
    once(desk, lambda: len(exchange.asked) == orders and not exchange.is_busy, act)


def fall_on(desk, seconds: float) -> None:
    """The price stays beyond the stop, ten ticks a second."""
    for tenth in range(int(seconds * 10)):
        desk.clock.at(tenth / 10, lambda: desk.tick(90.0))
    desk.clock.run(seconds)


def sizes(exchange) -> list[int]:
    return [quantity for quantity, _when in exchange.asked]


def moments(parts: list[int]) -> list[tuple[int, int]]:
    """Every (orders of an exit, how many of them were answered) for exits of ``parts``."""
    return [(count, answered) for count in parts for answered in range(count + 1)]


# ---------------------------------------------------------------- at every moment


@pytest.mark.parametrize("lag", [0.0, 60.0])
@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize(("parts", "answered"), moments([2, 3, 10]))
def test_a_close_between_two_orders_of_an_exit_closes_the_rest_once(
    desk, presses, parts, answered, press, lag
) -> None:
    """However late the position book is, and whatever the row still shows."""
    exchange = desk.open(FREEZE * parts, [])
    exchange.position_lag = lag
    once_answered(desk, answered, getattr(presses, press))
    fall_on(desk, 20)
    ((body, code),) = presses.answers
    assert (body["status"], code) == ("success", 200)
    assert sizes(exchange) == [FREEZE] * parts
    assert not desk.stop_is_on()
    assert desk.monitor._closing == {}


@pytest.mark.parametrize(("parts", "answered"), moments([2, 3, 10]))
def test_a_stop_removed_between_two_orders_of_its_exit_sends_no_more(
    desk, presses, parts, answered
) -> None:
    exchange = desk.open(FREEZE * parts, [])
    once_answered(desk, answered, presses.remove)
    fall_on(desk, 20)
    assert len(exchange.asked) == answered
    assert not desk.stop_is_on()
    if answered in (0, parts):
        assert not desk.alerts
        return
    left = FREEZE * (parts - answered)
    ((status, message),) = desk.notices
    assert status == "error"
    assert f"{parts - answered} not sent, for {left}." in message
    assert f"It sends nothing more. {left} is still open and has no stop." in message
    assert desk.alerts[-1].needs_trader


@pytest.mark.parametrize("change", ["moved", "removed and saved"])
def test_a_new_level_does_not_stop_the_exit(desk, presses, change) -> None:
    exchange = desk.open(FREEZE * 3, [])

    def save_again() -> None:
        if change != "moved":
            presses.remove()
        desk.monitor.save_stop({**saved_by_hand(), "current_sl": 92.0})

    once_answered(desk, 1, save_again)
    fall_on(desk, 20)
    assert sizes(exchange) == [FREEZE] * 3
    assert not desk.stop_is_on()


def saved_by_hand() -> dict:
    stop = {"side": "BUY", "entry_price": 100.0, "initial_sl": 95.0, "is_active": True}
    return {**LEG, "mode": "live", **stop}


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("lag", [0.0, 60.0])
def test_only_the_order_on_its_way_can_close_a_part_twice(desk, presses, press, lag) -> None:
    """The broker takes five seconds for every answer. A late book does not show the order."""
    exchange = desk.open(FREEZE * 2, ["fill@5"] * 9)
    exchange.position_lag = lag
    once(desk, lambda: exchange.is_busy, getattr(presses, press))
    fall_on(desk, 40)
    twice = FREEZE if lag else 0
    assert exchange.may_close() == exchange.opened + twice
    if lag:
        exchange.faults.clear()
        assert (
            f"Your Close went out too, so {FREEZE} may have been closed twice." in desk.errors[-1]
        )
        assert desk.alerts[-1].needs_trader


# ---------------------------------------------------------------- what the Close reads


@pytest.mark.parametrize("fault", ["hangs", "fails"])
def test_a_row_close_that_cannot_read_goes_by_what_the_exit_knows(desk, presses, fault) -> None:
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        if fault == "hangs":
            exchange.reads_hang_until = desk.clock.now + 200
        else:
            exchange.position_answer = lambda: (False, {"status": "error", "message": "no"}, 500)
        presses.close_row()

    once_answered(desk, 1, close)
    fall_on(desk, 250)
    ((body, _code),) = presses.answers
    assert body["status"] == "success"
    assert sizes(exchange) == [FREEZE] * 3
    assert presses.took[0] < CLOSE_READ_SEC + 1


@pytest.mark.parametrize("wanted", [FREEZE * 3, FREEZE * 5])
def test_what_was_added_since_the_stop_fired_is_told_and_not_sold(desk, presses, wanted) -> None:
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        exchange.opened += FREEZE * 2
        presses.close_row(wanted)

    once_answered(desk, 1, close)
    fall_on(desk, 20)
    assert exchange.may_close() == FREEZE * 3
    assert f"your Close sends {FREEZE * 2} of the {wanted}." in desk.notices[0][1]
    assert f"The position book still shows {FREEZE * 2} open" in desk.errors[-1]
    assert "What is open has no stop." in desk.errors[-1]


def test_a_close_after_the_exit_says_what_a_late_book_still_shows(desk, presses) -> None:
    exchange = desk.open(FREEZE * 2, [])
    exchange.position_lag = 60.0
    once_answered(desk, 2, presses.close_row)
    fall_on(desk, 20)
    ((status, message),) = desk.notices
    assert status == "warning"
    assert "The stop has closed this position already, so your Close sent nothing." in message
    assert f"The position book still shows {FREEZE * 2} open; it may be late." in message


@pytest.mark.parametrize("fault", ["hangs", "fails"])
def test_close_all_that_cannot_read_sends_nothing_and_the_stop_goes_on(
    desk, presses, fault
) -> None:
    """The late answer sends nothing either."""
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        if fault == "hangs":
            exchange.reads_hang_until = desk.clock.now + 20
        else:
            exchange.position_answer = lambda: (False, {"status": "error", "message": "no"}, 500)
            desk.clock.at(1, lambda: setattr(exchange, "position_answer", None))
        presses.close_all()

    once_answered(desk, 1, close)
    fall_on(desk, 60)
    ((body, code),) = presses.answers
    assert (body["status"], code) == ("error", 502)
    assert body["message"].endswith("Nothing was closed.")
    assert presses.took[0] < CLOSE_READ_SEC + 1
    assert sizes(exchange) == [FREEZE] * 3
    assert not desk.stop_is_on()


# ---------------------------------------------------------------- what the Close gets


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("answered", [0, 1])
def test_a_refused_close_leaves_the_rest_to_the_stop(desk, presses, press, answered) -> None:
    exchange = desk.open(FREEZE * 2, [])

    def close() -> None:
        exchange.script = ["refused"] * (2 - answered)
        getattr(presses, press)()

    once_answered(desk, answered, close)
    fall_on(desk, 20)
    ((body, _code),) = presses.answers
    assert body["status"] == "error"
    assert "is still open, and the stop goes on trying to close it." in body["message"]
    assert exchange.left() == 0
    assert exchange.may_close() == FREEZE * 2
    assert not desk.stop_is_on()


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("lag", [0.0, 60.0])
@pytest.mark.parametrize(
    ("answered", "script"),
    [
        (answered, script)
        for answered in (0, 1, 2)
        for script in (["fill", "refused"], ["refused", "fill"], ["fill", "no_route", "refused"])
    ],
)
def test_the_stop_goes_on_with_the_refused_part_of_a_close(
    desk, presses, press, lag, answered, script
) -> None:
    exchange = desk.open(FREEZE * 5, [])
    exchange.position_lag = lag

    def close() -> None:
        exchange.script = list(script)
        getattr(presses, press)()

    once_answered(desk, answered, close)
    fall_on(desk, 20)
    ((body, code),) = presses.answers
    refused = FREEZE * (len(script) - script.count("fill"))
    assert (body["status"], code) == ("error", 502)
    assert f"{refused} is still open, and the stop goes on trying to close it." in body["message"]
    assert len(exchange.asked) == 5 + refused // FREEZE
    assert exchange.may_close() == FREEZE * 5
    assert not desk.stop_is_on()


@pytest.mark.parametrize("sender", ["stop", "trader"])
def test_what_a_close_leaves_to_the_stop_waits_like_its_own_refused_parts(
    desk, presses, sender
) -> None:
    exchange = desk.open(FREEZE * 2, ["fill", "refused", "refused", "refused"])
    if sender == "trader":
        once_answered(desk, 0, presses.close_row)
    fall_on(desk, 40)
    asked = [when for _quantity, when in exchange.asked]
    waits = [round(later - when) for when, later in zip(asked[1:], asked[2:], strict=False)]
    assert waits == [3, 6, 12]


def test_the_stop_reads_the_position_before_it_sends_what_a_close_left(desk, presses) -> None:
    """They close the rest in their broker's app."""
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        exchange.script = ["fill", "refused"]
        presses.close_row()
        exchange.placed.append(
            {"quantity": FREEZE, "fills": [(FREEZE, desk.clock.now)], "cancelled": False}
        )

    once_answered(desk, 1, close)
    fall_on(desk, 20)
    assert sizes(exchange) == [FREEZE] * 3
    assert not desk.stop_is_on()


@pytest.mark.parametrize("press", [ROW, ALL])
@pytest.mark.parametrize("answer", ["lost_resting", "gateway"])
def test_a_close_without_a_clear_answer_needs_the_trader(desk, presses, press, answer) -> None:
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        exchange.script = ["fill", answer]
        getattr(presses, press)()

    once_answered(desk, 1, close)
    fall_on(desk, 60)
    row = desk.stop_row()
    assert row["exit_state"] == "needs_you"
    assert "Your Close did not finish." in row["exit_message"]
    assert f"{FREEZE} may still be open." in row["exit_message"]
    assert exchange.may_close() == FREEZE * 3


def test_a_close_refused_in_part_beside_an_order_on_its_way_needs_the_trader(desk, presses) -> None:
    exchange = desk.open(FREEZE * 3, ["lost_resting@15"])
    once(desk, lambda: exchange.is_busy, presses.close_row)
    desk.clock.at(1, lambda: exchange.script.extend(["fill"]))
    exchange.script += ["fill", "refused", "refused"]
    fall_on(desk, 60)
    row = desk.stop_row()
    assert row["exit_state"] == "needs_you"
    assert exchange.may_close() == FREEZE * 2


def test_who_heard_that_there_is_no_answer_hears_that_their_close_finished(desk, presses) -> None:
    """The stop's order is answered while the Close is on its way."""
    exchange = desk.open(FREEZE * 2, ["fill@12", "fill@8"])
    exchange.position_lag = 60.0
    desk.clock.at(11, presses.close_row)
    fall_on(desk, 40)
    exchange.faults.clear()
    assert desk.notices[0][1].startswith("No answer from the broker yet")
    assert len(desk.alerts) > 1


# ---------------------------------------------------------------- pressed twice


@pytest.mark.parametrize("has_fired", [True, False])
@pytest.mark.parametrize("second", [ROW, ALL])
@pytest.mark.parametrize("first", [ROW, ALL])
@pytest.mark.parametrize("wait", [0.0, 0.01, 0.1, 0.3, 1.0, 5.0])
def test_a_second_close_before_the_first_has_an_answer_sends_nothing(
    desk, presses, first, second, wait, has_fired
) -> None:
    """A double click, F6 beside the row, the row beside F6, and F6 twice."""
    exchange = desk.open(FREEZE * 3, [])
    exchange.position_lag = 60.0

    def close() -> None:
        exchange.script = ["fill@6"]
        getattr(presses, first)()

    if has_fired:
        once_answered(desk, 1, close)
        once_answered(desk, 1, lambda: (time.sleep(wait), getattr(presses, second)()))
        fall_on(desk, 30)
    else:
        desk.clock.at(0, close)
        desk.clock.at(wait, getattr(presses, second))
        desk.clock.run(30)
    refused, answered = presses.answers
    assert refused == ({"status": "error", "message": CLOSE_UNDER_WAY}, 409)
    assert answered[0]["status"] == "success"
    assert exchange.may_close() == FREEZE * 3
    assert desk.monitor._closing == {}


@pytest.mark.parametrize("answer", ["fill", "refused", "lost_resting@5", "gateway"])
@pytest.mark.parametrize("press", [ROW, ALL])
def test_the_next_close_is_let_through_once_the_first_has_any_answer(
    desk, presses, press, answer
) -> None:
    exchange = desk.exchange
    exchange.opened = FREEZE
    exchange.script = [answer]
    desk.clock.at(0, lambda: (getattr(presses, press)(), getattr(presses, press)()))
    desk.clock.run(30)
    _first, (body, _code) = presses.answers
    assert body["status"] == "success"
    exchange.faults.clear()


OTHERS = [
    LEG_OF_STOP._replace(symbol="NIFTY30DEC2626000PE"),
    LEG_OF_STOP._replace(exchange="BFO"),
    LEG_OF_STOP._replace(product="MIS"),
]


@pytest.fixture
def broker_with_many(desk, monkeypatch) -> list[Leg]:
    """Every leg has a position, and each order takes two seconds."""
    sent: list[Leg] = []

    def send(leg: Leg, _action: str, quantity: int, _auth: tuple) -> ExitAnswer:
        sent.append(leg)
        time.sleep(2)
        answer = {"status": "success"}
        return ExitAnswer((OrderOutcome(quantity, Outcome.ACCEPTED),), answer, 200)

    rows = [{**leg._asdict(), "quantity": "75"} for leg in [LEG_OF_STOP, *OTHERS]]
    monkeypatch.setattr(monitor_module, "send_exit", send)
    monkeypatch.setattr(scalping_exit, "read_positions", lambda _auth: (rows, ""))
    for leg in [LEG_OF_STOP, *OTHERS]:
        scalping_db.track_symbol(**leg._asdict(), mode="live")
    return sent


def close_leg(desk, leg: Leg) -> tuple[dict, int]:
    return desk.request(scalping.close_leg, {**leg._asdict(), "action": "SELL", "quantity": 75})


@pytest.mark.parametrize("other", OTHERS)
def test_closes_of_different_positions_do_not_wait_for_each_other(
    desk, broker_with_many, other
) -> None:
    codes: list[int] = []
    for leg in (LEG_OF_STOP, other):
        desk.clock.at(0, lambda leg=leg: codes.append(close_leg(desk, leg)[1]))
    desk.clock.run(2.5)
    assert codes == [200, 200]


def test_a_close_in_the_other_mode_is_another_one(desk) -> None:
    with (
        desk.monitor.closing([LEG_OF_STOP], "live"),
        desk.monitor.closing([LEG_OF_STOP], "analyze") as closes,
    ):
        assert closes.legs == (LEG_OF_STOP,)
        assert closes.left_out == ()


def test_close_all_leaves_out_what_the_row_is_closing_and_says_so(desk, broker_with_many) -> None:
    answers: list[tuple] = []
    desk.clock.at(0, lambda: close_leg(desk, LEG_OF_STOP))
    desk.clock.at(1, lambda: answers.append(desk.request(scalping.close_all)))
    desk.clock.run(20)
    ((body, code),) = answers
    assert (body["status"], code) == ("success", 200)
    assert broker_with_many == [LEG_OF_STOP, *OTHERS]
    assert body["left_out"] == [LEG_OF_STOP.symbol]
    assert body["message"] == (
        "Closed 3 scalping position(s). Left out, because your Close of it is already under way: "
        f"{LEG_OF_STOP.symbol}."
    )


def test_a_row_closed_by_close_all_is_refused_until_that_has_its_answer(
    desk, broker_with_many
) -> None:
    """Also after its own orders went out, while others are still closed."""
    codes: list[int] = []
    desk.clock.at(0, lambda: desk.request(scalping.close_all))
    for second in (1, 3, 7, 9):
        desk.clock.at(second, lambda: codes.append(close_leg(desk, LEG_OF_STOP)[1]))
    desk.clock.run(20)
    assert codes == [409, 409, 409, 200]


# ---------------------------------------------------------------- no mark stays behind


class _EndedRequest(greenlet.GreenletExit):
    """What the server raises in a request it ends."""


def _raises(error: BaseException) -> Callable:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    return fail


@pytest.mark.parametrize("error", [RuntimeError("broken"), _EndedRequest()])
@pytest.mark.parametrize(
    ("press", "place"),
    [
        (ROW, "send_exit"),
        (ALL, "send_exit"),
        (ROW, "read_open_quantity_in_time"),
        (ALL, "read_positions_in_time"),
    ],
)
def test_a_close_that_breaks_off_leaves_no_mark(
    desk, presses, monkeypatch, press, place, error
) -> None:
    """Also in a request the server ends. Once orders may have gone out, the trader has to look."""
    owner = scalping_exit if place == "read_positions_in_time" else monitor_module
    whole = getattr(owner, place)
    exchange = desk.open(FREEZE * 2, [])

    def close() -> None:
        monkeypatch.setattr(owner, place, _raises(error))
        try:
            getattr(presses, press)()
        except (RuntimeError, _EndedRequest):
            assert desk.monitor._closing == {}
        monkeypatch.setattr(owner, place, whole)

    once_answered(desk, 1, close)
    fall_on(desk, 20)
    assert presses.answers == []
    if place == "send_exit":
        assert sizes(exchange) == [FREEZE]
        assert desk.stop_row()["exit_state"] == "needs_you"
    else:
        assert sizes(exchange) == [FREEZE] * 2
        assert not desk.stop_is_on()


@pytest.mark.parametrize(
    "answers", [["fill"], ["refused"], ["lost_before"], ["fill", "refused"], ["slow"]]
)
@pytest.mark.parametrize("press", [ROW, ALL])
def test_no_answer_to_a_close_leaves_a_mark(desk, presses, press, answers) -> None:
    exchange = desk.open(FREEZE * 3, [])

    def close() -> None:
        exchange.script = list(answers)
        getattr(presses, press)()

    once_answered(desk, 1, close)
    fall_on(desk, 80)
    assert len(presses.answers) == 1
    assert desk.monitor._closing == {}


def test_close_all_holds_every_stop_and_lets_each_go_when_it_is_done(desk) -> None:
    legs = [Leg(symbol, "NFO", "NRML") for symbol in ("A", "B")]
    monitor = desk.monitor
    keys = [(f"NFO:{leg.symbol}:NRML", "live") for leg in legs]
    with monitor.closing(legs, "live") as closes:
        assert [monitor._is_held(key) for key in keys] == [True, True]
        closes.let_go_on(legs[0])
        closes.let_go_on(legs[0])
        assert [monitor._is_held(key) for key in keys] == [False, True]
        assert list(monitor._closing) == keys
    assert monitor._closing == {}


def test_a_close_whose_read_finds_no_thread_goes_by_what_the_exit_knows(
    desk, presses, monkeypatch
) -> None:
    exchange = desk.open(FREEZE * 2, [])

    def close() -> None:
        no_thread = SimpleNamespace(start=_raises(RuntimeError("can't start new thread")))
        monkeypatch.setattr(scalping_exit.threading, "Thread", lambda **_kwargs: no_thread)
        presses.close_row()

    once_answered(desk, 1, close)
    fall_on(desk, 5)
    assert sizes(exchange) == [FREEZE] * 2


@pytest.mark.parametrize("moment", [n / 100 for n in range(0, 60, 4)])
def test_a_restart_while_the_trader_closes_does_not_sell_twice(desk, presses, moment) -> None:
    exchange = desk.open(FREEZE * 3, ["fill", "refused", "refused"])
    exchange.position_lag = 60.0
    desk.breach(1)
    desk.clock.at(0, lambda: presses.close_row(FREEZE * 2))
    desk.clock.run(moment)
    desk.start_app()
    fall_on(desk, 30)
    assert exchange.may_close() <= FREEZE * 3


# ---------------------------------------------------------------- everybody else's split orders


def _split(**more) -> tuple[bool, dict, int]:
    order = {"quantity": FREEZE * 2 + 75, "splitsize": FREEZE, "pricetype": "MARKET"}
    return split_order_service.split_order({**LEG, "action": "SELL", **order}, "key", **more)


def test_an_ordinary_split_order_is_sent_as_before(desk) -> None:
    exchange = desk.exchange
    exchange.opened = FREEZE * 2 + 75
    answers: list[tuple] = []
    start = desk.clock.now
    desk.clock.at(0, lambda: answers.append(_split()))
    desk.clock.run(5)
    ((ok, body, code),) = answers
    assert (ok, code, len(body["results"])) == (True, 200, 3)
    assert body["total_quantity"] == FREEZE * 2 + 75
    assert [(size, round(when - start, 2)) for size, when in exchange.asked] == [
        (FREEZE, 0.02),
        (FREEZE, 0.16),
        (75, 0.30),
    ]


@pytest.mark.parametrize("goes_on_for", [None, 1, 2, 3])
def test_a_split_order_in_the_sandbox_asks_before_each_further_order(
    desk, monkeypatch, goes_on_for
) -> None:
    placed: list[int] = []

    def place(order: dict, *_args: object, **_kwargs: object) -> tuple[bool, dict, int]:
        placed.append(int(order["quantity"]))
        return True, {"orderid": str(len(placed))}, 200

    monkeypatch.setattr(split_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr("services.sandbox_service.sandbox_place_order", place)
    monkeypatch.setattr("services.quotes_service.get_quotes", lambda **_kwargs: (False, {}, 500))
    more = {} if goes_on_for is None else {"may_go_on": lambda: len(placed) < goes_on_for}
    _ok, body, _code = _split(**more)
    assert placed == [FREEZE, FREEZE, 75][:goes_on_for]
    assert body["total_quantity"] == sum(placed)


@pytest.mark.parametrize("caller_tells", [True, False])
@pytest.mark.parametrize("second", ["fill", "refused"])
def test_the_page_hears_how_many_of_a_split_order_were_placed(
    desk, monkeypatch, second, caller_tells
) -> None:
    """And whether an exit was cut, because its stop says that itself."""
    said: list[dict] = []
    monkeypatch.setattr(
        split_order_service.bus,
        "publish",
        lambda event: event.topic == "split.completed" and on_split_completed(event),
    )
    monkeypatch.setattr(extensions.socketio, "emit", lambda _event, data: said.append(data))
    desk.exchange.opened = FREEZE * 2 + 75
    desk.exchange.script = ["fill", second]
    desk.clock.at(0, lambda: _split(caller_tells=caller_tells))
    desk.clock.run(5)
    counts = [(data["successful"], data["total"], data["caller_tells"]) for data in said]
    assert counts == [(3 if second == "fill" else 2, 3, caller_tells)]


# ---------------------------------------------------------------- whatever the trader does


class Run(NamedTuple):
    """What one random run came to."""

    #: More at the exchange than was open.
    over: int
    #: The longest an open part stayed beyond the stop with nothing on its way for
    #: it, in seconds. Once the trader has removed the stop that is their choice.
    bare: float
    #: How many orders got no clear answer. A Close may repeat those.
    unclear: int


ANSWERS = ["fill"] * 5 + ["refused", "refused_200", "no_route"]
UNCLEAR = ["lost", "lost_resting", "gateway"]
WAITS = ["", "", "", "@1", "@5", "@15"]


def one_run(desk, seed: int, horizon: int = 90) -> Run:
    """A stop fires, and the trader closes or removes it at any moment, once or twice.

    One press in four is a double click or two buttons in a row, before the first
    has its answer. The row is not refreshed while an exit is on its way, only
    after an answer to them. Reads may hang or fail from the moment they press,
    books are up to a minute late, and any answer may be slow, a refusal, or in
    half of the runs unclear. Once the stop is gone and nothing of theirs is
    under way, they close only what the book shows rightly, which is the limit of
    every release.
    """
    chance = random.Random(seed)
    answers = ANSWERS + (UNCLEAR if seed % 2 else [])
    script = [chance.choice(answers) + chance.choice(WAITS) for _ in range(20)]
    parts = chance.choice([1, 2, 3, 5, 10])
    exchange = desk.open(FREEZE * parts, script)
    exchange.position_lag = float(chance.choice([0, 0, 0.5, 2, 8, 60]))
    scalping_db.track_symbol(**LEG, mode="live")
    presses = Presses(desk)
    row = exchange.opened
    pressed = 0
    is_removed = False

    def press() -> None:
        nonlocal pressed, is_removed, row
        is_late = exchange.shown() != exchange.left()
        if is_late and not pressed and not desk.monitor._states:
            return
        pressed += 1
        trouble = chance.choice(["", "", "hangs", "fails"])
        if trouble == "hangs":
            exchange.reads_hang_until = desk.clock.now + chance.choice([3, 30, 240])
        elif trouble == "fails":
            exchange.position_answer = lambda: (False, {"status": "error", "message": "no"}, 500)
            desk.clock.at(chance.random() * 20, lambda: setattr(exchange, "position_answer", None))
        close_row = (lambda: presses.close_row(row)) if row else presses.close_all
        choice = chance.choice([close_row, presses.close_all, presses.remove])
        is_removed = is_removed or choice == presses.remove
        choice()
        pressed -= 1
        row = exchange.shown()

    for _ in range(chance.choice([1, 1, 2])):
        moment = chance.random() * chance.choice([1, 4, 20])
        desk.clock.at(moment, press)
        if chance.random() < 0.25:
            desk.clock.at(moment + chance.choice([0.05, 0.2, 1]), press)

    bare = longest = 0.0

    def look() -> None:
        nonlocal bare, longest, row
        if not desk.monitor._exit_inflight:
            row = exchange.shown()
        waits = exchange.may_close() < exchange.opened and not exchange.is_busy
        bare = bare + 0.1 if waits and not is_removed else 0.0
        longest = max(longest, bare)

    for tenth in range(horizon * 10):
        desk.clock.at(tenth / 10, lambda: desk.tick(90.0))
        desk.clock.at(tenth / 10 + 0.05, look)
    desk.clock.run(horizon)
    used = [answer.partition("@")[0] for answer in script[: len(script) - len(exchange.script)]]
    unclear = sum(answer in UNCLEAR for answer in used)
    return Run(max(0, exchange.may_close() - exchange.opened), round(longest, 1), unclear)


@pytest.mark.parametrize("seed", range(300))
def test_closing_or_removing_at_any_moment_closes_no_more_than_the_order_on_its_way(
    desk, seed
) -> None:
    run = one_run(desk, seed)
    desk.exchange.faults.clear()
    assert run.over <= FREEZE * (1 + run.unclear)
    assert desk.monitor._closing == {}
