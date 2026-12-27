"""Keep Live and Sandbox apart in a strategy book from before it stored the mode.

The rows already there say nothing about the mode, so it is worked out from
what the platform recorded elsewhere, and a row is given a mode only when every
trace of it points the same way:

* the sandbox's own orders: an id found there is a Sandbox order;
* the form of the id: a sandbox id is always 14 digits, the date first
  (YYMMDD), so an id of any other form is a broker's. The reverse proves
  nothing, because Noren brokers number their orders the same way;
* the order logs, which are two tables, one per mode, and outlive both a
  sandbox reset and the book's own order tags.

A leg is Live or Sandbox when its order tags and every logged order of that
strategy in that contract agree. Otherwise it is undecided: kept with its
figures, which go on counting in both modes until the trader says which one it
was. An upgrade must not change what a strategy reads about a position it holds:
its exit would stop firing, or its entry would buy a second time.

Known limit: sandbox trades older than the tag retention are missed when both
the sandbox was reset and the analyzer log was cleared since.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Index, MetaData, Table, bindparam, func, insert, inspect, select, update
from sqlalchemy.exc import SQLAlchemyError

from database.strategy_book_db import (
    LIVE,
    SANDBOX,
    UNDECIDED,
    StrategyOrderTag,
    StrategyPendingFill,
    StrategyPosition,
)
from utils.logging import get_logger

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection, Engine

logger = get_logger(__name__)

POSITIONS = StrategyPosition.__table__
TAGS = StrategyOrderTag.__table__
PENDING = StrategyPendingFill.__table__
ADD_MODE = {
    "strategy_order_tags": (
        "ALTER TABLE strategy_order_tags ADD COLUMN mode VARCHAR(10) DEFAULT 'undecided' NOT NULL"
    ),
    "strategy_pending_fills": (
        "ALTER TABLE strategy_pending_fills "
        "ADD COLUMN mode VARCHAR(10) DEFAULT 'undecided' NOT NULL"
    ),
    "strategy_positions": (
        "ALTER TABLE strategy_positions ADD COLUMN mode VARCHAR(10) DEFAULT 'undecided' NOT NULL"
    ),
}
LEG_KEY = ("user_id", "strategy", "symbol", "exchange", "product")

#: The logged calls that place orders. Others name an order id too, and one of
#: them (a status query) is answered in whichever mode the platform is in, not
#: the mode the order was sent in.
PLACING = (
    "placeorder",
    "placesmartorder",
    "basketorder",
    "splitorder",
    "optionsorder",
    "optionsmultiorder",
)

_SANDBOX_ID = re.compile(r"(\d{6})\d{8}")


def _set_by_key() -> defaultdict[Any, set[str]]:
    return defaultdict(set)


@dataclass
class Evidence:
    """The modes each order id, and each strategy's orders in a contract, are known from."""

    orders: defaultdict[str, set[str]] = field(default_factory=_set_by_key)
    contracts: defaultdict[tuple[str, str], set[str]] = field(default_factory=_set_by_key)
    #: False when the sandbox's orders could not be read. A leg without a trace
    #: of Sandbox may then still have one, so none is called Live.
    sandbox_read: bool = True

    def mode_of_order(self, orderid: str) -> str:
        known = set(self.orders.get(orderid, ()))
        if not may_be_sandbox_id(orderid):
            known.add(LIVE)
        return _only(known)

    def mode_of_leg(self, strategy: str, symbol: str, booked: set[str]) -> str:
        """``booked`` are the modes of the orders known to have filled into it."""
        mode = _only(self.contracts.get((strategy, symbol), set()) | booked)
        return UNDECIDED if mode == LIVE and not self.sandbox_read else mode


@dataclass(frozen=True)
class Outcome:
    """How many legs and order tags went to each mode."""

    legs: Counter[str]
    orders: Counter[str]


def may_be_sandbox_id(orderid: str) -> bool:
    """Whether the sandbox could have issued this id. A broker could have too."""
    form = _SANDBOX_ID.fullmatch(orderid)
    if form is None:
        return False
    try:
        datetime.strptime(form[1], "%y%m%d")
    except ValueError:
        return False
    return True


def _only(known: set[str]) -> str:
    return next(iter(known)) if len(known) == 1 else UNDECIDED


