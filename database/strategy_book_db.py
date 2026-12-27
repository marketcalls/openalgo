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
* **A row from before the modes were kept apart may be undecided.** It is kept
  under ``UNDECIDED``, belongs to neither mode's figures, and waits for the
  trader (`settle_undecided`). `database/strategy_book_migration.py` has the
  rule that decides the others.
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
  session on (`_held`), except on a crypto venue, which carries MIS over. What
  the broker's square-off realized is not known, so nothing is booked for it.
  An order that closes a whole position (`record_closing_order`) ends every leg
  in that contract at its own fill price, once it has filled completely.
* **Realized P&L accumulates**; `today_realized` resets on the first fill of
  a new trading date, which keeps it aligned with the ~3 AM IST session
  rollover without needing a scheduler.

Unrealized P&L is deliberately *not* stored. It is a function of the last
traded price and would be stale the moment it was written; it is computed at
read time in `services/strategy_pnl_service.py`.
"""

import os
import threading
from datetime import datetime, timedelta
from typing import Any, Literal, TypedDict

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    false,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.constants import CRYPTO_EXCHANGES
from utils.env_config import env_int
from utils.logging import get_logger
from utils.session import get_trading_session_date

logger = get_logger(__name__)

BookMode = Literal["live", "sandbox"]
LIVE: BookMode = "live"
SANDBOX: BookMode = "sandbox"
UNDECIDED = "undecided"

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
    # The side of the fills booked so far. NULL until the first one.
    action = Column(String(10), nullable=True)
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
    trade_date = Column(String(10), nullable=True)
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


class OpenBook(TypedDict):
    """What one user's strategies hold in one mode, for a page to show."""

    legs: list[StrategyLeg]
    unfilled_orders: list[UnfilledOrder]
    undecided_legs: list[StrategyLeg]


def init_strategy_book_db() -> None:
    """Create tables if absent, then apply the migrations. Idempotent."""
    global _initialized
    from database.sandbox_db import engine as sandbox_engine
    from database.strategy_book_migration import separate_modes

    Base.metadata.create_all(bind=engine)
    add_missing_columns(engine)
    separate_modes(engine, sandbox_engine)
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


#: Columns introduced after a table's first release. Each has a default in the
#: database or takes NULL, so an older version, which does not name them, can
#: still write its rows.
_ADDED_COLUMNS = (
    ("strategy_order_tags", "applied_notional", "FLOAT NOT NULL DEFAULT 0.0"),
    ("strategy_order_tags", "closes_position", "BOOLEAN NOT NULL DEFAULT false"),
    ("strategy_order_tags", "action", "VARCHAR(10)"),
    ("strategy_pending_fills", "completes_order", "BOOLEAN NOT NULL DEFAULT false"),
)


def missing_columns(bind: Engine) -> list[tuple[str, str, str]]:
    """The added columns a book does not have yet: table, column and definition."""
    found = inspect(bind)
    present = {
        table: {column["name"] for column in found.get_columns(table)}
        for table in {table for table, _, _ in _ADDED_COLUMNS}.intersection(found.get_table_names())
    }
    return [
        (table, column, definition)
        for table, column, definition in _ADDED_COLUMNS
        if table in present and column not in present[table]
    ]


def add_missing_columns(bind: Engine) -> list[str]:
    """Add columns introduced after a table's first release. Idempotent.

    create_all() only creates missing *tables*, so an install that already has
    them would otherwise never gain a column and every query against the model
    would fail. A failure therefore propagates, so the book stays uninitialized
    and startup retries it.

    Returns:
        The columns added, as ``table.column``.
    """
    added = []
    for table, column, definition in missing_columns(bind):
        with bind.begin() as conn:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
        logger.info(f"Strategy book DB: added {table}.{column}")
        added.append(f"{table}.{column}")
    return added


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


