# database/strategy_book_db.py
"""
Per-strategy position book and P&L ledger.

The broker nets positions per `(symbol, exchange, product)` and knows nothing
about which strategy opened them, so two strategies trading the same contract
are indistinguishable downstream. This module keeps a parallel book keyed by
strategy so a workflow can ask "how is *this* strategy doing?" and exit on
its own P&L rather than the account's.

Design notes:

* **Live and Sandbox are two books.** Every row carries the mode its order was
  sent in, taken from the event, and every read names one. A strategy tried in
  Sandbox and then run Live under the same name would otherwise answer one
  figure mixed from both, and an exit trigger would act on it with real money.
  An order is known by its id and its mode together, because a sandbox id has
  the form Noren brokers use (YYMMDD and an eight-digit sequence).
* **A leg from before the modes were kept apart may be undecided.** It may hold
  Live trades, Sandbox trades or both. Until the trader says which
  (`strategy_book_undecided`) it counts in both modes, so that an upgrade by itself
  changes no figure. The leg stays as it was; ``StrategyCarriedLeg`` holds what
  it has come to in each mode with that mode's fills since.
  `database/strategy_book_migration.py` has the rule that decides the others.
* **Fed entirely from the event bus.** `order.placed` supplies the
  orderid -> strategy mapping (the only place the tag is known) and
  `order.update` supplies fills. Nothing in the order execution path is
  modified, so live trading is untouched by this feature.
* **Idempotent.** Order updates can arrive more than once - a broker feed and
  a postback may both report the same fill - so applied quantity is tracked
  per order and only the unseen delta is booked. This also makes partial
  fills fall out naturally.
* **Weighted-average cost**, matching how OpenAlgo and Indian brokers report
  `average_price`. A position flipping through zero realizes the closed leg
  and reopens the remainder at the fill price.
* **A leg ends with its position.** An intraday leg is flat from the next
  exchange day on (`_held`), except on a crypto venue, which carries MIS over.
  What the broker's square-off realized is not known, so nothing is booked for
  it. An order that closes a whole position (`record_closing_order`) ends what
  every leg in that contract held when it was recorded, at its own fill price,
  once it has filled completely. What fills before that is booked only if one
  leg was in the position: with several, whose it was is not known.
* **Delivery shares are holdings from the next exchange day on**, and the
  position book then lists only what that day trades (`_in_position`). A leg
  holds both, because its strategy does, so a close ends only the part in the
  position.
* **Realized P&L accumulates**; `today_realized` resets on the first fill of
  a new trading date, which keeps it aligned with the ~3 AM IST session
  rollover without needing a scheduler.

Unrealized P&L is deliberately *not* stored. It is a function of the last
traded price and would be stale the moment it was written; it is computed at
read time in `services/strategy_pnl_service.py`.
"""

import os
import threading
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Literal, NamedTuple, TypedDict

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    and_,
    false,
    inspect,
    or_,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.constants import CRYPTO_EXCHANGES
from utils.env_config import env_int
from utils.logging import get_logger
from utils.session import get_exchange_date, get_trading_session_date, last_exchange_date

logger = get_logger(__name__)

BookMode = Literal["live", "sandbox"]
LIVE: BookMode = "live"
SANDBOX: BookMode = "sandbox"
UNDECIDED = "undecided"

#: The strategy of an order that OpenAlgo placed without the name of one.
NO_STRATEGY = "(no strategy)"

# Serializes the read-modify-write of an order's applied-quantity watermark and
# its position row. The event bus dispatches on a thread pool, so concurrent
# updates for one order would otherwise double-book or lose a fill. Reentrant
# because draining a buffered fill re-enters apply_fill. Production is a single
# worker, so an in-process lock is sufficient.
_fill_lock = threading.RLock()

# Set once the tables exist. Reads must fail loudly rather than report an empty
# book: a strategy P&L of zero is indistinguishable from "flat and fine" to an
# exit trigger, so an uninitialized book must never be reported as one.
_initialized = False


class StrategyBookUnavailable(RuntimeError):
    """The per-strategy book could not be read, so its figures are unknown."""


engine = create_db_engine()

db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
Base.query = db_session.query_property()


