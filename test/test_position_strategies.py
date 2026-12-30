"""Which strategy holds each position, as the Positions page asks for it.

A wrong name here is a trader closing somebody else's trade, and an empty answer
reads as "none of this came from OpenAlgo". So what the book does not know has to
come back as not known.
"""

from __future__ import annotations

import itertools
import random
import re
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.orders as orders_views
import database.auth_db as auth_db
import database.settings_db as settings_db
import database.strategy_book_db as book
import services.close_position_service as close_service
import services.order_router_service as order_router
import services.place_smart_order_service as smart_order_service
import services.position_strategies_service as service
import services.sandbox_service as sandbox_service
import services.strategy_names as strategy_names
import utils.latency_monitor as latency_monitor
import utils.session as sessions
from database.strategy_book_undecided import settle_undecided
from limiter import limiter
from services.strategy_pnl_service import strategy_figures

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


@pytest.fixture
def positions(monkeypatch):
    """What the broker's position book lists, by product. Emptying it is a flat account."""
    quantities: dict[str, Any] = {}

    def read(*, auth_token, broker):
        listed = [{**SBIN, "product": key, "quantity": n} for key, n in quantities.items()]
        return True, {"data": listed}, 200

    monkeypatch.setattr(service, "get_positionbook", read, raising=False)
    return quantities


def at(monkeypatch, moment):
    """Set the wall clock in India that the days are read from."""
    now = datetime.fromisoformat(f"{moment}+05:30")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(sessions, "datetime", Clock)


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
                "newest": 100,
                "average_price": 812.5,
                "today_realized_pnl": 0.0,
                "alone": True,
                "own_figures": False,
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

    at(monkeypatch, "2099-01-01 10:00")
    assert read(client)["legs"] == []


def test_a_leg_with_no_owner_adds_to_the_traders_own(client):
    trade("1", "BUY", 100, 500.0)
    trade("2", "BUY", 100, 520.0, user="")

    assert held(client) == {("EMA Cross", True): (200.0, 510.0)}


@pytest.mark.parametrize(
    ("tag", "page"),
    [
        ("calendar_arbitrage", "Calendar Arbitrage"),
        ("chart-trading", "Charts"),
        ("GTT", "GTT"),
        ("GTT Modify", "GTT"),
        ("Holdings", "Holdings"),
        ("OptionChain", "Option Chain"),
        ("Scalping", "Scalping"),
        ("UI Exit Position", "Positions"),
        (book.NO_STRATEGY, "OpenAlgo"),
    ],
)
def test_an_order_from_one_of_openalgos_pages_is_named_after_the_page(client, tag, page):
    trade("1", "BUY", 10, 500.0, tag)

    (leg,) = read(client)["legs"]
    assert (leg["strategy"], leg["name"], leg["manual"]) == (tag, page, True)


def test_pages_that_closed_each_other_out_hold_nothing_from_the_next_day_on(client, monkeypatch):
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 200.0, "OptionChain", **carried)
        trade("2", "SELL", 100, 300.0, "Scalping", **carried)
        trade("3", "BUY", 50, 200.0, "chart-trading", symbol="TCS", **carried)
        assert len(read(client)["legs"]) == 3
    trade("4", "BUY", 10, 250.0, **carried)

    assert held(client) == {
        ("EMA Cross", True): (10.0, 250.0),
        ("chart-trading", True): (50.0, 200.0),
    }

    trade("5", "BUY", 100, 250.0, "OptionChain", **carried)
    assert held(client)["OptionChain", True] == (200.0, 225.0)
    assert held(client)["Scalping", True] == (-100.0, 300.0)


def test_pages_of_a_sandbox_crypto_position_are_left_out_by_product(client, monkeypatch):
    where = {**BITCOIN, "mode": book.SANDBOX}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 0.1, 100.0, "OptionChain", product="NRML", **where)
        trade("2", "BUY", 0.2, 100.0, "chart-trading", product="NRML", **where)
        trade("3", "SELL", 0.3, 100.0, "Scalping", product="NRML", **where)
        trade("4", "BUY", 0.3, 100.0, "OptionChain", product="CNC", **where)

    # 0.1 + 0.2 - 0.3 is not 0 in binary, and one product does not close another.
    assert [(leg["product"], leg["quantity"]) for leg in read(client, "sandbox")["legs"]] == [
        ("CNC", 0.3)
    ]


def test_pages_that_closed_each_other_out_stay_until_the_session_ends(client, monkeypatch):
    monkeypatch.setenv("SESSION_EXPIRY_TIME", "06:00")
    at(monkeypatch, "2026-12-28 23:00")
    trade("1", "BUY", 100, 200.0, "OptionChain", product="NRML")
    trade("2", "SELL", 100, 300.0, "Scalping", product="NRML")

    at(monkeypatch, "2026-12-29 05:00")
    assert len(read(client)["legs"]) == 2
    at(monkeypatch, "2026-12-29 07:00")
    assert read(client)["legs"] == []


def newest(browser, mode="live"):
    return {leg["name"]: leg["newest"] for leg in read(browser, mode)["legs"] if leg["newest"]}


def test_what_the_pages_hold_is_from_their_newest_orders(client, monkeypatch):
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 200.0, "OptionChain", **carried)
        trade("2", "SELL", 100, 300.0, "Scalping", **carried)
    trade("3", "BUY", 100, 250.0, "Scalping", **carried)
    assert newest(client) == {"Scalping": 100.0}

    at(monkeypatch, "2099-01-01 10:00")
    assert newest(client) == {"Scalping": 100.0}
    trade("4", "SELL", 40, 260.0, "Scalping", **carried)
    assert newest(client) == {"Scalping": 60.0}
    trade("5", "BUY", 30, 260.0, "chart-trading", **carried)
    assert newest(client) == {"Charts": 30.0, "Scalping": 60.0}


def test_what_an_old_close_button_closed_is_not_what_the_pages_hold(client, monkeypatch):
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 200.0, "OptionChain", **carried)
        trade("2", "SELL", 100, 300.0, "UI Exit Position", **carried)
    before_the_upgrade()
    trade("3", "BUY", 100, 250.0, "chart-trading", **carried)
    assert newest(client) == {"Charts": 100.0}

    book.db_session.query(book.StrategyOrderTag).filter(
        book.StrategyOrderTag.orderid.in_(["1", "2"])
    ).delete()
    book.db_session.commit()
    assert newest(client) == {"Charts": 100.0}


def test_orders_that_are_not_recorded_leave_the_pages_on_the_side_of_the_whole(client):
    trade("1", "BUY", 100, 200.0, "OptionChain", product="NRML")
    trade("2", "SELL", 60, 200.0, "Scalping", product="NRML")
    book.db_session.query(book.StrategyOrderTag).delete()
    book.db_session.commit()

    assert newest(client) == {"Option Chain": 100.0}


def test_a_fill_the_book_never_saw_leaves_the_pages_on_the_side_of_the_whole(
    client, order_book, monkeypatch
):
    rows, _reads = order_book
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 50, 200.0, "Scalping", **carried)
        trade("2", "BUY", 50, 200.0, "Scalping", **carried)
        trade("3", "SELL", 100, 200.0, "Scalping", **carried)
        trade("4", "BUY", 100, 200.0, "OptionChain", **carried)
        trade("5", "SELL", 100, 200.0, "chart-trading", **carried)
    place("6", "Scalping", **carried)
    rows.append(row("6", "BUY", 50, average_price=310.0))

    assert newest(client) == {"Option Chain": 100.0, "Scalping": 50.0}


