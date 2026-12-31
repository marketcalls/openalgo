#!/usr/bin/env python3
"""Migration: the agent panel's chats on /trading become the OpenAlgo bot's chats.

The agent panel beside the chart now runs the built-in bot, and a chat opened
there is one of that bot's chats: stored with ``surface = 'chat'`` and marked
``opened_on = 'trading'``, so the Agent page lists it with a Trading tag and
continues it. This migration:

1. adds ``ag_conversation.opened_on`` (nullable ``VARCHAR(20)``) when it is
   missing;
2. moves every ``surface = 'chart'`` conversation to ``surface = 'chat'`` with
   ``opened_on = 'trading'``. Those chats already have ``bot_id`` null, the
   built-in bot.

Idempotent: a second run finds no chart conversation and changes nothing.
``--revert`` moves every chat opened on trading back to ``surface = 'chart'``,
which the previous release reads. The column stays: the previous release does
not map it and never reads it.

Usage:
    cd upgrade
    uv run migrate_agent_trading_chats.py            # Apply
    uv run migrate_agent_trading_chats.py --status   # Report, change nothing
    uv run migrate_agent_trading_chats.py --revert   # Undo the move
"""

from __future__ import annotations

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

# The app's SQLite pragmas, so this waits for a write lock as long as the app does.
import _pragmas  # noqa: E402, F401
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

TABLE = "ag_conversation"
COLUMN = "opened_on"
TRADING = "trading"

ADD_COLUMN = f"ALTER TABLE {TABLE} ADD COLUMN {COLUMN} VARCHAR(20)"
COUNT_CHART = f"SELECT COUNT(*) FROM {TABLE} WHERE surface = 'chart'"
COUNT_TRADING = f"SELECT COUNT(*) FROM {TABLE} WHERE {COLUMN} = :trading AND surface = 'chat'"
MOVE = f"UPDATE {TABLE} SET surface = 'chat', {COLUMN} = :trading WHERE surface = 'chart'"
REVERT = f"UPDATE {TABLE} SET surface = 'chart' WHERE {COLUMN} = :trading AND surface = 'chat'"


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative ``sqlite:///`` path absolute against the project root.

    Run from ``upgrade/``, a relative default would otherwise point at
    ``upgrade/db/openalgo.db``, which SQLAlchemy creates empty on connect.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path).replace("\\", "/")


def get_database_url() -> str:
    """``DATABASE_URL`` from the project's ``.env``, with the project default."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend."""
    prefix = "sqlite:///"
    return db_url[len(prefix) :] if db_url.startswith(prefix) else None


def has_table(engine: Engine) -> bool:
    """Whether the agent's conversation table exists yet."""
    return TABLE in set(inspect(engine).get_table_names())


def has_column(engine: Engine) -> bool:
    """Whether ``ag_conversation.opened_on`` exists."""
    return COLUMN in {column["name"] for column in inspect(engine).get_columns(TABLE)}


def counts(engine: Engine) -> tuple[int, int]:
    """``(chart conversations still to move, chats opened on trading)``."""
    with engine.connect() as connection:
        chart = int(connection.execute(text(COUNT_CHART)).scalar_one())
        trading = (
            int(connection.execute(text(COUNT_TRADING), {"trading": TRADING}).scalar_one())
            if has_column(engine)
            else 0
        )
    return chart, trading


def status(engine: Engine) -> bool:
    """Report what applying would change. Changes nothing.

    Returns:
        True when there is nothing to apply.
    """
    print("\nAgent trading chats status")
    print("-" * 46)
    if not has_table(engine):
        print(f"{TABLE} does not exist yet; the agent migration creates it with the column.")
        return True
    column = has_column(engine)
    chart, trading = counts(engine)
    print(f"  {TABLE}.{COLUMN:<12} {'present' if column else 'MISSING'}")
    print(f"  chart conversations to move  {chart}")
    print(f"  chats opened on trading      {trading}")
    print("-" * 46)
    if column and chart == 0:
        print("Up to date. Nothing to do.")
        return True
    print("Migration needed.")
    return False


def apply(engine: Engine) -> bool:
    """Add the column when missing, then move the chart conversations.

    Returns:
        True on success.
    """
    if not has_table(engine):
        print(f"  {TABLE} does not exist yet; the agent migration creates it. Nothing to do.")
        return True
    try:
        if not has_column(engine):
            with engine.begin() as connection:
                connection.execute(text(ADD_COLUMN))
            print(f"  [OK] Added column {TABLE}.{COLUMN}")
        with engine.begin() as connection:
            moved = connection.execute(text(MOVE), {"trading": TRADING}).rowcount
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not move the trading panel's chats: {type(exc).__name__}: {exc}")
        return False
    if moved:
        print(f"  [OK] Moved {moved} trading panel chat(s) to the OpenAlgo bot")
    else:
        print("  No trading panel chat to move. Nothing to do.")
    return True


def revert(engine: Engine) -> bool:
    """Move every chat opened on trading back to the chart surface.

    Returns:
        True on success.
    """
    if not has_table(engine) or not has_column(engine):
        print("  Nothing to revert: no chat was opened on trading.")
        return True
    try:
        with engine.begin() as connection:
            moved = connection.execute(text(REVERT), {"trading": TRADING}).rowcount
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not move the chats back: {type(exc).__name__}: {exc}")
        return False
    print(f"  [OK] Moved {moved} chat(s) back to the chart surface")
    return True


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 when the migration could not be applied.
    """
    parser = argparse.ArgumentParser(description="Agent trading panel chats migration")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true", help="Report, change nothing")
    group.add_argument("--revert", action="store_true", help="Move the chats back to chart")
    args = parser.parse_args()

    db_url = get_database_url()
    print("\nAgent Trading Chats Migration")
    print("-" * 46)
    print(f"Database: {db_url if not db_url.startswith('sqlite') else 'sqlite://...'}")
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("Database file does not exist yet. Nothing to do.")
        return 0

    engine = create_engine(db_url, poolclass=NullPool)
    try:
        if args.status:
            status(engine)
            return 0
        ok = revert(engine) if args.revert else apply(engine)
        print("-" * 46)
        print("Migration complete." if ok else "Migration failed. See the messages above.")
        return 0 if ok else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
