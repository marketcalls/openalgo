#!/usr/bin/env python3
"""
Migration: Live and Sandbox apart in the per-strategy position book

The strategy book (the Flow Strategy P&L node, an OpenScript deployment's
profit) kept one row per strategy and contract, whichever mode the orders were
sent in, so a strategy run in Sandbox and then Live answered one mixed figure.
Every row now carries its mode:

- strategy_order_tags, strategy_pending_fills and strategy_positions get a
  mode column;
- an order is unique per id and mode, and a leg per contract and mode;
- the rows already there get the mode every record of them points to
  (database/strategy_book_migration.py has the rule). One that cannot be
  decided is kept as "undecided" and counts in both modes, as it did before,
  until you say which one it was.

The tables also gain the columns that say what a close ended and on which day a
leg was last traded.

No row is removed and no id or figure changes. The app runs the same step when
it starts; this script reaches the installs that upgrade before restarting,
and it lists the undecided legs.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_strategy_book_modes.py           # Apply migration
    uv run migrate_strategy_book_modes.py --status  # Check status without changing anything

    # Say which mode a strategy's undecided legs belong to (stop OpenAlgo first)
    uv run migrate_strategy_book_modes.py --strategy "My strategy" --mode live
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402  (imported for its effect, after sys.path)


def is_missing_file(db_url: str) -> bool:
    """Whether a sqlite URL names a file that is not there yet."""
    path = db_url.removeprefix("sqlite:///")
    return path != db_url and path not in ("", ":memory:") and not Path(path).exists()


def install_databases() -> tuple[str, str]:
    """This install's main and sandbox database URLs.

    The working folder becomes the project root, where the app runs: the paths
    in .env are relative to it, and from upgrade/ they would name new, empty
    databases the app never opens.
    """
    from dotenv import load_dotenv

    os.chdir(PROJECT_ROOT)
    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return (
        os.environ.setdefault("DATABASE_URL", "sqlite:///db/openalgo.db"),
        os.environ.setdefault("SANDBOX_DATABASE_URL", "sqlite:///db/sandbox.db"),
    )


def undecided_rows(engine: Engine) -> list[tuple[str, str, float]]:
    """Strategy, contract and quantity of each undecided leg, the open ones first."""
    from sqlalchemy import inspect, select

    from database.strategy_book_db import UNDECIDED, StrategyPosition

    table = StrategyPosition.__table__
    if table.name not in inspect(engine).get_table_names():
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.strategy, table.c.symbol, table.c.quantity)
            .where(table.c.mode == UNDECIDED)
            .order_by(table.c.quantity == 0, table.c.strategy, table.c.symbol)
        )
        return [(row.strategy, row.symbol, float(row.quantity)) for row in rows]


def report_undecided(engine: Engine) -> None:
    rows = undecided_rows(engine)
    if not rows:
        return
    print(f"  {len(rows)} leg(s) could be Live or Sandbox and count in both, as before:")
    for strategy, symbol, quantity in rows:
        print(f"    {strategy}: {symbol}, {f'open {quantity:g}' if quantity else 'closed'}")
    print("  To say which one a strategy's legs belong to, stop OpenAlgo and run:")
    print('    uv run migrate_strategy_book_modes.py --strategy "NAME" --mode live|sandbox')


def show_status(engine: Engine) -> int:
    from database.strategy_book_migration import tables_without_mode

    waiting = [table.name for table in tables_without_mode(engine)]
    if waiting:
        print(f"  Migration needed. No mode yet in: {', '.join(waiting)}")
    else:
        print("  Up to date. Live and Sandbox are kept apart.")
        report_undecided(engine)
    return 0


def migrate(engine: Engine, sandbox_url: str) -> int:
    from database.engine_factory import create_db_engine
    from database.strategy_book_db import Base, add_missing_columns
    from database.strategy_book_migration import separate_modes

    Base.metadata.create_all(engine)
    add_missing_columns(engine)
    sandbox = None if is_missing_file(sandbox_url) else create_db_engine(sandbox_url)
    try:
        outcome = separate_modes(engine, sandbox)
    finally:
        if sandbox is not None:
            sandbox.dispose()
    if outcome is None:
        print("  [SKIP] Live and Sandbox are already kept apart")
    else:
        for name, counts in (("legs", outcome.legs), ("order tags", outcome.orders)):
            decided = ", ".join(f"{count} {mode}" for mode, count in sorted(counts.items()))
            print(f"  [OK] {name}: {decided or 'none'}")
    report_undecided(engine)
    return 0


def settle(strategy: str, mode: str) -> int:
    from database.strategy_book_db import LIVE, SANDBOX
    from database.strategy_book_undecided import settle_undecided

    settled = settle_undecided(strategy, LIVE if mode == "live" else SANDBOX, user_id=None)
    if not settled:
        print(f'  [FAIL] No undecided legs under the name "{strategy}"')
        return 1
    print(f"  [OK] {settled} leg(s) of {strategy} now count as {mode.title()}")
    return 0


def main() -> int:
    """Entry point: 0 on success, 1 on failure."""
    parser = argparse.ArgumentParser(description="Keep Live and Sandbox apart in the strategy book")
    parser.add_argument("--status", action="store_true", help="Report without changing anything")
    parser.add_argument("--strategy", help="A strategy whose undecided legs you want to settle")
    parser.add_argument("--mode", choices=("live", "sandbox"), help="The mode those legs were in")
    args = parser.parse_args()
    if bool(args.strategy) != bool(args.mode):
        parser.error("--strategy and --mode are given together")

    db_url, sandbox_url = install_databases()
    if is_missing_file(db_url):
        print("No database yet. The app creates it on first start.")
        return 0

    from sqlalchemy.exc import SQLAlchemyError

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    print("Migration: Live and Sandbox apart in the strategy book")
    try:
        if args.status:
            return show_status(engine)
        done = migrate(engine, sandbox_url)
        return settle(args.strategy, args.mode) if args.strategy else done
    except (SQLAlchemyError, RuntimeError) as exc:
        print(f"  [FAIL] Could not update the strategy book: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
