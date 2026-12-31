#!/usr/bin/env python3
"""
Migration: bots run commands

Adds what a bot needs to run commands on this computer:

- ag_bot.commands_on: whether the bot may run commands. Every existing bot gets
  false, the same as a new one: commands are off until the trader turns them on.
- ag_bot.command_level: how its commands are approved once on ("ask", "auto",
  "full"). Existing bots get "ask", the level a bot starts at when the trader
  turns commands on; with commands off it decides nothing.
- ag_bot.command_folder: the folder its commands run in; null (its own folder
  in this user's data folder) for every existing bot.
- The same three columns on ag_builtin_bot, with the same values, for the
  built-in bot.
- ag_conversation.command_level: a chat's own level; null follows its bot for
  every existing chat.
- ag_command_rule: the commands the trader saved with "Always allow this
  command", and ag_command_run: the record of every command a bot ran.

Nothing existing is changed: the columns are added with the values above and
the tables are new, so there is no value to preserve and nothing to backfill.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_agent_commands.py           # Apply migration
    uv run migrate_agent_commands.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# The app's SQLite pragmas, so this waits for a write lock as the running app does.
import _pragmas  # noqa: E402,F401
from sqlalchemy import inspect, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

BOT_TABLE = "ag_bot"
BUILTIN_BOT_TABLE = "ag_builtin_bot"
CONVERSATION_TABLE = "ag_conversation"
NEW_TABLES = ("ag_command_rule", "ag_command_run")


@dataclass(frozen=True)
class ColumnPart:
    """One column this migration adds, and the DDL that adds it."""

    table: str
    name: str
    #: The column definition after its name, valid on SQLite and PostgreSQL.
    definition: str


COLUMNS = (
    *(
        part
        for table in (BOT_TABLE, BUILTIN_BOT_TABLE)
        for part in (
            ColumnPart(table, "commands_on", "BOOLEAN NOT NULL DEFAULT false"),
            ColumnPart(table, "command_level", "VARCHAR(8) NOT NULL DEFAULT 'ask'"),
            ColumnPart(table, "command_folder", "TEXT"),
        )
    ),
    ColumnPart(CONVERSATION_TABLE, "command_level", "VARCHAR(8)"),
)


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
    """What this migration would add, as ``table.column`` and table names.

    A column of a table the database does not have yet is not listed: the app
    creates that table whole, with the column, at its next start.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    missing: list[str] = []
    for part in COLUMNS:
        if part.table not in tables:
            continue
        names = {column["name"] for column in inspector.get_columns(part.table)}
        if part.name not in names:
            missing.append(f"{part.table}.{part.name}")
    missing.extend(table for table in NEW_TABLES if table not in tables)
    return missing


def apply(engine: Engine) -> list[str]:
    """Add every missing part; returns what was added."""
    missing = set(missing_parts(engine))
    added: list[str] = []
    with engine.begin() as connection:
        for part in COLUMNS:
            label = f"{part.table}.{part.name}"
            if label in missing:
                connection.execute(
                    text(f"ALTER TABLE {part.table} ADD COLUMN {part.name} {part.definition}")
                )
                added.append(label)
    tables = [table for table in NEW_TABLES if table in missing]
    if tables:
        from database.agent_db import Base

        Base.metadata.create_all(
            engine, tables=[Base.metadata.tables[name] for name in tables], checkfirst=True
        )
        added.extend(tables)
    return added


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Add what bots need to run commands")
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
            print("Bots run commands")
            print("-" * 62)
            for part in missing:
                print(f"  {part:<48} missing")
            print(f"Would add {len(missing)} part(s)." if missing else "Nothing to change.")
            return 0

        print("=" * 62)
        print("Migration: bots run commands")
        print("=" * 62)
        if not missing:
            print("  [SKIP] The columns and tables already exist")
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
        print(f"  [FAIL] Could not add the command parts: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
