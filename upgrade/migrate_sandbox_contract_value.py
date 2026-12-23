#!/usr/bin/env python3
"""
Migration: Sandbox contract size

Adds contract_value to sandbox_positions and sandbox_trades: how much of a coin
one crypto contract is, as the broker listed it when the position was opened or
the trade made. A broker's list drops a contract once it has expired, and the
position settles after that.

The columns are empty for every existing row, and stay empty for an Indian
exchange, whose contract is 1. The app fills them for open crypto positions and
for crypto trades at the next start, from the contract list it still holds.

The app adds the columns at startup too, so an installation that only restarts
is upgraded as well. This migration is idempotent.

Usage:
    cd upgrade
    uv run migrate_sandbox_contract_value.py           # Apply migration
    uv run migrate_sandbox_contract_value.py --status  # Check status without changing anything
"""

import argparse
import os
import sys

UPGRADE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(UPGRADE_DIR), UPGRADE_DIR]
import _pragmas  # noqa: F401,E402  # The app's lock wait, on this process's engines
from migrate_sandbox_charges import get_database_url, sqlite_file  # noqa: E402
from sqlalchemy import inspect  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

COLUMN = "contract_value"


def main() -> int:
    """Entry point.

    Returns:
        The process exit code: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(
        description="Add the contract size to sandbox positions and trades"
    )
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No sandbox database yet. The app creates it on first start.")
        return 0

    # Importing the models builds the app's own engine from this, and a relative path would
    # point it at upgrade/db.
    os.environ["SANDBOX_DATABASE_URL"] = db_url
    from database.engine_factory import create_db_engine
    from database.sandbox_db import CONTRACT_VALUE_TABLES, add_contract_value_columns

    engine = create_db_engine(db_url)
    try:
        inspector = inspect(engine)
        missing = [
            table
            for table in CONTRACT_VALUE_TABLES
            if inspector.has_table(table)
            and all(column["name"] != COLUMN for column in inspector.get_columns(table))
        ]
        if not any(inspector.has_table(table) for table in CONTRACT_VALUE_TABLES):
            print("No sandbox tables yet. The app creates them on first start.")
            return 0
        print("Sandbox contract size")
        print("-" * 62)
        if not missing:
            print("  Up to date. Nothing to do.")
        elif args.status:
            print("\n".join(f"  Would add {table}.{COLUMN}." for table in missing))
        else:
            for table in add_contract_value_columns(engine):
                print(f"  [OK] Added {table}.{COLUMN}")
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not update the sandbox database: {type(exc).__name__}: {exc}")
        return 1
    else:
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
