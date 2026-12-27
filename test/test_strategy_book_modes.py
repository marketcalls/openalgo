"""The strategy book keeps Live and Sandbox apart, and each reader reads its own mode.

A strategy tried in Sandbox and then run Live under the same name places orders
in both. The figures of one must never reach a reader of the other: a Flow exit
trigger acts on them with real money.
"""

from __future__ import annotations

import inspect
from datetime import date, timedelta
from typing import Any, cast

import pytest
from flask import Flask, session
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool
from test_gthread_sandbox_support import prepare_databases, reset_user

import blueprints.sandbox as sandbox_views
import database.auth_db as auth_db
import database.strategy_book_db as book
import subscribers.strategy_book_subscriber as subscriber
from events import MultiOrderCompletedEvent, OrderPlacedEvent, OrderUpdateEvent
from services import openscript_books
from services.flow_executor_service import NodeExecutor, WorkflowContext
from services.strategy_pnl_service import get_strategy_pnl

USER = "book-user"
KEY = "book-user-api-key"
LEG: dict[str, Any] = {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"}


@pytest.fixture
def own_book(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", session)
    monkeypatch.setattr(book, "_initialized", False)
    monkeypatch.setattr(auth_db, "verify_api_key", lambda key: USER if key == KEY else None)
    book.init_strategy_book_db()
    yield engine
    session.remove()
    engine.dispose()


def trade(mode, orderid, action, quantity, price, strategy="Breakout"):
    """One filled order, as the two events the platform publishes for it."""
    subscriber.on_order_placed(
        OrderPlacedEvent(
            mode=mode, strategy=strategy, action=action, orderid=orderid, api_key=KEY, **LEG
        )
    )
    subscriber.on_order_update(
        OrderUpdateEvent(
            mode=mode,
            action=action,
            quantity=quantity,
            orderid=orderid,
            order_status="complete",
            filled_quantity=quantity,
            average_price=price,
            **LEG,
        )
    )


class Account:
    """A Flow client whose position book answers from one side of the platform."""

    def __init__(self, mode, *rows):
        self.answer = {"status": "success", "data": list(rows)}
        if mode == "analyze":
            self.answer["mode"] = "analyze"

    def positionbook(self):
        return self.answer


def position(quantity, ltp):
    return {**LEG, "quantity": quantity, "ltp": ltp}


def test_a_sandbox_fill_never_reaches_a_live_reader(own_book):
    trade("analyze", "26122700000001", "BUY", 100, 500.0)
    trade("live", "261227000000001", "BUY", 10, 600.0)

    live = get_strategy_pnl(Account("live", position(10, 610.0)), strategy="Breakout")

    assert (live["open_quantity"], live["legs"][0]["average_price"]) == (10.0, 600.0)
    assert live["total"] == 100.0


def test_each_reader_reads_only_its_own_mode(own_book):
    trade("analyze", "26122700000001", "BUY", 100, 500.0)
    trade("live", "261227000000001", "BUY", 10, 600.0)

    sandbox = get_strategy_pnl(Account("analyze", position(100, 490.0)), strategy="Breakout")

    assert (sandbox["mode"], sandbox["open_quantity"], sandbox["total"]) == (
        "sandbox",
        100.0,
        -1000.0,
    )


def test_a_flow_node_follows_the_platform_when_it_is_switched_with_a_position_open(own_book):
    """Flow sends its orders to the mode the platform is in, so it reads that one."""
    trade("live", "261227000000001", "BUY", 10, 600.0)

    def open_quantity(mode, *rows):
        account = cast(Any, Account(mode, *rows))
        executor = NodeExecutor(account, WorkflowContext(), [], "Breakout")
        return executor.execute_strategy_pnl({})["open_quantity"]

    assert open_quantity("live", position(10, 610.0)) == 10.0
    assert open_quantity("analyze") == 0.0
    assert open_quantity("live", position(10, 610.0)) == 10.0


def test_the_sandbox_position_book_names_its_mode():
    """The reader takes the mode from this answer, so the marker must not go away."""
    from sandbox.position_manager import PositionManager

    prepare_databases()
    ok, answer, _status = PositionManager("strategy_book_modes").get_open_positions(
        update_mtm=False
    )

    assert ok and answer["mode"] == "analyze"


def test_an_openscript_deployment_reads_the_mode_of_its_run(own_book, monkeypatch):
    trade("analyze", "26122700000001", "BUY", 100, 500.0, strategy="openscript_probe")
    trade("live", "261227000000001", "BUY", 10, 600.0, strategy="openscript_probe")
    rows = {"sandbox": [position(100, 490.0)], "live": [position(10, 610.0)]}

    def fetch(kind, mode, _api_key):
        if kind == "orderbook":
            return True, {"data": {"orders": [{**LEG, "strategy": "openscript_probe"}]}}
        return True, {"data": rows[mode]}

    monkeypatch.setattr(openscript_books, "_fetch", fetch)
    monkeypatch.setattr(openscript_books, "tag_for", lambda name: name)

    assert openscript_books.positions("openscript_probe", KEY, "live")["total_pnl"] == 100.0
    assert openscript_books.positions("openscript_probe", KEY, "sandbox")["total_pnl"] == -1000.0


def test_a_sandbox_and_a_broker_order_with_one_id_are_two_orders(own_book):
    """A Noren broker numbers its orders the way the sandbox does."""
    trade("analyze", "26122700329676", "BUY", 100, 500.0)
    trade("live", "26122700329676", "SELL", 10, 600.0)

    assert [leg["quantity"] for leg in book.get_strategy_legs("live")] == [-10.0]
    assert [leg["quantity"] for leg in book.get_strategy_legs("sandbox")] == [100.0]


def test_a_fill_waiting_for_its_tag_is_not_taken_by_the_other_mode(own_book):
    book.apply_fill("26122700329676", 100, 500.0, "BUY", mode="sandbox")

    book.record_order_tag("26122700329676", USER, "Breakout", "SBIN", "NSE", "MIS", mode="live")
    assert book.get_strategy_legs("live") == []

    book.record_order_tag("26122700329676", USER, "Breakout", "SBIN", "NSE", "MIS", mode="sandbox")
    assert [leg["quantity"] for leg in book.get_strategy_legs("sandbox")] == [100.0]


def test_an_event_in_an_unknown_mode_is_refused_and_not_booked_as_live(own_book):
    with pytest.raises(ValueError, match="demo"):
        trade("demo", "1", "BUY", 1, 1.0)

    assert book.get_order_tag("1", "live") is None


def test_each_leg_of_a_multi_leg_order_is_booked_in_the_mode_it_was_sent_in(own_book):
    """The event's own mode is read after the last leg, when it may have changed."""
    subscriber.on_batch_completed(
        MultiOrderCompletedEvent(
            mode="analyze",
            strategy="Breakout",
            api_key=KEY,
            results=[{**LEG, "orderid": "L1", "mode": "live"}, {**LEG, "orderid": "L2"}],
        )
    )

    assert book.get_order_tag("L1", "live") is not None
    assert book.get_order_tag("L1", "sandbox") is None
    assert book.get_order_tag("L2", "sandbox") is not None


# A leg from before the modes were kept apart, that could be either.


def undecided(product="NRML", exchange="NFO", quantity=50.0, days_ago=3, today_realized=0.0):
    traded = date.fromisoformat(book._session_date()) - timedelta(days=days_ago)
    book.db_session.add(
        book.StrategyPosition(
            user_id=USER,
            strategy="Breakout",
            symbol="SBIN",
            exchange=exchange,
            product=product,
            mode=book.UNDECIDED,
            quantity=quantity,
            average_price=100.0,
            realized_pnl=2000.0,
            today_realized_pnl=today_realized,
            trade_date=traded.isoformat(),
        )
    )
    book.db_session.commit()
    book.db_session.remove()
    return {"symbol": "SBIN", "exchange": exchange, "product": product, "ltp": 110.0}


def breakout(mode, *rows):
    return get_strategy_pnl(Account(mode, *rows), strategy="Breakout")


@pytest.mark.parametrize("mode", ["live", "analyze"])
def test_no_figure_is_given_while_an_undecided_leg_may_be_the_open_position(own_book, mode):
    row = undecided()

    answer = breakout(mode, {**row, "quantity": 50})

    assert answer["status"] == "error"
    assert "total" not in answer
    assert "Breakout traded SBIN before" in answer["message"]


def test_an_undecided_leg_the_account_does_not_hold_is_left_out_and_counted(own_book):
    row = undecided()

    answer = breakout("live", {**row, "quantity": 0})

    assert answer["status"] == "success"
    assert (answer["total"], answer["open_quantity"], answer["undecided_legs"]) == (0.0, 0.0, 1)


def test_an_undecided_leg_traded_again_since_still_refuses_once_the_account_is_flat(own_book):
    """Closing it books a sale with nothing to close, which reads as a short position."""
    row = undecided(product="MIS", exchange="NSE", days_ago=0)
    trade("live", "261227000000001", "SELL", 50, 110.0)

    assert breakout("live", {**row, "quantity": 0})["status"] == "error"


@pytest.mark.parametrize(
    ("exchange", "days_ago", "status"),
    [("NSE", 1, "success"), ("NSE", 0, "error"), ("CRYPTO", 1, "error")],
)
def test_an_intraday_leg_is_only_open_on_its_own_day_except_on_a_crypto_venue(
    own_book, exchange, days_ago, status
):
    row = undecided(product="MIS", exchange=exchange, days_ago=days_ago)

    assert breakout("live", {**row, "quantity": 50})["status"] == status


def test_an_undecided_leg_that_realized_today_refuses_the_figure(own_book):
    undecided(quantity=0.0, days_ago=0, today_realized=-900.0)

    assert breakout("live")["status"] == "error"


def test_settling_an_undecided_leg_gives_it_to_the_mode_named(own_book):
    row = undecided()

    assert book.settle_undecided("Breakout", "live", USER) == 1

    answer = breakout("live", {**row, "quantity": 50})
    assert (answer["realized"], answer["unrealized"]) == (2000.0, 500.0)
    assert book.get_strategy_legs("sandbox") == []


def test_settling_nets_a_leg_with_what_was_traded_since(own_book):
    undecided(product="MIS", exchange="NSE", days_ago=0)
    trade("live", "261227000000001", "SELL", 50, 110.0)

    assert book.settle_undecided("Breakout", "live", USER) == 1

    (leg,) = book.get_strategy_legs("live")
    assert (leg["quantity"], leg["average_price"]) == (0.0, 0.0)
    assert (leg["realized_pnl"], leg["today_realized_pnl"]) == (2500.0, 500.0)
    assert book.get_undecided_legs() == []


def test_a_fill_decides_the_mode_of_an_undecided_order(own_book):
    book.db_session.add(
        book.StrategyOrderTag(
            orderid="26122700329676", mode=book.UNDECIDED, user_id=USER, strategy="Breakout", **LEG
        )
    )
    book.db_session.commit()

    book.apply_fill("26122700329676", 10, 600.0, "BUY", mode="live")

    assert [leg["quantity"] for leg in book.get_strategy_legs("live")] == [10.0]
    tag = book.get_order_tag("26122700329676", "live")
    assert tag is not None and tag.mode == "live"


# What a page showing both modes reads.


def test_the_open_book_holds_one_users_open_legs_and_unfilled_orders_in_one_mode(own_book):
    trade("live", "1", "BUY", 10, 600.0)
    trade("live", "2", "BUY", 5, 10.0, strategy="Closed")
    trade("live", "3", "SELL", 5, 11.0, strategy="Closed")
    trade("analyze", "4", "BUY", 100, 500.0)
    resting: tuple[tuple[str, str, book.BookMode], ...] = (
        ("5", USER, "live"),
        ("6", USER, "sandbox"),
        ("7", "else", "live"),
    )
    for orderid, user, mode in resting:
        book.record_order_tag(orderid, user, "Breakout", "SBIN", "NSE", "MIS", mode=mode)
    undecided()

    held = book.get_open_book(USER, "live")

    assert [(leg["strategy"], leg["quantity"]) for leg in held["legs"]] == [
        ("Breakout", 10.0),
        ("Closed", 0.0),
    ]
    assert [order["orderid"] for order in held["unfilled_orders"]] == ["5"]
    assert [leg["quantity"] for leg in held["undecided_legs"]] == [50.0]


def test_an_open_book_that_cannot_be_read_is_not_an_empty_one(own_book, monkeypatch):
    monkeypatch.setattr(book, "_initialized", False)

    with pytest.raises(book.StrategyBookUnavailable):
        book.get_open_book(USER, "live")


# Resetting the sandbox.


def test_resetting_the_sandbox_clears_its_part_of_the_book_only(own_book):
    trade("analyze", "26122700000001", "BUY", 100, 500.0)
    trade("analyze", "26122700000002", "SELL", 100, 450.0)
    trade("live", "261227000000001", "BUY", 10, 600.0)
    assert breakout("analyze")["today_total"] == -5000.0

    assert book.clear_sandbox_book(USER, orders_deleted=True) == 1

    assert breakout("analyze")["today_total"] == 0.0
    assert breakout("live", position(10, 610.0))["total"] == 100.0
    assert book.get_order_tag("26122700000001", "sandbox") is None
    assert book.get_order_tag("261227000000001", "live") is not None


def test_a_reset_that_keeps_the_orders_still_books_the_one_left_resting(own_book):
    trade("analyze", "26122700000001", "BUY", 100, 500.0)
    book.record_order_tag("26122700000002", USER, "Breakout", "SBIN", "NSE", "MIS", mode="sandbox")

    book.clear_sandbox_book(USER, orders_deleted=False)
    book.apply_fill("26122700000001", 100, 500.0, "BUY", mode="sandbox")
    book.apply_fill("26122700000002", 7, 400.0, "BUY", mode="sandbox")

    assert [leg["quantity"] for leg in book.get_strategy_legs("sandbox")] == [7.0]


def press_reset(monkeypatch):
    """The reset on the sandbox page, without writing its settings."""
    monkeypatch.setattr(sandbox_views, "set_config", lambda *_: True)
    app = Flask(__name__)
    app.secret_key = "test-only"
    with app.test_request_context(json={}, method="POST"):
        session["user"] = USER
        return app.make_response(inspect.unwrap(sandbox_views.reset_config)())


def test_the_reset_on_the_sandbox_page_clears_the_sandbox_legs(own_book, monkeypatch):
    prepare_databases()
    trade("analyze", "26122700000001", "BUY", 100, 500.0)

    assert press_reset(monkeypatch).status_code == 200
    assert book.get_strategy_legs("sandbox") == []


def test_a_reset_that_fails_keeps_the_book_with_the_positions(own_book, monkeypatch):
    def locked(*_):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(sandbox_views, "_wipe_sandbox_account", locked)
    trade("analyze", "26122700000001", "BUY", 100, 500.0)

    assert press_reset(monkeypatch).status_code == 500
    assert [leg["quantity"] for leg in book.get_strategy_legs("sandbox")] == [100.0]


def test_the_weekly_funds_reset_clears_the_sandbox_legs(own_book):
    from sandbox.fund_manager import FundManager

    prepare_databases()
    reset_user(USER)
    trade("analyze", "26122700000001", "BUY", 100, 500.0)
    trade("live", "261227000000001", "BUY", 10, 600.0)
    funds = FundManager(USER)
    funds._reset_funds(funds._ensure_funds_initialized())

    assert book.get_strategy_legs("sandbox") == []
    assert [leg["quantity"] for leg in book.get_strategy_legs("live")] == [10.0]