class StrategyOrderTag(Base):
    """orderid -> strategy, captured when the order is placed.

    Fills arrive later carrying only an orderid, so without this the strategy
    that produced a trade cannot be recovered.
    """

    __tablename__ = "strategy_order_tags"
    __table_args__ = (Index("uq_strategy_order_tag", "orderid", "mode", unique=True),)

    id = Column(Integer, primary_key=True)
    orderid = Column(String(64), nullable=False)
    mode = Column(String(10), nullable=False, server_default=UNDECIDED)
    user_id = Column(String(64), nullable=False, index=True)
    strategy = Column(String(120), nullable=False, index=True)
    symbol = Column(String(64), nullable=False)
    exchange = Column(String(20), nullable=False)
    product = Column(String(20), nullable=False)
    # True for an order that closes the whole position in its contract. It has
    # no leg of its own: its fill ends the legs the strategies hold there.
    closes_position = Column(Boolean, nullable=False, default=False, server_default=false())
    # What that position held of each leg when the order was recorded, by leg id,
    # less what was booked since. None for a leg whose part is not known.
    legs_at_close = Column(JSON, nullable=True)
    # Cumulative quantity already booked for this order, so a repeated or
    # partial-fill update only contributes its unseen delta.
    applied_quantity = Column(Float, nullable=False, default=0.0)
    # Cumulative notional (quantity x price) already booked. Brokers report
    # `average_price` cumulatively, so the incremental price of a partial fill
    # must be derived from the change in notional - booking the delta at the
    # latest cumulative average corrupts the cost basis whenever partials
    # execute at different prices.
    applied_notional = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class StrategyPendingFill(Base):
    """A fill whose order tag had not been recorded yet.

    EventBus callbacks run on a shared pool, and in analyze mode an
    immediately marketable order publishes its fill from the sandbox engine
    *before* place_order_service publishes order.placed. Without buffering,
    such a fill finds no tag and is lost permanently.
    """

    __tablename__ = "strategy_pending_fills"

    id = Column(Integer, primary_key=True)
    orderid = Column(String(64), nullable=False, index=True)
    mode = Column(String(10), nullable=False, server_default=UNDECIDED)
    filled_quantity = Column(Float, nullable=False)
    average_price = Column(Float, nullable=False)
    action = Column(String(10), nullable=False)
    completes_order = Column(Boolean, nullable=False, default=False, server_default=false())
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class StrategyPosition(Base):
    """Open position and accumulated realized P&L for one strategy leg in one mode."""

    __tablename__ = "strategy_positions"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "strategy", "symbol", "exchange", "product", "mode", name="uq_strategy_leg"
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    strategy = Column(String(120), nullable=False, index=True)
    symbol = Column(String(64), nullable=False, index=True)
    exchange = Column(String(20), nullable=False)
    product = Column(String(20), nullable=False)
    mode = Column(String(10), nullable=False, server_default=UNDECIDED)
    # Signed: positive long, negative short.
    quantity = Column(Float, nullable=False, default=0.0)
    average_price = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    today_realized_pnl = Column(Float, nullable=False, default=0.0)
    #: The session of the last fill: today_realized_pnl is of that session.
    trade_date = Column(String(10), nullable=True)
    #: The exchange day of the last fill. NULL when an older version booked it.
    traded_on = Column(String(10), nullable=True)
    #: Held before the first fill of that day. NULL when that is not known.
    session_start_quantity = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class StrategyCarriedLeg(Base):
    """What an undecided leg has come to in one mode, with that mode's fills since.

    It cannot be worked out from the undecided leg and the mode's own when they
    are read: the average price and the realized P&L depend on the order of the
    fills. An exit at 110 and a new entry at 120 leave an average of 120, while
    the two finished legs put together would say the price of the first entry.
    """

    __tablename__ = "strategy_carried_legs"
    __table_args__ = (UniqueConstraint("leg_id", "mode", name="uq_strategy_carried_leg"),)

    id = Column(Integer, primary_key=True)
    #: The undecided row of strategy_positions.
    leg_id = Column(Integer, nullable=False)
    mode = Column(String(10), nullable=False)
    quantity = Column(Float, nullable=False, default=0.0)
    average_price = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    today_realized_pnl = Column(Float, nullable=False, default=0.0)
    #: The session of the last fill: today_realized_pnl is of that session.
    trade_date = Column(String(10), nullable=True)
    #: The exchange day of the last fill. NULL when an older version booked it.
    traded_on = Column(String(10), nullable=True)
    #: Held before the first fill of that day. NULL when that is not known.
    session_start_quantity = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class StrategyLeg(TypedDict):
    """One strategy's position in one contract, as the book holds it."""

    strategy: str
    symbol: str
    exchange: str
    product: str
    quantity: float
    average_price: float
    realized_pnl: float
    today_realized_pnl: float
    traded_today: bool
    #: Whether nothing was held before this exchange day's orders. False when that is not known.
    flat_overnight: bool
    updated_at: str | None


class UnfilledOrder(TypedDict):
    """An order a strategy placed that the book has not seen a fill for."""

    orderid: str
    strategy: str
    symbol: str
    exchange: str
    product: str
    placed_at: str
    placed_today: bool
    closes_position: bool
    booked_quantity: float
    booked_notional: float
    #: What a close still has to end, by strategy and product: 0 where that is not known.
    to_end: dict[tuple[str, str], float]


class FilledOrder(TypedDict):
    """An order the book counts. It records how much was filled, not whether it was bought or sold."""

    strategy: str
    symbol: str
    exchange: str
    product: str
    quantity: float
    closes_position: bool


class OpenBook(TypedDict):
    """What one user's strategies hold in one mode, for a page to show."""

    legs: list[StrategyLeg]
    #: The legs that were closed before this session in contracts that can be carried into it.
    closed_legs: list[StrategyLeg]
    unknown_legs: list[StrategyLeg]
    unfilled_orders: list[UnfilledOrder]
    undecided_legs: list[StrategyLeg]


def init_strategy_book_db() -> None:
    """Create tables if absent, then apply the migrations. Idempotent."""
    global _initialized
    from database import strategy_book_undecided
    from database.sandbox_db import engine as sandbox_engine
    from database.strategy_book_migration import separate_modes

    Base.metadata.create_all(bind=engine)
    add_missing_columns(engine)
    separate_modes(engine, sandbox_engine)
    strategy_book_undecided.take_back_mixed_legs()
    strategy_book_undecided.name_undecided_strategies()
    _prune_old_tags()
    _initialized = True
    logger.debug("Strategy book DB initialized")


def is_initialized() -> bool:
    """Whether the book is usable. False means its figures are unknown."""
    return _initialized


# One tag row exists per order, forever, and the key space is every order ever
# placed - so it needs a retention bound. An order cannot report new fills days
# after the fact, making anything past this window safe to drop.
_TAG_RETENTION = timedelta(days=env_int("STRATEGY_TAG_RETENTION_DAYS", 30, minimum=1))


def _prune_old_tags() -> None:
    """Drop order tags well past the point where new fills could arrive."""
    try:
        cutoff = datetime.now() - _TAG_RETENTION
        removed = (
            db_session.query(StrategyOrderTag)
            .filter(StrategyOrderTag.created_at < cutoff)
            .delete(synchronize_session=False)
        )
        # Committed whether or not anything matched. The DELETE opens SQLite's
        # write transaction the moment it runs, and a prune that matches
        # nothing is the ordinary case, so committing only when `removed` was
        # truthy left that transaction open on this thread's session.
        #
        # This runs from app startup, inside the single app context that wraps
        # the whole of `_init_databases_and_schedulers`. `teardown_appcontext`
        # therefore does not fire until every startup step has finished, so the
        # write lock was held straight through the ones that still had writing
        # to do. Every other writer on openalgo.db backed off for its full
        # budget and failed with "database is locked", strategy recovery among
        # them, which is how a run that was already finished stayed open across
        # every restart.
        db_session.commit()
        if removed:
            logger.info(f"Strategy book: pruned {removed} order tag(s) past retention")
    except Exception:
        db_session.rollback()
        logger.exception("Could not prune old order tags")
    finally:
        # Released here rather than left to the context teardown, which does
        # not run until the rest of startup has finished.
        db_session.remove()