def test_a_live_crypto_position_is_from_the_newest_orders_of_any_product(client):
    trade("1", "BUY", 0.3, 100.0, "OptionChain", product="NRML", **BITCOIN)
    trade("2", "SELL", 0.3, 100.0, "Scalping", product="MIS", **BITCOIN)
    trade("3", "BUY", 0.2, 100.0, "chart-trading", product="CNC", **BITCOIN)

    assert newest(client) == {"Charts": 0.2}


def test_orders_from_before_a_close_are_not_what_the_pages_hold(client):
    trade("1", "BUY", 100, 200.0, "OptionChain", product="NRML")
    leg = {**SBIN, "product": "NRML"}
    book.record_closing_order("2", USER, "UI Exit Position", **leg, mode=book.LIVE)
    book.apply_fill("2", 100, 210.0, "SELL", mode=book.LIVE, completes_order=True)
    trade("3", "BUY", 50, 200.0, "Scalping", product="NRML")
    trade("4", "BUY", 50, 200.0, "OptionChain", product="NRML")
    trade("5", "SELL", 50, 200.0, "chart-trading", product="NRML")

    assert newest(client) == {"Option Chain": 50.0}


def test_the_newest_orders_name_the_pages_that_bought_what_is_held_or_nobody():
    dice = random.Random(20261228)
    answers: Counter[str] = Counter()
    for _ in range(4000):
        pages = ["OptionChain", "Scalping", "chart-trading"][: dice.randint(1, 3)]
        placed = [
            (
                service.Holder(dice.choice(pages), "SBIN", "NSE", "NRML"),
                dice.choice([-50, 50, 100]),
            )
            for _ in range(dice.randint(1, 8))
        ]
        parts: dict[Any, float] = {}
        for holder, signed in placed:
            parts[holder] = parts.get(holder, 0.0) + signed
        net = sum(parts.values())
        if not net:
            continue
        wanted: dict[Any, float] = {}
        left = abs(net)
        for holder, signed in reversed(placed):
            if signed * net > 0 and left:
                taken = min(abs(signed), left) * (1 if net > 0 else -1)
                wanted[holder] = wanted.get(holder, 0.0) + taken
                left -= abs(taken)
        orders: list[Any] = [
            {**holder._asdict(), "quantity": abs(signed), "closes_position": False}
            for holder, signed in reversed(placed)
        ]
        found = service._by_newest_orders(
            {holder: part for holder, part in parts.items() if part}, orders
        )
        answers["named" if found else "not known"] += 1
        assert found is None or found == wanted
    assert answers["named"] > 3 * answers["not known"] > 0


def test_a_strategys_figures_are_those_of_the_strategy_pnl_node(client, monkeypatch):
    dice = random.Random(7)
    prices = [{**SBIN, "product": product, "ltp": 260.0} for product in ("NRML", "MIS")]
    sides = ("BUY", "SELL")
    for number in range(60):
        who = dice.choice(["EMA Cross", "RSI Dip", "OptionChain", "Scalping"])
        order = (dice.choice(sides), dice.choice([50, 100]), float(dice.randint(200, 300)), who)
        product = dice.choice(["NRML", "MIS"])
        if number < 30:
            with an_earlier_day(monkeypatch):
                trade(str(number), *order, product=product)
        else:
            trade(str(number), *order, product=product)
        node = {
            (name, leg["product"]): (leg["quantity"], leg["average_price"], leg["today_realized"])
            for name, figures in strategy_figures(book.LIVE, prices, user_id=USER).items()
            for leg in figures["legs"]
        }
        for leg in read(client)["legs"]:
            assert node[leg["strategy"], leg["product"]] == (
                leg["quantity"],
                pytest.approx(leg["average_price"], abs=1e-4),
                pytest.approx(leg["today_realized_pnl"], abs=1e-4),
            )


@pytest.mark.parametrize(
    ("other", "where", "alone"),
    [
        ([], {"product": "NRML"}, True),
        ([("EMA Cross", "BUY", 100, 300.0)], {"product": "NRML"}, True),
        (
            [("OptionChain", "BUY", 100, 300.0), ("Scalping", "SELL", 100, 250.0)],
            {"product": "NRML"},
            False,
        ),
        (
            [("RSI Dip", "BUY", 100, 300.0), ("RSI Dip", "SELL", 100, 250.0)],
            {"product": "NRML"},
            False,
        ),
        (
            [("RSI Dip", "BUY", 100, 300.0), ("RSI Dip", "SELL", 100, 250.0)],
            {"product": "MIS"},
            True,
        ),
        ([("RSI Dip", "BUY", 100, 300.0), ("RSI Dip", "SELL", 100, 250.0)], {}, True),
    ],
)
def test_a_strategy_is_alone_when_nobody_else_had_a_part_of_what_is_carried(
    client, monkeypatch, other, where, alone
):
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 200.0, **where)
        for number, (strategy, action, quantity, price) in enumerate(other, start=2):
            trade(str(number), action, quantity, price, strategy, **where)
    trade("9", "BUY", 5, 200.0, **where)

    (leg,) = read(client)["legs"]
    assert (leg["strategy"], leg["alone"]) == ("EMA Cross", alone)


CHARTS_BUYS = ("chart-trading", "BUY", 100, 300.0)
SCALPING_BUYS = ("Scalping", "BUY", 50, 300.0)
SCALPING_SELLS = ("Scalping", "SELL", 50, 250.0)


@pytest.mark.parametrize(
    ("earlier", "today", "where", "known"),
    [
        ([CHARTS_BUYS], [], {"product": "NRML"}, True),
        ([CHARTS_BUYS], [CHARTS_BUYS], {"product": "NRML"}, True),
        ([], [CHARTS_BUYS, SCALPING_SELLS], {"product": "NRML"}, True),
        ([SCALPING_BUYS, SCALPING_SELLS], [CHARTS_BUYS], {"product": "NRML"}, True),
        ([CHARTS_BUYS], [SCALPING_SELLS], {"product": "NRML"}, False),
        ([CHARTS_BUYS, SCALPING_SELLS], [], {"product": "NRML"}, False),
        ([CHARTS_BUYS, SCALPING_BUYS, SCALPING_SELLS], [], {"product": "NRML"}, False),
        ([CHARTS_BUYS, SCALPING_SELLS], [CHARTS_BUYS], {"product": "MIS"}, True),
        ([], [CHARTS_BUYS, SCALPING_SELLS], {}, True),
        ([CHARTS_BUYS], [CHARTS_BUYS], {}, False),
    ],
)
def test_the_figures_of_the_pages_are_known_unless_two_share_what_was_held_overnight(
    client, monkeypatch, earlier, today, where, known
):
    number = itertools.count(1)
    with an_earlier_day(monkeypatch):
        for strategy, action, quantity, price in earlier:
            trade(str(next(number)), action, quantity, price, strategy, **where)
    for strategy, action, quantity, price in [*today, ("EMA Cross", "BUY", 5, 300.0)]:
        trade(str(next(number)), action, quantity, price, strategy, **where)

    legs = read(client)["legs"]
    assert {leg["own_figures"] for leg in legs if leg["manual"]} == {known}
    assert [leg["own_figures"] for leg in legs if not leg["manual"]] == [False]


def test_the_figures_of_the_pages_are_not_known_with_an_order_that_may_be_theirs(
    client, order_book, monkeypatch
):
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 300.0, "chart-trading", **carried)
    place("2", "Scalping", **carried)

    legs = read(client)["legs"]
    assert {(leg["name"], leg["confirmed"]): leg["own_figures"] for leg in legs} == {
        ("Charts", True): False,
        ("Scalping", False): False,
    }
    rows, _reads = order_book
    rows.append(row("2", "BUY", 50, average_price=310.0))
    assert {leg["own_figures"] for leg in read(client)["legs"]} == {False}


