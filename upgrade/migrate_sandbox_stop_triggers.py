#!/usr/bin/env python3
"""
Migration: Sandbox stop triggers

Adds sandbox_stop_triggers: one row for each resting stop-limit (SL) order
whose trigger was touched, with that trigger price and the time. The order is
a limit order from then on. Nothing in sandbox_orders changes.

The status "open" cannot say it, so what an open SL order already in the
database counts as depends on where the database comes from:

- From 2.0.4.4 or before: it is not recorded, and waits for its trigger. Those
  releases also used "open" for a stop that was never touched.
- From a build that already sent the untouched stops back to waiting (the
  setting open_stop_orders_requeued is present): it is recorded as touched.

Creating the table, recording the orders and removing that setting are one
transaction. The app does the same at every start, so whichever comes first
does it, and running it again changes nothing.

Usage:
    cd upgrade
    uv run migrate_sandbox_stop_triggers.py           # Apply migration
    uv run migrate_sandbox_stop_triggers.py --status  # Check status without changing anything
"""

import argparse
import os
import sys

UPGRADE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(UPGRADE_DIR), UPGRADE_DIR]
import _pragmas  # noqa: F401,E402  # The app's lock wait, on this process's engines
from migrate_sandbox_charges import get_database_url, sqlite_file  # noqa: E402
from sqlalchemy import Engine, func, inspect, select  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402


def pending(engine: Engine) -> list[str]:
    """What this migration would still change, in words; empty when it is done."""
    from database.sandbox_db import (
        STOPS_REQUEUED_KEY,
        SandboxConfig,
        SandboxOrders,
        SandboxStopTrigger,
    )

    inspector = inspect(engine)
    work = []
    if not inspector.has_table(SandboxStopTrigger.__tablename__):
        work.append(f"create {SandboxStopTrigger.__tablename__}")
    open_stops = select(func.count()).where(
        SandboxOrders.price_type == "SL", SandboxOrders.order_status == "open"
    )
    setting = select(SandboxConfig.id).where(SandboxConfig.config_key == STOPS_REQUEUED_KEY)
    with engine.connect() as conn:
        if conn.execute(setting).first():
            count = conn.execute(open_stops).scalar()
            work.append(f"record {count} open stop-limit order(s) as touched")
    return work


def migrate(engine: Engine) -> int:
    """Apply the migration, printing what it does.

    Returns:
        The process exit code: 0 on success, 1 on failure.
    """
    from database.sandbox_db import record_fired_stops

    work = pending(engine)
    recorded = record_fired_stops(engine)
    if not work:
        print("  [SKIP] Already done")
        return 0
    print(f"  [OK] sandbox_stop_triggers is ready, {recorded} open stop-limit order(s) recorded")
    if pending(engine):
        print("  [FAIL] The change did not reach the database")
        return 1
    return 0


def main() -> int:
    """Entry point.

    Returns:
        The process exit code: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Record which sandbox stops were touched")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No sandbox database yet. The app creates it on first start.")
        return 0

    from database.engine_factory import create_db_engine

    # Importing the models builds the app's own engine from this, and a relative path would
    # point it at upgrade/db.
    os.environ["SANDBOX_DATABASE_URL"] = db_url
    engine = create_db_engine(db_url)
    try:
        if not inspect(engine).has_table("sandbox_orders"):
            print("No sandbox tables yet. The app creates them on first start.")
            return 0
        print("Sandbox stop triggers")
        print("-" * 62)
        if not args.status:
            return migrate(engine)
        work = pending(engine)
        print(f"  Would {', and '.join(work)}." if work else "  Up to date. Nothing to do.")
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not update the sandbox database: {type(exc).__name__}: {exc}")
        return 1
    else:
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
