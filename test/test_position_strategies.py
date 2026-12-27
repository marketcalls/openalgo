"""Which strategy holds each position, as the Positions page asks for it.

A wrong name here is a trader closing somebody else's trade, and an empty answer
reads as "you placed all of this by hand". So what the book does not know has to
come back as not known.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.orders as orders_views
import database.strategy_book_db as book
import services.position_strategies_service as service
import utils.session as sessions
from limiter import limiter

USER = "positions-user"
SBIN: dict[str, Any] = {"symbol": "SBIN", "exchange": "NSE", "product": "CNC"}
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def own_book(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    book_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", book_session)
    monkeypatch.setattr(book, "_initialized", False)
    book.init_strategy_book_db()
    yield engine
    book_session.remove()
    engine.dispose()


@pytest.fixture
def client(own_book, monkeypatch):
    monkeypatch.setattr(sessions, "is_session_valid", lambda: True)
    app = Flask(__name__)
    app.secret_key = "test-only"
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(orders_views.orders_bp)
    with app.test_client() as browser:
        with browser.session_transaction() as signed_in:
            signed_in["user"], signed_in["broker"] = USER, "any"
        yield browser


@pytest.fixture
def order_book(monkeypatch):
    """A broker that sends no order updates, and what its order book answers."""
    rows: list[dict[str, Any]] = []
    reads: list[str] = []

    def read(*, auth_token, broker):
        reads.append(broker)
        return True, {"data": {"orders": rows}}, 200

    monkeypatch.setattr(service, "get_order_update_status", dict)
    monkeypatch.setattr(service, "get_auth_token", lambda _user: "token")
    monkeypatch.setattr(service, "get_orderbook", read)
    rows_and_reads = (rows, reads)
    return rows_and_reads


def place(orderid, strategy="EMA Cross", *, mode=book.LIVE, user=USER, days_ago=0, **where):
    book.record_order_tag(orderid, user, strategy, **{**SBIN, **where}, mode=mode)
    if days_ago:
        book.db_session.query(book.StrategyOrderTag).filter_by(orderid=orderid).update(
            {"created_at": datetime.now() - timedelta(days=days_ago)}
        )
        book.db_session.commit()
        book.db_session.remove()


def trade(orderid, action, quantity, price, strategy="EMA Cross", *, mode=book.LIVE, **where):
    place(orderid, strategy, mode=mode, **where)
    book.apply_fill(orderid, quantity, price, action, mode=mode)


def row(orderid, action, quantity, status="complete", **extra):
    return {
        "orderid": orderid,
        "action": action,
        "quantity": quantity,
        "order_status": status,
        **extra,
    }


def read(browser, mode="live"):
    answer = browser.get(f"/positions/strategies?mode={mode}")
    assert answer.status_code == 200
    return answer.get_json()


def held(browser, mode="live"):
    return {
        (leg["strategy"], leg["confirmed"]): (leg["quantity"], leg["average_price"])
        for leg in read(browser, mode)["legs"]
    }


def test_the_answer_names_each_strategys_part_of_a_position(client):
    trade("1", "BUY", 100, 812.5, mode=book.SANDBOX, product="MIS")

    assert read(client, "sandbox") == {
        "status": "success",
        "mode": "sandbox",
        "legs": [
            {
                "symbol": "SBIN",
                "exchange": "NSE",
                "product": "MIS",
                "strategy": "EMA Cross",
                "name": "EMA Cross",
                "manual": False,
                "quantity": 100,
                "average_price": 812.5,
                "today_realized_pnl": 0.0,
                "confirmed": True,
            }
        ],
        "undecided": [],
    }
    assert read(client, "live")["legs"] == []


def test_only_the_signed_in_traders_legs_are_shown(client):
    trade("1", "BUY", 100, 500.0, user="someone-else")

    assert read(client)["legs"] == []


def test_a_strategy_that_closed_today_is_named_and_one_that_closed_before_is_not(
    client, monkeypatch
):
    trade("1", "BUY", 10, 500.0)
    trade("2", "SELL", 10, 510.0)

    (leg,) = read(client)["legs"]
    assert (leg["quantity"], leg["today_realized_pnl"]) == (0.0, 100.0)

    monkeypatch.setattr(book, "_session_date", lambda: "2099-01-01")
    assert read(client)["legs"] == []


def test_a_leg_with_no_owner_adds_to_the_traders_own(client):
    trade("1", "BUY", 100, 500.0)
    trade("2", "BUY", 100, 520.0, user="")

    assert held(client) == {("EMA Cross", True): (200.0, 510.0)}


@pytest.mark.parametrize("tag", sorted(service.MANUAL_STRATEGIES))
def test_an_order_placed_by_hand_is_marked(client, tag):
    trade("1", "BUY", 10, 500.0, tag)

    (leg,) = read(client)["legs"]
    assert leg["manual"] is True


def test_an_id_is_shown_as_the_name_it_stands_for(client, monkeypatch):
    deployment = "openscript_EMA Cross_SBIN_NSE_5m_ab12".replace(" ", "")
    monkeypatch.setattr(
        service,
        "all_run_configs",
        lambda: {deployment: {"script": "EMA.oscript", "interval": "5m"}},
    )
    monkeypatch.setattr(
        service, "list_user_routines", lambda _user: [{"id": 7, "name": "Morning breakout"}]
    )
    for number, tag in enumerate(
        [deployment, "openscript_Gone_SBIN_NSE_5m", "OpenAlgo Routine 7", "OpenAlgo Routine 8"]
    ):
        trade(str(number), "BUY", 10, 500.0, tag)

    assert {leg["strategy"]: leg["name"] for leg in read(client)["legs"]} == {
        deployment: "EMA (5m)",
        "openscript_Gone_SBIN_NSE_5m": "openscript_Gone_SBIN_NSE_5m",
        "OpenAlgo Routine 7": "Morning breakout",
        "OpenAlgo Routine 8": "OpenAlgo Routine 8",
    }


# Orders the book saw no fill for.


def test_with_a_live_order_feed_an_unfilled_order_is_not_filled(client, order_book, monkeypatch):
    rows, reads = order_book
    rows.append(row("1", "BUY", 100))
    monkeypatch.setattr(service, "get_order_update_status", lambda: {USER: {"connected": False}})
    place("1")

    assert (read(client)["legs"], reads) == ([], [])


def test_the_sandbox_reports_its_own_fills(client, order_book):
    _rows, reads = order_book
    place("1", mode=book.SANDBOX)

    assert (read(client, "sandbox")["legs"], reads) == ([], [])


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (row("1", "BUY", 100, average_price=500.0), {("EMA Cross", True): (100.0, 500.0)}),
        (row("1", "SELL", "100", average_price="500"), {("EMA Cross", True): (-100.0, 500.0)}),
        (row("1", "BUY", 100), {("EMA Cross", True): (100.0, None)}),
        (
            row("1", "BUY", 100, "cancelled", filled_quantity=60),
            {("EMA Cross", True): (60.0, None)},
        ),
        (row("1", "BUY", 100, "open"), {}),
        (row("1", "BUY", 100, "trigger pending"), {}),
        (row("1", "BUY", 100, "rejected"), {}),
        (row("1", "BUY", 100, "cancelled"), {}),
        (row("1", "BUY", 100, "PartiallyFilled"), {("EMA Cross", False): (0.0, None)}),
        (row("1", "", 100), {("EMA Cross", False): (0.0, None)}),
        (row("2", "BUY", 100), {("EMA Cross", False): (0.0, None)}),
    ],
)
def test_without_a_feed_todays_orders_are_settled_by_the_order_book(
    client, order_book, answer, expected
):
    rows, reads = order_book
    rows.append(answer)
    place("1")

    assert (held(client), reads) == (expected, ["any"])


def test_an_order_of_an_earlier_day_stays_unconfirmed_and_reads_no_order_book(client, order_book):
    rows, reads = order_book
    rows.append(row("1", "BUY", 100))
    place("1", days_ago=2)
    place("2", days_ago=2)
    place("3", days_ago=2, product="MIS")

    # One line for the contract, and none for the intraday order, whose day is over.
    (leg,) = read(client)["legs"]
    assert (leg["product"], leg["confirmed"], leg["quantity"], leg["average_price"]) == (
        "CNC",
        False,
        0.0,
        None,
    )
    assert reads == []


def test_an_order_placed_by_hand_is_never_unconfirmed(client, order_book):
    """What no strategy claims is shown as placed by hand already."""
    place("1", "chart-trading", days_ago=2)

    assert read(client)["legs"] == []


def test_the_order_book_nets_a_strategys_orders_and_its_position_ends_with_a_close(
    client, order_book
):
    rows, reads = order_book
    place("1")
    place("2")
    book.record_closing_order("3", USER, "UI Exit Position", **SBIN, mode=book.LIVE)
    place("4", "Breakout")
    rows += [
        row("4", "BUY", 5, average_price=520.0),
        row("3", "SELL", 60, "open"),
        row("2", "SELL", 40, average_price=510.0),
        row("1", "BUY", 100, average_price=500.0),
    ]
    assert held(client) == {
        ("EMA Cross", True): (60.0, 500.0),
        ("Breakout", True): (5.0, 520.0),
    }

    rows[1] = row("3", "SELL", 60, average_price=515.0)

    ema, breakout = read(client)["legs"]
    assert (ema["quantity"], ema["today_realized_pnl"]) == (0.0, 1300.0)
    assert breakout["quantity"] == 5.0
    assert reads == ["any", "any"]


def test_a_close_also_answers_for_the_earlier_orders_nobody_could_confirm(client, order_book):
    rows, _reads = order_book
    place("1", days_ago=2)
    place("2", days_ago=2, symbol="INFY")
    book.record_closing_order("3", USER, "UI Exit Position", **SBIN, mode=book.LIVE)
    rows.append(row("3", "SELL", 60, average_price=515.0))

    (leg,) = read(client)["legs"]
    assert (leg["symbol"], leg["confirmed"]) == ("INFY", False)


def test_one_unknown_price_leaves_the_price_and_profit_unknown(client, order_book):
    rows, _reads = order_book
    place("1")
    place("2")
    rows += [row("1", "BUY", 100, average_price=500.0), row("2", "SELL", 40)]

    (leg,) = read(client)["legs"]
    assert (leg["quantity"], leg["average_price"], leg["today_realized_pnl"]) == (60.0, None, 0.0)


def test_an_order_book_that_cannot_be_read_confirms_nothing(client, order_book, monkeypatch):
    monkeypatch.setattr(service, "get_orderbook", lambda **_: (False, {"message": "down"}, 500))
    place("1")

    assert held(client) == {("EMA Cross", False): (0.0, None)}


def test_the_answer_never_writes_to_the_book(client, order_book):
    rows, _reads = order_book
    rows.append(row("1", "BUY", 100, average_price=500.0))
    place("1")

    read(client)

    assert book.get_strategy_legs(book.LIVE) == []
    (order,) = book.get_open_book(USER, book.LIVE)["unfilled_orders"]
    assert order["orderid"] == "1"


# A book that cannot be read, and requests that say nothing useful.


def test_a_book_that_cannot_be_read_is_an_error_and_not_an_empty_answer(client, monkeypatch):
    monkeypatch.setattr(book, "_initialized", False)

    answer = client.get("/positions/strategies?mode=live")

    assert answer.status_code == 503
    assert answer.get_json()["status"] == "error" and "legs" not in answer.get_json()


@pytest.mark.parametrize("query", ["", "?mode=analyze", "?mode=undecided"])
def test_a_read_names_live_or_sandbox(client, query):
    assert client.get(f"/positions/strategies{query}").status_code == 400


# Positions from before Live and Sandbox were kept apart.


def undecided(strategy="EMA Cross", user=USER, **where):
    book.db_session.add(
        book.StrategyPosition(
            user_id=user,
            strategy=strategy,
            mode=book.UNDECIDED,
            quantity=50.0,
            average_price=400.0,
            trade_date="2026-12-01",
            **{**SBIN, **where},
        )
    )
    book.db_session.commit()
    book.db_session.remove()


@pytest.mark.parametrize("mode", ["live", "sandbox"])
def test_a_position_of_an_unknown_mode_is_asked_about_and_not_claimed(client, mode):
    undecided()
    undecided(product="MIS")
    undecided("UI Exit Position", product="")

    answer = read(client, mode)

    assert answer["legs"] == []
    assert answer["undecided"] == [
        {
            "strategy": "EMA Cross",
            "name": "EMA Cross",
            "symbol": "SBIN",
            "exchange": "NSE",
            "product": "CNC",
            "quantity": 50,
        }
    ]


def test_the_trader_settles_their_own_positions_only(client):
    undecided()
    undecided(user="someone-else")

    answer = client.post(
        "/positions/strategies/undecided", json={"strategy": "EMA Cross", "mode": "sandbox"}
    )

    assert (answer.status_code, answer.get_json()) == (200, {"status": "success", "settled": 1})
    assert held(client, "sandbox") == {("EMA Cross", True): (50.0, 400.0)}
    assert held(client) == {}
    assert [leg["quantity"] for leg in book.get_undecided_legs("someone-else")] == [50.0]


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"strategy": "EMA Cross"},
        {"mode": "live"},
        {"strategy": "", "mode": "live"},
        {"strategy": ["EMA Cross"], "mode": "live"},
        {"strategy": "EMA Cross", "mode": ["live"]},
        {"strategy": "EMA Cross", "mode": "analyze"},
        {"strategy": "EMA Cross", "mode": "undecided"},
    ],
)
def test_an_answer_that_is_not_one_settles_nothing(client, body):
    undecided()

    assert client.post("/positions/strategies/undecided", json=body).status_code == 400
    assert len(book.get_undecided_legs(USER)) == 1


# The names OpenAlgo's own screens give an order.

#: Names in the same code that no order dialog sends: alerts a trader copies to
#: another platform, a Flow node's option strategy, and a log line without one.
NOT_AN_ORDER_BY_HAND = {
    "GoCharting Alert",
    "TradingView Line Alert",
    "TradingView Strategy",
    "Unknown",
    "straddle",
}
NAMED_ON_A_SCREEN = re.compile(
    r"""(["']?)\bstrategy\1[ ]*[:=][ ]*["']([^"']+)["']"""
    r"""|STRATEGY\s*=\s*["']([^"']+)["']"""
    r"""|placeBasketOrder\(\s*\w+,\s*["']([^"']+)["']"""
    r"""|get\("strategy",\s*"([^"]+)"\)"""
)


def test_every_name_an_order_dialog_sends_is_known_as_placed_by_hand():
    """A dialog with a new name would otherwise show the trader's own order as a strategy's."""
    sources = [
        path
        for pattern in ("frontend/src/**/*.ts", "frontend/src/**/*.tsx", "blueprints/*.py")
        for path in ROOT.glob(pattern)
        if ".test." not in path.name and "test" not in path.parts
    ]
    found = {
        next(name for name in match.groups()[1:] if name)
        for path in sources
        for match in NAMED_ON_A_SCREEN.finditer(path.read_text(encoding="utf-8"))
    }

    assert found - NOT_AN_ORDER_BY_HAND == service.MANUAL_STRATEGIES
