"""A strategy's leg ends when its position ends without an order from the strategy.

The trader presses Close, the sandbox squares the position off, or the broker
does at the end of the day. A leg left open after that gives the next position
in the contract the wrong strategy name, and lets an exit built on the
strategy's P&L sell what is no longer held.
"""

from __future__ import annotations

import inspect
import threading
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from flask import Flask, session
from sqlalchemy import create_engine, text
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool
from test_gthread_sandbox_support import prepare_databases, quote, release_sessions, reset_user

import blueprints.orders as orders_views
import database.auth_db as auth_db
import database.strategy_book_db as book
import services.sandbox_service as sandbox_service
import subscribers.strategy_book_subscriber as subscriber
import utils.event_bus as event_bus
import utils.session as session_utils
from database.strategy_book_undecided import settle_undecided
from events import OrderPlacedEvent, OrderUpdateEvent, PositionClosedEvent
from services.position_strategies_service import strategy_positions

USER = "leg-ends-user"
KEY = "leg-ends-api-key"
OTHER_KEY = "someone-elses-api-key"
SBIN: dict[str, Any] = {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"}
CARRIED: dict[str, Any] = {"symbol": "NIFTY30DEC26FUT", "exchange": "NFO", "product": "NRML"}
DELIVERY: dict[str, Any] = {**SBIN, "product": "CNC"}


class DirectBus:
    """The strategy book's subscriptions, each called as its event is published."""

    def __init__(self) -> None:
        self.callbacks: dict[str, list[Any]] = {}

    def subscribe(self, topic, callback, name="", critical=False):
        assert critical, f"{name} may be shed under load"
        self.callbacks.setdefault(topic, []).append(callback)

    def publish(self, event):
        for callback in self.callbacks.get(event.topic, []):
            callback(event)


@pytest.fixture
def bus(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    book_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", book_session)
    monkeypatch.setattr(book, "_initialized", False)
    monkeypatch.setattr(auth_db, "verify_api_key", {KEY: USER, OTHER_KEY: "someone-else"}.get)
    book.init_strategy_book_db()
    direct = DirectBus()
    subscriber.register(direct)
    yield direct
    book_session.remove()
    engine.dispose()


def fill(orderid, action, filled, price, *, of=None, status="complete", mode="live", **extra):
    return OrderUpdateEvent(
        mode=mode,
        orderid=orderid,
        action=action,
        quantity=of or filled,
        filled_quantity=filled,
        order_status=status,
        average_price=price,
        **{**SBIN, **extra},
    )


def trade(bus, orderid, action, quantity, price, strategy="EMA Cross", **where):
    mode, key = where.pop("mode", "live"), where.pop("key", KEY)
    contract = {**SBIN, **where}
    bus.publish(
        OrderPlacedEvent(
            mode=mode, strategy=strategy, action=action, orderid=orderid, api_key=key, **contract
        )
    )
    bus.publish(fill(orderid, action, quantity, price, mode=mode, **contract))


def closing(orderid, **where):
    """What the Live Close button on the Positions page publishes."""
    return PositionClosedEvent(
        mode="live", api_type="closeposition", orderid=orderid, api_key=KEY, **{**SBIN, **where}
    )


def held(mode="live", **narrowed):
    return {
        (leg["strategy"], leg["symbol"], leg["product"]): leg["quantity"]
        for leg in book.get_strategy_legs(mode, **narrowed)
    }


def the_leg(mode="live"):
    (leg,) = book.get_strategy_legs(mode)
    return leg


def at(monkeypatch, moment):
    """Set the wall clock in India that the days are read from."""
    now = datetime.fromisoformat(f"{moment}+05:30")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(session_utils, "datetime", Clock)


def on_the_next_day(monkeypatch):
    at(monkeypatch, "2099-01-01 10:00")


# The day ends.


@pytest.mark.parametrize(
    ("where", "left"),
    [
        (SBIN, (0.0, 0.0)),
        (DELIVERY, (100.0, 500.0)),
        (CARRIED, (100.0, 500.0)),
        ({"symbol": "BTCUSDFUT", "exchange": "CRYPTO", "product": "MIS"}, (100.0, 500.0)),
    ],
)
def test_an_intraday_leg_ends_with_its_day_except_on_a_crypto_venue(bus, monkeypatch, where, left):
    trade(bus, "1", "BUY", 120, 500.0, **where)
    trade(bus, "2", "SELL", 20, 510.0, **where)
    assert the_leg()["quantity"] == 100.0

    on_the_next_day(monkeypatch)

    leg = the_leg()
    assert (leg["quantity"], leg["average_price"]) == left
    assert (leg["realized_pnl"], leg["today_realized_pnl"]) == (200.0, 0.0)


def test_the_first_fill_of_a_day_starts_from_a_flat_intraday_leg(bus, monkeypatch):
    trade(bus, "1", "BUY", 100, 500.0)

    on_the_next_day(monkeypatch)
    trade(bus, "2", "SELL", 30, 510.0)

    leg = the_leg()
    assert (leg["quantity"], leg["average_price"], leg["realized_pnl"]) == (-30.0, 510.0, 0.0)


GOLD: dict[str, Any] = {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"}


def test_an_intraday_leg_ends_at_three_whatever_the_session_expiry_time(bus, monkeypatch):
    """MCX is open when a session set to end at 15:30 does."""
    monkeypatch.setenv("SESSION_EXPIRY_TIME", "15:30")
    at(monkeypatch, "2026-12-28 11:00")
    trade(bus, "1", "BUY", 2, 500.0, **GOLD)

    at(monkeypatch, "2026-12-28 15:31")
    assert the_leg()["quantity"] == 2.0
    trade(bus, "2", "SELL", 1, 510.0, **GOLD)

    at(monkeypatch, "2026-12-29 02:59")
    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (1.0, 10.0)
    at(monkeypatch, "2026-12-29 03:00")
    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (0.0, 10.0)
    at(monkeypatch, "2026-12-29 15:30")
    assert the_leg()["today_realized_pnl"] == 0.0


def undecided_leg(quantity, *, days_ago=1, user=USER, **where):
    traded = date.fromisoformat(book._session_date()) - timedelta(days=days_ago)
    book.db_session.add(
        book.StrategyPosition(
            user_id=user,
            strategy="EMA Cross",
            mode=book.UNDECIDED,
            quantity=quantity,
            average_price=400.0,
            realized_pnl=70.0,
            trade_date=traded.isoformat(),
            **{**SBIN, **where},
        )
    )
    book.db_session.commit()
    book.db_session.remove()


def counted(mode):
    ((leg,), _undecided) = book.get_counted_legs(mode, USER)
    return leg["quantity"], leg["average_price"], leg["realized_pnl"]


def test_an_undecided_intraday_leg_ends_with_its_day_in_both_modes(bus):
    undecided_leg(100.0)
    assert (counted("live")[0], counted("sandbox")[0]) == (0.0, 0.0)

    trade(bus, "1", "SELL", 30, 510.0)

    assert counted("live") == (-30.0, 510.0, 70.0)
    assert counted("sandbox") == (0.0, 0.0, 70.0)


def test_an_intraday_leg_opened_before_the_upgrade_lasts_the_day_out(bus):
    undecided_leg(100.0, days_ago=0)

    trade(bus, "1", "SELL", 30, 510.0)

    assert (counted("live")[0], counted("sandbox")[0]) == (70.0, 100.0)


@pytest.mark.parametrize(
    ("expiry", "stored_at", "open_at", "ends_at"),
    [
        ("15:30", "2026-12-28 11:00", "2026-12-28 15:31", "2026-12-29 03:00"),
        ("15:30", "2026-12-28 16:00", "2026-12-29 02:59", "2026-12-30 03:00"),
        ("03:00", "2026-12-28 11:00", "2026-12-29 02:59", "2026-12-29 03:00"),
        ("00:00", "2026-12-28 11:00", "2026-12-29 02:59", "2026-12-29 03:00"),
    ],
)
def test_an_intraday_leg_of_the_older_version_lasts_until_three_after_its_session(
    bus, monkeypatch, expiry, stored_at, open_at, ends_at
):
    """It kept the session and not the day, so the leg ends when it has for certain."""
    monkeypatch.setenv("SESSION_EXPIRY_TIME", expiry)
    at(monkeypatch, stored_at)
    undecided_leg(2.0, days_ago=0, **GOLD)

    at(monkeypatch, open_at)
    assert counted("live")[0] == 2.0
    at(monkeypatch, ends_at)
    assert counted("live")[0] == 0.0


@pytest.mark.parametrize(
    ("mode", "left"), [("live", (-30.0, 510.0, 70.0)), ("sandbox", (0.0, 0.0, 70.0))]
)
def test_settling_an_intraday_leg_of_an_earlier_day_does_not_bring_it_back(bus, mode, left):
    undecided_leg(100.0)
    trade(bus, "1", "SELL", 30, 510.0)

    settle_undecided("EMA Cross", mode, USER)

    assert counted(mode) == left


def test_a_settled_leg_keeps_the_day_it_was_last_traded_on(bus, monkeypatch):
    monkeypatch.setenv("SESSION_EXPIRY_TIME", "15:30")
    at(monkeypatch, "2026-12-28 11:00")
    undecided_leg(100.0, days_ago=3, **GOLD)
    trade(bus, "1", "BUY", 2, 500.0, **GOLD)

    settle_undecided("EMA Cross", "live", USER)

    at(monkeypatch, "2026-12-28 15:31")
    assert the_leg()["quantity"] == 2.0


# The whole position is closed.


def test_closing_a_position_ends_every_leg_in_it_at_the_fill_price(bus):
    trade(bus, "1", "BUY", 100, 500.0, **CARRIED)
    trade(bus, "2", "SELL", 40, 505.0, strategy="Breakout", **CARRIED)
    trade(bus, "3", "BUY", 10, 502.0, strategy="chart-trading", **CARRIED)

    bus.publish(closing("4", **CARRIED))
    bus.publish(fill("4", "SELL", 70, 510.0, **CARRIED))

    legs = {leg["strategy"]: leg for leg in book.get_strategy_legs("live")}
    assert {name: (leg["quantity"], leg["average_price"]) for name, leg in legs.items()} == {
        "EMA Cross": (0.0, 0.0),
        "Breakout": (0.0, 0.0),
        "chart-trading": (0.0, 0.0),
    }
    assert {name: leg["today_realized_pnl"] for name, leg in legs.items()} == {
        "EMA Cross": 1000.0,
        "Breakout": -200.0,
        "chart-trading": 80.0,
    }


def test_a_close_leaves_other_contracts_products_users_and_the_other_mode_alone(bus):
    trade(bus, "1", "BUY", 100, 500.0)
    trade(bus, "2", "BUY", 100, 500.0, **DELIVERY)
    trade(bus, "3", "BUY", 100, 500.0, symbol="INFY")
    trade(bus, "4", "BUY", 100, 500.0, exchange="BSE", strategy="On BSE")
    trade(bus, "5", "BUY", 100, 500.0, key=OTHER_KEY, strategy="Someone else's")
    trade(bus, "6", "BUY", 100, 500.0, mode="analyze")

    bus.publish(closing("7"))
    bus.publish(fill("7", "SELL", 100, 510.0))

    assert held() == {
        ("EMA Cross", "SBIN", "MIS"): 0.0,
        ("EMA Cross", "SBIN", "CNC"): 100.0,
        ("EMA Cross", "INFY", "MIS"): 100.0,
        ("On BSE", "SBIN", "MIS"): 100.0,
        ("Someone else's", "SBIN", "MIS"): 100.0,
    }
    assert held("sandbox") == {("EMA Cross", "SBIN", "MIS"): 100.0}


PERPETUAL: dict[str, Any] = {"symbol": "BTCUSDFUT", "exchange": "CRYPTO"}


@pytest.mark.parametrize(
    ("symbol", "listed", "bought"),
    [("BTCUSDFUT", "NRML", "MIS"), ("BTCUSDFUT", "NRML", "CNC"), ("BTCINR", "CNC", "NRML")],
)
def test_a_live_crypto_close_ends_the_legs_of_every_product(bus, symbol, listed, bought):
    """A crypto venue lists a contract under one product, whatever its orders were sent with."""
    where = {"symbol": symbol, "exchange": "CRYPTO"}
    trade(bus, "1", "BUY", 0.1, 500.0, **where, product=bought)
    trade(bus, "2", "BUY", 0.2, 500.0, **where, product=bought)
    trade(bus, "3", "BUY", 0.05, 500.0, strategy="Breakout", **where, product=listed)

    bus.publish(closing("4", **where, product=listed))
    bus.publish(fill("4", "SELL", 0.35, 510.0, **where, product=listed))

    legs = {(leg["strategy"], leg["product"]): leg for leg in book.get_strategy_legs("live")}
    assert {key: leg["quantity"] for key, leg in legs.items()} == {
        ("EMA Cross", bought): 0.0,
        ("Breakout", listed): 0.0,
    }
    assert legs["EMA Cross", bought]["realized_pnl"] == pytest.approx(3.0)
    assert legs["Breakout", listed]["realized_pnl"] == pytest.approx(0.5)


def test_a_live_crypto_close_filled_in_part_ends_that_part_of_the_only_leg(bus):
    trade(bus, "1", "BUY", 0.3, 500.0, **PERPETUAL)

    bus.publish(closing("2", **PERPETUAL, product="NRML"))
    bus.publish(part_of("2", "SELL", 0.1, 510.0, of=0.3, **PERPETUAL, product="NRML"))
    assert the_leg()["quantity"] == pytest.approx(0.2)

    bus.publish(fill("2", "SELL", 0.3, 510.0, **PERPETUAL, product="NRML"))
    assert (the_leg()["quantity"], the_leg()["product"]) == (0.0, "MIS")
    assert the_leg()["realized_pnl"] == pytest.approx(3.0)


@pytest.mark.parametrize(
    ("sold", "left"), [(0.1, (0.1, 0.1)), (0.25, (0.0, 0.05)), (0.3, (0.0, 0.0))]
)
def test_one_strategy_under_two_products_is_one_holder_of_a_close_filled_in_part(bus, sold, left):
    trade(bus, "1", "BUY", 0.2, 500.0, **PERPETUAL)
    trade(bus, "2", "BUY", 0.1, 500.0, **PERPETUAL, product="NRML")
    where = {**PERPETUAL, "product": "NRML"}

    bus.publish(closing("3", **where))
    bus.publish(part_of("3", "SELL", sold, 510.0, of=0.4, **where))
    bus.publish(part_of("3", "SELL", sold, 510.0, of=0.4, status="cancelled", **where))
    assert list(held().values()) == pytest.approx(list(left))

    bus.publish(closing("4", **where))
    bus.publish(fill("4", "SELL", 0.3 - sold, 400.0, **where))
    assert list(held().values()) == [0.0, 0.0]
    booked = sum(leg["realized_pnl"] for leg in book.get_strategy_legs("live"))
    assert booked == pytest.approx(sold * 10 - (0.3 - sold) * 100)


def test_a_close_filled_in_part_is_booked_once_and_its_rest_later(bus):
    trade(bus, "1", "BUY", 0.2, 500.0, **PERPETUAL)
    trade(bus, "2", "BUY", 0.1, 500.0, **PERPETUAL, product="NRML")
    where = {**PERPETUAL, "product": "NRML"}

    bus.publish(closing("3", **where))
    for _again in range(2):
        bus.publish(part_of("3", "SELL", 0.15, 510.0, of=0.3, **where))
    assert list(held().values()) == pytest.approx([0.05, 0.1])

    bus.publish(fill("3", "SELL", 0.3, 505.0, **where))
    assert list(held().values()) == [0.0, 0.0]
    booked = sum(leg["realized_pnl"] for leg in book.get_strategy_legs("live"))
    assert booked == pytest.approx(1.5)


def test_a_close_leaves_no_speck_of_a_fractional_position_to_end(bus):
    """0.1 and 0.2 add up to a little more than 0.3."""
    trade(bus, "1", "BUY", 0.1, 500.0, **PERPETUAL)
    trade(bus, "2", "BUY", 0.2, 500.0, **PERPETUAL)
    trade(bus, "3", "BUY", 0.05, 500.0, **PERPETUAL, product="NRML")
    where = {**PERPETUAL, "product": "NRML"}

    bus.publish(closing("4", **where))
    bus.publish(part_of("4", "SELL", 0.3, 510.0, of=0.35, **where))

    assert list(held().values()) == [0.0, 0.05]
    tag = book.get_order_tag("4", "live")
    assert tag is not None and list(tag.legs_at_close.values()) == [0.05]


def test_a_part_of_a_close_leaves_the_next_product_whole(bus):
    for number, (quantity, product) in enumerate([(0.7, "NRML"), (0.1, "MIS"), (0.05, "CNC")]):
        trade(bus, str(number), "BUY", quantity, 500.0, **PERPETUAL, product=product)
    where = {**PERPETUAL, "product": "NRML"}

    bus.publish(closing("8", **where))
    bus.publish(part_of("8", "SELL", 0.8, 510.0, of=0.85, **where))

    assert list(held().values()) == [0.0, 0.0, 0.05]


def test_shares_bought_and_sold_in_fractions_today_are_not_in_the_position(bus, monkeypatch):
    trade(bus, "1", "BUY", 0.1, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    for number, (action, quantity) in enumerate([("BUY", 0.1), ("BUY", 0.2), ("SELL", 0.3)], 2):
        trade(bus, str(number), action, quantity, 500.0, **DELIVERY)

    bus.publish(closing("8", **DELIVERY))

    tag = book.get_order_tag("8", "live")
    assert tag is not None and tag.legs_at_close == {}


def test_a_repeated_fill_that_differs_by_a_speck_is_no_new_part():
    assert book.new_part(0.3, 150.0, 0.1 + 0.2, 510.0) == (0.0, 510.0)


def test_a_leg_reset_since_was_another_holder_of_a_close_filled_in_part(bus):
    trade(bus, "1", "BUY", 0.2, 500.0, **PERPETUAL)
    trade(bus, "2", "BUY", 0.1, 500.0, **PERPETUAL, product="NRML")
    trade(bus, "3", "BUY", 0.3, 500.0, strategy="Breakout", **PERPETUAL)
    where = {**PERPETUAL, "product": "NRML"}
    bus.publish(closing("4", **where))

    assert book.reset_strategy(USER, "Breakout") == 1
    bus.publish(part_of("4", "SELL", 0.15, 510.0, of=0.6, **where))

    assert list(held().values()) == [0.2, 0.1]


def test_an_undecided_leg_beside_the_modes_own_is_no_one_holder(bus):
    """It may be the other mode's, and then was not in the position that was closed."""
    undecided_leg(0.2, days_ago=0, **PERPETUAL)
    trade(bus, "1", "BUY", 0.1, 500.0, **PERPETUAL, product="NRML")
    where = {**PERPETUAL, "product": "NRML"}

    bus.publish(closing("2", **where))
    bus.publish(part_of("2", "SELL", 0.25, 510.0, of=0.3, **where))

    assert held()["EMA Cross", "BTCUSDFUT", "NRML"] == 0.1


def test_a_part_is_not_booked_when_one_of_a_strategys_legs_is_not_known(bus):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    book.db_session.query(book.StrategyPosition).update(
        {"traded_on": None, "session_start_quantity": None}
    )
    book.db_session.commit()
    trade(bus, "2", "BUY", 5, 500.0, key="unknown", **DELIVERY)

    bus.publish(closing("3", **DELIVERY))
    bus.publish(part_of("3", "SELL", 4, 510.0, of=15, **DELIVERY))

    assert sorted(leg["quantity"] for leg in book.get_strategy_legs("live")) == [5.0, 10.0]


def test_a_live_crypto_close_leaves_what_an_older_sandbox_close_left_behind(bus):
    """2.0.4.4 booked the sandbox's Close as a trade without a product, so in no position."""
    undecided_leg(-3.0, **PERPETUAL, product="")
    trade(bus, "1", "BUY", 0.3, 500.0, **PERPETUAL)

    bus.publish(closing("2", **PERPETUAL, product="NRML"))
    bus.publish(part_of("2", "SELL", 0.1, 510.0, of=0.3, **PERPETUAL, product="NRML"))

    assert the_leg()["quantity"] == pytest.approx(0.2)


def test_a_sandbox_crypto_close_leaves_the_other_product_alone(bus):
    """The sandbox keeps a position for each product, on a crypto venue too."""
    trade(bus, "1", "BUY", 3, 500.0, mode="analyze", **PERPETUAL, product="MIS")
    trade(bus, "2", "BUY", 2, 500.0, mode="analyze", **PERPETUAL, product="NRML")
    sold = {**PERPETUAL, "product": "MIS"}

    assert book.record_closing_order("3", USER, "UI Exit Position", **sold, mode=book.SANDBOX)
    bus.publish(fill("3", "SELL", 3, 510.0, mode="analyze", **sold))

    assert held("sandbox") == {
        ("EMA Cross", "BTCUSDFUT", "MIS"): 0.0,
        ("EMA Cross", "BTCUSDFUT", "NRML"): 2.0,
    }


@pytest.mark.parametrize(
    ("settled", "left"), [("live", (0.0, 0.0, 11070.0)), ("sandbox", (100.0, 400.0, 70.0))]
)
def test_a_close_ends_an_undecided_leg_in_its_own_mode_only(bus, settled, left):
    undecided_leg(100.0, **CARRIED)

    bus.publish(closing("1", **CARRIED))
    bus.publish(fill("1", "SELL", 100, 510.0, **CARRIED))

    assert counted("live") == (0.0, 0.0, 11070.0)
    assert counted("sandbox") == (100.0, 400.0, 70.0)
    settle_undecided("EMA Cross", settled, USER)
    assert counted(settled) == left


def test_a_close_ends_an_undecided_leg_and_what_was_traded_since(bus):
    undecided_leg(100.0, **CARRIED)
    trade(bus, "1", "BUY", 100, 500.0, **CARRIED)

    bus.publish(closing("2", **CARRIED))
    bus.publish(fill("2", "SELL", 200, 510.0, **CARRIED))
    settle_undecided("EMA Cross", "sandbox", USER)

    # Live keeps the trades known to be its own, Sandbox the older position.
    assert counted("live") == (0.0, 0.0, 1000.0)
    assert counted("sandbox") == (100.0, 400.0, 70.0)


def test_a_close_ends_a_leg_the_book_recorded_no_owner_for(bus):
    """The book named no owner for API orders before it read one from the key."""
    undecided_leg(100.0, user="", **CARRIED)
    settle_undecided("EMA Cross", "live", None)

    bus.publish(closing("1", **CARRIED))
    bus.publish(fill("1", "SELL", 100, 510.0, **CARRIED))

    assert the_leg()["quantity"] == 0.0


def test_a_close_that_fills_before_its_event_ends_the_legs(bus):
    trade(bus, "1", "BUY", 100, 500.0)

    bus.publish(fill("2", "SELL", 100, 510.0))
    bus.publish(closing("2"))

    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (0.0, 1000.0)


@pytest.mark.parametrize("next_day", [False, True])
def test_a_close_leaves_a_fill_booked_after_it_was_recorded_whole(bus, monkeypatch, next_day):
    """An order that rested through the close may fill before the close does."""
    trade(bus, "1", "BUY", 40, 500.0, **CARRIED)
    bus.publish(
        OrderPlacedEvent(mode="live", strategy="Breakout", orderid="2", api_key=KEY, **CARRIED)
    )
    bus.publish(closing("3", **CARRIED))
    if next_day:
        on_the_next_day(monkeypatch)

    bus.publish(fill("2", "BUY", 100, 495.0, **CARRIED))
    bus.publish(fill("3", "SELL", 40, 500.0, **CARRIED))

    legs = {leg["strategy"]: leg for leg in book.get_strategy_legs("live")}
    assert {name: (leg["quantity"], leg["realized_pnl"]) for name, leg in legs.items()} == {
        "EMA Cross": (0.0, 0.0),
        "Breakout": (100.0, 0.0),
    }


def test_a_close_that_fills_before_its_event_ends_what_the_legs_hold_at_the_event(bus):
    """The fill names no contract to the book, so nothing is noted when it arrives."""
    trade(bus, "1", "BUY", 40, 500.0)
    bus.publish(fill("2", "SELL", 40, 510.0))
    trade(bus, "3", "BUY", 10, 505.0, strategy="Breakout")

    bus.publish(closing("2"))
    trade(bus, "4", "BUY", 25, 505.0, strategy="Breakout")
    bus.publish(fill("2", "SELL", 40, 510.0))

    assert held() == {("EMA Cross", "SBIN", "MIS"): 0.0, ("Breakout", "SBIN", "MIS"): 25.0}


def part_of(orderid, action, filled, price, *, of, status="partially filled", **where):
    return fill(orderid, action, filled, price, of=of, status=status, **where)


@pytest.mark.parametrize("event_first", [True, False])
def test_a_close_filled_in_part_books_that_part_of_the_only_leg(bus, event_first):
    trade(bus, "1", "BUY", 100, 500.0)
    part = part_of("2", "SELL", 60, 508.0, of=100)

    for event in (closing("2"), part) if event_first else (part, closing("2")):
        bus.publish(event)
    bus.publish(part)
    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (40.0, 480.0)

    bus.publish(fill("2", "SELL", 100, 510.0))
    bus.publish(part)
    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (0.0, 1000.0)


@pytest.mark.parametrize("status", ["cancelled", "complete"])
def test_a_close_after_one_that_filled_in_part_books_only_the_rest(bus, status):
    """Some brokers call an order complete once what is left of it was cancelled."""
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))
    bus.publish(part_of("2", "SELL", 60, 510.0, of=100))
    bus.publish(part_of("2", "SELL", 60, 510.0, of=100, status=status))
    assert the_leg()["quantity"] == 40.0

    bus.publish(closing("3"))
    bus.publish(fill("3", "SELL", 40, 400.0))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, -3400.0)


def test_a_close_filled_in_part_books_nothing_when_several_legs_were_in_it(bus):
    """Whose shares went is not known. The next close books what it sold itself."""
    trade(bus, "1", "BUY", 60, 500.0)
    trade(bus, "2", "BUY", 40, 500.0, strategy="Breakout")
    bus.publish(closing("3"))
    bus.publish(part_of("3", "SELL", 60, 510.0, of=100))
    bus.publish(part_of("3", "SELL", 60, 510.0, of=100, status="cancelled"))
    assert set(held().values()) == {60.0, 40.0}

    bus.publish(closing("4"))
    bus.publish(fill("4", "SELL", 40, 400.0))

    legs = {leg["strategy"]: leg for leg in book.get_strategy_legs("live")}
    assert {name: (leg["quantity"], leg["realized_pnl"]) for name, leg in legs.items()} == {
        "EMA Cross": (0.0, -2400.0),
        "Breakout": (0.0, -1600.0),
    }


def test_a_leg_whose_part_is_not_known_may_be_the_one_a_close_filled_in_part(bus):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    trade(bus, "2", "BUY", 10, 500.0, strategy="Breakout", **DELIVERY)
    book.db_session.query(book.StrategyPosition).filter_by(strategy="Breakout").update(
        {"session_start_quantity": None}
    )
    book.db_session.commit()

    bus.publish(closing("3", **DELIVERY))
    bus.publish(part_of("3", "SELL", 8, 510.0, of=20, **DELIVERY))

    assert set(held().values()) == {10.0}


@pytest.mark.parametrize(("settled", "left"), [("live", 40.0), ("sandbox", 100.0)])
def test_a_close_filled_in_part_books_that_part_of_an_undecided_leg(bus, settled, left):
    undecided_leg(100.0, days_ago=0)
    bus.publish(closing("1"))
    bus.publish(part_of("1", "SELL", 60, 510.0, of=100))
    assert (counted("live")[0], counted("sandbox")[0]) == (40.0, 100.0)

    settle_undecided("EMA Cross", settled, USER)

    assert held(settled) == {("EMA Cross", "SBIN", "MIS"): left}


def test_a_close_books_all_its_profit_on_an_undecided_leg_it_may_not_have_held(bus):
    """The undecided leg is the sandbox's, so the Live position was the ten bought since."""
    undecided_leg(100.0, days_ago=0)
    trade(bus, "1", "BUY", 10, 500.0)

    bus.publish(closing("2"))
    bus.publish(fill("2", "SELL", 10, 510.0))
    settle_undecided("EMA Cross", "sandbox", USER)

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 100.0)


