"""A crypto price keeps every digit in the sandbox; an Indian one reads at two, as before."""

from __future__ import annotations

import random
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import COIN, FUTURE, Ledger, close_account, open_account
from sqlalchemy import DECIMAL, Column, Integer, String, false, insert, select, type_coerce
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from test_gthread_sandbox_support import release_sessions, run_in_thread

USER = "sandbox_crypto_prices"
PRICES = ["0.0849", "0.00001234", "0.000000001", "95000.5", "101.666666666667", "0.10", "7.00"]


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    open_account(monkeypatch, USER)
    yield Ledger(USER)
    close_account()


@pytest.fixture
def database_that_rounds(monkeypatch: pytest.MonkeyPatch, ledger: Ledger) -> Ledger:
    """The rules as they are on PostgreSQL, which keeps two places of a DECIMAL(10, 2)."""
    from database import sandbox_types

    monkeypatch.setattr(sandbox_types, "keeps_full_numbers", lambda: False)
    return ledger


def _coin(ledger: Ledger, action: str, price: str, ltp: str, **more: Any) -> str:
    where = {"symbol": COIN, "exchange": "CRYPTO", "product": "NRML", **more}
    return ledger.place(action, 10, float(price), ltp=float(ltp), **where)


# ---------------------------------------------------------------------------
# What the columns read back
# ---------------------------------------------------------------------------


def _price_columns() -> list[Column[Any]]:
    from database.sandbox_db import Base
    from database.sandbox_types import SandboxPrice

    tables = Base.metadata.sorted_tables
    return [c for table in tables for c in table.columns if isinstance(c.type, SandboxPrice)]


def test_every_order_trade_position_and_gtt_price_is_covered() -> None:
    assert {str(column) for column in _price_columns()} == {
        "sandbox_orders.price",
        "sandbox_orders.trigger_price",
        "sandbox_orders.average_price",
        "sandbox_trades.price",
        "sandbox_positions.average_price",
        "sandbox_positions.ltp",
        "sandbox_gtt.last_price",
        "sandbox_gtt_legs.trigger_price",
        "sandbox_gtt_legs.price",
    }


def _filler(column: Column[Any]) -> Any:
    known = {
        "action": "BUY",
        "price_type": "LIMIT",
        "order_status": "open",
        "product": "NRML",
        "trigger_type": "single",
        "trigger_direction": "above",
        "leg_status": "active",
        "pricetype": "LIMIT",
    }
    if column.name in known:
        return known[column.name]
    return "x" if isinstance(column.type, String) else 1


