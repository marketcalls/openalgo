#!/usr/bin/env python3
"""
Migration: agent skills turn on per bot, and start off

Run after migrate_agent.py, which adds the new columns (ag_bot.skills,
ag_skill.enabled) and the ag_uploaded_skill table from the models.

Before this release, the skills that ship with OpenAlgo (OpenScript and Flow)
were on for every bot. Now every skill is off for every bot until the trader
turns it on in that bot's Skills settings, on an upgrade as on a new install:
the new ag_bot.skills column starts empty, and the built-in bot has no skills
setting, so nothing needs writing to turn them off.

An install that was in use (it has a chat or a bot) gets one Inbox item asking
whether to turn OpenScript and Flow on for a bot. A new install gets none. The
decision is kept in the ag_setting row skills_offer, so the item is made at
most once, whether this script or the app's start runs first, and answering it
never brings it back. Learned skills stay on: the new ag_skill.enabled column
defaults to on.

This migration is idempotent - safe to run multiple times. Nothing is deleted.

Usage:
    cd upgrade
    uv run migrate_agent_skills_per_bot.py           # Apply migration
    uv run migrate_agent_skills_per_bot.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402

NEEDED_COLUMNS = {
    "ag_bot": ("skills",),
    "ag_skill": ("enabled",),
    "ag_setting": ("key",),
    "ag_inbox": ("state",),
}
MARKER = "skills_offer"


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    Args:
        db_url: The database URL.

    Returns:
        str: The URL with any relative SQLite path made absolute.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if not path or path == ":memory:" or os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path)


def get_database_url() -> str:
    """The database this instance uses.

    Returns:
        str: The SQLAlchemy URL.
    """
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend.

    Args:
        db_url: The database URL.

    Returns:
        str | None: The file path.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def missing_columns(engine: Engine) -> list[str]:
    """The columns this migration needs that migrate_agent.py has not added yet.

    Returns:
        list[str]: ``table.column`` for each one missing.
    """
    from sqlalchemy import inspect

    found = inspect(engine)
    tables = set(found.get_table_names())
    missing: list[str] = []
    for table, columns in NEEDED_COLUMNS.items():
        present = (
            {column["name"] for column in found.get_columns(table)} if table in tables else set()
        )
        missing.extend(f"{table}.{column}" for column in columns if column not in present)
    return missing


def decided(engine: Engine) -> str | None:
    """The marker's value: ``offered`` or ``fresh`` once decided, None before.

    Returns:
        str | None: The stored decision.
    """
    from sqlalchemy import text

    with engine.connect() as connection:
        return connection.execute(
            text("SELECT value FROM ag_setting WHERE key = :key"), {"key": MARKER}
        ).scalar()


def main() -> int:
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Agent skills turn on per bot, and start off")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No database yet. Nothing to migrate.")
        return 0

    os.environ["DATABASE_URL"] = db_url
    from sqlalchemy.exc import SQLAlchemyError

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        print("=" * 62)
        print("Migration: Agent skills turn on per bot, and start off")
        print("=" * 62)
        missing = missing_columns(engine)
        if missing:
            print(f"  [FAIL] Run migrate_agent.py first. Missing: {', '.join(missing)}")
            return 0 if args.status else 1
        before = decided(engine)
        if before is not None:
            print(f"  Already decided ({before}). Nothing to do.")
            return 0
        if args.status:
            print("  Would ask about skills once in the Inbox, if this install was in use.")
            return 0
        from services.agent.skills.offer import settle_install

        item = settle_install()
        if item is not None:
            print(f"  [OK] Asked once in the Inbox whether to turn skills on (item {item})")
        else:
            print(f"  [OK] Nothing to ask ({decided(engine) or 'not decided'})")
        print("-" * 62)
        print("Migration complete.")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