def test_a_close_that_buys_books_no_part_of_a_leg_that_is_long(bus):
    """The position was short because of what was sold by hand."""
    trade(bus, "1", "BUY", 40, 500.0)
    bus.publish(closing("2"))

    bus.publish(part_of("2", "BUY", 30, 510.0, of=60))
    assert the_leg()["quantity"] == 40.0

    bus.publish(fill("2", "BUY", 60, 510.0))
    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 400.0)


def test_a_close_filled_in_part_buys_back_that_part_of_a_short_leg(bus):
    trade(bus, "1", "SELL", 100, 500.0)
    bus.publish(closing("2"))

    bus.publish(part_of("2", "BUY", 60, 490.0, of=100))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (-40.0, 600.0)


def test_a_part_without_a_price_does_not_move_the_price_of_the_rest(bus):
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))

    bus.publish(part_of("2", "SELL", 60, 0.0, of=100))
    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (40.0, 0.0)

    bus.publish(fill("2", "SELL", 100, 510.0))
    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 400.0)


def test_a_close_does_not_end_what_was_bought_after_its_part_filled(bus):
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))
    bus.publish(part_of("2", "SELL", 60, 500.0, of=100))
    trade(bus, "3", "BUY", 30, 500.0)

    bus.publish(fill("2", "SELL", 100, 500.0))

    assert the_leg()["quantity"] == 30.0


