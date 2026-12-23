#!/usr/bin/env python
"""
Sandbox Trigger-Pending Status Migration Script for OpenAlgo

SL and SL-M orders in sandbox mode used to sit as "open" from the moment
they were placed until the trigger price was hit, with no way to tell them
apart from a normal resting LIMIT order. Real exchanges keep SL/SL-M orders
in a separate Stop-Loss order book until the trigger fires, reported back as
order_status "trigger pending" - not "open" (see broker/zerodha/streaming/
zerodha_order_adapter.py's _STATUS_MAP and docs/api/websocket-streaming/
order-updates.md, which already document "trigger pending" as a live-broker
status). This migration lets the sandbox engine store that same status.

SQLite does not support altering a CHECK constraint in place, so this
rebuilds sandbox_orders with the widened constraint via the standard
create-new / copy-data / drop-old / rename procedure, preserving every
existing row and every existing index.

Changes:
- Widens sandbox_orders.order_status CHECK constraint to also allow
  'trigger pending'

Usage:
    cd upgrade
    uv run migrate_sandbox_trigger_pending.py           # Apply migration
    uv run migrate_sandbox_trigger_pending.py --status  # Check status

Migration: 005
Created: 2026-07-24
"""

import argparse
import os
import re
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402
from dotenv import load_dotenv
from sqlalchemy import (
    DDL,
    TableClause,
    column,
    create_engine,
    exists,
    insert,
    select,
    table,
    text,
    update,
)

from utils.logging import get_logger

logger = get_logger(__name__)

# Migration metadata
MIGRATION_NAME = "sandbox_trigger_pending_status"
MIGRATION_VERSION = "005"

# Load environment
parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(parent_dir, ".env"))

SET_ASIDE_REASON = (
    "Cancelled by the upgrade: an earlier upgrade was interrupted and had set this order aside. "
    "Place it again if you still want it"
)

NEW_ORDER_STATUS_VALUES = "'open', 'trigger pending', 'complete', 'cancelled', 'rejected'"

# Every index that migrate_sandbox.py's create_all_tables() creates on
# sandbox_orders - recreated after the rebuild so nothing is lost.
SANDBOX_ORDERS_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_orderid ON sandbox_orders(orderid)",
    "CREATE INDEX IF NOT EXISTS idx_user_id ON sandbox_orders(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_symbol ON sandbox_orders(symbol)",
    "CREATE INDEX IF NOT EXISTS idx_exchange ON sandbox_orders(exchange)",
    "CREATE INDEX IF NOT EXISTS idx_order_status ON sandbox_orders(order_status)",
    "CREATE INDEX IF NOT EXISTS idx_user_status ON sandbox_orders(user_id, order_status)",
    "CREATE INDEX IF NOT EXISTS idx_symbol_exchange ON sandbox_orders(symbol, exchange)",
    # Also created by the SQLAlchemy model's own __table_args__ (database/sandbox_db.py)
    "CREATE INDEX IF NOT EXISTS idx_sandbox_user_status ON sandbox_orders(user_id, order_status)",
    "CREATE INDEX IF NOT EXISTS idx_sandbox_symbol_exchange ON sandbox_orders(symbol, exchange)",
]


def get_sandbox_db_engine():
    """Get sandbox database engine"""
    sandbox_db_url = os.getenv("SANDBOX_DATABASE_URL", "sqlite:///db/sandbox.db")

    if sandbox_db_url.startswith("sqlite:///"):
        db_path = sandbox_db_url.replace("sqlite:///", "")

        if not os.path.isabs(db_path):
            db_path = os.path.join(parent_dir, db_path)

        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        sandbox_db_url = f"sqlite:///{db_path}"
        logger.info(f"Sandbox DB path: {db_path}")

    return create_engine(sandbox_db_url)


def _constraint_allows_trigger_pending(conn) -> bool:
    """Inspect the live CHECK constraint text on sandbox_orders for 'trigger pending'."""
    result = conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='sandbox_orders'")
    )
    row = result.fetchone()
    if not row or not row[0]:
        return False
    return "trigger pending" in row[0]


def _exists(conn, table: str) -> bool:
    """Whether the database has this table."""
    query = text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:table")
    return conn.execute(query, {"table": table}).fetchone() is not None


def _index_statements(conn, table: str) -> list[str]:
    """The CREATE INDEX statements of a table, naming sandbox_orders whatever it is called now."""
    query = text(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=:table AND sql IS NOT NULL"
    )
    return [
        re.sub(rf'(\bON\s+)"?{table}"?', r"\1sandbox_orders", sql, count=1, flags=re.IGNORECASE)
        for (sql,) in conn.execute(query, {"table": table})
    ]