def test_pages_are_alone_together_until_a_strategy_has_a_part(client, monkeypatch):
    carried = {"product": "NRML"}
    trade("1", "BUY", 100, 300.0, "chart-trading", **carried)
    trade("2", "BUY", 50, 300.0, "Scalping", **carried)
    assert [leg["alone"] for leg in read(client)["legs"]] == [True, True]

    with an_earlier_day(monkeypatch):
        trade("3", "BUY", 100, 200.0, **carried)
        trade("4", "SELL", 100, 250.0, **carried)
    assert {(leg["name"], leg["alone"]) for leg in read(client)["legs"]} == {
        ("Charts", False),
        ("Scalping", False),
    }


def test_pages_that_closed_each_other_out_today_are_still_named(client):
    trade("1", "BUY", 100, 200.0, "OptionChain", product="NRML")
    trade("2", "SELL", 100, 300.0, "Scalping", product="NRML")

    assert set(held(client)) == {("OptionChain", True), ("Scalping", True)}


def test_a_page_order_settled_by_the_order_book_counts_as_traded_today(
    client, order_book, monkeypatch
):
    rows, _reads = order_book
    carried = {"product": "NRML"}
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 100, 200.0, "OptionChain", **carried)
        trade("2", "SELL", 50, 300.0, "Scalping", **carried)
    place("3", "Scalping", **carried)
    rows.append(row("3", "SELL", 50, average_price=310.0))

    assert held(client) == {
        ("OptionChain", True): (100.0, 200.0),
        ("Scalping", True): (-100.0, 305.0),
    }


@pytest.mark.parametrize(
    "tag", ["Charts", "charts ", "Option Chain", "scalping", "OpenAlgo", "Manual", "not confirmed"]
)
def test_a_strategy_called_what_a_page_is_says_that_it_is_a_strategy(client, tag):
    trade("1", "BUY", 10, 500.0, tag)
    undecided(tag, symbol="TCS")

    answer = read(client)
    (leg,) = answer["legs"]
    assert (leg["name"], leg["manual"]) == (f'"{tag}" (strategy)', False)
    assert [old["name"] for old in answer["undecided"]] == [f'"{tag}" (strategy)']


def test_an_id_is_shown_as_the_name_it_stands_for(client, monkeypatch):
    deployment = "openscript_EMA Cross_SBIN_NSE_5m_ab12".replace(" ", "")
    monkeypatch.setattr(
        strategy_names,
        "all_run_configs",
        lambda: {deployment: {"script": "EMA.oscript", "interval": "5m"}},
    )
    monkeypatch.setattr(
        strategy_names, "list_user_routines", lambda _user: [{"id": 7, "name": "Morning breakout"}]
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


def routines(monkeypatch, *names):
    listed = [{"id": number, "name": name} for number, name in enumerate(names, 7)]
    monkeypatch.setattr(strategy_names, "list_user_routines", lambda _user: listed)


def names_of(legs):
    return {leg["strategy"]: leg["name"] for leg in legs}


def test_strategies_of_one_name_on_a_contract_are_told_apart(client, monkeypatch):
    routines(monkeypatch, "Breakout", "Breakout")
    for number, tag in enumerate(["Breakout", "OpenAlgo Routine 7", "OpenAlgo Routine 8"]):
        trade(str(number), "BUY", 10, 500.0, tag)

    legs = read(client)["legs"]
    assert names_of(legs) == {
        "Breakout": "Breakout",
        "OpenAlgo Routine 7": "Breakout (OpenAlgo Routine 7)",
        "OpenAlgo Routine 8": "Breakout (OpenAlgo Routine 8)",
    }
    assert not any(leg["alone"] for leg in legs)


def test_routines_called_like_a_page_are_told_apart_beside_it(client, monkeypatch):
    routines(monkeypatch, "Charts", "Charts")
    for number, tag in enumerate(["chart-trading", "OpenAlgo Routine 7", "OpenAlgo Routine 8"]):
        trade(str(number), "BUY", 10, 500.0, tag)

    assert names_of(read(client)["legs"]) == {
        "chart-trading": "Charts",
        "OpenAlgo Routine 7": '"Charts" (strategy) (OpenAlgo Routine 7)',
        "OpenAlgo Routine 8": '"Charts" (strategy) (OpenAlgo Routine 8)',
    }


def test_one_that_closed_its_part_is_told_apart_too(client, monkeypatch):
    routines(monkeypatch, "Breakout", "Breakout")
    trade("1", "BUY", 10, 500.0, "OpenAlgo Routine 7")
    trade("2", "SELL", 10, 510.0, "OpenAlgo Routine 7")
    trade("3", "BUY", 10, 500.0, "OpenAlgo Routine 8")

    assert names_of(read(client)["legs"])["OpenAlgo Routine 8"] == "Breakout (OpenAlgo Routine 8)"


def test_a_name_is_kept_where_no_contract_is_shared(client, monkeypatch):
    on_sbin, on_infy = "openscript_trend_SBIN_NSE_5m", "openscript_trend_INFY_NSE_5m"
    saved = {"script": "trend.oscript", "interval": "5m"}
    monkeypatch.setattr(strategy_names, "all_run_configs", lambda: {on_sbin: saved, on_infy: saved})
    trade("1", "BUY", 10, 500.0, on_sbin)
    trade("2", "BUY", 10, 1500.0, on_infy, symbol="INFY")

    assert names_of(read(client)["legs"]) == {on_sbin: "trend (5m)", on_infy: "trend (5m)"}


# Orders the book saw no fill for.


@pytest.mark.parametrize(
    ("connected", "expected", "asked"),
    [(True, {}, []), (False, {("EMA Cross", True): (100.0, None)}, ["any"])],
)
def test_an_order_is_unfilled_only_if_the_order_feed_is_up_to_say_so(
    client, order_book, monkeypatch, connected, expected, asked
):
    rows, reads = order_book
    rows.append(row("1", "BUY", 100))
    status = {USER: {"connected": connected}}
    monkeypatch.setattr(service, "get_order_update_status", lambda: status)
    place("1")

    assert (held(client), reads) == (expected, asked)


def test_an_order_of_today_is_settled_after_a_session_that_expires_in_the_afternoon(
    client, order_book, monkeypatch
):
    rows, _reads = order_book
    rows.append(row("1", "BUY", 100))
    place("1", product="MIS")
    morning = datetime.fromisoformat("2026-12-28 11:00+05:30").astimezone().replace(tzinfo=None)
    book.db_session.query(book.StrategyOrderTag).update({"created_at": morning})
    book.db_session.commit()

    monkeypatch.setenv("SESSION_EXPIRY_TIME", "15:30")
    at(monkeypatch, "2026-12-28 15:31")
    assert held(client) == {("EMA Cross", True): (100.0, None)}
    at(monkeypatch, "2026-12-29 03:00")
    assert held(client) == {}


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


def test_an_order_from_a_page_whose_fill_was_not_seen_is_not_confirmed(client, order_book):
    """It may be what holds the position, so that is not a trade made elsewhere."""
    place("1", "chart-trading", days_ago=2)

    (leg,) = read(client)["legs"]
    assert (leg["name"], leg["manual"], leg["confirmed"]) == ("Charts", True, False)


def test_the_order_book_nets_a_strategys_orders_and_its_position_ends_with_a_close(
    client, order_book, positions
):
    rows, reads = order_book
    positions["CNC"] = "5"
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


def press_close(orderid):
    book.record_closing_order(orderid, USER, "UI Exit Position", **SBIN, mode=book.LIVE)


def legs_of(browser):
    return {
        leg["strategy"]: (leg["confirmed"], leg["quantity"], leg["today_realized_pnl"])
        for leg in read(browser)["legs"]
    }


@pytest.mark.parametrize(
    ("booked", "left", "expected"),
    [
        (True, {"CNC": 100}, {"EMA Cross": (True, 0.0, 600.0), "Breakout": (False, 0.0, 0.0)}),
        (True, {}, {"EMA Cross": (True, 0.0, 600.0), "Breakout": (True, 0.0, None)}),
        (True, None, {"EMA Cross": (True, 0.0, 600.0), "Breakout": (False, 0.0, 0.0)}),
        (False, {"CNC": 100}, {"EMA Cross": (False, 0.0, 0.0), "Breakout": (False, 0.0, 0.0)}),
        (False, {}, {"EMA Cross": (True, 0.0, None), "Breakout": (True, 0.0, None)}),
    ],
)
def test_an_order_that_may_have_filled_after_a_close_is_not_confirmed(
    client, order_book, positions, monkeypatch, booked, left, expected
):
    """The order book does not say which of the two came first. A flat account does."""
    rows, _reads = order_book
    if left is None:
        monkeypatch.setattr(service, "get_positionbook", lambda **_: (False, {}, 500))
    else:
        positions.update(left)
    if booked:
        trade("1", "BUY", 40, 500.0)
    else:
        place("1")
        rows.append(row("1", "BUY", 40, average_price=500.0))
    place("2", "Breakout")
    press_close("3")
    rows += [
        row("2", "BUY", 100, average_price=495.0),
        row("3", "SELL", 40, average_price=515.0),
    ]

    assert legs_of(client) == expected


def test_an_order_whose_state_is_not_known_is_not_ended_by_a_close(client, order_book, positions):
    rows, _reads = order_book
    trade("1", "BUY", 40, 500.0)
    place("2", "Breakout")
    press_close("3")
    rows.append(row("3", "SELL", 40, average_price=515.0))

    positions["CNC"] = 100
    assert legs_of(client)["Breakout"] == (False, 0.0, 0.0)
    positions.clear()
    assert legs_of(client) == {"EMA Cross": (True, 0.0, 600.0)}


def test_a_close_the_order_book_reports_ends_only_what_was_held_when_it_was_pressed(
    client, order_book
):
    rows, _reads = order_book
    trade("1", "BUY", 40, 500.0)
    press_close("2")
    trade("3", "BUY", 25, 600.0)
    rows.append(row("2", "SELL", 40, average_price=510.0))

    (leg,) = read(client)["legs"]
    assert (leg["confirmed"], leg["quantity"]) == (True, 25.0)
    assert (leg["average_price"], leg["today_realized_pnl"]) == (None, None)


def test_a_close_the_book_saw_only_in_part_is_finished_by_the_order_book(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 100, 500.0)
    press_close("2")
    book.apply_fill("2", 60, 510.0, "SELL", mode=book.LIVE)
    assert legs_of(client) == {"EMA Cross": (True, 40.0, 600.0)}

    rows.append(row("2", "SELL", 100, average_price=514.0))

    assert legs_of(client) == {"EMA Cross": (True, 0.0, 1400.0)}


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        ([], {"EMA Cross": (True, 40.0, 600.0)}),
        (["Breakout"], {"EMA Cross": (True, 100.0, 0.0), "Breakout": (True, 100.0, 0.0)}),
    ],
)
def test_a_close_cancelled_after_a_part_filled_ends_that_part_of_the_only_leg(
    client, order_book, others, expected
):
    rows, _reads = order_book
    for number, strategy in enumerate(["EMA Cross", *others]):
        trade(str(number), "BUY", 100, 500.0, strategy)
    press_close("8")
    rows.append(row("8", "SELL", 200, "cancelled", filled_quantity=60, average_price=510.0))

    assert legs_of(client) == expected