@pytest.mark.parametrize("status", ["rejected", "cancelled"])
def test_a_close_that_is_refused_or_cancelled_ends_nothing(bus, status):
    trade(bus, "1", "BUY", 100, 500.0)

    bus.publish(closing("2"))
    bus.publish(fill("2", "SELL", 0, 0.0, of=100, status=status))

    assert the_leg()["quantity"] == 100.0


def test_a_broker_message_about_one_fill_does_not_complete_a_close(bus):
    """IIFL Capital reports each fill as a complete order of that fill's size."""
    from broker.iiflcapital.streaming.iiflcapital_order_adapter import IiflCapitalOrderUpdateAdapter

    adapter = object.__new__(IiflCapitalOrderUpdateAdapter)
    message = {
        "brokerOrderId": "2",
        "exchange": "",
        "transactionType": "SELL",
        "filledQuantity": 60,
        "tradedPrice": 508.0,
    }
    (normalize,) = (
        method
        for name, method in inspect.getmembers(adapter, inspect.ismethod)
        if name.startswith("_normalize_trade")
    )
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))

    bus.publish(OrderUpdateEvent(mode="live", **normalize(message)))

    assert the_leg()["quantity"] == 40.0


def test_a_close_reported_again_does_not_end_the_next_position(bus):
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))
    bus.publish(fill("2", "SELL", 100, 510.0))
    trade(bus, "3", "BUY", 25, 520.0)

    bus.publish(fill("2", "SELL", 100, 510.0))
    bus.publish(closing("2"))

    assert (the_leg()["quantity"], the_leg()["average_price"]) == (25.0, 520.0)