#: Columns introduced after a table's first release, as (table, column, statement).
#: Each has a default in the database or takes NULL, so an older version, which
#: does not name them, can still write its rows.
_ADDED_COLUMNS = (
    (
        "strategy_order_tags",
        "applied_notional",
        text(
            "ALTER TABLE strategy_order_tags ADD COLUMN applied_notional FLOAT NOT NULL DEFAULT 0.0"
        ),
    ),
    (
        "strategy_order_tags",
        "closes_position",
        text(
            "ALTER TABLE strategy_order_tags "
            "ADD COLUMN closes_position BOOLEAN NOT NULL DEFAULT false"
        ),
    ),
    (
        "strategy_order_tags",
        "legs_at_close",
        text("ALTER TABLE strategy_order_tags ADD COLUMN legs_at_close JSON"),
    ),
    (
        "strategy_pending_fills",
        "completes_order",
        text(
            "ALTER TABLE strategy_pending_fills "
            "ADD COLUMN completes_order BOOLEAN NOT NULL DEFAULT false"
        ),
    ),
    (
        "strategy_positions",
        "traded_on",
        text("ALTER TABLE strategy_positions ADD COLUMN traded_on VARCHAR(10)"),
    ),
    (
        "strategy_positions",
        "session_start_quantity",
        text("ALTER TABLE strategy_positions ADD COLUMN session_start_quantity FLOAT"),
    ),
    (
        "strategy_carried_legs",
        "traded_on",
        text("ALTER TABLE strategy_carried_legs ADD COLUMN traded_on VARCHAR(10)"),
    ),
    (
        "strategy_carried_legs",
        "session_start_quantity",
        text("ALTER TABLE strategy_carried_legs ADD COLUMN session_start_quantity FLOAT"),
    ),
)


def add_missing_columns(bind: Engine) -> None:
    """Add columns introduced after a table's first release. Idempotent.

    create_all() only creates missing *tables*, so an install that already has
    them would otherwise never gain a column and every query against the model
    would fail. A failure therefore propagates, so the book stays uninitialized
    and startup retries it.
    """
    found = inspect(bind)
    tables = found.get_table_names()
    for table, column, statement in _ADDED_COLUMNS:
        if table not in tables or column in {c["name"] for c in found.get_columns(table)}:
            continue
        with bind.begin() as conn:
            conn.execute(statement)
        logger.info(f"Strategy book DB: added {table}.{column}")


def _session_date() -> str:
    """The current trading session's date (03:00 IST rollover), as ISO text.

    Not ``date.today()``: that is the server's local calendar date, which
    mislabels everything traded between midnight and the rollover and is not
    even IST on a host outside India.
    """
    try:
        return get_trading_session_date()
    except Exception:
        logger.exception("Could not resolve trading session date; falling back to local date")
        return datetime.now().date().isoformat()


def _exchange_day_of(created_at: datetime) -> str:
    """The exchange day a stored time falls in. The book stores the server's local time."""
    return get_exchange_date(created_at.astimezone())


def _traded_today(figures: Any) -> bool:
    """Whether the last fill of a leg was on the current exchange day.

    Of a fill an older version booked, only the session is known. It counts until
    the day that session ends in is over, so an open position is never taken as ended.
    """
    if figures.traded_on:
        return figures.traded_on == get_exchange_date()
    return bool(figures.trade_date) and get_exchange_date() <= last_exchange_date(
        figures.trade_date
    )


def _ends_with_its_day(row: Any) -> bool:
    """Whether a position in a leg's or an order's contract is intraday.

    The broker and the sandbox both square one off on its own day, without an
    order from the strategy. A crypto venue carries it over.
    """
    return row.product == "MIS" and row.exchange not in CRYPTO_EXCHANGES


def is_carried(row: Any) -> bool:
    """Whether the position book keeps a contract's position from one day to the next."""
    return row.product == "NRML" or row.exchange in CRYPTO_EXCHANGES


def _held(leg: Any, figures: Any) -> tuple[float, float]:
    """What a leg holds now: signed quantity and average price."""
    if _ends_with_its_day(leg) and not _traded_today(figures):
        return 0.0, 0.0
    return float(figures.quantity or 0), float(figures.average_price or 0)


def _in_position(leg: Any, figures: Any) -> float | None:
    """What the position book lists of a leg, signed, or None when that is not known.

    Of delivery shares it lists what the day traded: the rest are holdings.
    A crypto venue has no holdings, so what was bought stays in its position book.
    """
    quantity, _average = _held(leg, figures)
    if leg.product != "CNC" or leg.exchange in CRYPTO_EXCHANGES:
        return quantity
    if not _traded_today(figures):
        return 0.0
    before = figures.session_start_quantity
    return None if before is None else without_speck(quantity - before)


def record_closing_order(
    orderid: str,
    user_id: str,
    placed_by: str,
    symbol: str,
    exchange: str,
    product: str,
    *,
    mode: BookMode,
) -> bool:
    """Remember an order that closes the whole position in a contract. Ignores duplicates.

    Once it has filled completely, it ends what every leg of that user in that
    contract and mode holds now. Refused when the user or any part of the contract
    is not known, because the legs it ended could then be another position's.
    """
    if not (user_id and symbol and exchange and product):
        logger.warning(
            f"Strategy book: the close order {orderid} does not name its position "
            f"(symbol={symbol!r} exchange={exchange!r} product={product!r}), so it ends no leg"
        )
        return False
    return record_order_tag(
        orderid, user_id, placed_by, symbol, exchange, product, mode=mode, closes_position=True
    )


def record_order_name(orderid: str, user_id: str, placed_by: str, *, mode: BookMode) -> bool:
    """Remember only who sent an order. What the strategies hold stays as it is when it fills.

    It is kept as a close in no contract, which has no leg of its own and ends none.
    """
    return record_order_tag(
        orderid, user_id, placed_by, "", "", "", mode=mode, closes_position=True
    )


def record_order_tag(
    orderid: str,
    user_id: str,
    strategy: str,
    symbol: str,
    exchange: str,
    product: str,
    *,
    mode: BookMode,
    closes_position: bool = False,
) -> bool:
    """Remember which strategy placed an order, and in which mode. Ignores duplicates.

    Takes the same lock as apply_fill. Serializing only fill application is not
    enough: a fill could find no tag, then the tag could be written and its
    (still empty) buffer drained, and only then would the fill be buffered -
    leaving it orphaned until it expired. Holding one lock across both makes
    the two orderings the only possible ones, and both are handled.
    """
    if not orderid or not strategy:
        return False
    with _fill_lock:
        # Fresh reads, and the session released afterwards, for the reason
        # given in apply_fill.
        db_session.expire_all()
        try:
            return _record_order_tag_locked(
                orderid, user_id, strategy, symbol, exchange, product, mode, closes_position
            )
        finally:
            db_session.remove()