@pytest.mark.parametrize(
    ("left", "expected"), [(40, (True, 40.0, 600.0)), (100, (False, 0.0, 0.0))]
)
def test_an_order_beside_a_close_that_filled_in_part_is_confirmed_by_the_position(
    client, order_book, positions, left, expected
):
    rows, _reads = order_book
    positions["CNC"] = left
    place("1")
    press_close("2")
    rows += [
        row("1", "BUY", 100, average_price=500.0),
        row("2", "SELL", 100, "cancelled", filled_quantity=60, average_price=510.0),
    ]

    assert legs_of(client) == {"EMA Cross": expected}


def test_a_second_close_ends_what_the_first_left(client, order_book, positions):
    rows, _reads = order_book
    place("1")
    press_close("2")
    press_close("3")
    rows += [
        row("1", "BUY", 100, average_price=500.0),
        row("2", "SELL", 100, "cancelled", filled_quantity=60, average_price=510.0),
        row("3", "SELL", 40, average_price=400.0),
    ]

    assert (positions, legs_of(client)) == ({}, {"EMA Cross": (True, 0.0, -3400.0)})


def test_a_part_of_a_close_is_nobodys_when_the_other_strategy_left_since(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 100, 500.0)
    trade("2", "BUY", 50, 500.0, "Breakout")
    press_close("3")
    trade("4", "SELL", 50, 500.0, "Breakout")
    rows.append(row("3", "SELL", 150, "cancelled", filled_quantity=60, average_price=510.0))

    assert legs_of(client)["EMA Cross"] == (True, 100.0, 0.0)


def test_a_part_of_a_close_is_nobodys_when_one_leg_is_not_known(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 10, 500.0, "Breakout")
    before_the_upgrade()
    trade("2", "BUY", 10, 500.0)
    trade("3", "BUY", 1, 500.0, "Breakout")
    press_close("4")
    rows.append(row("4", "SELL", 21, "cancelled", filled_quantity=8, average_price=510.0))

    assert legs_of(client)["EMA Cross"] == (True, 10.0, 0.0)


def test_a_part_of_a_close_was_not_a_strategys_elsewhere_or_after_it(client, order_book):
    rows, _reads = order_book
    place("0", "On INFY", symbol="INFY")
    rows.append(row("0", "BUY", 7, average_price=500.0))
    trade("1", "BUY", 100, 500.0)
    press_close("2")
    trade("3", "BUY", 10, 500.0, "Breakout")
    rows.append(row("2", "SELL", 100, "cancelled", filled_quantity=60, average_price=510.0))

    assert legs_of(client) == {
        "EMA Cross": (True, 40.0, 600.0),
        "Breakout": (True, 10.0, 0.0),
        "On INFY": (True, 7.0, 0.0),
    }


def test_a_close_prices_strategies_on_both_sides_by_what_is_left_between_them(
    client, order_book, positions
):
    rows, _reads = order_book
    trade("1", "BUY", 50, 500.0)
    place("2", "Breakout")
    press_close("3")
    rows += [
        row("2", "SELL", 20, average_price=505.0),
        row("3", "SELL", 30, average_price=510.0),
    ]

    assert (positions, legs_of(client)) == (
        {},
        {"EMA Cross": (True, 0.0, 500.0), "Breakout": (True, 0.0, -100.0)},
    )


def test_a_close_ends_what_was_left_by_one_that_filled_in_part_and_an_exit(
    client, order_book, positions
):
    rows, _reads = order_book
    place("1")
    press_close("2")
    place("3")
    press_close("4")
    rows += [
        row("1", "BUY", 100, average_price=500.0),
        row("2", "SELL", 100, "cancelled", filled_quantity=40, average_price=510.0),
        row("3", "SELL", 100, average_price=505.0),
        row("4", "BUY", 40, average_price=495.0),
    ]

    assert (positions, figures_of(client)) == ({}, (0.0, 0.0, 1100.0))