def tables_without_mode(engine: Engine) -> list[Table]:
    """The book's tables that do not store the mode yet. A missing table is not one."""
    found = inspect(engine)
    present = set(found.get_table_names())
    return [
        table
        for table in (TAGS, PENDING, POSITIONS)
        if table.name in present
        and "mode" not in {column["name"] for column in found.get_columns(table.name)}
    ]


def separate_modes(engine: Engine, sandbox_engine: Engine | None) -> Outcome | None:
    """Add the mode to the book's tables and decide it for the rows already there.

    One transaction: an interrupted run leaves the book as it was and the next
    one starts over. Ids and figures are kept.

    Args:
        engine: The database holding the strategy book and the order logs.
        sandbox_engine: The sandbox database, or None when there is none yet.

    Returns:
        What was decided, or None when the modes were already kept apart.
    """
    if not tables_without_mode(engine):
        return None
    evidence = _gather(engine, sandbox_engine)
    with _write_transaction(engine) as conn:
        for table in tables_without_mode(engine):
            conn.exec_driver_sql(ADD_MODE[table.name])
        outcome = _decide(conn, evidence)
        _widen_order_key(conn)
        _widen_leg_key(conn)
    logger.info("Strategy book: Live and Sandbox are kept apart from now on")
    return outcome


@contextmanager
def _write_transaction(engine: Engine) -> Iterator[Connection]:
    """A transaction that covers schema changes on SQLite too.

    Python's sqlite3 opens a transaction only before a write to rows, so an
    ALTER TABLE would commit by itself; its own handling is turned off for this
    connection and the transaction is opened by hand.
    """
    with engine.connect() as conn:
        if conn.dialect.name == "sqlite":
            driver: Any = conn.connection.driver_connection
            driver.isolation_level = None
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        yield conn
        conn.commit()


def _gather(engine: Engine, sandbox_engine: Engine | None) -> Evidence:
    evidence = Evidence()
    with engine.connect() as conn:
        if not conn.scalar(select(func.count()).select_from(POSITIONS)) and not conn.scalar(
            select(func.count()).select_from(TAGS)
        ):
            return evidence
    if sandbox_engine is not None:
        try:
            _add_sandbox_orders(sandbox_engine, evidence)
        except SQLAlchemyError as exc:
            evidence.sandbox_read = False
            logger.warning(
                f"Strategy book: the sandbox database could not be read ({type(exc).__name__}), "
                "so no position a strategy already holds is taken to be Live only"
            )
    _add_logged_orders(engine, evidence)
    return evidence


def _add_sandbox_orders(sandbox_engine: Engine, evidence: Evidence) -> None:
    from database.sandbox_db import SandboxOrders

    if SandboxOrders.__tablename__ not in inspect(sandbox_engine).get_table_names():
        return
    with sandbox_engine.connect() as conn:
        for orderid, strategy, symbol in conn.execute(
            select(SandboxOrders.orderid, SandboxOrders.strategy, SandboxOrders.symbol)
        ):
            evidence.orders[orderid].add(SANDBOX)
            evidence.contracts[(strategy or "").strip(), symbol].add(SANDBOX)


def _add_logged_orders(engine: Engine, evidence: Evidence) -> None:
    from database.analyzer_db import AnalyzerLog
    from database.apilog_db import OrderLog

    present = set(inspect(engine).get_table_names())
    logs: tuple[tuple[Any, str], ...] = ((OrderLog, LIVE), (AnalyzerLog, SANDBOX))
    with engine.connect() as conn:
        for log, mode in logs:
            if log.__tablename__ not in present:
                continue
            for request_text, response_text in conn.execute(
                select(log.request_data, log.response_data).where(log.api_type.in_(PLACING))
            ):
                try:
                    request, response = json.loads(request_text), json.loads(response_text)
                except ValueError:
                    logger.debug("Strategy book: a logged order that is not JSON was passed over")
                    continue
                placed = set(_values(response, "orderid"))
                if not placed or not isinstance(request, dict):
                    continue
                for orderid in placed:
                    evidence.orders[orderid].add(mode)
                strategy = str(request.get("strategy") or "").strip()
                for symbol in {*_values(request, "symbol"), *_values(response, "symbol")}:
                    evidence.contracts[strategy, symbol].add(mode)


