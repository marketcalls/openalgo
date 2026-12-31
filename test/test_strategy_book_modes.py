"""The strategy book keeps Live and Sandbox apart, and each reader reads its own mode.

A strategy tried in Sandbox and then run Live under the same name places orders
in both. The figures of one must never reach a reader of the other: a Flow exit
trigger acts on them with real money.
"""

from __future__ import annotations

import inspect
import random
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
import database.strategy_book_undecided as undecided_legs
import subscribers.strategy_book_subscriber as subscriber
from database.strategy_book_undecided import settle_undecided
from events import (
    GTTTriggeredEvent,
    MultiOrderCompletedEvent,
    OrderPlacedEvent,
    OrderUpdateEvent,
)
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


def trade(mode, orderid, action, quantity, price, strategy="Breakout", **leg):
    """One filled order, as the two events the platform publishes for it."""
    contract = {**LEG, **leg}
    subscriber.on_order_placed(
        OrderPlacedEvent(
            mode=mode, strategy=strategy, action=action, orderid=orderid, api_key=KEY, **contract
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
            **contract,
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


def position(quantity, ltp, **leg):
    return {**LEG, **leg, "quantity": quantity, "ltp": ltp}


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


# An order that names no strategy is OpenAlgo's own, not a trade made elsewhere.


@pytest.mark.parametrize("mode", ["live", "analyze"])
@pytest.mark.parametrize("nameless", ["", "  ", None])
def test_an_order_without_a_strategy_is_booked_as_openalgos(own_book, mode, nameless):
    trade(mode, "1", "BUY", 10, 100.0, strategy=nameless)

    (leg,) = book.get_strategy_legs(BOOK_MODE[mode])
    assert (leg["strategy"], leg["quantity"], leg["average_price"]) == (
        book.NO_STRATEGY,
        10.0,
        100.0,
    )


def test_the_legs_of_a_multi_leg_order_without_a_strategy_are_openalgos(own_book):
    subscriber.on_batch_completed(
        MultiOrderCompletedEvent(mode="live", api_key=KEY, results=[{**LEG, "orderid": "L1"}])
    )

    tag = book.get_order_tag("L1", "live")
    assert tag is not None
    assert tag.strategy == book.NO_STRATEGY


@pytest.mark.parametrize("strategy", ["Breakout", "GTT"])
def test_the_order_a_sandbox_gtt_placed_belongs_to_who_placed_the_gtt(own_book, strategy):
    subscriber.on_gtt_triggered(
        GTTTriggeredEvent(
            mode="analyze", strategy=strategy, triggered_order_id="G1", api_key=KEY, **LEG
        )
    )
    book.apply_fill("G1", 10, 100.0, "SELL", mode="sandbox")

    (leg,) = book.get_strategy_legs("sandbox", USER)
    assert (leg["strategy"], leg["product"], leg["quantity"]) == (strategy, "MIS", -10.0)


def test_a_gtt_order_belongs_to_the_user_the_event_names_and_not_to_the_keys_owner(own_book):
    subscriber.on_gtt_triggered(
        GTTTriggeredEvent(
            mode="analyze",
            strategy="Breakout",
            triggered_order_id="G1",
            api_key=KEY,
            request_data={"user_id": "another-user"},
            **LEG,
        )
    )

    tag = book.get_order_tag("G1", "sandbox")
    assert tag is not None
    assert tag.user_id == "another-user"


def test_a_gtt_that_placed_no_order_books_nothing(own_book):
    subscriber.on_gtt_triggered(GTTTriggeredEvent(mode="analyze", strategy="Breakout", **LEG))

    assert book.db_session.query(book.StrategyOrderTag).count() == 0


# A leg from before the modes were kept apart, that could be either.

BOOK_MODE: dict[str, book.BookMode] = {"live": "live", "analyze": "sandbox"}
OTHER = {"live": "analyze", "analyze": "live"}


def forget_modes(strategy="Breakout"):
    """What the upgrade leaves of a strategy whose trades it cannot tell apart."""
    for table in (book.StrategyPosition, book.StrategyOrderTag):
        book.db_session.query(table).filter_by(strategy=strategy).update({"mode": book.UNDECIDED})
    book.db_session.commit()
    book.db_session.remove()


def held_before(quantity=50, price=100.0, **leg):
    """An open position from before the upgrade, under an order id either mode could have."""
    trade("live", "26122000000001", "BUY", quantity, price, **leg)
    forget_modes()


def figures(mode, *rows, strategy="Breakout"):
    answer = get_strategy_pnl(Account(mode, *rows), strategy=strategy)
    assert answer["status"] == "success"
    return {key: value for key, value in answer.items() if key != "strategy"}


@pytest.mark.parametrize("mode", ["live", "analyze"])
@pytest.mark.parametrize("seed", range(5))
def test_an_upgrade_changes_no_figure_and_neither_does_settling(own_book, monkeypatch, mode, seed):
    """The reference is one leg fed every fill in order, which is all the book kept before."""
    draw = random.Random(seed)  # noqa: S311  (test data)
    marks = [position(1, 101.0), position(1, 99.5, symbol="INFY")]
    day = date(2026, 12, 20)

    def same_figures(undecided):
        reference = figures(mode, *marks, strategy="One leg")
        assert figures(mode, *marks, strategy="Upgraded") == {
            **reference,
            "undecided_legs": undecided,
        }

    for number in range(14):
        day += timedelta(days=draw.choice([0, 0, 1]))
        monkeypatch.setattr(book, "_session_date", day.isoformat)
        monkeypatch.setattr(book, "get_exchange_date", day.isoformat)
        symbol = "SBIN" if number in (0, 6) else draw.choice(["SBIN", "INFY"])
        fill = (draw.choice(["BUY", "SELL"]), draw.randint(1, 5) * 10, draw.randint(90, 110))
        for strategy in ("One leg", "Upgraded"):
            trade(mode, f"{strategy}-{number}", *fill, strategy=strategy, symbol=symbol)
        if number == 5:
            forget_modes("Upgraded")
            _legs, undecided = book.get_counted_legs("live", strategy="Upgraded")
        if number > 5:
            own = (draw.choice(["BUY", "SELL"]), draw.randint(1, 5) * 10, draw.randint(90, 110))
            for strategy in ("Upgraded", "Other mode"):
                trade(OTHER[mode], f"{strategy}-o{number}", *own, strategy=strategy, symbol=symbol)
            same_figures(undecided)

    assert settle_undecided("Upgraded", BOOK_MODE[mode], USER) == undecided

    same_figures(0)
    other = OTHER[mode]
    assert figures(other, *marks, strategy="Upgraded") == figures(
        other, *marks, strategy="Other mode"
    )


@pytest.mark.parametrize("mode", ["live", "analyze"])
def test_a_carried_position_the_account_no_longer_lists_is_still_open(own_book, mode):
    """Delivery shares move to the holdings, and an entry that waits for 0 must not buy again."""
    held_before(product="CNC")

    answer = figures(mode)

    assert (answer["open_quantity"], answer["unpriced_legs"]) == (50.0, 1)
    assert answer["undecided_legs"] == 1


def test_an_exit_and_a_new_entry_leave_the_price_of_the_new_entry(own_book):
    held_before()
    trade("live", "1", "SELL", 50, 110.0)
    assert figures("live")["open_quantity"] == 0.0

    trade("live", "2", "BUY", 50, 120.0)

    answer = figures("live", position(50, 121.0))
    assert answer["legs"][0]["average_price"] == 120.0
    assert (answer["realized"], answer["unrealized"]) == (500.0, 50.0)
    assert figures("analyze", position(50, 121.0))["legs"][0]["average_price"] == 100.0


def test_a_flow_run_says_that_undecided_legs_are_included_and_how_to_settle_them(own_book):
    held_before()
    logs: list[dict[str, Any]] = []

    account = cast(Any, Account("live", position(50, 110.0)))
    NodeExecutor(account, WorkflowContext(), logs, "Breakout").execute_strategy_pnl({})

    (warning,) = [entry["message"] for entry in logs if entry["level"] == "warning"]
    assert "are included" in warning
    assert '--strategy "Breakout" --mode live' in warning


def test_settling_covers_the_users_legs_and_those_without_an_owner(own_book):
    held_before()
    today = book._session_date()
    for owner in ("", "someone else"):
        book.db_session.add(
            book.StrategyPosition(
                user_id=owner, strategy="Breakout", quantity=5.0, trade_date=today, **LEG
            )
        )
    book.db_session.commit()

    assert settle_undecided("Breakout", "sandbox", USER) == 2
    assert [leg["quantity"] for leg in book.get_counted_legs("live")[0]] == [5.0]

    assert settle_undecided("Breakout", "sandbox", None) == 1


def test_settling_gives_the_orders_already_booked_the_mode_too(own_book):
    """An order of the same id the mode already knows keeps its own tag."""
    held_before()
    trade("live", "26122000000001", "BUY", 50, 100.0)
    book.record_order_tag("9", USER, "Breakout", "SBIN", "NSE", "MIS", mode="live")
    book.db_session.query(book.StrategyOrderTag).filter_by(orderid="9").update(
        {"mode": book.UNDECIDED}
    )
    book.db_session.commit()

    assert settle_undecided("Breakout", "live", USER) == 1

    tags: list[Any] = book.db_session.query(book.StrategyOrderTag).all()
    assert {(tag.orderid, tag.mode) for tag in tags} == {
        ("26122000000001", "live"),
        ("9", "undecided"),
    }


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


# Starting up.


def written_by_2_0_4_4(orderid, quantity):
    """A fill it books: into the contract's one leg, with no mode on the order's tag."""
    book.db_session.add(
        book.StrategyOrderTag(
            orderid=orderid, user_id=USER, strategy="Breakout", applied_quantity=quantity, **LEG
        )
    )
    (leg,) = book.db_session.query(book.StrategyPosition).filter_by(strategy="Breakout")
    leg.quantity += quantity
    book.db_session.commit()
    book.db_session.remove()


def test_a_leg_the_previous_version_traded_in_is_undecided_after_coming_back(own_book):
    trade("live", "1", "BUY", 10, 600.0)
    written_by_2_0_4_4("26122700000001", 5)

    for _start in range(2):
        book.init_strategy_book_db()

        assert book.get_strategy_legs("live") == []
        assert figures("live")["open_quantity"] == figures("analyze")["open_quantity"] == 15.0

    settle_undecided("Breakout", "live", USER)
    book.init_strategy_book_db()

    assert [leg["quantity"] for leg in book.get_strategy_legs("live")] == [15.0]


def test_a_start_keeps_what_was_traded_in_one_mode_since_the_upgrade(own_book):
    held_before()
    trade("live", "1", "SELL", 20, 110.0)

    book.init_strategy_book_db()

    assert [leg["quantity"] for leg in book.get_strategy_legs("live")] == [-20.0]
    assert figures("live")["open_quantity"] == 30.0


def test_a_start_names_the_strategies_with_undecided_legs_once(own_book, monkeypatch):
    warned: list[str] = []
    monkeypatch.setattr(undecided_legs.logger, "warning", warned.append)
    book.init_strategy_book_db()
    assert warned == []

    held_before()
    trade("live", "1", "BUY", 1, 1.0, strategy="Decided")
    book.init_strategy_book_db()

    (message,) = warned
    assert "Breakout" in message and "Decided" not in message
    assert "migrate_strategy_book_modes.py" in message


# Orders sent in parts.


@pytest.fixture
def switched_between_parts(monkeypatch):
    """The first part goes to the broker, then the platform is switched to Sandbox."""
    import restx_api  # noqa: F401  (the order services only import after it)
    from services import options_multiorder_service, place_options_order_service

    parts = iter(
        [
            (True, {"status": "success", "orderid": "261227000000001"}, 200),
            (True, {"status": "success", "orderid": "26122700000001", "mode": "analyze"}, 200),
        ]
    )
    contract = {"symbol": "NIFTY30DEC2624000CE", "exchange": "NFO", "underlying_ltp": 24000.0}
    published: list[Any] = []
    for service in (place_options_order_service, options_multiorder_service):
        monkeypatch.setattr(service, "place_order", lambda **_: next(parts))
        monkeypatch.setattr(service, "get_analyze_mode", lambda: True)
        monkeypatch.setattr(service, "get_order_rate_limit", lambda: 0)
        monkeypatch.setattr(service, "get_option_symbol", lambda **_: (True, contract, 200))
        monkeypatch.setattr(service.bus, "publish", published.append)
    return published


def assert_each_part_is_booked_where_it_was_sent():
    assert book.get_order_tag("261227000000001", "live") is not None
    assert book.get_order_tag("261227000000001", "sandbox") is None
    assert book.get_order_tag("26122700000001", "sandbox") is not None
    assert book.get_order_tag("26122700000001", "live") is None


def test_an_options_order_in_parts_is_booked_where_each_part_was_sent(
    own_book, switched_between_parts
):
    from services.place_options_order_service import place_options_order

    order = {
        "strategy": "Breakout",
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "offset": "ATM",
        "option_type": "CE",
        "action": "BUY",
        "quantity": 150,
        "splitsize": 75,
        "product": "NRML",
        "apikey": KEY,
    }
    ok, _answer, _status = place_options_order(order, auth_token="token", broker="broker")
    assert ok

    (event,) = switched_between_parts
    subscriber.on_batch_completed(event)

    assert_each_part_is_booked_where_it_was_sent()


def test_a_multi_leg_order_in_parts_is_booked_where_each_part_was_sent(
    own_book, switched_between_parts
):
    from services.options_multiorder_service import resolve_and_place_leg

    leg = {"offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 150, "splitsize": 75}
    result = resolve_and_place_leg(leg, {"underlying": "NIFTY"}, KEY, 0, 1)

    subscriber.on_batch_completed(
        MultiOrderCompletedEvent(mode="analyze", strategy="Breakout", api_key=KEY, results=[result])
    )

    assert_each_part_is_booked_where_it_was_sent()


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
    trade("live", "8", "BUY", 50, 100.0, strategy="Before")
    forget_modes("Before")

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
    assert figures("analyze")["today_total"] == -5000.0

    assert book.clear_sandbox_book(USER, orders_deleted=True) == 1

    assert figures("analyze")["today_total"] == 0.0
    assert figures("live", position(10, 610.0))["total"] == 100.0
    assert book.get_order_tag("26122700000001", "sandbox") is None
    assert book.get_order_tag("261227000000001", "live") is not None


def test_a_reset_ends_an_undecided_leg_in_the_sandbox_and_keeps_it_in_live(own_book):
    held_before()
    trade("analyze", "26122700000001", "SELL", 20, 110.0)

    book.clear_sandbox_book(USER, orders_deleted=True)

    assert (figures("analyze")["open_quantity"], figures("analyze")["realized"]) == (0.0, 0.0)
    assert figures("live")["open_quantity"] == 50.0
    trade("analyze", "26122700000002", "BUY", 7, 120.0)
    assert figures("analyze")["legs"][0]["average_price"] == 120.0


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