@pytest.mark.parametrize("booked", [True, False])
def test_a_close_does_not_end_again_what_an_earlier_one_ended(
    client, order_book, positions, booked
):
    rows, _reads = order_book
    positions["CNC"] = 25
    place("1")
    if booked:
        book.apply_fill("1", 40, 500.0, "BUY", mode=book.LIVE)
    press_close("2")
    press_close("3")
    trade("4", "BUY", 25, 500.0)
    rows += [
        row("1", "BUY", 40, average_price=500.0),
        row("2", "SELL", 40, average_price=500.0),
        row("3", "SELL", 30, average_price=500.0),
    ]

    assert legs_of(client) == {"EMA Cross": (True, 25.0, None)}


def test_an_order_the_feed_had_not_reported_when_the_close_filled_came_after_it(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 40, 500.0)
    place("2", "Breakout")
    press_close("3")
    book.apply_fill("3", 40, 500.0, "SELL", mode=book.LIVE, completes_order=True)
    rows += [
        row("2", "BUY", 100, average_price=495.0),
        row("3", "SELL", 40, average_price=500.0),
    ]

    assert legs_of(client)["Breakout"] == (True, 100.0, 0.0)


# A crypto broker takes an order with any product and lists the contract under one.

BITCOIN: dict[str, Any] = {"symbol": "BTCUSDFUT", "exchange": "CRYPTO"}


def close_bitcoin(orderid):
    where = {**BITCOIN, "product": "NRML"}
    book.record_closing_order(orderid, USER, "UI Exit Position", **where, mode=book.LIVE)


def bitcoin_listed(monkeypatch, quantity):
    listed = [{**BITCOIN, "product": "NRML", "quantity": quantity}] if quantity else []
    monkeypatch.setattr(service, "get_positionbook", lambda **_: (True, {"data": listed}, 200))


def by_product(browser, mode="live"):
    return {
        (leg["strategy"], leg["product"]): (leg["confirmed"], round(leg["quantity"], 8))
        for leg in read(browser, mode)["legs"]
    }


@pytest.mark.parametrize(
    ("left", "expected"),
    [
        (0, {("EMA Cross", "MIS"): (True, 0.0), ("Breakout", "NRML"): (True, 0.0)}),
        (0.05, {("EMA Cross", "MIS"): (False, 0.0), ("Breakout", "NRML"): (False, 0.0)}),
    ],
)
def test_a_crypto_close_ends_an_order_sent_with_another_product(
    client, order_book, monkeypatch, left, expected
):
    rows, _reads = order_book
    bitcoin_listed(monkeypatch, left)
    place("1", **BITCOIN, product="MIS")
    place("2", "Breakout", **BITCOIN, product="NRML")
    rows += [
        row("1", "BUY", 0.3, average_price=500.0),
        row("2", "BUY", 0.05, average_price=500.0),
    ]
    assert by_product(client) == {
        ("EMA Cross", "MIS"): (True, 0.3),
        ("Breakout", "NRML"): (True, 0.05),
    }

    close_bitcoin("3")
    rows.append(row("3", "SELL", 0.35, average_price=510.0))

    assert by_product(client) == expected


@pytest.mark.parametrize(
    "bought", [(0.1, 0.2), (0.7, 0.1), (0.1, 0.1, 0.1), (1.1, 2.2), (0.29, 0.57, 0.14)]
)
@pytest.mark.parametrize("side", [1, -1])
def test_a_close_after_several_fractional_orders_gives_the_profit(
    client, order_book, positions, monkeypatch, bought, side
):
    """0.1 and 0.2 add up to a little more than 0.3."""
    rows, _reads = order_book
    opens, ends = ("BUY", "SELL") if side > 0 else ("SELL", "BUY")
    for number, quantity in enumerate(bought, start=1):
        place(str(number), **BITCOIN, product="NRML")
        rows.append(row(str(number), opens, quantity, average_price=500.0))
    close_bitcoin("8")
    whole = round(sum(bought), 8)
    rows.append(row("8", ends, whole, average_price=510.0))

    assert figures_of(client) == (0.0, 0.0, pytest.approx(10 * whole * side))

    bitcoin_listed(monkeypatch, 0.05)
    place("9", **BITCOIN, product="NRML")
    rows.append(row("9", "BUY", 0.05, average_price=520.0))
    assert figures_of(client) == (0.05, 520.0, pytest.approx(10 * whole * side))


@pytest.mark.parametrize("booked", [True, False])
def test_a_second_close_of_a_fractional_position_gives_the_profit(
    client, order_book, positions, booked
):
    rows, _reads = order_book
    for number, quantity in enumerate((0.1, 0.2), start=1):
        if booked:
            trade(str(number), "BUY", quantity, 500.0, **BITCOIN, product="NRML")
        else:
            place(str(number), **BITCOIN, product="NRML")
            rows.append(row(str(number), "BUY", quantity, average_price=500.0))
    close_bitcoin("8")
    close_bitcoin("9")
    rows += [
        row("8", "SELL", 0.3, "cancelled", filled_quantity=0.1, average_price=510.0),
        row("9", "SELL", 0.2, average_price=400.0),
    ]

    assert figures_of(client) == (0.0, 0.0, pytest.approx(-19.0))


@pytest.mark.parametrize("booked", [True, False])
def test_a_strategy_that_left_a_fractional_position_is_no_holder_of_it(
    client, order_book, positions, monkeypatch, booked
):
    """It bought 0.1 and 0.2 and sold 0.3."""
    rows, _reads = order_book
    bitcoin_listed(monkeypatch, 0.1)
    if booked:
        trade("0", "BUY", 0.1, 500.0, **BITCOIN, product="NRML")
    trades = [("BUY", 0.1), ("BUY", 0.2), ("SELL", 0.3)] + [("SELL", 0.1)] * booked
    for number, (action, quantity) in enumerate(trades, start=1):
        place(str(number), **BITCOIN, product="NRML")
        rows.append(row(str(number), action, quantity, average_price=500.0))
    place("7", "Breakout", **BITCOIN, product="NRML")
    close_bitcoin("8")
    rows += [
        row("7", "BUY", 0.2, average_price=500.0),
        row("8", "SELL", 0.2, "cancelled", filled_quantity=0.1, average_price=510.0),
    ]

    assert by_product(client) == {
        ("EMA Cross", "NRML"): (True, 0.0),
        ("Breakout", "NRML"): (True, 0.1),
    }


def test_a_close_opens_no_speck_on_the_other_side(client, order_book, positions):
    rows, _reads = order_book
    trade("1", "BUY", 0.1, 500.0, **BITCOIN, product="NRML")
    for number, (action, quantity) in enumerate([("BUY", 0.1), ("BUY", 0.2), ("SELL", 0.3)], 2):
        place(str(number), **BITCOIN, product="NRML")
        rows.append(row(str(number), action, quantity, average_price=500.0))
    close_bitcoin("8")
    rows.append(row("8", "SELL", 0.1, average_price=510.0))

    assert figures_of(client) == (0.0, 0.0, pytest.approx(1.0))


def test_a_part_of_a_close_leaves_the_next_product_whole(client, order_book):
    rows, _reads = order_book
    for number, (quantity, product) in enumerate([(0.7, "NRML"), (0.1, "MIS"), (0.05, "CNC")]):
        trade(str(number), "BUY", quantity, 500.0, **BITCOIN, product=product)
    close_bitcoin("8")
    rows.append(row("8", "SELL", 0.85, "cancelled", filled_quantity=0.8, average_price=510.0))

    assert [leg["quantity"] for leg in read(client)["legs"]] == [0.0, 0.0, 0.05]


def test_a_missed_purchase_without_a_price_keeps_the_profit_made_before(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 10, 500.0)
    trade("2", "SELL", 10, 510.0)
    place("3")
    rows.append(row("3", "BUY", 5))

    assert figures_of(client) == (5.0, None, 100.0)