def _record_order_tag_locked(
    orderid: str,
    user_id: str,
    strategy: str,
    symbol: str,
    exchange: str,
    product: str,
    mode: BookMode,
    closes_position: bool,
) -> bool:
    try:
        existing = (
            db_session.query(StrategyOrderTag)
            .filter_by(orderid=str(orderid), mode=mode)
            .one_or_none()
        )
        if existing:
            return True
        tag: Any = StrategyOrderTag(
            orderid=str(orderid),
            mode=mode,
            user_id=user_id or "",
            strategy=strategy,
            symbol=symbol or "",
            exchange=exchange or "",
            product=product or "",
            closes_position=closes_position,
        )
        if closes_position:
            tag.legs_at_close = {
                str(leg.id): part
                for leg, figures in _legs_closed_by(tag, mode)
                if (part := _in_position(leg, figures)) != 0
            }
        db_session.add(tag)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not tag order {orderid} with strategy {strategy}")
        return False

    _drain_pending_fills(str(orderid), mode)
    return True


def _drain_pending_fills(orderid: str, mode: BookMode) -> None:
    """Apply any fills that arrived before this order's tag was recorded.

    Each row is deleted only *after* its fill is booked. Deleting first would
    lose the fill permanently if booking then failed. Booking first is safe in
    the other direction too: apply_fill is idempotent on the applied-quantity
    watermark, so a row that is booked but not yet deleted is a no-op on retry.
    """
    try:
        pending = (
            db_session.query(StrategyPendingFill)
            .filter_by(orderid=orderid, mode=mode)
            .order_by(StrategyPendingFill.id)
            .all()
        )
        rows = [
            (p.id, p.filled_quantity, p.average_price, p.action, p.completes_order) for p in pending
        ]
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not read buffered fills for order {orderid}")
        return

    for row_id, qty, price, action, completes in rows:
        try:
            logger.info(f"Applying buffered fill for order {orderid} (arrived before its tag)")
            apply_fill(orderid, qty, price, action, mode=mode, completes_order=completes)
            db_session.query(StrategyPendingFill).filter_by(id=row_id).delete(
                synchronize_session=False
            )
            db_session.commit()
        except Exception:
            db_session.rollback()
            # Left in place deliberately: the row is retried on the next tag or
            # fill for this order, and pruned by age if it never applies.
            logger.exception(f"Could not apply buffered fill {row_id} for order {orderid}")


def _buffer_fill(
    orderid: str,
    filled_quantity: float,
    average_price: float,
    action: str,
    mode: BookMode,
    completes_order: bool,
) -> None:
    """Hold a fill until its order tag is recorded.

    Most untagged fills are not racing anything - they are ordinary orders
    placed outside any strategy, and their tag will never arrive. Those rows
    are pruned by age so the table cannot grow without bound.
    """
    if not orderid:
        return
    try:
        _prune_pending_fills()
        db_session.add(
            StrategyPendingFill(
                orderid=str(orderid),
                mode=mode,
                filled_quantity=abs(float(filled_quantity or 0)),
                average_price=float(average_price or 0),
                action=str(action or ""),
                completes_order=completes_order,
            )
        )
        db_session.commit()
        logger.debug(f"Buffered fill for untagged order {orderid}")
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not buffer fill for order {orderid}")


# A tag that is going to arrive arrives within milliseconds - the buffer only
# has to survive the publish race, never a session.
_PENDING_FILL_TTL = timedelta(minutes=env_int("STRATEGY_PENDING_FILL_TTL_MIN", 10, minimum=1))


def _prune_pending_fills() -> None:
    """Drop buffered fills whose tag never arrived (ordinary untagged orders)."""
    try:
        cutoff = datetime.now() - _PENDING_FILL_TTL
        removed = (
            db_session.query(StrategyPendingFill)
            .filter(StrategyPendingFill.created_at < cutoff)
            .delete(synchronize_session=False)
        )
        # Unconditionally, for the reason given in _prune_old_tags: the DELETE
        # takes the write lock whether or not it matches a row, so a commit
        # guarded on the row count leaves the transaction open.
        db_session.commit()
        if removed:
            # The bulk delete bypasses the identity map; drop the stale entries
            # so a reused primary key does not warn on the next flush.
            db_session.expire_all()
            logger.debug(f"Strategy book: pruned {removed} unclaimed buffered fill(s)")
    except Exception:
        db_session.rollback()
        logger.exception("Could not prune pending fills")


def get_order_tag(orderid: str, mode: BookMode) -> StrategyOrderTag | None:
    """The tag of the order this id names in ``mode``, or else an undecided one."""
    try:
        tags = {
            tag.mode: tag
            for tag in db_session.query(StrategyOrderTag).filter_by(orderid=str(orderid))
        }
        return tags.get(mode) or tags.get(UNDECIDED)
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not read order tag for {orderid}")
        return None


class TaggedOrder(NamedTuple):
    """What an order's tag says of it."""

    strategy: str
    symbol: str
    exchange: str
    product: str


