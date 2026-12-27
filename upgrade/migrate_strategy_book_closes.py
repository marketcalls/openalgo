#!/usr/bin/env python3
"""
Migration: a strategy's leg ends when its position is closed

Close on the Positions page, and the sandbox's own square-off, close a position
without an order from the strategy that opened it. The strategy book now
remembers such an order and ends the legs in that contract when it has filled:

- strategy_order_tags gets closes_position and action;
- strategy_pending_fills gets completes_order.

Delivery shares are holdings from the next session on. To tell them from what a
strategy trades that day, strategy_positions and strategy_carried_legs get
session_start_quantity.

Every column has a default or takes NULL, no row changes, and an older version
can still write to the tables. The app runs the same step when it starts; this
script reaches the installs that upgrade before restarting.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_strategy_book_closes.py           # Apply migration
    uv run migrate_strategy_book_closes.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import sys

from migrate_strategy_book_modes import install_databases, is_missing_file
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


def migrate(engine: Engine, *, status: bool) -> None:
    from database.strategy_book_db import add_missing_columns

    added = ", ".join(add_missing_columns(engine, dry_run=status))
    if status:
        print(f"  Migration needed: {added}" if added else "  Up to date.")
    else:
        print(f"  [OK] Added {added}" if added else "  [SKIP] Already up to date")


def main() -> int:
    """Entry point: 0 on success, 1 on failure."""
    parser = argparse.ArgumentParser(description="End a strategy's leg when its position closes")
    parser.add_argument("--status", action="store_true", help="Report without changing anything")
    args = parser.parse_args()

    db_url, _sandbox_url = install_databases()
    if is_missing_file(db_url):
        print("No database yet. The app creates it on first start.")
        return 0

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    print("Migration: a strategy's leg ends when its position is closed")
    try:
        migrate(engine, status=args.status)
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not update the strategy book: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