def test_a_close_leaves_no_speck_of_a_fractional_position(client, order_book, positions):
    rows, _reads = order_book
    trade("1", "BUY", 0.1, 500.0, **BITCOIN, product="NRML")
    trade("2", "BUY", 0.2, 500.0, **BITCOIN, product="NRML")
    trade("3", "BUY", 0.05, 500.0, **BITCOIN, product="MIS")
    close_bitcoin("8")
    rows.append(row("8", "SELL", 0.35, "cancelled", filled_quantity=0.3, average_price=510.0))

    assert {leg["product"]: leg["quantity"] for leg in read(client)["legs"]} == {
        "NRML": 0.0,
        "MIS": 0.05,
    }


def test_a_crypto_close_answers_for_an_earlier_order_of_another_product(client, order_book):
    rows, _reads = order_book
    place("1", days_ago=2, **BITCOIN, product="MIS")
    assert by_product(client) == {("EMA Cross", "MIS"): (False, 0.0)}

    close_bitcoin("2")
    rows.append(row("2", "SELL", 0.3, average_price=510.0))

    assert by_product(client) == {}


def test_a_crypto_close_ends_of_each_product_what_was_held_when_it_was_pressed(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 0.3, 500.0, **BITCOIN, product="MIS")
    trade("2", "BUY", 0.2, 500.0, **BITCOIN, product="NRML")
    close_bitcoin("3")
    trade("4", "BUY", 0.05, 500.0, **BITCOIN, product="MIS")
    rows.append(row("3", "SELL", 0.5, average_price=510.0))

    assert by_product(client) == {
        ("EMA Cross", "MIS"): (True, 0.05),
        ("EMA Cross", "NRML"): (True, 0.0),
    }


def test_a_part_of_a_crypto_close_is_taken_from_a_strategys_products_in_turn(client, order_book):
    """As in the book: one strategy is one holder."""
    rows, _reads = order_book
    trade("1", "BUY", 0.3, 500.0, **BITCOIN, product="MIS")
    trade("2", "BUY", 0.2, 500.0, **BITCOIN, product="NRML")
    close_bitcoin("3")
    rows.append(row("3", "SELL", 0.5, "cancelled", filled_quantity=0.4, average_price=510.0))

    assert by_product(client) == {
        ("EMA Cross", "MIS"): (True, 0.0),
        ("EMA Cross", "NRML"): (True, 0.1),
    }


@pytest.mark.parametrize("mode", ["live", "sandbox"])
def test_a_crypto_leg_is_answered_with_the_product_it_was_bought_with(client, mode):
    trade("1", "BUY", 0.3, 500.0, mode=mode, **BITCOIN, product="MIS")
    trade("2", "BUY", 0.2, 500.0, mode=mode, **BITCOIN, product="NRML")

    assert by_product(client, mode) == {
        ("EMA Cross", "MIS"): (True, 0.3),
        ("EMA Cross", "NRML"): (True, 0.2),
    }


def test_a_close_on_an_indian_exchange_leaves_an_order_of_another_product(client, order_book):
    rows, _reads = order_book
    place("1", product="MIS")
    press_close("2")
    rows += [
        row("1", "BUY", 100, average_price=500.0),
        row("2", "SELL", 40, average_price=510.0),
    ]

    assert by_product(client) == {("EMA Cross", "MIS"): (True, 100.0)}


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
    assert (leg["quantity"], leg["average_price"], leg["today_realized_pnl"]) == (60.0, None, None)


# A feed that missed one fill and reported later ones. When it filled is not known.


def figures_of(browser):
    (leg,) = read(browser)["legs"]
    assert leg["confirmed"]
    return leg["quantity"], leg["average_price"], leg["today_realized_pnl"]


@pytest.mark.parametrize("bought_again_at", [120.0, 110.0])
def test_a_fill_missed_before_booked_ones_gives_a_quantity_and_no_figures(
    client, order_book, bought_again_at
):
    rows, _reads = order_book
    place("1")
    trade("2", "SELL", 100, 110.0)
    trade("3", "BUY", 100, bought_again_at)
    rows += [
        row("1", "BUY", 100, average_price=100.0, **SBIN),
        row("2", "SELL", 100, average_price=110.0, **SBIN),
        row("3", "BUY", 100, average_price=bought_again_at, **SBIN),
    ]

    assert figures_of(client) == (100.0, None, None)


def test_a_missed_fill_that_leaves_nothing_held_gives_the_profit(client, order_book):
    """It is the same in whichever order they filled."""
    rows, _reads = order_book
    place("1")
    trade("2", "SELL", 100, 110.0)
    rows += [
        row("1", "BUY", 100, average_price=100.0, **SBIN),
        row("2", "SELL", 100, average_price=110.0, **SBIN),
    ]

    assert figures_of(client) == (0.0, 0.0, 1000.0)


def test_a_missed_fill_beside_a_sale_of_older_shares_gives_no_profit(
    client, order_book, monkeypatch
):
    """The strategy still holds shares, so what the sale made depends on which came first."""
    rows, _reads = order_book
    with an_earlier_day(monkeypatch):
        trade("0", "BUY", 10, 500.0)
    place("1")
    trade("2", "SELL", 10, 530.0)
    rows += [
        row("1", "BUY", 10, average_price=520.0, **SBIN),
        row("2", "SELL", 10, average_price=530.0, **SBIN),
    ]

    assert figures_of(client) == (0.0, None, None)


def test_a_later_order_does_not_make_up_for_one_whose_time_is_not_known(client, order_book):
    rows, _reads = order_book
    place("1")
    trade("2", "SELL", 100, 110.0)
    trade("3", "BUY", 100, 120.0)
    place("4")
    rows += [
        row("1", "BUY", 100, average_price=100.0, **SBIN),
        row("2", "SELL", 100, average_price=110.0, **SBIN),
        row("3", "BUY", 100, average_price=120.0, **SBIN),
        row("4", "BUY", 10, average_price=130.0, **SBIN),
    ]

    assert figures_of(client) == (110.0, None, None)


@pytest.mark.parametrize(("sold", "left"), [(10, 0.0), (4, 6.0), (15, -5.0)])
def test_a_missed_sale_of_shares_that_cost_an_unknown_price_gives_no_profit(
    client, order_book, monkeypatch, sold, left
):
    """The strategy's average is of the shares it held before as well."""
    rows, _reads = order_book
    with an_earlier_day(monkeypatch):
        trade("0", "BUY", 20, 500.0)
    trade("1", "BUY", 10, 530.0)
    place("2")
    rows.append(row("2", "SELL", sold, average_price=530.0))

    assert figures_of(client) == (left, None, None)


def test_an_order_after_a_missed_one_left_nothing_held_starts_afresh(client, order_book):
    rows, _reads = order_book
    place("1")
    trade("2", "SELL", 100, 110.0)
    place("3")
    rows += [
        row("1", "BUY", 100, average_price=100.0, **SBIN),
        row("2", "SELL", 100, average_price=110.0, **SBIN),
        row("3", "BUY", 50, average_price=120.0, **SBIN),
    ]

    assert figures_of(client) == (50.0, 120.0, 1000.0)