def get_order_tags(
    user_id: str, mode: BookMode, orderids: Collection[str]
) -> dict[str, TaggedOrder]:
    """What the tags of one user's orders in ``mode`` say, by order id.

    An order from before Live and Sandbox were kept apart is there under its
    undecided tag. One that is not there has no tag, or had it longer ago than tags
    are kept.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    with _reading():
        rows: list[Any] = (
            db_session.query(StrategyOrderTag)
            .filter(StrategyOrderTag.orderid.in_(orderids))
            .filter(StrategyOrderTag.mode.in_((mode, UNDECIDED)))
            .filter(StrategyOrderTag.user_id.in_(owners_of(user_id)))
            .all()
        )
        return {
            row.orderid: TaggedOrder(row.strategy, row.symbol, row.exchange, row.product)
            for row in sorted(rows, key=lambda row: bool(row.mode == mode))
        }


def apply_fill(
    orderid: str,
    filled_quantity: float,
    average_price: float,
    action: str,
    *,
    mode: BookMode,
    completes_order: bool = False,
) -> dict | None:
    """Book the unseen portion of a fill against its strategy's position.

    ``completes_order`` says that this fill leaves nothing of the order open. It
    matters for an order that closes a whole position (`_end_legs`).

    Returns a summary of the affected leg, or None when the order is unknown
    (not placed with a strategy tag) or the fill adds nothing new.

    Serialized: the event bus dispatches callbacks on a thread pool, so two
    updates for the same order can run concurrently. Reading the watermark,
    booking the delta and writing the watermark back must be one critical
    section or a duplicate event double-books the fill.

    The lock alone is not enough. The bus runs callbacks on long-lived pool
    threads, each with its own scoped session, and SQLAlchemy does not refresh
    an object already in a session's identity map when it is queried again. A
    worker that loaded this order's tag earlier (a duplicate event that booked
    nothing and never committed) would read its old watermark, inside the lock,
    and book the same quantity a second time. So the session is expired before
    the watermark is read and released afterwards, whichever thread runs this.
    """
    with _fill_lock:
        db_session.expire_all()
        try:
            return _apply_fill_locked(
                orderid, filled_quantity, average_price, action, mode, completes_order
            )
        finally:
            db_session.remove()


def _apply_fill_locked(
    orderid: str,
    filled_quantity: float,
    average_price: float,
    action: str,
    mode: BookMode,
    completes_order: bool,
) -> dict | None:
    tag = get_order_tag(orderid, mode)
    if tag is None:
        # The fill beat its own order.placed event. Buffer it; record_order_tag
        # drains the buffer as soon as the tag lands.
        _buffer_fill(orderid, filled_quantity, average_price, action, mode, completes_order)
        return None

    filled_quantity = abs(float(filled_quantity or 0))
    if tag.closes_position:
        side = str(action).upper()
        _end_legs(tag, filled_quantity, float(average_price or 0), side, mode, completes_order)
        return None

    delta = filled_quantity - float(tag.applied_quantity or 0)
    if delta <= 0:
        return None  # already booked; duplicate or out-of-order event

    # `average_price` is cumulative over the whole order, so the incremental
    # price is the change in notional over the change in quantity. Booking the
    # delta at the cumulative average would misprice partials filled at
    # different levels.
    cumulative_notional = filled_quantity * float(average_price or 0)
    incremental_notional = cumulative_notional - float(tag.applied_notional or 0)
    price = incremental_notional / delta if delta else float(average_price or 0)
    signed = delta if str(action).upper() == "BUY" else -delta

    try:
        contract = dict(contract_of(tag))
        legs = {leg.mode: leg for leg in db_session.query(StrategyPosition).filter_by(**contract)}
        leg = legs.get(mode)
        if leg is None:
            leg = StrategyPosition(**contract, mode=mode)
            db_session.add(leg)
        _book(leg, leg, signed, price)
        if UNDECIDED in legs:
            _book(legs[UNDECIDED], _carried(legs[UNDECIDED], mode), signed, price)

        tag.mode = mode
        tag.applied_quantity = filled_quantity
        tag.applied_notional = cumulative_notional
        db_session.commit()
        return {
            "strategy": leg.strategy,
            "symbol": leg.symbol,
            "exchange": leg.exchange,
            "product": leg.product,
            "quantity": round(float(leg.quantity), 4),
            "average_price": round(float(leg.average_price), 4),
            "realized_pnl": round(float(leg.realized_pnl), 4),
            "today_realized_pnl": round(float(leg.today_realized_pnl), 4),
            "booked_quantity": round(delta, 4),
        }
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not apply fill for order {orderid}")
        return None


def contract_of(row: Any) -> tuple[tuple[str, str], ...]:
    """What tells one strategy's contracts apart, as filter arguments."""
    return tuple(
        (name, getattr(row, name))
        for name in ("user_id", "strategy", "symbol", "exchange", "product")
    )


def _carried(undecided: Any, mode: BookMode) -> Any:
    """The row that follows an undecided leg in ``mode``, started from it if there is none."""
    carried = (
        db_session.query(StrategyCarriedLeg).filter_by(leg_id=undecided.id, mode=mode).one_or_none()
    )
    if carried is None:
        carried = StrategyCarriedLeg(leg_id=undecided.id, mode=mode)
        copy_figures(undecided, carried)
        db_session.add(carried)
    return carried


def copy_figures(source: Any, target: Any) -> None:
    for name in (
        "quantity",
        "average_price",
        "realized_pnl",
        "today_realized_pnl",
        "trade_date",
        "traded_on",
        "session_start_quantity",
    ):
        setattr(target, name, getattr(source, name))


def _book(leg: Any, figures: Any, signed: float, price: float, known: float = 1.0) -> None:
    """Net ``signed`` more at ``price`` into a leg, whose figures may be a carried row's.

    ``known`` is the share of it that traded at that price. The P&L of the rest is
    not known, so none is booked.
    """
    quantity, average = _held(leg, figures)
    if not _traded_today(figures):
        figures.session_start_quantity = quantity
    figures.traded_on = get_exchange_date()
    today = _session_date()
    if figures.trade_date != today:
        figures.today_realized_pnl = 0.0
        figures.trade_date = today
    figures.quantity, figures.average_price, realized = net_fill(quantity, average, signed, price)
    figures.realized_pnl = float(figures.realized_pnl or 0) + realized * known
    figures.today_realized_pnl = float(figures.today_realized_pnl or 0) + realized * known


def position_contract(
    symbol: str, exchange: str, product: str, mode: BookMode
) -> tuple[str, str, str]:
    """What tells one position from another in the position book of a mode.

    A crypto venue has no products. Its brokers take any with an order and list the
    contract under one, so there the product is left empty. The sandbox keeps a
    position for each product on every exchange.
    """
    one_product = mode == LIVE and exchange in CRYPTO_EXCHANGES
    return symbol, exchange, "" if one_product else product


def _legs_closed_by(close: Any, mode: BookMode) -> list[tuple[Any, Any]]:
    """The legs in the contract of a close order, each with the row of its figures.

    An undecided leg ends in this mode only: the other mode's position, if it
    was that one, is still open.
    """
    symbol, exchange, product = position_contract(close.symbol, close.exchange, close.product, mode)
    legs = _narrowed(
        db_session.query(StrategyPosition).filter_by(symbol=symbol, exchange=exchange),
        owners_of(close.user_id),
        None,
    ).filter(StrategyPosition.mode.in_((mode, UNDECIDED)))
    # A leg without a product is an older sandbox Close booked as a trade, in no position.
    listed = StrategyPosition.product == product if product else StrategyPosition.product != ""
    legs = legs.filter(listed)
    return [(leg, leg if leg.mode == mode else _carried(leg, mode)) for leg in legs]


def without_speck(quantity: float) -> float:
    """A difference of quantities, or 0 for what binary fractions leave of 0.1 + 0.2 - 0.3."""
    return 0.0 if abs(quantity) < 1e-9 else quantity