def _session_of(created_at: datetime) -> str:
    """The session a stored time falls in. The book stores the server's local time."""
    return get_trading_session_date(created_at.astimezone())


def _carries_over(row: Any) -> bool:
    """Whether a position in a leg's or an order's contract outlives its trading day.

    The broker and the sandbox both square an intraday position off on its own
    day, without an order from the strategy. A crypto venue carries it over.
    """
    return row.product != "MIS" or row.exchange in CRYPTO_EXCHANGES


def _held(leg: Any, today: str) -> tuple[float, float]:
    """What a leg holds in the session ``today``: signed quantity and average price."""
    if leg.trade_date != today and not _carries_over(leg):
        return 0.0, 0.0
    return float(leg.quantity or 0), float(leg.average_price or 0)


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

    Once it has filled completely, every leg of that user in that contract and
    mode ends. Refused when the user or any part of the contract is not known,
    because the legs it ended could then be another position's.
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
        db_session.add(
            StrategyOrderTag(
                orderid=str(orderid),
                mode=mode,
                user_id=user_id or "",
                strategy=strategy,
                symbol=symbol or "",
                exchange=exchange or "",
                product=product or "",
                closes_position=closes_position,
            )
        )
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

    ``completes_order`` says that this fill leaves nothing of the order open. An
    order that closes a whole position acts on that alone (`_end_legs`).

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
        if completes_order and not tag.applied_quantity:
            _end_legs(tag, filled_quantity, float(average_price or 0), mode)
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
    today = _session_date()

    try:
        leg = (
            db_session.query(StrategyPosition)
            .filter_by(
                user_id=tag.user_id,
                strategy=tag.strategy,
                symbol=tag.symbol,
                exchange=tag.exchange,
                product=tag.product,
                mode=mode,
            )
            .one_or_none()
        )
        if leg is None:
            leg = StrategyPosition(
                user_id=tag.user_id,
                strategy=tag.strategy,
                symbol=tag.symbol,
                exchange=tag.exchange,
                product=tag.product,
                mode=mode,
                trade_date=today,
            )
            db_session.add(leg)

        _trade(leg, signed, price, today)

        tag.mode = mode
        tag.action = "BUY" if signed > 0 else "SELL"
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


def _trade(leg: Any, signed: float, price: float, today: str) -> None:
    """Net ``signed`` more at ``price`` into a leg, and book what that realizes."""
    quantity, average = _held(leg, today)
    if leg.trade_date != today:
        leg.today_realized_pnl = 0.0
        leg.trade_date = today
    leg.quantity, leg.average_price, realized = net_fill(quantity, average, signed, price)
    leg.realized_pnl = float(leg.realized_pnl or 0) + realized
    leg.today_realized_pnl = float(leg.today_realized_pnl or 0) + realized