def test_a_missed_order_placed_after_the_last_booked_fill_keeps_the_figures(client, order_book):
    rows, _reads = order_book
    trade("1", "BUY", 100, 100.0)
    trade("2", "SELL", 50, 110.0)
    place("3")
    rows.append(row("3", "BUY", 50, average_price=120.0))

    assert figures_of(client) == (100.0, 110.0, 500.0)


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        ([], (200.0, 110.0, 0.0)),
        ([row("8", "SELL", 5, "open", **SBIN)], (200.0, 110.0, 0.0)),
        ([row("8", "SELL", 5, **{**SBIN, "product": "MIS"})], (200.0, 110.0, 0.0)),
        ([row("8", "SELL", 5, **SBIN)], (200.0, None, None)),
        ([row("8", "SELL", 5, "unheard of", **SBIN)], (200.0, None, None)),
    ],
)
def test_a_missed_fill_keeps_the_figures_when_the_day_only_added(
    client, order_book, others, expected
):
    rows, _reads = order_book
    place("1")
    trade("2", "BUY", 100, 120.0)
    rows += [
        row("1", "BUY", 100, average_price=100.0, **SBIN),
        row("2", "BUY", 100, average_price=120.0, **SBIN),
        *others,
    ]

    assert figures_of(client) == expected


@pytest.mark.parametrize(("short", "left"), [(50, 60.0), (150, -40.0), (105, 5.0)])
def test_a_missed_fill_beside_ones_that_bought_a_short_back_gives_no_figures(
    client, order_book, monkeypatch, short, left
):
    """Which of them closed it, and at what profit, depends on which came first."""
    where = {"symbol": "NIFTY26JANFUT", "exchange": "NFO", "product": "NRML"}
    rows, _reads = order_book
    with an_earlier_day(monkeypatch):
        trade("0", "SELL", short, 500.0, **where)
    place("1", **where)
    trade("2", "BUY", 100, 500.0 if short == 105 else 510.0, **where)
    rows += [
        row("1", "BUY", 10, average_price=520.0, **where),
        row("2", "BUY", 100, average_price=510.0, **where),
    ]

    assert figures_of(client) == (left, None, None)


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
    undecided(product="NRML")
    undecided(user="someone-else")

    answer = client.post(
        "/positions/strategies/undecided", json={"strategy": "EMA Cross", "mode": "sandbox"}
    )

    assert (answer.status_code, answer.get_json()) == (200, {"status": "success", "settled": 1})
    assert held(client, "sandbox") == {("EMA Cross", True): (50.0, 400.0)}
    assert held(client) == {}
    assert [leg["quantity"] for leg in book.get_counted_legs("live", "someone-else")[0]] == [50.0]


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
    assert book.get_counted_legs("live", USER)[1] == 1


# Delivery shares, which are holdings from the next session on.


@contextmanager
def an_earlier_day(monkeypatch):
    with monkeypatch.context() as earlier:
        at(earlier, "2026-12-01 10:00")
        yield


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        ([], {}),
        ([("BUY", 10)], {("EMA Cross", True): (10.0, None)}),
        ([("SELL", 10)], {("EMA Cross", True): (-10.0, None)}),
        ([("SELL", 15)], {("EMA Cross", True): (-15.0, None)}),
        ([("BUY", 10), ("SELL", 4)], {("EMA Cross", True): (6.0, None)}),
        ([("BUY", 5), ("SELL", 5)], {("EMA Cross", True): (0.0, 0.0)}),
    ],
)
def test_a_delivery_leg_counts_what_it_traded_today_and_not_its_holdings(
    client, monkeypatch, today, expected
):
    with an_earlier_day(monkeypatch):
        trade("0", "BUY", 10, 500.0)
    for number, (action, quantity) in enumerate(today, start=1):
        trade(str(number), action, quantity, 520.0)

    assert held(client) == expected
    (leg,) = book.get_strategy_legs(book.LIVE)
    bought = sum(quantity if action == "BUY" else -quantity for action, quantity in today)
    assert leg["quantity"] == 10 + bought


def test_a_delivery_leg_that_was_flat_overnight_has_todays_price(client, monkeypatch):
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0)
        trade("2", "SELL", 10, 505.0)
    trade("3", "BUY", 5, 520.0)

    assert held(client) == {("EMA Cross", True): (5.0, 520.0)}


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        ({"symbol": "NIFTY26JANFUT", "exchange": "NFO", "product": "NRML"}, (20.0, 510.0)),
        ({"product": "MIS"}, (10.0, 520.0)),
        # Spot on a crypto venue stays in its position book: it has no holdings.
        ({"symbol": "BTCINR", "exchange": "CRYPTO"}, (20.0, 510.0)),
    ],
)
def test_any_other_leg_counts_whole(client, monkeypatch, where, expected):
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0, **where)
    trade("2", "BUY", 10, 520.0, **where)

    assert held(client) == {("EMA Cross", True): expected}


@pytest.mark.parametrize(
    ("today", "closed", "since", "left"),
    [
        ([("BUY", 10)], ("SELL", 10), [], 0.0),
        ([("SELL", 10)], ("BUY", 10), [], 0.0),
        ([], ("SELL", 5), [], 0.0),
        ([("BUY", 10)], ("SELL", 10), [("BUY", 3)], 3.0),
        ([("BUY", 10)], ("SELL", 10), [("SELL", 4)], -4.0),
        ([], ("SELL", 5), [("SELL", 10)], -10.0),
    ],
)
def test_a_closed_delivery_position_leaves_what_was_traded_since(
    client, monkeypatch, today, closed, since, left
):
    with an_earlier_day(monkeypatch):
        trade("0", "BUY", 10, 500.0)
    for number, (action, quantity) in enumerate(today, start=1):
        trade(str(number), action, quantity, 520.0)

    side, size = closed
    book.record_closing_order("8", USER, "UI Exit Position", **SBIN, mode=book.LIVE)
    for action, quantity in since:
        trade("9", action, quantity, 525.0)
    book.apply_fill("8", size, 530.0, side, mode=book.LIVE, completes_order=True)

    assert sum(leg["quantity"] for leg in read(client)["legs"]) == left


def test_shares_bought_back_at_an_unknown_price_are_not_confirmed(client, monkeypatch):
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0)
    trade("2", "SELL", 10, 520.0)

    book.record_closing_order("3", USER, "UI Exit Position", **SBIN, mode=book.LIVE)
    book.apply_fill("3", 10, 0.0, "BUY", mode=book.LIVE, completes_order=True)

    assert held(client) == {("EMA Cross", False): (0.0, None)}


def before_the_upgrade():
    book.db_session.query(book.StrategyPosition).update(
        {"traded_on": None, "session_start_quantity": None}
    )
    book.db_session.commit()
    book.db_session.remove()


def test_a_delivery_leg_last_traded_on_a_day_before_the_upgrade_starts_from_what_it_holds(
    client, monkeypatch
):
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0)
    before_the_upgrade()
    assert read(client)["legs"] == []

    trade("2", "BUY", 4, 520.0)

    assert held(client) == {("EMA Cross", True): (4.0, None)}


def test_a_delivery_leg_traded_on_the_day_of_the_upgrade_is_not_known_until_the_next(
    client, monkeypatch
):
    trade("1", "BUY", 10, 500.0)
    trade("2", "BUY", 10, 500.0, product="MIS")
    before_the_upgrade()
    trade("3", "BUY", 4, 520.0)

    assert [
        (leg["product"], leg["confirmed"], leg["quantity"], leg["average_price"])
        for leg in read(client)["legs"]
    ] == [("MIS", True, 10.0, 500.0), ("CNC", False, 0.0, None)]

    book.record_closing_order("5", USER, "UI Exit Position", **SBIN, mode=book.LIVE)
    book.apply_fill("5", 14, 525.0, "SELL", mode=book.LIVE, completes_order=True)
    assert held(client)["EMA Cross", False] == (0.0, None)

    at(monkeypatch, "2099-01-01 10:00")
    assert read(client)["legs"] == []
    trade("4", "SELL", 14, 530.0)
    assert held(client) == {("EMA Cross", True): (-14.0, None)}