def test_a_close_reported_again_does_not_end_what_an_earlier_order_bought_since(bus):
    """An order that rested through the close opens a position when it fills."""
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(
        OrderPlacedEvent(mode="live", strategy="EMA Cross", orderid="2", api_key=KEY, **SBIN)
    )
    bus.publish(closing("3"))
    bus.publish(fill("3", "SELL", 100, 510.0))
    bus.publish(fill("2", "BUY", 25, 490.0))

    bus.publish(fill("3", "SELL", 100, 510.0))

    assert (the_leg()["quantity"], the_leg()["average_price"]) == (25.0, 490.0)


def test_a_close_keeps_what_a_strategy_bought_after_it_was_sent(bus):
    """A close can rest at the broker while a strategy goes on trading."""
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))
    trade(bus, "3", "BUY", 50, 500.0)
    trade(bus, "4", "BUY", 20, 505.0, strategy="Breakout")

    bus.publish(fill("2", "SELL", 100, 510.0))

    assert held() == {("EMA Cross", "SBIN", "MIS"): 50.0, ("Breakout", "SBIN", "MIS"): 20.0}
    (ema,) = book.get_strategy_legs("live", strategy="EMA Cross")
    assert (ema["average_price"], ema["today_realized_pnl"]) == (500.0, 1000.0)