def new_part(
    booked_quantity: float, booked_notional: float, filled_quantity: float, average_price: float
) -> tuple[float, float]:
    """How much of an order's cumulative fill is not booked yet, and at what price.

    A price of 0 is one that is not known. A part booked without its price counts
    at the average of the whole.
    """
    new = max(without_speck(filled_quantity - booked_quantity), 0.0)
    if not average_price or not new:
        return new, average_price
    before = booked_notional or booked_quantity * average_price
    return new, (filled_quantity * average_price - before) / new


def _taken_from_one(
    held: dict[str, float | None], legs: list[tuple[Any, Any]], sold: float
) -> dict[str, float | None]:
    """What a part of a close order took: known only if one strategy had the position.

    One that has it under two products gives up the first leg first. An undecided
    leg beside another may not have been in this position.
    """
    owners = [leg.strategy for leg, _ in legs if str(leg.id) in held and leg.mode != UNDECIDED]
    one_owner = len(owners) == len(held) and len(set(owners)) == 1 and None not in held.values()
    if len(held) != 1 and not one_owner:
        return {}
    taken: dict[str, float | None] = {}
    for leg_id, part in held.items():
        if part and part * sold > 0:
            ended = min(part, sold, key=abs)
            taken[leg_id] = ended
            sold = without_speck(sold - ended)
    return taken


def _end_legs(
    close: Any, filled_quantity: float, price: float, action: str, mode: BookMode, completes: bool
) -> None:
    """End what the position held of every leg, once a close order filled completely.

    That is what it held when the close was recorded. A close can rest at the
    broker, or be reported late, and what was booked in the meantime was not
    part of the position closed. Neither are delivery shares that are holdings.
    Where it is not known how many are, the leg is left alone.

    A part of the order that filled is booked as it is reported if one strategy had
    the position. With several, whose it was is not known, so nothing is booked
    before the whole has filled.

    What is taken never exceeds what the leg holds now, or what it sold out of
    its holdings and has not bought back: an exit that filled before the close
    may be reported after it. Where the order filled less than it ends, the rest
    had been closed before at a price that is not known, so P&L is booked for the
    share it filled.

    What is left to end is stored on the close in the same commit, so a close
    reported again cannot end the next position.
    """
    held: dict[str, float | None] = close.legs_at_close or {}
    filled, fill_price = new_part(
        float(close.applied_quantity or 0),
        float(close.applied_notional or 0),
        filled_quantity,
        price,
    )
    try:
        legs = _legs_closed_by(close, mode)
        sold = -filled if action == "BUY" else filled
        taken = held if completes else _taken_from_one(held, legs, sold)
        if not completes and not taken:
            return
        ending = []
        for leg, figures in legs:
            closed = taken.get(str(leg.id)) or 0.0
            quantity, average = _held(leg, figures)
            part = _in_position(leg, figures) or 0.0
            most = max(quantity, part) if closed > 0 else min(quantity, part)
            if closed * most <= 0:
                continue
            if not fill_price and not quantity:
                # Shares bought back at an unknown price would read as all profit.
                figures.session_start_quantity = None
                continue
            ending.append((leg, figures, min(closed, most, key=abs), average))

        net = abs(sum(ended for _leg, _figures, ended, _average in ending))
        # An undecided leg may be the other mode's, and then was not in this position.
        undecided = any(leg.mode == UNDECIDED for leg, *_rest in ending)
        known = min(1.0, filled / net) if net and not undecided else 1.0
        for leg, figures, ended, average in ending:
            # Without a price the P&L is not known, so none is booked: a fill
            # at zero would read as the loss of the whole position.
            _book(leg, figures, -ended, fill_price or average, known)

        close.legs_at_close = {
            leg_id: left
            for leg_id, part in held.items()
            if part and (left := without_speck(part - (taken.get(leg_id) or 0.0)))
        }
        close.applied_quantity = filled_quantity
        close.applied_notional = filled_quantity * price
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not end the legs that close order {close.orderid} emptied")
        return
    if ending:
        names = ", ".join(sorted({leg.strategy for leg, *_rest in ending}))
        logger.info(
            f"Strategy book: {close.symbol} {close.product} closed at "
            f"{fill_price or 'an unknown price'}, which ends what {names} held in the position"
        )


def net_fill(
    quantity: float, average: float, signed: float, price: float
) -> tuple[float, float, float]:
    """A position after ``signed`` more at ``price``: quantity, average, realized P&L."""
    if quantity == 0 or (quantity > 0) == (signed > 0):
        total = abs(quantity) + abs(signed)
        return quantity + signed, (average * abs(quantity) + price * abs(signed)) / total, 0.0

    closing = min(abs(signed), abs(quantity))
    realized = closing * (price - average) * (1.0 if quantity > 0 else -1.0)
    left = without_speck(quantity + signed)
    if not left:
        return 0.0, 0.0, realized
    return left, price if abs(signed) > closing else average, realized


def get_strategy_legs(
    mode: BookMode, user_id: str | None = None, strategy: str | None = None
) -> list[StrategyLeg]:
    """Every leg whose trades are known to be of one mode, optionally narrowed.

    An undecided leg is not among them; `get_counted_legs` has those too.

    Raises:
        StrategyBookUnavailable: the book is not initialized or cannot be read.
            Returning an empty list here would be reported as a P&L of zero,
            which an exit trigger cannot distinguish from a flat, healthy
            strategy - so an unknown book is raised, never rendered as zero.
    """
    return _read_legs(mode, _only_user(user_id), strategy)