def _create_indexes(conn, statements: list[str]) -> None:
    """Create each index whose name is free, then the canonical set as a backstop."""
    for statement in statements:
        create = re.sub(
            r"^(CREATE\s+(?:UNIQUE\s+)?INDEX\s+)(?!IF\b)",
            r"\1IF NOT EXISTS ",
            statement,
            flags=re.IGNORECASE,
        )
        conn.exec_driver_sql(create)
    for statement in SANDBOX_ORDERS_INDEXES:
        conn.execute(text(statement))


def _columns(conn, table: str) -> dict[str, str]:
    """Each column of a table with its declared type."""
    query = text("SELECT name, type FROM pragma_table_info(:table)")
    return dict(conn.execute(query, {"table": table}).tuples().all())


def finish_interrupted_move(conn) -> None:
    """Bring back the orders an interrupted run left in sandbox_orders_old.

    Earlier versions of this script committed each step on its own, so one that
    was killed could leave the orders set aside under that name, with no
    sandbox_orders or with one the app has made since and may have used.

    Nothing watched those orders in the meantime, so none comes back working,
    and none comes back that a reset of the sandbox has deleted.
    """
    if not _exists(conn, "sandbox_orders_old"):
        return
    set_aside = _columns(conn, "sandbox_orders_old")
    aside = table("sandbox_orders_old", *map(column, set_aside))
    _cancel_what_was_working(conn, aside)
    if not _exists(conn, "sandbox_orders"):
        conn.execute(text("ALTER TABLE sandbox_orders_old RENAME TO sandbox_orders"))
        logger.info("Restored sandbox_orders, which an interrupted run had renamed")
        return

    quoted = conn.dialect.identifier_preparer.quote_identifier
    current = _columns(conn, "sandbox_orders")
    for name, kind in set_aside.items():
        if name not in current:
            context = {"name": quoted(name), "kind": kind}
            add = DDL("ALTER TABLE sandbox_orders ADD COLUMN %(name)s %(kind)s", context=context)
            conn.execute(add)

    # The orders placed since then were numbered from 1 again. Nothing refers to
    # an order by this number, so they move behind the older ones.
    highest = conn.execute(
        text(
            "SELECT (SELECT COALESCE(MAX(id), 0) FROM sandbox_orders_old)"
            " + (SELECT COALESCE(MAX(id), 0) FROM sandbox_orders)"
        )
    ).scalar()
    conn.execute(text("UPDATE sandbox_orders SET id = id + :highest"), {"highest": highest})

    # An order id carries its day and millisecond, so one found in both is one order.
    orders = table("sandbox_orders", *map(column, set_aside))
    missing = select(aside).where(aside.c.orderid.not_in(select(orders.c.orderid)))
    if _exists(conn, "sandbox_funds"):
        missing = missing.where(~_deleted_by_a_reset(aside))
    moved = conn.execute(insert(orders).from_select(list(set_aside), missing)).rowcount
    indexes = _index_statements(conn, "sandbox_orders_old")
    conn.execute(text("DROP TABLE sandbox_orders_old"))
    _create_indexes(conn, indexes)
    logger.info(f"Brought back {moved} orders an interrupted run had set aside")


def _deleted_by_a_reset(aside: TableClause):
    """Whether an order is from before its owner's last reset; both are timed in IST."""
    funds = table("sandbox_funds", *map(column, ("user_id", "reset_count", "last_reset_date")))
    return (
        exists()
        .where(
            funds.c.user_id == aside.c.user_id,
            funds.c.reset_count > 0,
            aside.c.order_timestamp < funds.c.last_reset_date,
        )
        .correlate(aside)
    )


def _cancel_what_was_working(conn, aside: TableClause) -> None:
    """Cancel the orders set aside while they were working, and free their margin."""
    values = {"order_status": "cancelled", "rejection_reason": SET_ASIDE_REASON}
    if "margin_blocked" in aside.c:
        values["margin_blocked"] = 0
    working = aside.c.order_status.in_(("open", "trigger pending"))
    conn.execute(update(aside).where(working).values(values))


def _work_left(conn) -> bool:
    """Whether an earlier run was interrupted, or the constraint is still the old one."""
    return _exists(conn, "sandbox_orders_old") or (
        _exists(conn, "sandbox_orders") and not _constraint_allows_trigger_pending(conn)
    )