def _end_legs(close: Any, filled_quantity: float, price: float, mode: BookMode) -> None:
    """End every leg in the contract that a completely filled close order emptied.

    A leg keeps what its strategy traded with orders placed after the close,
    because that was not part of the position closed: a close can rest at the
    broker, or be reported late, while the strategy goes on trading. What is
    taken never exceeds what the leg holds now.

    The filled quantity is stored on the close in the same commit, so a close
    reported again finds it and cannot end the next position.
    """
    today = _session_date()
    contract = {
        "user_id": close.user_id,
        "symbol": close.symbol,
        "exchange": close.exchange,
        "product": close.product,
        "mode": mode,
    }
    ended = []
    try:
        traded_since: dict[str, float] = {}
        for order in (
            db_session.query(StrategyOrderTag)
            .filter_by(closes_position=False, **contract)
            .filter(StrategyOrderTag.id > close.id, StrategyOrderTag.action.isnot(None))
        ):
            signed = float(order.applied_quantity or 0) * (1 if order.action == "BUY" else -1)
            traded_since[order.strategy] = traded_since.get(order.strategy, 0.0) + signed

        for leg in db_session.query(StrategyPosition).filter_by(**contract):
            quantity, average = _held(leg, today)
            closed = quantity - traded_since.get(leg.strategy, 0.0)
            if quantity * closed <= 0:
                continue
            closed = min(quantity, closed, key=abs)
            # Without a price the P&L is not known, so none is booked: a fill
            # at zero would read as the loss of the whole position.
            _trade(leg, -closed, price or average, today)
            ended.append(f"{leg.strategy} {closed:g}")

        close.applied_quantity = filled_quantity
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not end the legs that close order {close.orderid} emptied")
        return
    if ended:
        logger.info(
            f"Strategy book: {close.symbol} {close.product} closed at "
            f"{price or 'an unknown price'}, which ends {', '.join(ended)}"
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
    left = quantity + signed
    if abs(left) < 1e-9:
        return 0.0, 0.0, realized
    return left, price if abs(signed) > closing else average, realized


def get_strategy_legs(
    mode: BookMode, user_id: str | None = None, strategy: str | None = None
) -> list[StrategyLeg]:
    """Every leg of one mode, optionally narrowed to one user and/or strategy.

    Raises:
        StrategyBookUnavailable: the book is not initialized or cannot be read.
            Returning an empty list here would be reported as a P&L of zero,
            which an exit trigger cannot distinguish from a flat, healthy
            strategy - so an unknown book is raised, never rendered as zero.
    """
    return _read_legs(mode, user_id, strategy)


def get_undecided_legs(
    user_id: str | None = None, strategy: str | None = None
) -> list[StrategyLeg]:
    """The legs that may hold Live trades, Sandbox trades or both.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    return _read_legs(UNDECIDED, user_id, strategy)


def _require_book() -> None:
    if not _initialized:
        raise StrategyBookUnavailable(
            "Strategy book is not initialized; per-strategy P&L is unavailable"
        )


def _read_legs(mode: str, user_id: str | None, strategy: str | None) -> list[StrategyLeg]:
    _require_book()
    # Same boundary the write path stamps, so a leg booked at 02:00 IST is not
    # read back as belonging to a different day.
    today = _session_date()
    try:
        query = db_session.query(StrategyPosition).filter_by(mode=mode)
        if user_id:
            query = query.filter_by(user_id=user_id)
        if strategy:
            query = query.filter_by(strategy=strategy)
        return [
            {
                "strategy": r.strategy,
                "symbol": r.symbol,
                "exchange": r.exchange,
                "product": r.product,
                "quantity": _held(r, today)[0],
                "average_price": _held(r, today)[1],
                "realized_pnl": float(r.realized_pnl or 0),
                # Stale once the trading date rolls over. The stored value is
                # only reset by the next fill, so a strategy read early in a
                # new session would otherwise report yesterday's figure.
                "today_realized_pnl": (
                    float(r.today_realized_pnl or 0) if r.trade_date == today else 0.0
                ),
                "traded_today": r.trade_date == today,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in query.all()
        ]
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read strategy legs")
        raise StrategyBookUnavailable("Could not read the strategy book") from exc


def get_open_book(user_id: str, mode: BookMode) -> OpenBook:
    """What one user's strategies hold in one mode, and what is still unexplained.

    ``legs`` are the ones that hold something, and the flat ones that traded in
    this session. ``unfilled_orders`` are the orders placed with a strategy that the book saw
    no fill for, within the tag retention. The book knows only that no fill
    arrived: the order may be open, rejected or cancelled, or it may have filled
    without the broker reporting it, so a caller settles each against the
    orderbook. A part-filled order is not listed, because a tag does not carry
    the quantity ordered, nor is an intraday order of an earlier session, whose
    position ended with its day whether it filled or not.

    Raises:
        StrategyBookUnavailable: as `get_strategy_legs`.
    """
    legs = [
        leg
        for leg in get_strategy_legs(mode, user_id)
        if leg["quantity"] != 0 or leg["traded_today"]
    ]
    today = _session_date()
    try:
        tags = (
            db_session.query(StrategyOrderTag)
            .filter_by(user_id=user_id, mode=mode, applied_quantity=0.0)
            .order_by(StrategyOrderTag.id)
            .all()
        )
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
            }
            for tag, placed_today in ((tag, _session_of(tag.created_at) == today) for tag in tags)
            if placed_today or _carries_over(tag)
        ]
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read the unfilled strategy orders")
        raise StrategyBookUnavailable("Could not read the strategy book") from exc
    undecided = [leg for leg in get_undecided_legs(user_id) if leg["quantity"] != 0]
    return {"legs": legs, "unfilled_orders": unfilled, "undecided_legs": undecided}


def settle_undecided(strategy: str, mode: BookMode, user_id: str | None) -> int:
    """Give a strategy's undecided legs to the mode the trader says they belong to.

    ``user_id`` None settles them for every user, which only the upgrade script does.

    A leg the strategy has traded again since is netted with it, the undecided
    part first, because it is the older one.

    Returns:
        How many legs were settled.
    """
    today = _session_date()
    with _fill_lock:
        db_session.expire_all()
        try:
            query = db_session.query(StrategyPosition).filter_by(strategy=strategy, mode=UNDECIDED)
            if user_id is not None:
                query = query.filter_by(user_id=user_id)
            undecided = query.all()
            for leg in undecided:
                newer = (
                    db_session.query(StrategyPosition)
                    .filter_by(
                        user_id=leg.user_id,
                        strategy=leg.strategy,
                        symbol=leg.symbol,
                        exchange=leg.exchange,
                        product=leg.product,
                        mode=mode,
                    )
                    .one_or_none()
                )
                if newer is None:
                    leg.mode = mode
                    continue
                _merge_older(newer, leg, today)
                db_session.delete(leg)
            db_session.commit()
            return len(undecided)
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.remove()


def _merge_older(leg: Any, older: Any, today: str) -> None:
    realized = 0.0
    quantity, average = _held(older, today)
    newer_quantity, newer_average = _held(leg, today)
    if newer_quantity:
        quantity, average, realized = net_fill(quantity, average, newer_quantity, newer_average)
    today_realized = sum(
        amount
        for amount, day in (
            (float(older.today_realized_pnl or 0), older.trade_date),
            (float(leg.today_realized_pnl or 0) + realized, leg.trade_date),
        )
        if day == today
    )
    leg.quantity, leg.average_price = quantity, average
    leg.realized_pnl = float(leg.realized_pnl or 0) + float(older.realized_pnl or 0) + realized
    leg.today_realized_pnl = today_realized
    leg.trade_date = max(leg.trade_date or "", older.trade_date or "") or None


def clear_sandbox_book(user_id: str, *, orders_deleted: bool) -> int:
    """Forget what a user's strategies hold in Sandbox, when the sandbox itself is reset.

    ``orders_deleted`` says whether the reset removed the sandbox orders too. If
    it did, their tags go with them; if not, an order still resting there keeps
    its tag and its fill is booked to its strategy.

    A row with no owner is cleared as well: the book recorded none for orders
    placed over the API before it read the owner from the key.

    Returns:
        How many legs were removed.
    """
    owners = (user_id, "")
    with _fill_lock:
        db_session.expire_all()
        try:
            cleared = (
                db_session.query(StrategyPosition)
                .filter(StrategyPosition.mode == SANDBOX, StrategyPosition.user_id.in_(owners))
                .delete(synchronize_session=False)
            )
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
        n = (
            db_session.query(StrategyPosition)
            .filter_by(user_id=user_id, strategy=strategy)
            .delete()
        )
        db_session.query(StrategyOrderTag).filter_by(user_id=user_id, strategy=strategy).delete(
            synchronize_session=False
        )
        db_session.commit()
        return n
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not reset strategy {strategy}")
        return 0
