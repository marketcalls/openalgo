# database/strategy_book_db.py
"""
Per-strategy position book and P&L ledger.

The broker nets positions per `(symbol, exchange, product)` and knows nothing
about which strategy opened them, so two strategies trading the same contract
are indistinguishable downstream. This module keeps a parallel book keyed by
strategy so a workflow can ask "how is *this* strategy doing?" and exit on
its own P&L rather than the account's.

Design notes:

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

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.env_config import env_int
from utils.logging import get_logger

logger = get_logger(__name__)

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

    id = Column(Integer, primary_key=True)
    orderid = Column(String(64), nullable=False, unique=True, index=True)
    user_id = Column(String(64), nullable=False, index=True)
    strategy = Column(String(120), nullable=False, index=True)
    mode = Column(String(16), nullable=False, default="live", index=True)
    symbol = Column(String(64), nullable=False)
    exchange = Column(String(20), nullable=False)
    product = Column(String(20), nullable=False)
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
    filled_quantity = Column(Float, nullable=False)
    average_price = Column(Float, nullable=False)
    action = Column(String(10), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class StrategyPosition(Base):
    """Open position and accumulated realized P&L for one strategy leg."""

    __tablename__ = "strategy_positions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "strategy",
            "mode",
            "symbol",
            "exchange",
            "product",
            name="uq_strategy_leg_mode",
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    strategy = Column(String(120), nullable=False, index=True)
    mode = Column(String(16), nullable=False, default="live", index=True)
    symbol = Column(String(64), nullable=False, index=True)
    exchange = Column(String(20), nullable=False)
    product = Column(String(20), nullable=False)
    # Signed: positive long, negative short.
    quantity = Column(Float, nullable=False, default=0.0)
    average_price = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    today_realized_pnl = Column(Float, nullable=False, default=0.0)
    trade_date = Column(String(10), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class StrategyDeployment(Base):
    """Per-strategy Live or Sandbox execution routing override and card metadata.

    When ``mode`` is ``'default'`` (or no row exists), the strategy follows the
    platform-wide Live/Sandbox switch. ``mode='live'`` routes that strategy's
    orders to the live broker even while the global switch is in Sandbox;
    ``mode='sandbox'`` keeps that strategy in Sandbox even while the global
    switch is Live.
    """

    __tablename__ = "strategy_deployments"
    __table_args__ = (UniqueConstraint("user_id", "strategy", name="uq_strategy_deployment"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(64), nullable=False, index=True)
    strategy = Column(String(120), nullable=False, index=True)
    mode = Column(String(16), nullable=False, default="default")
    capital = Column(Float, nullable=True)
    multiplier = Column(Integer, nullable=False, default=1)
    order_tag = Column(String(120), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


VALID_DEPLOYMENT_MODES = frozenset({"live", "sandbox", "default"})


def normalize_book_mode(mode: str | None) -> str:
    """Map an execution mode label to the canonical book key ('live' or 'analyze')."""
    if isinstance(mode, str) and mode.strip().lower() in ("analyze", "sandbox"):
        return "analyze"
    return "live"


def init_strategy_book_db() -> None:
    """Create tables if absent, then apply column migrations. Idempotent."""
    global _initialized
    Base.metadata.create_all(bind=engine)
    _migrate_add_columns()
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


def _migrate_add_columns() -> None:
    """Add columns introduced after the table's first release (idempotent).

    create_all() only creates missing *tables*, so an install that already has
    strategy_order_tags or strategy_positions would otherwise never gain newer
    columns and queries against the model would fail. A failure therefore
    propagates, so the book stays uninitialized and startup retries it.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    if "strategy_order_tags" in table_names:
        existing_tags = {c["name"] for c in inspector.get_columns("strategy_order_tags")}
        with engine.begin() as conn:
            if "applied_notional" not in existing_tags:
                conn.execute(
                    text(
                        "ALTER TABLE strategy_order_tags "
                        "ADD COLUMN applied_notional FLOAT NOT NULL DEFAULT 0.0"
                    )
                )
                logger.info("Strategy book DB: added applied_notional column")
            if "mode" not in existing_tags:
                conn.execute(
                    text(
                        "ALTER TABLE strategy_order_tags "
                        "ADD COLUMN mode VARCHAR(16) NOT NULL DEFAULT 'live'"
                    )
                )
                logger.info("Strategy book DB: added mode column to strategy_order_tags")

    if "strategy_positions" in table_names:
        existing_pos = {c["name"] for c in inspector.get_columns("strategy_positions")}
        if "mode" not in existing_pos:
            dialect = engine.dialect.name
            with engine.begin() as conn:
                if dialect == "sqlite":
                    # SQLite cannot alter a UNIQUE constraint in place; rebuild
                    # the table atomically so live and sandbox rows for the same
                    # strategy and contract stay distinct.
                    conn.execute(
                        text(
                            "CREATE TABLE strategy_positions_new ("
                            "id INTEGER PRIMARY KEY, "
                            "user_id VARCHAR(64) NOT NULL, "
                            "strategy VARCHAR(120) NOT NULL, "
                            "mode VARCHAR(16) NOT NULL DEFAULT 'live', "
                            "symbol VARCHAR(64) NOT NULL, "
                            "exchange VARCHAR(20) NOT NULL, "
                            "product VARCHAR(20) NOT NULL, "
                            "quantity FLOAT NOT NULL DEFAULT 0.0, "
                            "average_price FLOAT NOT NULL DEFAULT 0.0, "
                            "realized_pnl FLOAT NOT NULL DEFAULT 0.0, "
                            "today_realized_pnl FLOAT NOT NULL DEFAULT 0.0, "
                            "trade_date VARCHAR(10), "
                            "updated_at DATETIME NOT NULL, "
                            "CONSTRAINT uq_strategy_leg_mode UNIQUE "
                            "(user_id, strategy, mode, symbol, exchange, product))"
                        )
                    )
                    conn.execute(
                        text(
                            "INSERT INTO strategy_positions_new ("
                            "id, user_id, strategy, mode, symbol, exchange, product, "
                            "quantity, average_price, realized_pnl, today_realized_pnl, "
                            "trade_date, updated_at"
                            ") SELECT "
                            "id, user_id, strategy, 'live', symbol, exchange, product, "
                            "quantity, average_price, realized_pnl, today_realized_pnl, "
                            "trade_date, updated_at "
                            "FROM strategy_positions"
                        )
                    )
                    conn.execute(text("DROP TABLE strategy_positions"))
                    conn.execute(
                        text("ALTER TABLE strategy_positions_new RENAME TO strategy_positions")
                    )
                    conn.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS ix_strategy_positions_user_id "
                            "ON strategy_positions (user_id)"
                        )
                    )
                    conn.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS ix_strategy_positions_strategy "
                            "ON strategy_positions (strategy)"
                        )
                    )
                    conn.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS ix_strategy_positions_mode "
                            "ON strategy_positions (mode)"
                        )
                    )
                    conn.execute(
                        text(
                            "CREATE INDEX IF NOT EXISTS ix_strategy_positions_symbol "
                            "ON strategy_positions (symbol)"
                        )
                    )
                else:
                    conn.execute(
                        text(
                            "ALTER TABLE strategy_positions "
                            "ADD COLUMN mode VARCHAR(16) NOT NULL DEFAULT 'live'"
                        )
                    )
                    conn.execute(
                        text(
                            "ALTER TABLE strategy_positions "
                            "DROP CONSTRAINT IF EXISTS uq_strategy_leg"
                        )
                    )
                    conn.execute(
                        text(
                            "ALTER TABLE strategy_positions "
                            "ADD CONSTRAINT uq_strategy_leg_mode "
                            "UNIQUE (user_id, strategy, mode, symbol, exchange, product)"
                        )
                    )
            logger.info("Strategy book DB: added mode column to strategy_positions")

    if "strategy_deployments" in table_names:
        existing_dep = {c["name"] for c in inspector.get_columns("strategy_deployments")}
        with engine.begin() as conn:
            if "capital" not in existing_dep:
                conn.execute(text("ALTER TABLE strategy_deployments ADD COLUMN capital FLOAT"))
                logger.info("Strategy book DB: added capital column to strategy_deployments")
            if "multiplier" not in existing_dep:
                conn.execute(
                    text(
                        "ALTER TABLE strategy_deployments "
                        "ADD COLUMN multiplier INTEGER NOT NULL DEFAULT 1"
                    )
                )
                logger.info("Strategy book DB: added multiplier column to strategy_deployments")
            if "order_tag" not in existing_dep:
                conn.execute(
                    text("ALTER TABLE strategy_deployments ADD COLUMN order_tag VARCHAR(120)")
                )
                logger.info("Strategy book DB: added order_tag column to strategy_deployments")