def widen_order_status_constraint(conn):
    """Rebuild sandbox_orders with 'trigger pending' added to the CHECK constraint.

    One transaction: a run that is killed changes nothing, and the next one
    starts over. Idempotent: if the constraint already allows 'trigger pending'
    (e.g. a fresh install created via database/sandbox_db.py's up-to-date model,
    or this migration already ran), this is a no-op.
    """
    if not _work_left(conn):
        logger.info("sandbox_orders needs no change, skipping")
        return

    conn.execute(text("PRAGMA foreign_keys=OFF"))
    # sqlite3 opens a transaction only for INSERT, UPDATE and DELETE, so without
    # this each ALTER and CREATE is committed on its own.
    conn.execute(text("BEGIN IMMEDIATE"))
    finish_interrupted_move(conn)
    if _work_left(conn):
        _rebuild(conn)
    conn.commit()
    conn.execute(text("PRAGMA foreign_keys=ON"))


def _rebuild(conn) -> None:
    """Replace sandbox_orders with a copy whose constraint is widened, WITHOUT committing."""
    logger.info("Rebuilding sandbox_orders to widen the order_status CHECK constraint...")

    # Derive the replacement schema from the LIVE table rather than hardcoding it.
    #
    # A hardcoded column list silently drops any column the installation has that
    # this script does not know about, and the subsequent DROP TABLE makes that
    # loss unrecoverable. That covers deployment-specific columns added by forks or
    # operators, and -- more importantly for us -- any column a future release adds
    # to sandbox_orders via ALTER TABLE, since this migration would then be
    # rebuilding the table from a stale definition.
    #
    # Read both before the RENAME: SQLite rewrites the stored CREATE statements to
    # reference sandbox_orders_old once the table is renamed.
    old_ddl = conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='sandbox_orders'")
    ).scalar()
    old_indexes = _index_statements(conn, "sandbox_orders")

    new_ddl, replaced = re.subn(
        r"order_status\s+IN\s*\([^)]*\)",
        f"order_status IN ({NEW_ORDER_STATUS_VALUES})",
        old_ddl,
        flags=re.IGNORECASE,
    )
    if replaced != 1:
        logger.info(
            "Could not locate exactly one order_status CHECK constraint "
            f"(found {replaced}); leaving sandbox_orders untouched"
        )
        return

    conn.execute(text("ALTER TABLE sandbox_orders RENAME TO sandbox_orders_old"))
    conn.exec_driver_sql(new_ddl)
    conn.execute(text("INSERT INTO sandbox_orders SELECT * FROM sandbox_orders_old"))

    result = conn.execute(text("SELECT COUNT(*) FROM sandbox_orders_old"))
    old_count = result.scalar()
    result = conn.execute(text("SELECT COUNT(*) FROM sandbox_orders"))
    new_count = result.scalar()
    if old_count != new_count:
        raise RuntimeError(
            f"Row count mismatch after rebuild: sandbox_orders_old had {old_count}, "
            f"new sandbox_orders has {new_count} - aborting, not dropping old table"
        )
    logger.info(f"Copied {new_count} existing orders to the rebuilt table")

    # Dropping the old table drops its indexes with it.
    conn.execute(text("DROP TABLE sandbox_orders_old"))
    _create_indexes(conn, old_indexes)
    logger.info("sandbox_orders rebuilt with widened order_status CHECK constraint")


def upgrade():
    """Apply the migration"""
    try:
        logger.info(f"Starting migration: {MIGRATION_NAME} (v{MIGRATION_VERSION})")

        engine = get_sandbox_db_engine()

        with engine.connect() as conn:
            widen_order_status_constraint(conn)

        logger.info(f"Migration {MIGRATION_NAME} completed successfully")
        return True

    except Exception as e:
        logger.error(f"Migration failed: {e}")
        import traceback

        traceback.print_exc()
        return False


def status():
    """Check migration status"""
    try:
        logger.info(f"Checking status of migration: {MIGRATION_NAME}")

        engine = get_sandbox_db_engine()

        with engine.connect() as conn:
            if _exists(conn, "sandbox_orders_old"):
                logger.info("An interrupted run left orders in sandbox_orders_old")
                logger.info("   Migration needed")
                return False
            if _constraint_allows_trigger_pending(conn):
                logger.info("order_status CHECK constraint allows 'trigger pending'")
                return True
            logger.info("order_status CHECK constraint does NOT allow 'trigger pending'")
            logger.info("   Migration needed")
            return False

    except Exception as e:
        logger.error(f"Status check failed: {e}")
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=f"Migration: {MIGRATION_NAME} (v{MIGRATION_VERSION})",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--status", action="store_true", help="Check migration status")

    args = parser.parse_args()

    if args.status:
        success = status()
    else:
        success = upgrade()

    sys.exit(0 if success else 1)
