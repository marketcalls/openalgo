#!/usr/bin/env python3
"""
Migration: approval levels for every tool

Adds the level a bot's and a chat's tools ask at:

- ag_bot.approval_level and ag_builtin_bot.approval_level: the level every tool
  but a command asks at ("ask", "auto", "full"). Every existing bot gets null,
  which reads as it worked before: everything but its commands asks, and its
  commands keep the level in command_level.
- ag_conversation.approval_level: a chat's own level; null for every existing
  chat, which follows its bot for everything but commands, as before.

Nothing existing is changed: the columns are added empty, so every bot, chat
and id stays as it was, and choosing a level later writes both columns.

The app adds them itself when it starts (``database/agent_start_db.py``), through
the same function, so either may run first.

This migration is idempotent: safe to run more than once.

Usage:
    cd upgrade
    uv run migrate_agent_approval_levels.py           # Apply migration
    uv run migrate_agent_approval_levels.py --status  # Check status without changing anything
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


def missing_parts(engine: Engine) -> list[str]:
    """What this migration would add, as ``table.column`` names."""
    from database.agent_start_db import missing_approval_levels

    return missing_approval_levels(engine)


def apply(engine: Engine) -> list[str]:
    """Add every missing column; returns what was added."""
    from database.agent_start_db import add_approval_levels

    return add_approval_levels(engine)


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Add approval levels for every tool")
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
        missing = missing_parts(engine)
        if args.status:
            print("Approval levels for every tool")
            print("-" * 62)
            for part in missing:
                print(f"  {part:<48} missing")
            print(f"Would add {len(missing)} part(s)." if missing else "Nothing to change.")
            return 0

        print("=" * 62)
        print("Migration: approval levels for every tool")
        print("=" * 62)
        if not missing:
            print("  [SKIP] The columns already exist")
            return 0
        added = apply(engine)
        left = missing_parts(engine)
        if left:
            print(f"  [FAIL] Could not add {', '.join(left)}")
            return 1
        for part in added:
            print(f"  [OK] Added {part}")
        print("-" * 62)
        print("Migration complete.")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not add the approval level columns: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