def _session_date() -> str:
    """The current trading session's date (03:00 IST rollover), as ISO text.

    Not ``date.today()``: that is the server's local calendar date, which
    mislabels everything traded between midnight and the rollover and is not
    even IST on a host outside India.
    """
    try:
        from utils.session import get_trading_session_date

        return get_trading_session_date()
    except Exception:
        logger.exception("Could not resolve trading session date; falling back to local date")
        return datetime.now().date().isoformat()


def record_order_tag(
    orderid: str,
    user_id: str,
    strategy: str,
    symbol: str,
    exchange: str,
    product: str,
    mode: str | None = None,
) -> bool:
    """Remember which strategy placed an order. Ignores duplicates.

    Takes the same lock as apply_fill. Serializing only fill application is not
    enough: a fill could find no tag, then the tag could be written and its
    (still empty) buffer drained, and only then would the fill be buffered -
    leaving it orphaned until it expired. Holding one lock across both makes
    the two orderings the only possible ones, and both are handled.
    """
    if not orderid or not strategy:
        return False
    book_mode = normalize_book_mode(mode)
    with _fill_lock:
        # Fresh reads, and the session released afterwards, for the reason
        # given in apply_fill.
        db_session.expire_all()
        try:
            return _record_order_tag_locked(
                orderid, user_id, strategy, symbol, exchange, product, book_mode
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
    mode: str = "live",
) -> bool:
    try:
        existing = db_session.query(StrategyOrderTag).filter_by(orderid=str(orderid)).one_or_none()
        if existing:
            return True
        db_session.add(
            StrategyOrderTag(
                orderid=str(orderid),
                user_id=user_id or "",
                strategy=strategy,
                mode=normalize_book_mode(mode),
                symbol=symbol or "",
                exchange=exchange or "",
                product=product or "",
            )
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not tag order {orderid} with strategy {strategy}")
        return False

    _drain_pending_fills(str(orderid))
    return True


def _drain_pending_fills(orderid: str) -> None:
    """Apply any fills that arrived before this order's tag was recorded.

    Each row is deleted only *after* its fill is booked. Deleting first would
    lose the fill permanently if booking then failed. Booking first is safe in
    the other direction too: apply_fill is idempotent on the applied-quantity
    watermark, so a row that is booked but not yet deleted is a no-op on retry.
    """
    try:
        pending = (
            db_session.query(StrategyPendingFill)
            .filter_by(orderid=orderid)
            .order_by(StrategyPendingFill.id)
            .all()
        )
        rows = [(p.id, p.filled_quantity, p.average_price, p.action) for p in pending]
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not read buffered fills for order {orderid}")
        return

    for row_id, qty, price, action in rows:
        try:
            logger.info(f"Applying buffered fill for order {orderid} (arrived before its tag)")
            apply_fill(orderid, qty, price, action)
            db_session.query(StrategyPendingFill).filter_by(id=row_id).delete(
                synchronize_session=False
            )
            db_session.commit()
        except Exception:
            db_session.rollback()
            # Left in place deliberately: the row is retried on the next tag or
            # fill for this order, and pruned by age if it never applies.
            logger.exception(f"Could not apply buffered fill {row_id} for order {orderid}")


def _buffer_fill(orderid: str, filled_quantity: float, average_price: float, action: str) -> None:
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
                filled_quantity=abs(float(filled_quantity or 0)),
                average_price=float(average_price or 0),
                action=str(action or ""),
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


def get_order_tag(orderid: str) -> StrategyOrderTag | None:
    try:
        return db_session.query(StrategyOrderTag).filter_by(orderid=str(orderid)).one_or_none()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not read order tag for {orderid}")
        return None


def apply_fill(
    orderid: str,
    filled_quantity: float,
    average_price: float,
    action: str,
) -> dict | None:
    """Book the unseen portion of a fill against its strategy's position.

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
            return _apply_fill_locked(orderid, filled_quantity, average_price, action)
        finally:
            db_session.remove()


def _apply_fill_locked(
    orderid: str,
    filled_quantity: float,
    average_price: float,
    action: str,
) -> dict | None:
    tag = get_order_tag(orderid)
    if tag is None:
        # The fill beat its own order.placed event. Buffer it; record_order_tag
        # drains the buffer as soon as the tag lands.
        _buffer_fill(orderid, filled_quantity, average_price, action)
        return None

    filled_quantity = abs(float(filled_quantity or 0))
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

    tag_mode = normalize_book_mode(getattr(tag, "mode", None))

    try:
        leg = (
            db_session.query(StrategyPosition)
            .filter_by(
                user_id=tag.user_id,
                strategy=tag.strategy,
                mode=tag_mode,
                symbol=tag.symbol,
                exchange=tag.exchange,
                product=tag.product,
            )
            .one_or_none()
        )
        if leg is None:
            leg = StrategyPosition(
                user_id=tag.user_id,
                strategy=tag.strategy,
                mode=tag_mode,
                symbol=tag.symbol,
                exchange=tag.exchange,
                product=tag.product,
                trade_date=today,
            )
            db_session.add(leg)

        if leg.trade_date != today:
            leg.today_realized_pnl = 0.0
            leg.trade_date = today

        qty = float(leg.quantity or 0)
        avg = float(leg.average_price or 0)

        if qty == 0 or (qty > 0) == (signed > 0):
            total = abs(qty) + abs(signed)
            leg.average_price = ((avg * abs(qty)) + (price * abs(signed))) / total
            leg.quantity = qty + signed
        else:
            closing = min(abs(signed), abs(qty))
            direction = 1.0 if qty > 0 else -1.0
            realized = closing * (price - avg) * direction
            leg.realized_pnl = float(leg.realized_pnl or 0) + realized
            leg.today_realized_pnl = float(leg.today_realized_pnl or 0) + realized
            remaining = abs(signed) - closing
            leg.quantity = qty + signed
            if abs(leg.quantity) < 1e-9:
                leg.quantity = 0.0
                leg.average_price = 0.0
            elif remaining > 0:
                leg.average_price = price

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


def get_strategy_legs(
    user_id: str | None = None,
    strategy: str | None = None,
    mode: str | None = None,
) -> list[dict]:
    """Every tracked leg, optionally narrowed to one user, strategy, and/or mode.

    Raises:
        StrategyBookUnavailable: the book is not initialized or cannot be read.
            Returning an empty list here would be reported as a P&L of zero,
            which an exit trigger cannot distinguish from a flat, healthy
            strategy - so an unknown book is raised, never rendered as zero.
    """
    if not _initialized:
        raise StrategyBookUnavailable(
            "Strategy book is not initialized; per-strategy P&L is unavailable"
        )
    # Same boundary the write path stamps, so a leg booked at 02:00 IST is not
    # read back as belonging to a different day.
    today = _session_date()
    try:
        db_session.expire_all()
        query = db_session.query(StrategyPosition)
        if user_id:
            query = query.filter_by(user_id=user_id)
        if strategy:
            query = query.filter_by(strategy=strategy)
        if mode is not None:
            query = query.filter_by(mode=normalize_book_mode(mode))
        return [
            {
                "strategy": r.strategy,
                "mode": normalize_book_mode(getattr(r, "mode", None)),
                "symbol": r.symbol,
                "exchange": r.exchange,
                "product": r.product,
                "quantity": float(r.quantity or 0),
                "average_price": float(r.average_price or 0),
                "realized_pnl": float(r.realized_pnl or 0),
                # Stale once the trading date rolls over. The stored value is
                # only reset by the next fill, so a strategy read early in a
                # new session would otherwise report yesterday's figure.
                "today_realized_pnl": (
                    float(r.today_realized_pnl or 0) if r.trade_date == today else 0.0
                ),
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in query.all()
        ]
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read strategy legs")
        raise StrategyBookUnavailable("Could not read the strategy book") from exc
    finally:
        db_session.remove()


def get_order_tags_for_user(
    user_id: str | None = None,
    mode: str | None = None,
    strategy: str | None = None,
) -> list[dict]:
    """Return recorded orderid -> strategy mappings for joining with broker books."""
    if not _initialized:
        return []
    try:
        db_session.expire_all()
        query = db_session.query(StrategyOrderTag)
        if user_id:
            query = query.filter_by(user_id=user_id)
        if mode is not None:
            query = query.filter_by(mode=normalize_book_mode(mode))
        if strategy:
            query = query.filter_by(strategy=strategy)
        return [
            {
                "orderid": r.orderid,
                "user_id": r.user_id,
                "strategy": r.strategy,
                "mode": normalize_book_mode(getattr(r, "mode", None)),
                "symbol": r.symbol,
                "exchange": r.exchange,
                "product": r.product,
                "applied_quantity": float(r.applied_quantity or 0),
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in query.all()
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read strategy order tags")
        return []
    finally:
        db_session.remove()


def get_strategy_deployment_mode(
    strategy: str,
    user_id: str | None = None,
) -> str | None:
    """Return explicit per-strategy deployment mode ('live' or 'sandbox'), or None for default.

    Matches either ``strategy`` or ``order_tag`` so a Python strategy whose
    display name differs from the ``strategy=`` string sent in API calls still
    resolves its Live/Sandbox rule reliably.

    Returns None when the book has not been initialized in this process (for
    example, isolated unit tests). Once initialized, any database error raises
    ``StrategyBookUnavailable`` so order paths fail closed instead of routing
    blindly to Live.
    """
    clean_strategy = (strategy or "").strip()
    if not clean_strategy or not _initialized:
        return None
    try:
        from sqlalchemy import or_

        db_session.expire_all()
        query = db_session.query(StrategyDeployment).filter(
            or_(
                StrategyDeployment.strategy == clean_strategy,
                StrategyDeployment.order_tag == clean_strategy,
            )
        )
        if user_id:
            query = query.filter_by(user_id=user_id)
        row = query.order_by(StrategyDeployment.updated_at.desc()).first()
        if row is None:
            return None
        stored = (row.mode or "").strip().lower()
        if stored == "default":
            return None
        if stored in ("live", "sandbox"):
            return stored
        raise StrategyBookUnavailable(
            f"Strategy deployment for {clean_strategy!r} has invalid mode {row.mode!r}"
        )
    except StrategyBookUnavailable:
        raise
    except Exception as exc:
        db_session.rollback()
        logger.exception(f"Could not read strategy deployment mode for {clean_strategy}")
        raise StrategyBookUnavailable(
            f"Could not read deployment mode for strategy {clean_strategy!r}"
        ) from exc
    finally:
        db_session.remove()


def set_strategy_deployment_mode(
    user_id: str,
    strategy: str,
    mode: str,
    *,
    capital: float | None = None,
    multiplier: int | None = None,
    order_tag: str | None = None,
    update_metadata: bool = False,
) -> str:
    """Persist per-strategy deployment mode ('live', 'sandbox', or 'default') and optional card metadata."""
    if not _initialized:
        raise StrategyBookUnavailable("Strategy book is not initialized")
    clean_strategy = (strategy or "").strip()
    if not clean_strategy:
        raise ValueError("Strategy name is required")
    if mode not in VALID_DEPLOYMENT_MODES:
        raise ValueError(
            f"Deployment mode must be one of: {', '.join(sorted(VALID_DEPLOYMENT_MODES))}"
        )

    clean_tag = order_tag.strip() if isinstance(order_tag, str) and order_tag.strip() else None

    with _fill_lock:
        db_session.expire_all()
        try:
            existing = (
                db_session.query(StrategyDeployment)
                .filter_by(user_id=user_id, strategy=clean_strategy)
                .one_or_none()
            )
            has_meta = (
                (capital is not None and capital > 0)
                or (multiplier is not None and multiplier != 1)
                or clean_tag is not None
                or (
                    not update_metadata
                    and existing is not None
                    and (
                        existing.capital is not None
                        or (existing.multiplier or 1) != 1
                        or bool(existing.order_tag)
                    )
                )
            )
            if mode == "default" and not has_meta:
                if existing is not None:
                    db_session.delete(existing)
            elif existing is not None:
                existing.mode = mode
                if update_metadata:
                    existing.capital = capital
                    existing.multiplier = multiplier if multiplier is not None else 1
                    existing.order_tag = clean_tag
                else:
                    if capital is not None:
                        existing.capital = capital
                    if multiplier is not None:
                        existing.multiplier = multiplier
                    if clean_tag is not None:
                        existing.order_tag = clean_tag
                existing.updated_at = datetime.now()
            else:
                db_session.add(
                    StrategyDeployment(
                        user_id=user_id,
                        strategy=clean_strategy,
                        mode=mode,
                        capital=capital,
                        multiplier=multiplier if multiplier is not None else 1,
                        order_tag=clean_tag,
                        updated_at=datetime.now(),
                    )
                )
            db_session.commit()
            return mode
        except Exception as exc:
            db_session.rollback()
            logger.exception(f"Could not save deployment mode for strategy {clean_strategy}")
            raise StrategyBookUnavailable(
                f"Could not save deployment mode for strategy {clean_strategy!r}"
            ) from exc
        finally:
            db_session.remove()


def list_strategy_deployment_details(user_id: str | None = None) -> dict[str, dict]:
    """Return full deployment config {strategy: {mode, capital, multiplier, order_tag, updated_at}}."""
    if not _initialized:
        return {}
    try:
        db_session.expire_all()
        query = db_session.query(StrategyDeployment)
        if user_id:
            query = query.filter_by(user_id=user_id)
        return {
            r.strategy: {
                "mode": r.mode if r.mode in VALID_DEPLOYMENT_MODES else "default",
                "capital": float(r.capital) if r.capital is not None else None,
                "multiplier": int(r.multiplier) if r.multiplier is not None else 1,
                "order_tag": r.order_tag or None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in query.all()
        }
    except Exception:
        db_session.rollback()
        logger.exception("Could not list strategy deployment details")
        return {}
    finally:
        db_session.remove()


def delete_strategy_deployment(user_id: str, strategy: str) -> bool:
    """Remove a strategy's Live/Sandbox deployment override row if present."""
    if not _initialized:
        raise StrategyBookUnavailable("Strategy book is not initialized")
    clean_strategy = (strategy or "").strip()
    if not clean_strategy:
        return False
    with _fill_lock:
        db_session.expire_all()
        try:
            deleted = (
                db_session.query(StrategyDeployment)
                .filter_by(user_id=user_id, strategy=clean_strategy)
                .delete(synchronize_session=False)
            )
            db_session.commit()
            return deleted > 0
        except Exception as exc:
            db_session.rollback()
            logger.exception(f"Could not delete deployment rule for strategy {clean_strategy}")
            raise StrategyBookUnavailable(
                f"Could not remove deployment rule for strategy {clean_strategy!r}"
            ) from exc
        finally:
            db_session.remove()


def list_strategy_deployments(user_id: str | None = None) -> dict[str, str]:
    """Return {strategy: 'live' | 'sandbox'} for all configured overrides."""
    if not _initialized:
        return {}
    try:
        db_session.expire_all()
        query = db_session.query(StrategyDeployment)
        if user_id:
            query = query.filter_by(user_id=user_id)
        return {r.strategy: r.mode for r in query.all() if r.mode in ("live", "sandbox")}
    except Exception:
        db_session.rollback()
        logger.exception("Could not list strategy deployments")
        return {}
    finally:
        db_session.remove()


def list_strategies(user_id: str | None = None, mode: str | None = None) -> list[str]:
    try:
        db_session.expire_all()
        query = db_session.query(StrategyPosition.strategy).distinct()
        if user_id:
            query = query.filter(StrategyPosition.user_id == user_id)
        if mode is not None:
            query = query.filter(StrategyPosition.mode == normalize_book_mode(mode))
        return sorted(r[0] for r in query.all())
    except Exception:
        db_session.rollback()
        logger.exception("Could not list strategies")
        return []
    finally:
        db_session.remove()


def reset_strategy(user_id: str, strategy: str, mode: str | None = None) -> int:
    """Delete a strategy's legs and its order tags. Administrative helper.

    The tags carry the applied-quantity watermark, so leaving them behind
    would make the reset strategy permanently unable to re-book those orders.
    Fills from orders still in flight at reset time become untagged and are
    ignored, which is the intended clean-slate semantic.
    """
    with _fill_lock:
        db_session.expire_all()
        try:
            pos_q = db_session.query(StrategyPosition).filter_by(user_id=user_id, strategy=strategy)
            tag_q = db_session.query(StrategyOrderTag).filter_by(user_id=user_id, strategy=strategy)
            if mode is not None:
                book_mode = normalize_book_mode(mode)
                pos_q = pos_q.filter_by(mode=book_mode)
                tag_q = tag_q.filter_by(mode=book_mode)
            n = pos_q.delete()
            tag_q.delete(synchronize_session=False)
            db_session.commit()
            return n
        except Exception:
            db_session.rollback()
            logger.exception(f"Could not reset strategy {strategy}")
            return 0
        finally:
            db_session.remove()