@pytest.mark.parametrize(("sold", "left"), [(100, 0.0), (150, -50.0)])
def test_a_close_leaves_a_leg_its_strategy_ended_or_turned_around_itself(bus, sold, left):
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))
    trade(bus, "3", "SELL", sold, 505.0)

    bus.publish(fill("2", "SELL", 100, 510.0))

    assert (the_leg()["quantity"], the_leg()["today_realized_pnl"]) == (left, 500.0)


@pytest.mark.parametrize(("side", "exit_side"), [("BUY", "SELL"), ("SELL", "BUY")])
def test_a_close_never_turns_a_leg_around(bus, side, exit_side):
    """An exit that filled before the close may be reported after it was recorded."""
    trade(bus, "1", side, 100, 500.0)
    bus.publish(closing("3"))
    trade(bus, "2", exit_side, 40, 500.0)

    bus.publish(fill("3", exit_side, 60, 500.0))

    assert the_leg()["quantity"] == 0.0


def test_a_close_with_no_price_ends_the_leg_and_books_no_profit(bus):
    """Tradejini reports a completed market order without its price."""
    trade(bus, "1", "BUY", 100, 500.0)
    bus.publish(closing("2"))

    bus.publish(fill("2", "SELL", 100, 0.0))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 0.0)


def test_closing_every_live_position_ends_nothing_because_no_order_is_named(bus):
    trade(bus, "1", "BUY", 100, 500.0)

    bus.publish(closing("", symbol="", exchange="", product=""))
    bus.publish(fill("2", "SELL", 100, 510.0))

    assert the_leg()["quantity"] == 100.0


