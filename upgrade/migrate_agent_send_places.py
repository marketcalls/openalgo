#!/usr/bin/env python3
"""
Migration: where a saved "Also send to" Slack or Discord goes

A routine, a check-back or a watch that also sends to Slack or Discord now keeps
where it was chosen to reach the trader (``options.send_places``): ``direct``,
their direct message with the bot, or ``webhook``, the alert channel. Until this
release those two were always the alert channel's webhook, so each one saved
without a place is recorded as ``webhook`` and keeps going where it did, even
when the trader has paired that app here since.

The app does the same when it starts (``database/agent_start_db.py``), through
the same function, so either may run first. It is done once: a place found
missing later is reported, never filled in.

Only the missing place is added: nothing else in the options, and no other row,
is changed. What undo holds for a routine is given its place the same way.

This migration is idempotent: safe to run more than once.

Usage:
    cd upgrade
    uv run migrate_agent_send_places.py           # Apply migration
    uv run migrate_agent_send_places.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# The app's SQLite pragmas, so this waits for a write lock as the running app does.
import _pragmas  # noqa: E402,F401
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    The documented invocation runs from upgrade/, and DATABASE_URL is relative
    by default ("sqlite:///db/openalgo.db"). Left relative it would point at
    upgrade/db/openalgo.db, which SQLAlchemy creates empty on connect.

    Args:
        db_url: The database URL.

    Returns:
        The URL with any relative SQLite path made absolute.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if not path or path == ":memory:" or os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path)


def get_database_url() -> str:
    """The database this instance uses, from .env, with the project default."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend."""
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def apply(engine: Engine, *, dry_run: bool = False) -> dict[str, int]:
    """Record every missing place in one transaction: how many rows of each table changed."""
    from database.agent_start_db import settle_send_places

    return settle_send_places(engine, dry_run=dry_run)


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Record where Also send to Slack or Discord goes")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No database yet. The app creates these on first start.")
        return 0

    os.environ["DATABASE_URL"] = db_url
    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        print("Migration: where a saved Also send to Slack or Discord goes")
        changed = apply(engine, dry_run=args.status)
        if not changed:
            print("  [SKIP] Nothing to change.")
        for table, count in changed.items():
            print(f"  {'Would change' if args.status else '[OK] Changed'} {count} in {table}")
        if not args.status or not changed:
            from database.agent_start_db import unplaced_line, unplaced_sends

            if left := unplaced_sends(engine):
                print(f"  [WARN] {unplaced_line(left)}")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not record where they go: {type(exc).__name__}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
