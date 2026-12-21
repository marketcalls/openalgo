#!/usr/bin/env python3
"""Seed official BSE F&O (BFO) index freeze limits on existing installs.

Adds the official BFO index freeze quantity defaults when missing:

    Index    Exchange   Freeze qty
    SENSEX   BFO             1,000
    BANKEX   BFO               900

A fresh install seeds these alongside NFO's data/qtyfreeze.csv when the
qty_freeze table is empty. Existing installs already hold NFO rows so startup
seeding does not run again; this migration adds the missing BFO rows in place.

Any BFO row already configured by an admin on the Freeze Quantities page is
left untouched and reported. An empty or missing table is left alone so the
startup seed loads both data/qtyfreeze.csv and the BFO defaults.

Idempotent, and safe to re-run.

Usage:
    cd upgrade
    uv run migrate_qty_freeze_bfo_2026.py
    uv run migrate_qty_freeze_bfo_2026.py --status
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Register the app's SQLite pragmas on this process's engines (GitHub issue #1726).
import upgrade._pragmas  # noqa: F401 -- side-effect import registers SQLite pragmas

TABLE = "qty_freeze"
EXCHANGE = "BFO"


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    Args:
        db_url: The database URL.

    Returns:
        The URL with any relative SQLite path resolved against PROJECT_ROOT.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if not path or path == ":memory:" or os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path)


def get_database_url() -> str:
    """Return the configured SQLAlchemy database URL."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """Return the file path a sqlite:/// URL points at, or None for other backends."""
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def plan(engine: Engine) -> list[tuple[str, int | None, int, str]] | None:
    """Compute what this migration would do for each BFO index underlying.

    Args:
        engine: An engine bound to the target database.

    Returns:
        List of ``(symbol, current, default, action)`` tuples where ``action``
        is ``"insert"``, ``"current"`` or ``"custom"`` (admin-configured, left
        alone), or ``None`` when the table is missing or empty so startup
        seeding runs unobstructed.
    """
    if TABLE not in set(inspect(engine).get_table_names()):
        return None

    from database.qty_freeze_db import DEFAULT_BFO_FREEZE_QTY, QtyFreeze

    with Session(engine) as session:
        if session.query(QtyFreeze).count() == 0:
            return None
        rows = (
            session.query(QtyFreeze)
            .filter(
                QtyFreeze.exchange == EXCHANGE,
                QtyFreeze.symbol.in_(list(DEFAULT_BFO_FREEZE_QTY)),
            )
            .all()
        )
        current: dict[str, int] = {str(row.symbol): int(row.freeze_qty) for row in rows}

    steps: list[tuple[str, int | None, int, str]] = []
    for symbol, default_qty in DEFAULT_BFO_FREEZE_QTY.items():
        value = current.get(symbol)
        if value is None:
            action = "insert"
        elif value == default_qty:
            action = "current"
        else:
            action = "custom"
        steps.append((symbol, value, default_qty, action))
    return steps


def describe(step: tuple[str, int | None, int, str]) -> str:
    """Format one human-readable report line for a planned step."""
    symbol, value, default_qty, action = step
    shown = "absent" if value is None else str(value)
    if action == "insert":
        return f"  {symbol:<11} {shown:>7} -> {default_qty} (row added)"
    if action == "current":
        return f"  {symbol:<11} {shown:>7}    already at the default limit"
    return (
        f"  {symbol:<11} {shown:>7}    set by an admin, left alone (BFO default is {default_qty})"
    )


def status(engine: Engine | None) -> bool:
    """Report what would change without modifying the database."""
    print("BSE F&O (BFO) index freeze limits status")
    print("-" * 62)
    steps = plan(engine) if engine is not None else None
    if steps is None:
        print("No freeze quantities stored yet. The app seeds NFO and BFO")
        print("defaults on startup.")
        return True
    for step in steps:
        print(describe(step))
    pending = sum(1 for step in steps if step[3] == "insert")
    print(f"Would add {pending} row(s)." if pending else "Nothing to change.")
    return True


def apply(engine: Engine) -> bool:
    """Insert missing BFO index defaults without overwriting existing rows."""
    try:
        steps = plan(engine)
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not read freeze quantities: {type(exc).__name__}: {exc}")
        return False

    if steps is None:
        print("  No freeze quantities stored yet. The app seeds NFO and BFO")
        print("  defaults on startup.")
        return True

    reported: list[tuple[str, int | None, int, str]] = []
    try:
        from database.qty_freeze_db import QtyFreeze

        with Session(engine) as session:
            inserted = 0
            for symbol, value, default_qty, action in steps:
                if action != "insert":
                    reported.append((symbol, value, default_qty, action))
                    continue
                # Re-check inside the transaction so an admin row added since
                # plan() ran is never overwritten.
                exists = (
                    session.query(QtyFreeze)
                    .filter(QtyFreeze.exchange == EXCHANGE, QtyFreeze.symbol == symbol)
                    .first()
                )
                if exists is None:
                    session.add(QtyFreeze(exchange=EXCHANGE, symbol=symbol, freeze_qty=default_qty))
                    inserted += 1
                    reported.append((symbol, value, default_qty, "insert"))
                else:
                    existing_qty = int(exists.freeze_qty)
                    actual = "current" if existing_qty == default_qty else "custom"
                    reported.append((symbol, existing_qty, default_qty, actual))
            session.commit()
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not write BFO freeze quantities: {type(exc).__name__}: {exc}")
        return False

    for step in reported:
        print(describe(step))
    if inserted:
        print(f"  [OK] Added {inserted} row(s). Restart OpenAlgo to apply them.")
    else:
        print("  [OK] Nothing to change.")
    return True


def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(
        description="Seed official BSE F&O (BFO) index freeze limits (SENSEX, BANKEX)"
    )
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    # database.qty_freeze_db builds its own engine from DATABASE_URL at import;
    # unset, that import fails. Nothing is written through that engine.
    os.environ.setdefault("DATABASE_URL", db_url)
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        # Nothing to migrate, and connecting would create an empty file.
        return 0 if status(None) else 1

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        if args.status:
            return 0 if status(engine) else 1
        print("=" * 62)
        print("Migration: BSE F&O (BFO) index freeze limits (SENSEX, BANKEX)")
        print("=" * 62)
        ok = apply(engine)
        print("-" * 62)
        print("Migration complete." if ok else "Migration failed. See the messages above.")
        return 0 if ok else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