def test_a_close_and_its_fill_arriving_together_end_the_leg(bus, monkeypatch):
    """The close is recorded between the look for it and the wait of its fill."""
    trade(bus, "1", "BUY", 100, 500.0)
    buffer_fill = book._buffer_fill
    recorder = threading.Thread(target=bus.publish, args=(closing("2"),))

    def record_the_close_first(*args, **kwargs):
        recorder.start()
        # Runs out only when the two are serialized, which is the point.
        recorder.join(0.5)
        buffer_fill(*args, **kwargs)

    monkeypatch.setattr(book, "_buffer_fill", record_the_close_first)
    bus.publish(fill("2", "SELL", 100, 510.0))
    recorder.join(30)

    assert not recorder.is_alive()
    assert the_leg()["quantity"] == 0.0


# Delivery shares, which are holdings from the next session on.


@pytest.mark.parametrize(
    ("today", "closed", "left"),
    [
        ([], ("SELL", 5), (10.0, 500.0, 0.0)),
        ([("BUY", 10)], ("SELL", 10), (10.0, 510.0, 200.0)),
        ([("SELL", 4)], ("BUY", 4), (10.0, 512.0, 80.0)),
        ([("SELL", 10)], ("BUY", 10), (10.0, 530.0, 200.0)),
        ([("SELL", 15)], ("BUY", 15), (10.0, 530.0, 150.0)),
    ],
)
def test_a_close_ends_todays_part_of_a_delivery_leg_and_keeps_its_holdings(
    bus, monkeypatch, today, closed, left
):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    for number, (action, quantity) in enumerate(today, start=2):
        trade(bus, str(number), action, quantity, 520.0, **DELIVERY)

    side, size = closed
    bus.publish(closing("8", **DELIVERY))
    bus.publish(fill("8", side, size, 530.0, **DELIVERY))

    leg = the_leg()
    assert (leg["quantity"], leg["average_price"], leg["realized_pnl"]) == left


@pytest.mark.parametrize(
    ("expiry", "filled_at"), [("03:00", "2026-12-29 09:15"), ("15:00", "2026-12-28 15:10")]
)
def test_a_close_that_waits_ends_the_shares_that_were_in_the_position(
    bus, monkeypatch, expiry, filled_at
):
    """Overnight they become holdings, which the waiting order then sells."""
    monkeypatch.setenv("SESSION_EXPIRY_TIME", expiry)
    at(monkeypatch, "2026-12-25 11:00")
    trade(bus, "1", "BUY", 5, 500.0, **DELIVERY)
    at(monkeypatch, "2026-12-28 11:00")
    trade(bus, "2", "BUY", 10, 500.0, **DELIVERY)
    bus.publish(closing("3", **DELIVERY))

    at(monkeypatch, filled_at)
    bus.publish(fill("3", "SELL", 10, 510.0, **DELIVERY))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (5.0, 100.0)


def test_todays_shares_are_in_the_position_after_a_session_expires_at_noon(bus, monkeypatch):
    monkeypatch.setenv("SESSION_EXPIRY_TIME", "12:00")
    at(monkeypatch, "2026-12-28 11:00")
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    at(monkeypatch, "2026-12-28 12:01")
    trade(bus, "2", "BUY", 5, 500.0, **DELIVERY)

    bus.publish(closing("3", **DELIVERY))
    bus.publish(fill("3", "SELL", 15, 510.0, **DELIVERY))

    assert the_leg()["quantity"] == 0.0


def test_a_close_ends_what_was_bought_by_hand_and_not_a_strategys_holdings(bus, monkeypatch):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    trade(bus, "2", "BUY", 5, 520.0, strategy="chart-trading", **DELIVERY)

    bus.publish(closing("3", **DELIVERY))
    bus.publish(fill("3", "SELL", 5, 530.0, **DELIVERY))

    legs = {leg["strategy"]: leg for leg in book.get_strategy_legs("live")}
    assert {name: (leg["quantity"], leg["realized_pnl"]) for name, leg in legs.items()} == {
        "EMA Cross": (10.0, 0.0),
        "chart-trading": (0.0, 50.0),
    }


@pytest.mark.parametrize(
    ("today", "closed", "since", "left"),
    [
        ([("BUY", 10)], ("SELL", 10), ("BUY", 3), 13.0),
        ([("BUY", 10)], ("SELL", 10), ("SELL", 4), 6.0),
        ([("BUY", 10)], ("SELL", 10), ("SELL", 10), 0.0),
        ([("SELL", 10)], ("BUY", 10), ("BUY", 10), 10.0),
        ([], ("SELL", 5), ("SELL", 10), 0.0),
    ],
)
def test_a_close_never_leaves_a_delivery_leg_more_than_its_strategy_holds(
    bus, monkeypatch, today, closed, since, left
):
    """The strategy trades between the close and its fill, out of its holdings if it must."""
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    for number, (action, quantity) in enumerate(today, start=2):
        trade(bus, str(number), action, quantity, 520.0, **DELIVERY)

    bus.publish(closing("8", **DELIVERY))
    action, quantity = since
    trade(bus, "9", action, quantity, 525.0, **DELIVERY)
    side, size = closed
    bus.publish(fill("8", side, size, 530.0, **DELIVERY))

    assert the_leg()["quantity"] == left