def test_a_delivery_leg_that_is_not_known_is_shown_so_until_its_day_ends(client, monkeypatch):
    monkeypatch.setenv("SESSION_EXPIRY_TIME", "15:00")
    at(monkeypatch, "2026-12-28 11:00")
    trade("1", "BUY", 10, 500.0)
    before_the_upgrade()
    trade("2", "BUY", 4, 520.0)

    at(monkeypatch, "2026-12-28 15:10")
    assert held(client) == {("EMA Cross", False): (0.0, None)}


def test_a_delivery_leg_that_2044_booked_into_is_not_known(client, monkeypatch):
    """After a downgrade: 2.0.4.4 moves the day on and knows no start and no mode."""
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0)
    place("2", mode=book.UNDECIDED)
    book.db_session.query(book.StrategyOrderTag).filter_by(orderid="2").update(
        {"applied_quantity": 5.0}
    )
    book.db_session.query(book.StrategyPosition).update(
        {"quantity": 15.0, "trade_date": book._session_date()}
    )
    book.db_session.commit()

    book.init_strategy_book_db()
    settle_undecided("EMA Cross", book.LIVE, USER)

    assert held(client) == {("EMA Cross", False): (0.0, None)}


def test_todays_order_book_adds_to_todays_part_of_a_delivery_leg(client, order_book, monkeypatch):
    rows, _reads = order_book
    with an_earlier_day(monkeypatch):
        trade("1", "BUY", 10, 500.0)
    place("2")
    rows.append(row("2", "BUY", 5, average_price=520.0))

    assert held(client) == {("EMA Cross", True): (5.0, 520.0)}


@pytest.mark.parametrize("traded_today", [True, False])
def test_a_settled_delivery_leg_counts_what_it_traded_today(client, traded_today):
    undecided()
    if traded_today:
        trade("1", "SELL", 20, 520.0)
        assert held(client) == {("EMA Cross", True): (-20.0, 520.0)}

    settle_undecided("EMA Cross", book.LIVE, USER)

    assert held(client) == ({("EMA Cross", True): (-20.0, None)} if traded_today else {})
    (leg,) = book.get_strategy_legs(book.LIVE)
    assert leg["quantity"] == (30.0 if traded_today else 50.0)


# The names OpenAlgo's own screens give an order.

#: Names in the same code that no order dialog sends: alerts a trader copies to
#: another platform, a Flow node's option strategy, and a log line without one.
NOT_AN_ORDER_BY_HAND = {
    "GoCharting Alert",
    "Strategy",
    "TradingView Line Alert",
    "TradingView Strategy",
    "Unknown",
    "straddle",
    "strategy:",
}
NAMED_ON_A_SCREEN = re.compile(
    r"""(["']?)\bstrategy\1[ ]*[:=][ ]*["']([^"']+)["']"""
    r"""|STRATEGY\s*=\s*["']([^"']+)["']"""
    r"""|placeBasketOrder\(\s*\w+,\s*["']([^"']+)["']"""
    r"""|get\("strategy",\s*"([^"]+)"\)"""
)


def test_every_name_an_order_dialog_sends_is_known_as_a_page():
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

    sent_by_the_server = {"GTT", "AUTO_SQUARE_OFF", book.NO_STRATEGY}
    assert found - NOT_AN_ORDER_BY_HAND == set(service.PAGE_NAMES) - sent_by_the_server


# Close and Close All on the page, when another tab has changed the mode since.

CLOSES = {"/close_position": SBIN, "/close_all_positions": {}}


@pytest.fixture
def closes(client, monkeypatch):
    """Where a close was sent. The mode is read by the code itself."""
    sent: list[str] = []
    accepted = {"status": "success", "message": "done"}

    class Broker:
        @staticmethod
        def place_smartorder_api(_order, _auth_token):
            sent.append("live")
            return None, accepted, "1"

        @staticmethod
        def close_all_positions(_api_key, _auth_token):
            sent.append("live")
            return accepted, 200

    def in_the_sandbox(*_order):
        sent.append("sandbox")
        return True, accepted, 200

    monkeypatch.setattr(orders_views, "get_auth_token", lambda _user: "token")
    monkeypatch.setattr(orders_views, "get_api_key_for_tradingview", lambda _user: "key")
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda _user: "key")
    monkeypatch.setattr(
        orders_views,
        "dynamic_import",
        lambda *_: {"place_smartorder_api": Broker.place_smartorder_api},
    )
    monkeypatch.setattr(order_router, "hold_for_approval", lambda *_: None)
    monkeypatch.setattr(smart_order_service, "get_auth_token_broker", lambda _key: ("token", "any"))
    for module in (close_service, smart_order_service):
        monkeypatch.setattr(module, "import_broker_module", lambda _broker: Broker)
    monkeypatch.setattr(close_service.bus, "publish", lambda _event: None)
    monkeypatch.setattr(latency_monitor, "_log_latency_async", lambda *_, **__: None)
    monkeypatch.setattr(sandbox_service, "sandbox_place_smart_order", in_the_sandbox)
    monkeypatch.setattr(sandbox_service, "sandbox_close_position", in_the_sandbox)
    return sent


def now_in(monkeypatch, mode, then=None):
    """Put OpenAlgo in a mode, and in ``then`` as soon as the mode has been read once."""

    class Setting(dict):
        reads = 0

        def get(self, _key, _default=None):
            self.reads += 1
            return (mode if self.reads == 1 or then is None else then) == "sandbox"

    monkeypatch.setattr(settings_db, "_settings_cache", Setting())


@pytest.mark.parametrize("route", CLOSES)
@pytest.mark.parametrize("mode", ["live", "sandbox"])
@pytest.mark.parametrize("named", [True, False])
def test_a_close_goes_to_the_mode_openalgo_is_in(client, closes, monkeypatch, route, mode, named):
    now_in(monkeypatch, mode)

    answer = client.post(route, json={**CLOSES[route], **({"mode": mode} if named else {})})

    assert (answer.status_code, closes) == (200, [mode])


@pytest.mark.parametrize("route", CLOSES)
@pytest.mark.parametrize(
    ("screen", "now", "label"), [("sandbox", "live", "Live"), ("live", "sandbox", "Sandbox")]
)
def test_a_close_pressed_in_the_other_mode_closes_nothing(
    client, closes, monkeypatch, route, screen, now, label
):
    now_in(monkeypatch, now)

    answer = client.post(route, json={**CLOSES[route], "mode": screen})

    assert (answer.status_code, closes) == (409, [])
    assert answer.get_json() == {
        "status": "error",
        "code": "mode_changed",
        "mode": now,
        "message": f"OpenAlgo is now in {label} mode. Nothing was closed.",
    }


@pytest.mark.parametrize("route", CLOSES)
@pytest.mark.parametrize("unknown", ["analyze", "", "LIVE", None, True, ["live"]])
def test_a_close_that_names_no_known_mode_closes_nothing(
    client, closes, monkeypatch, route, unknown
):
    now_in(monkeypatch, "live")

    answer = client.post(route, json={**CLOSES[route], "mode": unknown})

    assert (answer.status_code, closes) == (400, [])


@pytest.mark.parametrize("route", CLOSES)
@pytest.mark.parametrize(("mode", "then"), [("sandbox", "live"), ("live", "sandbox")])
def test_a_close_never_reaches_a_mode_that_was_switched_to_while_it_was_sent(
    client, closes, monkeypatch, route, mode, then
):
    now_in(monkeypatch, mode, then)

    client.post(route, json={**CLOSES[route], "mode": mode})

    assert then not in closes


def test_close_all_needs_no_body(client, closes, monkeypatch):
    now_in(monkeypatch, "live")

    assert (client.post("/close_all_positions").status_code, closes) == (200, ["live"])