def get_counted_legs(
    mode: BookMode, user_id: str | None = None, strategy: str | None = None
) -> tuple[list[StrategyLeg], int]:
    """The legs one mode's figures are made of, and how many of them are undecided.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    with _reading():
        counted = counted_rows(mode, _only_user(user_id), strategy)
        today = _session_date()
        legs = [_as_leg(leg, figures, today) for leg, figures in counted]
        return legs, sum(leg.mode == UNDECIDED for leg, _ in counted)


def counted_rows(
    mode: BookMode, owners: tuple[str, ...] | None, strategy: str | None
) -> list[tuple[Any, Any]]:
    """Each leg that counts in ``mode``, with the row holding its figures there.

    An undecided leg stands for its whole contract: the row that follows it
    holds the mode's own fills too.
    """
    rows = (
        _narrowed(
            db_session.query(StrategyPosition, StrategyCarriedLeg).outerjoin(
                StrategyCarriedLeg,
                and_(
                    StrategyCarriedLeg.leg_id == StrategyPosition.id,
                    StrategyCarriedLeg.mode == mode,
                    StrategyPosition.mode == UNDECIDED,
                ),
            ),
            owners,
            strategy,
        )
        .filter(StrategyPosition.mode.in_((mode, UNDECIDED)))
        .order_by(StrategyPosition.id)
        .all()
    )
    undecided = {contract_of(leg) for leg, _ in rows if leg.mode == UNDECIDED}
    return [
        (leg, carried or leg)
        for leg, carried in rows
        if leg.mode == UNDECIDED or contract_of(leg) not in undecided
    ]


def _only_user(user_id: str | None) -> tuple[str, ...] | None:
    return (user_id,) if user_id else None


def owners_of(user_id: str) -> tuple[str, ...]:
    """The owners whose rows are this user's.

    A row with no owner is included: the book recorded none for orders placed
    over the API before it read the owner from the key.
    """
    return (user_id, "")


def _narrowed(query: Any, owners: tuple[str, ...] | None, strategy: str | None) -> Any:
    if owners is not None:
        query = query.filter(StrategyPosition.user_id.in_(owners))
    if strategy:
        query = query.filter(StrategyPosition.strategy == strategy)
    return query


@contextmanager
def _reading() -> Iterator[None]:
    """Turn a book that cannot be read into StrategyBookUnavailable."""
    if not _initialized:
        raise StrategyBookUnavailable(
            "Strategy book is not initialized; per-strategy P&L is unavailable"
        )
    try:
        yield
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read the strategy book")
        raise StrategyBookUnavailable("Could not read the strategy book") from exc


def _read_legs(
    mode: str, owners: tuple[str, ...] | None, strategy: str | None
) -> list[StrategyLeg]:
    with _reading():
        rows = _narrowed(
            db_session.query(StrategyPosition).filter_by(mode=mode), owners, strategy
        ).order_by(StrategyPosition.id)
        today = _session_date()
        return [_as_leg(row, row, today) for row in rows]


def _as_leg(leg: Any, figures: Any, today: str) -> StrategyLeg:
    quantity, average = _held(leg, figures)
    return {
        "strategy": leg.strategy,
        "symbol": leg.symbol,
        "exchange": leg.exchange,
        "product": leg.product,
        "quantity": quantity,
        "average_price": average,
        "realized_pnl": float(figures.realized_pnl or 0),
        # Stale once the trading date rolls over. The stored value is only reset
        # by the next fill, so a strategy read early in a new session would
        # otherwise report yesterday's figure. `today` is the boundary the write
        # path stamps, so a leg booked at 02:00 IST is not read back as another
        # day's.
        "today_realized_pnl": (
            float(figures.today_realized_pnl or 0) if figures.trade_date == today else 0.0
        ),
        "traded_today": figures.trade_date == today,
        "flat_overnight": (
            figures.session_start_quantity == 0 if _traded_today(figures) else quantity == 0
        ),
        "updated_at": figures.updated_at.isoformat() if figures.updated_at else None,
    }


def _position_part(leg: Any, today: str) -> StrategyLeg | None:
    """A leg as the position book has it, or None when that is not known."""
    whole = _as_leg(leg, leg, today)
    part = _in_position(leg, leg)
    if part is None:
        return None
    average = whole["average_price"] if part == whole["quantity"] else 0.0
    return {**whole, "quantity": part, "average_price": average}


def _by_holder(
    held: dict[str, float | None], holders: dict[str, tuple[str, str]]
) -> dict[tuple[str, str], float]:
    """What a close has to end, by holder. One has a second leg where one names no owner."""
    totals: dict[tuple[str, str], float] = {}
    for leg_id, part in held.items():
        if holder := holders.get(leg_id):
            totals[holder] = totals.get(holder, 0.0) + (part or 0.0)
    return totals


def get_open_book(user_id: str, mode: BookMode) -> OpenBook:
    """What one user's strategies hold in one mode, and what is still unexplained.

    ``legs`` are the trades known to be of this mode, a flat leg only if it
    traded in this session; one that closed before it is in ``closed_legs``. A delivery leg is there with what it traded this
    exchange day, as in the position book, and with an average price of 0 when
    its own mixes in shares from before. ``unknown_legs`` are the delivery legs
    whose part in the position is not known. ``undecided_legs`` are listed apart,
    as they were left, for the trader to be asked about (`settle_undecided` takes
    the answer); the P&L figures of both modes include them.

    ``unfilled_orders`` are the orders placed with a strategy that the book saw
    no fill for, within the tag retention. The book knows only that no fill
    arrived: the order may be open, rejected or cancelled, or it may have filled
    without the broker reporting it, so a caller settles each against the
    orderbook. A part-filled order is not listed, because a tag does not carry
    the quantity ordered, unless it is a close that has more to end, nor is an intraday order of an earlier day, whose
    position ended with that day whether it filled or not.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    owners = owners_of(user_id)
    with _reading():
        today = _session_date()
        rows: list[Any] = (
            _narrowed(db_session.query(StrategyPosition), owners, None)
            .filter(StrategyPosition.mode.in_((mode, UNDECIDED)))
            .order_by(StrategyPosition.id)
            .all()
        )
        shown = [
            row
            for row in rows
            if row.mode == mode and (row.trade_date == today or _in_position(row, row) != 0)
        ]
        listed = {row.id for row in shown}
        parts = [(row, _position_part(row, today)) for row in shown]
        tags: list[Any] = (
            db_session.query(StrategyOrderTag)
            .filter_by(mode=mode)
            .filter(or_(StrategyOrderTag.applied_quantity == 0, StrategyOrderTag.closes_position))
            .filter(StrategyOrderTag.symbol != "")
            .filter(StrategyOrderTag.user_id.in_(owners))
            .order_by(StrategyOrderTag.id)
            .all()
        )
        holders = {str(row.id): (row.strategy, row.product) for row in rows if row.mode == mode}
        unfilled: list[UnfilledOrder] = [
            {
                "orderid": tag.orderid,
                "strategy": tag.strategy,
                "symbol": tag.symbol,
                "exchange": tag.exchange,
                "product": tag.product,
                "placed_at": tag.created_at.isoformat(),
                "placed_today": placed_today,
                "closes_position": tag.closes_position,
                "booked_quantity": float(tag.applied_quantity or 0),
                "booked_notional": float(tag.applied_notional or 0),
                "to_end": _by_holder(tag.legs_at_close or {}, holders),
            }
            for tag, placed_today in (
                (tag, _exchange_day_of(tag.created_at) == get_exchange_date()) for tag in tags
            )
            if (placed_today or not _ends_with_its_day(tag))
            and (tag.legs_at_close or not tag.applied_quantity)
        ]
        return {
            "legs": [part for _, part in parts if part],
            "closed_legs": [
                _as_leg(row, row, today)
                for row in rows
                if row.mode == mode and row.id not in listed and is_carried(row)
            ],
            "unknown_legs": [_as_leg(row, row, today) for row, part in parts if part is None],
            "unfilled_orders": unfilled,
            "undecided_legs": [
                _as_leg(row, row, today) for row in rows if row.mode != mode and _held(row, row)[0]
            ],
        }