def test_shares_bought_back_at_an_unknown_price_are_not_booked_as_free(bus, monkeypatch):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    trade(bus, "2", "SELL", 10, 520.0, **DELIVERY)

    bus.publish(closing("3", **DELIVERY))
    bus.publish(fill("3", "BUY", 10, 0.0, **DELIVERY))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 200.0)


@pytest.mark.parametrize(
    "where", [CARRIED, {"symbol": "BTCINR", "exchange": "CRYPTO", "product": "CNC"}]
)
def test_a_close_ends_a_carried_leg_and_crypto_spot_whole(bus, monkeypatch, where):
    trade(bus, "1", "BUY", 10, 500.0, **where)
    on_the_next_day(monkeypatch)

    bus.publish(closing("2", **where))
    bus.publish(fill("2", "SELL", 10, 530.0, **where))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (0.0, 300.0)


def test_a_close_ends_nothing_of_a_delivery_leg_traded_on_the_day_of_the_upgrade(bus):
    """The older version did not keep how many of the shares were holdings."""
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    book.db_session.query(book.StrategyPosition).update({"session_start_quantity": None})
    book.db_session.commit()
    book.db_session.remove()
    trade(bus, "2", "BUY", 5, 520.0, **DELIVERY)

    bus.publish(closing("3", **DELIVERY))
    bus.publish(fill("3", "SELL", 15, 530.0, **DELIVERY))

    assert (the_leg()["quantity"], the_leg()["realized_pnl"]) == (15.0, 0.0)


@pytest.mark.parametrize(
    ("today", "closed", "left"),
    [
        ([], ("SELL", 5), (100.0, 400.0, 70.0)),
        ([("BUY", 100)], ("SELL", 100), (100.0, 450.0, 6070.0)),
        ([("SELL", 100)], ("BUY", 100), (100.0, 510.0, 10070.0)),
    ],
)
def test_a_close_keeps_the_holdings_of_an_undecided_delivery_leg(bus, today, closed, left):
    undecided_leg(100.0, **DELIVERY)
    for number, (action, quantity) in enumerate(today, start=1):
        trade(bus, str(number), action, quantity, 500.0, **DELIVERY)

    side, size = closed
    bus.publish(closing("8", **DELIVERY))
    bus.publish(fill("8", side, size, 510.0, **DELIVERY))

    assert counted("live") == left
    assert counted("sandbox") == (100.0, 400.0, 70.0)
    settle_undecided("EMA Cross", "live", USER)
    assert counted("live") == left

    # The settled leg still knows which of its shares are holdings.
    trade(bus, "9", "BUY", 7, 510.0, **DELIVERY)
    bus.publish(closing("10", **DELIVERY))
    bus.publish(fill("10", "SELL", 7, 510.0, **DELIVERY))
    assert the_leg()["quantity"] == 100.0


# The screens and the sandbox, through their own code.


class Broker:
    """A broker module that accepts the close and gives it an id."""

    @staticmethod
    def place_smartorder_api(order, _token):
        assert (order["quantity"], order["position_size"]) == ("0", "0")
        return None, {"message": "placed"}, "2"


def press_close(monkeypatch, *, sandbox=False, product="CNC"):
    monkeypatch.setattr(orders_views, "get_auth_token", lambda _user: "token")
    monkeypatch.setattr(orders_views, "get_analyze_mode", lambda: sandbox)
    monkeypatch.setattr(orders_views, "get_api_key_for_tradingview", lambda _user: KEY)
    monkeypatch.setattr(
        orders_views,
        "dynamic_import",
        lambda *_: {"place_smartorder_api": Broker.place_smartorder_api},
    )
    app = Flask(__name__)
    app.secret_key = "test-only"
    contract = {"symbol": "RELIANCE", "exchange": "NSE", "product": product}
    with app.test_request_context(json=contract, method="POST"):
        session["user"], session["broker"] = USER, "any"
        return app.make_response(inspect.unwrap(orders_views.close_position)())


def test_close_on_the_positions_page_ends_the_leg_in_live(bus, monkeypatch):
    monkeypatch.setattr(event_bus, "bus", bus)
    reliance = {"symbol": "RELIANCE", "exchange": "NSE", "product": "CNC"}
    trade(bus, "1", "BUY", 100, 500.0, **reliance)

    assert press_close(monkeypatch).status_code == 200
    bus.publish(fill("2", "SELL", 100, 510.0, **reliance))

    assert held() == {("EMA Cross", "RELIANCE", "CNC"): 0.0}


@pytest.fixture
def sandbox(bus, monkeypatch):
    """The sandbox's own engine, holding 10 RELIANCE that a strategy bought at 2500."""
    import services.place_smart_order_service as smart_orders
    from sandbox.execution_engine import ExecutionEngine

    prepare_databases()
    reset_user(USER)
    price = {"now": 2500.0}
    monkeypatch.setattr(ExecutionEngine, "_fetch_quote", lambda *_: quote(price["now"]))
    monkeypatch.setattr(event_bus, "bus", bus)
    monkeypatch.setattr(smart_orders, "bus", bus)
    monkeypatch.setattr(smart_orders, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(smart_orders, "get_auth_token_broker", lambda _key: ("token", "any"))
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)

    sandbox_order(bus, "BUY", 10)
    assert held("sandbox") == {("EMA Cross", "RELIANCE", "CNC"): 10.0}
    price["now"] = 2510.0
    yield
    release_sessions()


def sandbox_order(bus, action, quantity, strategy="EMA Cross"):
    from sandbox.order_manager import OrderManager

    ok, answer, _status = OrderManager(USER).place_order(
        {
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "action": action,
            "quantity": quantity,
            "price_type": "MARKET",
            "product": "CNC",
            "strategy": strategy,
        }
    )
    assert ok, answer
    bus.publish(
        OrderPlacedEvent(
            mode="analyze",
            strategy=strategy,
            symbol="RELIANCE",
            exchange="NSE",
            product="CNC",
            orderid=answer["orderid"],
            api_key=KEY,
        )
    )


def on_the_day_the_shares_are_holdings(monkeypatch):
    from database.sandbox_db import SandboxPositions, db_session
    from sandbox.holdings_manager import HoldingsManager

    db_session.query(SandboxPositions).filter_by(user_id=USER).update(
        {"created_at": datetime.now() - timedelta(days=2)}
    )
    db_session.commit()
    settled, message = HoldingsManager(USER).process_t1_settlement()
    assert settled, message
    on_the_next_day(monkeypatch)