def _read_back(column: Column[Any], exchange: str, prices: list[Decimal]) -> list[list[Any]]:
    """Each price in a fresh in-memory database, read in every way a query can name it.

    The first list is the column on its own and the second is how 2.0.4.4 read
    it. Then come the column under a label and an alias of its table, and beside
    each table of the sandbox.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from database.sandbox_db import Base, SandboxGTT

    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    table = column.table
    needed = [
        c
        for c in table.columns
        if not c.nullable and not c.primary_key and c.default is None and c.name != column.name
    ]
    with engine.begin() as conn:
        if "exchange" not in table.c:
            parents = [
                {"gtt_id": f"x{i}", "exchange": exchange, "last_price": 1}
                for i in range(len(prices))
            ]
            gtt = SandboxGTT.__table__
            required = [c for c in gtt.columns if not c.nullable and not c.primary_key]
            fill = {c.name: _filler(c) for c in required if c.default is None}
            conn.execute(insert(gtt), [{**fill, **parent} for parent in parents])
        for i, price in enumerate(prices):
            row = {c.name: _filler(c) for c in needed}
            row |= {
                c.name: f"x{i}" for c in table.columns if c.unique or c.name in ("gtt_id", "symbol")
            }
            row |= {"exchange": exchange} if "exchange" in table.c else {}
            row |= {c.name: i for c in table.columns if c.unique and isinstance(c.type, Integer)}
            conn.execute(insert(table).values({**row, column.name: price}))
        as_before: Any = type_coerce(column, DECIMAL(10, 2))
        alias = table.alias()
        queries = [
            *(select(wanted).order_by(table.c.id) for wanted in (column, as_before)),
            select(column.label("shown")).order_by(table.c.id),
            select(alias.c[column.name]).order_by(alias.c.id),
            *(
                select(column).select_from(table.outerjoin(other, false())).order_by(table.c.id)
                for other in Base.metadata.sorted_tables
                if other is not table
            ),
        ]
        reads = [[row[0] for row in conn.execute(query)] for query in queries]
    engine.dispose()
    return reads


@pytest.mark.parametrize("column", _price_columns(), ids=str)
@pytest.mark.parametrize("exchange", ["NSE", "NFO", "MCX", "CDS"])
def test_an_indian_price_reads_to_the_digit_as_it_did(column: Column[Any], exchange: str) -> None:
    pick = random.Random(f"{column}{exchange}")  # noqa: S311  # test data
    prices = [
        Decimal(str(round(pick.uniform(0.01, 99999), pick.choice([0, 1, 2, 3, 4, 12]))))
        for _ in range(400)
    ]
    now, before, *others = _read_back(column, exchange, prices)
    assert [str(price) for price in now] == [str(price) for price in before]
    assert all(other == now for other in others)


@pytest.mark.parametrize("column", _price_columns(), ids=str)
def test_a_crypto_price_reads_in_full(column: Column[Any]) -> None:
    now, _before, *others = _read_back(column, "CRYPTO", [Decimal(price) for price in PRICES])
    assert now == [Decimal(price) for price in PRICES]
    assert all(other == now for other in others)
    assert [str(price) for price in now[-2:]] == ["0.10", "7.00"]


def test_the_tables_are_declared_as_they_were() -> None:
    for column in _price_columns():
        ddl = str(CreateTable(column.table).compile(dialect=postgresql.dialect()))
        assert f"{column.name} DECIMAL(10, 2)" in ddl


def test_a_price_is_found_by_the_value_it_reads_as(ledger: Ledger) -> None:
    from database.sandbox_db import SandboxOrders

    order = _coin(ledger, "BUY", "0.0461", "0.0465")

    def look() -> tuple[Any, ...]:
        entity = SandboxOrders.query.filter_by(orderid=order).one()
        found = SandboxOrders.query.filter(SandboxOrders.price == entity.price).with_entities(
            SandboxOrders.orderid, SandboxOrders.price
        )
        return tuple(found.filter(SandboxOrders.user_id == USER).one())

    assert run_in_thread(look) == (order, Decimal("0.0461"))


# ---------------------------------------------------------------------------
# What a trader gets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "trigger", "limit", "untouched", "touched"),
    [
        ("BUY", "0.0849", "0.0900", "0.0812", "0.0850"),
        ("SELL", "0.0849", "0.0800", "0.0890", "0.0848"),
    ],
)
@pytest.mark.parametrize("kind", ["SL", "SL-M"])
def test_a_crypto_stop_waits_for_its_own_trigger(
    ledger: Ledger, kind: str, action: str, trigger: str, limit: str, untouched: str, touched: str
) -> None:
    more = {"price_type": kind, "trigger": float(trigger)}
    stop = _coin(ledger, action, limit if kind == "SL" else "0", untouched, **more)
    ledger.tick(float(untouched), stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(float(touched), stop)
    assert ledger.order(stop)["fills"] == [Decimal(touched)]


def test_a_crypto_limit_below_the_market_rests_and_fills_at_its_price(ledger: Ledger) -> None:
    order = _coin(ledger, "BUY", "0.0461", "0.0465")
    ledger.tick(0.0462, order)
    assert ledger.order(order)["status"] == "open"
    ledger.tick(0.0460, order)
    assert ledger.order(order)["fills"] == [Decimal("0.0461")]


def test_a_small_change_to_a_crypto_trigger_is_a_change(ledger: Ledger) -> None:
    waiting = _coin(ledger, "BUY", "0.0900", "0.0812", price_type="SL", trigger=0.0849)
    assert ledger.modify(waiting, trigger_price=0.0851)[0]
    ledger.tick(0.0850, waiting)
    assert ledger.order(waiting)["fills"] == []

    fired = _coin(ledger, "BUY", "0.0855", "0.0812", price_type="SL", trigger=0.0849)
    ledger.tick(0.0870, fired)
    assert ledger.modify(fired, trigger_price=0.0849)[0]
    ok, response, _ = ledger.modify(fired, trigger_price=0.0851)
    assert not ok
    assert "already triggered" in response["message"]


def test_a_trigger_that_moves_within_a_cent_is_a_change(ledger: Ledger) -> None:
    fired = _coin(ledger, "BUY", "0.0855", "0.0750", price_type="SL", trigger=0.08)
    ledger.tick(0.0870, fired)
    ok, response, _ = ledger.modify(fired, trigger_price=0.0811)
    assert not ok
    assert "already triggered" in response["message"]


def test_the_books_and_the_cost_report_show_the_price_in_full(ledger: Ledger) -> None:
    from sqlalchemy import func

    from database.sandbox_db import SandboxTrades, db_session
    from sandbox.charge_manager import cost_report
    from sandbox.order_manager import OrderManager
    from sandbox.position_manager import PositionManager

    order = _coin(ledger, "BUY", "0.0461", "0.0461")
    resting = _coin(ledger, "BUY", "0.0402", "0.0461", price_type="LIMIT")

    def books() -> dict[str, Any]:
        day = db_session.query(func.date(SandboxTrades.trade_timestamp)).filter_by(orderid=order)
        on = __import__("datetime").date.fromisoformat(day.scalar())
        status = OrderManager(USER).get_order_status(order)[1]["data"]
        listed = OrderManager(USER).get_orderbook()[1]["data"]["orders"]
        trade = PositionManager(USER).get_tradebook()[1]["data"][0]
        position = PositionManager(USER).get_position_for_symbol(COIN, "CRYPTO", "NRML")
        return {
            "status": status["average_price"],
            "orders": {row["orderid"]: row["price"] for row in listed},
            "trade": (trade["price"], trade["average_price"]),
            "position": position["average_price"],
            "report": cost_report(USER, on, on)["trades"][0]["price"],
        }

    assert run_in_thread(books) == {
        "status": 0.0461,
        "orders": {resting: 0.0402},
        "trade": (0.0461, 0.0461),
        "position": 0.0461,
        "report": 0.0461,
    }


def test_a_crypto_gtt_fires_at_its_own_trigger(ledger: Ledger) -> None:
    from database.sandbox_db import SandboxGTTLeg
    from sandbox.gtt_manager import GTTManager, leg_is_triggered_by

    def place_and_read() -> tuple[Decimal, Decimal, list[bool], dict[str, Any]]:
        ok, response, _ = GTTManager(USER).place_gtt(_gtt("0.0849", "0.0851"), 0.0812)
        assert ok, response
        leg = SandboxGTTLeg.query.filter_by(gtt_id=response["trigger_id"]).one()
        fires = [
            leg_is_triggered_by(leg.trigger_direction, leg.trigger_price, ltp)
            for ltp in (0.0812, 0.0848, 0.0849)
        ]
        shown = GTTManager(USER).list_gtts()[1]["data"][0]
        return leg.trigger_price, leg.price, fires, shown

    trigger, price, fires, shown = run_in_thread(place_and_read)
    assert (trigger, price) == (Decimal("0.0849"), Decimal("0.0851"))
    assert fires == [False, False, True]
    assert (shown["trigger_prices"], shown["last_price"]) == ([0.0849], 0.0812)


def _gtt(trigger: str, price: str, **changes: Any) -> dict[str, Any]:
    return {
        "trigger_type": "SINGLE",
        "symbol": COIN,
        "exchange": "CRYPTO",
        "action": "BUY",
        "product": "NRML",
        "quantity": 10,
        "pricetype": "LIMIT",
        "price": float(price),
        "triggerprice_tg": float(trigger),
        **changes,
    }


# ---------------------------------------------------------------------------
# A database that rounds as it saves
# ---------------------------------------------------------------------------


@pytest.fixture
def rounded_on_save(database_that_rounds: Ledger) -> Iterator[Ledger]:
    """SQLite made to keep two places of every price, as PostgreSQL does."""
    from database.sandbox_db import engine

    names: dict[str, list[str]] = {}
    for column in _price_columns():
        names.setdefault(column.table.name, []).append(column.name)
    created = []
    with engine.begin() as conn:
        for table, columns in names.items():
            rounded = ", ".join(f"{name} = round({name}, 2)" for name in columns)
            for event in ("INSERT", f"UPDATE OF {', '.join(columns)}"):
                created.append(f"two_places_{table}_{event[:6]}")
                conn.exec_driver_sql(
                    f"CREATE TRIGGER {created[-1]} AFTER {event} ON {table} "
                    f"BEGIN UPDATE {table} SET {rounded} WHERE id = NEW.id; END"
                )
    yield database_that_rounds
    release_sessions()
    with engine.begin() as conn:
        for trigger in created:
            conn.exec_driver_sql(f"DROP TRIGGER {trigger}")


@pytest.mark.parametrize("kind", ["SL", "SL-M"])
@pytest.mark.parametrize(
    ("action", "trigger", "limit", "untouched", "touched", "filled"),
    [
        ("BUY", "0.09", "0.10", "0.0899", "0.0903", "0.09"),
        ("SELL", "0.09", "0.08", "0.0901", "0.0897", "0.09"),
    ],
)
def test_a_stop_there_fires_at_the_trigger_its_order_shows(
    rounded_on_save: Ledger,
    kind: str,
    action: str,
    trigger: str,
    limit: str,
    untouched: str,
    touched: str,
    filled: str,
) -> None:
    ledger = rounded_on_save
    more = {"price_type": kind, "trigger": float(trigger)}
    stop = _coin(ledger, action, limit if kind == "SL" else "0", untouched, **more)
    assert ledger.order(stop)["trigger"] == Decimal(trigger)

    ledger.tick(float(untouched), stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(float(touched), stop)
    assert ledger.order(stop)["fills"] == [Decimal(filled)]


def test_a_stop_there_that_ran_past_its_limit_waits_and_fills_at_the_limit_it_shows(
    rounded_on_save: Ledger,
) -> None:
    ledger = rounded_on_save
    stop = _coin(ledger, "BUY", "0.10", "0.0850", price_type="SL", trigger=0.09)
    ledger.tick(0.1049, stop)
    ledger.tick(0.1001, stop)
    assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == ("open", [])
    assert "already triggered" in ledger.modify(stop, trigger_price=0.12)[1]["message"]
    ledger.tick(0.0999, stop)
    assert ledger.order(stop)["fills"] == [Decimal("0.10")]


def test_a_gtt_there_fires_at_the_trigger_it_shows_whatever_its_last_price_rounds_to(
    rounded_on_save: Ledger,
) -> None:
    from database.sandbox_db import SandboxGTTLeg
    from sandbox.gtt_manager import GTTManager, leg_is_triggered_by

    def place_and_read() -> tuple[dict[str, Any], list[bool]]:
        manager = GTTManager(rounded_on_save.user)
        ok, response, _ = manager.place_gtt(_gtt("0.09", "0.10"), 0.0899)
        assert ok, response
        leg = SandboxGTTLeg.query.filter_by(gtt_id=response["trigger_id"]).populate_existing().one()
        fires = [
            leg_is_triggered_by(leg.trigger_direction, leg.trigger_price, ltp)
            for ltp in (0.0899, 0.09, 0.0901)
        ]
        return manager.list_gtts()[1]["data"][0], fires

    shown, fires = run_in_thread(place_and_read)
    assert (shown["trigger_prices"], shown["last_price"]) == ([0.09], 0.09)
    assert fires == [False, True, True]


def test_such_a_database_refuses_a_crypto_price_it_would_round(
    database_that_rounds: Ledger,
) -> None:
    from sandbox.gtt_manager import GTTManager
    from sandbox.order_manager import OrderManager

    order = {"symbol": COIN, "exchange": "CRYPTO", "action": "BUY", "quantity": 10}
    order |= {"price": 0.0849, "price_type": "LIMIT", "product": "NRML"}
    refused = run_in_thread(lambda: OrderManager(USER).place_order(order))
    gtt_refused = run_in_thread(lambda: GTTManager(USER).place_gtt(_gtt("0.0849", "0.09"), 0.08))
    kept = _coin(database_that_rounds, "BUY", "0.08", "0.09")
    changed = database_that_rounds.modify(kept, price=0.0849)

    def change_gtt() -> tuple[bool, dict[str, Any], int]:
        ok, response, _ = GTTManager(USER).place_gtt(_gtt("0.09", "0.10"), 0.08)
        assert ok, response
        return GTTManager(USER).modify_gtt(response["trigger_id"], _gtt("0.0849", "0.10"))

    gtt_changed = run_in_thread(change_gtt)

    for ok, response, status in (refused, gtt_refused, changed, gtt_changed):
        assert (ok, status) == (False, 400)
        assert "keeps two decimals, so it cannot hold the price 0.0849" in response["message"]
    assert database_that_rounds.order(kept)["price"] == Decimal("0.08")


def test_such_a_database_treats_indian_orders_as_before(database_that_rounds: Ledger) -> None:
    order = database_that_rounds.place(
        "BUY", 10, 84.1275, ltp=85, symbol=FUTURE, exchange="NFO", product="NRML"
    )
    assert database_that_rounds.order(order)["price"] == Decimal("84.13")


def test_such_a_database_is_not_asked_for_a_price_as_text(database_that_rounds: Ledger) -> None:
    from database.sandbox_db import SandboxOrders

    statement = select(SandboxOrders.price).compile(dialect=postgresql.dialect())
    assert "CASE" not in str(statement)