def get_filled_orders(
    user_id: str, mode: BookMode, strategies: Collection[str], symbols: Collection[str]
) -> list[FilledOrder]:
    """The orders behind what ``strategies`` hold in ``symbols``, and every close, newest first.

    They reach back as far as the tag retention, and no further than today for a
    contract whose position book starts empty each day.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    with _reading():
        tags = (
            db_session.query(StrategyOrderTag)
            .filter_by(mode=mode)
            .filter(StrategyOrderTag.applied_quantity > 0)
            .filter(StrategyOrderTag.user_id.in_(owners_of(user_id)))
            .filter(StrategyOrderTag.symbol.in_(symbols))
            .filter(
                or_(StrategyOrderTag.strategy.in_(strategies), StrategyOrderTag.closes_position)
            )
            .order_by(StrategyOrderTag.id.desc())
        )
        return [
            {
                "strategy": tag.strategy,
                "symbol": tag.symbol,
                "exchange": tag.exchange,
                "product": tag.product,
                "quantity": float(tag.applied_quantity),
                "closes_position": tag.closes_position,
            }
            for tag in tags
            if is_carried(tag) or _exchange_day_of(tag.created_at) == get_exchange_date()
        ]


_FLAT = StrategyCarriedLeg(
    quantity=0.0, average_price=0.0, realized_pnl=0.0, today_realized_pnl=0.0
)


def clear_sandbox_book(user_id: str, *, orders_deleted: bool) -> int:
    """Forget what a user's strategies hold in Sandbox, when the sandbox itself is reset.

    ``orders_deleted`` says whether the reset removed the sandbox orders too. If
    it did, their tags go with them; if not, an order still resting there keeps
    its tag and its fill is booked to its strategy.

    An undecided leg is kept, because it may be Live, and no longer counts in
    Sandbox.

    Returns:
        How many legs were removed.
    """
    owners = owners_of(user_id)
    with _fill_lock:
        db_session.expire_all()
        try:
            cleared = (
                db_session.query(StrategyPosition)
                .filter(StrategyPosition.mode == SANDBOX, StrategyPosition.user_id.in_(owners))
                .delete(synchronize_session=False)
            )
            for leg in db_session.query(StrategyPosition).filter(
                StrategyPosition.mode == UNDECIDED, StrategyPosition.user_id.in_(owners)
            ):
                copy_figures(_FLAT, _carried(leg, SANDBOX))
            if orders_deleted:
                db_session.query(StrategyOrderTag).filter(
                    StrategyOrderTag.mode == SANDBOX, StrategyOrderTag.user_id.in_(owners)
                ).delete(synchronize_session=False)
                db_session.query(StrategyPendingFill).filter_by(mode=SANDBOX).delete(
                    synchronize_session=False
                )
            db_session.commit()
            return cleared
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.remove()


# SQLite refuses a statement with too many bound values, and a busy account's
# order book is longer than the smallest limit still in use.
_TAG_LOOKUP_CHUNK = 500


def get_order_strategies(orderids: list[str], user_id: str, mode: BookMode) -> dict[str, str]:
    """Which strategy placed each of these orders of one mode, for those a strategy placed.

    An order missing from the answer carried no strategy tag, such as one placed
    by hand at the broker. As in `get_order_tag`, a tag whose mode is not known
    answers for an order that has none of this mode.

    Raises:
        StrategyBookUnavailable: the tags cannot be read. An empty answer would
            say that no strategy placed any of these orders.
    """
    wanted = sorted({str(orderid) for orderid in orderids if orderid})
    found: dict[str, dict[str, str]] = {mode: {}, UNDECIDED: {}}
    with _reading():
        for start in range(0, len(wanted), _TAG_LOOKUP_CHUNK):
            rows = (
                db_session.query(
                    StrategyOrderTag.mode, StrategyOrderTag.orderid, StrategyOrderTag.strategy
                )
                .filter(StrategyOrderTag.user_id == user_id)
                .filter(StrategyOrderTag.mode.in_((mode, UNDECIDED)))
                .filter(StrategyOrderTag.orderid.in_(wanted[start : start + _TAG_LOOKUP_CHUNK]))
            )
            for tag_mode, orderid, strategy in rows:
                found[tag_mode][orderid] = strategy
    return {**found[UNDECIDED], **found[mode]}


def list_strategies(mode: BookMode, user_id: str | None = None) -> list[str]:
    try:
        query = db_session.query(StrategyPosition.strategy).filter_by(mode=mode).distinct()
        if user_id:
            query = query.filter(StrategyPosition.user_id == user_id)
        return sorted(r[0] for r in query.all())
    except Exception:
        db_session.rollback()
        logger.exception("Could not list strategies")
        return []


def reset_strategy(user_id: str, strategy: str) -> int:
    """Delete a strategy's legs and its order tags. Administrative helper.

    The tags carry the applied-quantity watermark, so leaving them behind
    would make the reset strategy permanently unable to re-book those orders.
    Fills from orders still in flight at reset time become untagged and are
    ignored, which is the intended clean-slate semantic.
    """
    try:
        legs = db_session.query(StrategyPosition).filter_by(user_id=user_id, strategy=strategy)
        db_session.query(StrategyCarriedLeg).filter(
            StrategyCarriedLeg.leg_id.in_(legs.with_entities(StrategyPosition.id))
        ).delete(synchronize_session=False)
        n = legs.delete()
        db_session.query(StrategyOrderTag).filter_by(user_id=user_id, strategy=strategy).delete(
            synchronize_session=False
        )
        db_session.commit()
        return n
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not reset strategy {strategy}")
        return 0