def test_close_on_the_positions_page_ends_the_leg_in_the_sandbox(sandbox, monkeypatch):
    from services import order_router_service

    monkeypatch.setattr(order_router_service, "hold_for_approval", lambda *_: None)

    assert press_close(monkeypatch, sandbox=True).status_code == 200

    assert held("sandbox") == {("EMA Cross", "RELIANCE", "CNC"): 0.0}
    assert the_leg("sandbox")["today_realized_pnl"] == 100.0


def test_closing_every_sandbox_position_ends_the_leg(sandbox):
    ok, answer, _status = sandbox_service.sandbox_close_position({}, KEY, {})

    assert ok and answer["closed_positions"] == 1
    assert held("sandbox") == {("EMA Cross", "RELIANCE", "CNC"): 0.0}
    assert the_leg("sandbox")["today_realized_pnl"] == 100.0


@pytest.mark.parametrize(
    ("today", "expected"), [([], []), ([("BUY", 7)], [7.0]), ([("SELL", 10)], [-10.0])]
)
def test_the_next_days_delivery_position_is_what_the_strategy_traded_that_day(
    bus, sandbox, monkeypatch, today, expected
):
    from sandbox.position_manager import PositionManager

    on_the_day_the_shares_are_holdings(monkeypatch)
    for action, quantity in today:
        sandbox_order(bus, action, quantity)

    ok, answer, _status = PositionManager(USER).get_open_positions(update_mtm=False)

    assert ok and [float(row["quantity"]) for row in answer["data"]] == expected
    legs = strategy_positions(USER, "sandbox", None)["legs"]
    assert [leg["quantity"] for leg in legs] == expected


def test_closing_the_next_days_sandbox_position_keeps_the_holdings(bus, sandbox, monkeypatch):
    from database.sandbox_db import SandboxHoldings

    on_the_day_the_shares_are_holdings(monkeypatch)
    sandbox_order(bus, "BUY", 7, strategy="chart-trading")

    ok, answer, _status = sandbox_service.sandbox_close_position({}, KEY, {})

    assert ok and answer["closed_positions"] == 1
    (holding,) = SandboxHoldings.query.filter_by(user_id=USER)
    assert float(holding.quantity) == 10.0
    assert held("sandbox") == {
        ("EMA Cross", "RELIANCE", "CNC"): 10.0,
        ("chart-trading", "RELIANCE", "CNC"): 0.0,
    }


def test_a_sandbox_order_that_borrows_the_name_of_the_square_off_ends_nothing(bus, sandbox):
    sandbox_order(bus, "SELL", 1, strategy="AUTO_SQUARE_OFF")

    assert held("sandbox", strategy="EMA Cross") == {("EMA Cross", "RELIANCE", "CNC"): 10.0}


def test_an_api_order_that_borrows_the_name_of_a_close_ends_nothing(bus):
    trade(bus, "1", "BUY", 100, 500.0, mode="analyze")
    order = {"quantity": "10", "position_size": "0", "product": "MIS"}

    bus.publish(
        OrderPlacedEvent(
            mode="analyze",
            strategy="UI Exit Position",
            orderid="2",
            request_data=order,
            api_key=KEY,
            **SBIN,
        )
    )
    bus.publish(fill("2", "SELL", 10, 510.0, mode="analyze"))

    assert held("sandbox")["EMA Cross", "SBIN", "MIS"] == 100.0


# A book from before, and going back to 2.0.4.4.


def columns_of(table):
    with book.engine.connect() as conn:
        return {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}


def test_a_book_from_before_gains_its_columns_and_keeps_its_rows(bus):
    trade(bus, "1", "BUY", 100, 500.0)
    added = {
        "strategy_order_tags": {"closes_position", "legs_at_close"},
        "strategy_pending_fills": {"completes_order"},
        "strategy_positions": {"traded_on", "session_start_quantity"},
        "strategy_carried_legs": {"traded_on", "session_start_quantity"},
    }
    with book.engine.begin() as conn:
        for table, names in added.items():
            for name in names & columns_of(table):
                conn.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {name}")

    book.init_strategy_book_db()
    book.init_strategy_book_db()

    assert all(names <= columns_of(table) for table, names in added.items())
    bus.publish(closing("2"))
    bus.publish(fill("2", "SELL", 100, 510.0))
    assert the_leg()["quantity"] == 0.0


def booked_by_2044(orderid, *, quantity, **where):
    """After a downgrade: 2.0.4.4 moves the day on, and keeps neither the start nor the mode."""
    book.db_session.add(
        book.StrategyOrderTag(
            orderid=orderid,
            user_id=USER,
            strategy="EMA Cross",
            mode=book.UNDECIDED,
            applied_quantity=5.0,
            **{**SBIN, **where},
        )
    )
    book.db_session.query(book.StrategyPosition).update(
        {"quantity": quantity, "trade_date": book._session_date()}
    )
    book.db_session.commit()


def test_a_close_ends_nothing_of_a_delivery_leg_that_2044_booked_into(bus, monkeypatch):
    trade(bus, "1", "BUY", 10, 500.0, **DELIVERY)
    on_the_next_day(monkeypatch)
    booked_by_2044("2", quantity=15.0, **DELIVERY)

    book.init_strategy_book_db()
    settle_undecided("EMA Cross", "live", USER)
    bus.publish(closing("3", **DELIVERY))
    bus.publish(fill("3", "SELL", 5, 530.0, **DELIVERY))

    assert the_leg()["quantity"] == 15.0


def test_an_intraday_leg_that_2044_booked_into_today_is_open(bus, monkeypatch):
    at(monkeypatch, "2026-12-24 11:00")
    trade(bus, "1", "BUY", 10, 500.0)
    on_the_next_day(monkeypatch)
    booked_by_2044("2", quantity=5.0)

    book.init_strategy_book_db()

    assert counted("live")[0] == 5.0


def test_the_older_version_can_still_write_to_the_book(bus):
    """2.0.4.4 names none of the new columns, so each has a default in the database."""
    with book.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO strategy_order_tags (orderid, user_id, strategy, symbol, exchange, "
                "product, applied_quantity, applied_notional, created_at) "
                "VALUES ('9', :user, 'EMA Cross', 'SBIN', 'NSE', 'MIS', 0, 0, :now)"
            ),
            {"user": USER, "now": datetime.now()},
        )
        conn.execute(
            text(
                "INSERT INTO strategy_pending_fills "
                "(orderid, filled_quantity, average_price, action, created_at) "
                "VALUES ('8', 10, 500, 'BUY', :now)"
            ),
            {"now": datetime.now()},
        )

    tag = book.db_session.query(book.StrategyOrderTag).filter_by(orderid="9").one()
    waiting = book.db_session.query(book.StrategyPendingFill).filter_by(orderid="8").one()
    assert not tag.closes_position
    assert not waiting.completes_order