def _values(payload: Any, key: str) -> Iterator[str]:
    """Every non-empty value under ``key``, at any depth of a logged payload."""
    if isinstance(payload, dict):
        if payload.get(key):
            yield str(payload[key])
        for value in payload.values():
            yield from _values(value, key)
    elif isinstance(payload, list):
        for value in payload:
            yield from _values(value, key)


def _decide(conn: Connection, evidence: Evidence) -> Outcome:
    # Named columns: an older table may still lack applied_notional here.
    leg = (TAGS.c[name] for name in LEG_KEY)
    tags = (
        conn.execute(
            select(TAGS.c.id, TAGS.c.orderid, TAGS.c.applied_quantity, *leg).where(
                TAGS.c.mode == UNDECIDED
            )
        )
        .mappings()
        .all()
    )
    tag_modes = {tag["id"]: evidence.mode_of_order(tag["orderid"]) for tag in tags}

    booked: defaultdict[tuple[Any, ...], set[str]] = defaultdict(set)
    for tag in tags:
        if tag["applied_quantity"]:
            booked[_leg_key(tag)].add(tag_modes[tag["id"]])

    legs = conn.execute(select(POSITIONS).where(POSITIONS.c.mode == UNDECIDED)).mappings().all()
    leg_modes = {
        leg["id"]: evidence.mode_of_leg(leg["strategy"], leg["symbol"], booked[_leg_key(leg)])
        for leg in legs
    }

    _store_modes(conn, TAGS, tag_modes)
    _store_modes(conn, POSITIONS, leg_modes, updated_at=POSITIONS.c.updated_at)
    return Outcome(legs=Counter(leg_modes.values()), orders=Counter(tag_modes.values()))


def _leg_key(row: Any) -> tuple[Any, ...]:
    return tuple(row[name] for name in LEG_KEY)


def _store_modes(conn: Connection, table: Table, modes: dict[int, str], **kept: Any) -> None:
    decided = [{"row": row, "decided": mode} for row, mode in modes.items() if mode != UNDECIDED]
    if decided:
        conn.execute(
            update(table)
            .where(table.c.id == bindparam("row"))
            .values(mode=bindparam("decided"), **kept),
            decided,
        )


def _widen_order_key(conn: Connection) -> None:
    """One tag per order id and mode, in place of one per order id."""
    present = {index["name"] for index in inspect(conn).get_indexes(TAGS.name)}
    if "ix_strategy_order_tags_orderid" in present:
        conn.exec_driver_sql("DROP INDEX ix_strategy_order_tags_orderid")
    wanted: Index = next(index for index in TAGS.indexes if index.name == "uq_strategy_order_tag")
    if wanted.name not in present:
        wanted.create(conn)


def _widen_leg_key(conn: Connection) -> None:
    """One leg per contract and mode, in place of one per contract."""
    keys = inspect(conn).get_unique_constraints(POSITIONS.name)
    if any("mode" in key["column_names"] for key in keys):
        return
    if conn.dialect.name == "sqlite":
        _rebuild_positions(conn)
        return
    conn.exec_driver_sql("ALTER TABLE strategy_positions DROP CONSTRAINT uq_strategy_leg")
    conn.exec_driver_sql(
        "ALTER TABLE strategy_positions ADD CONSTRAINT uq_strategy_leg "
        "UNIQUE (user_id, strategy, symbol, exchange, product, mode)"
    )


def _rebuild_positions(conn: Connection) -> None:
    """SQLite cannot change a table's constraint, so the rows move to a new table."""
    old = Table(POSITIONS.name, MetaData(), autoload_with=conn)
    rows = [dict(row) for row in conn.execute(select(old)).mappings()]
    for index in old.indexes:
        index.drop(conn)
    conn.exec_driver_sql("ALTER TABLE strategy_positions RENAME TO strategy_positions_before_modes")
    POSITIONS.create(conn)
    if rows:
        conn.execute(insert(POSITIONS), rows)
    moved = conn.scalar(select(func.count()).select_from(POSITIONS))
    if moved != len(rows):
        raise RuntimeError(f"Only {moved} of {len(rows)} strategy legs were copied")
    conn.exec_driver_sql("DROP TABLE strategy_positions_before_modes")
