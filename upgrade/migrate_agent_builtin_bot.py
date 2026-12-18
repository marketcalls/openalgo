#!/usr/bin/env python3
"""
Migration: the built-in agent bot gets a row of its own, like every other bot

Before this release the built-in bot (the "OpenAlgo" bot every chat without a
bot of its own belongs to, and the one the /trading panel runs) kept only its
name, its skills and its "Automations on" switch, in three ag_setting rows.
Everything else was fixed in code: every toolkit and connector, the default
model, trading as the request and the operator's switch allow, never on paper,
and no look of its own.

This migration adds the ag_builtin_bot table, with the same fields as ag_bot
but archived and position, and writes its one row from that data:

- name, skills and Automations on from the three ag_setting rows, when set;
- every toolkit and connector, the default model and the model's own
  reasoning effort, May place orders on and Trade on paper off, so the bot
  runs exactly as it did;
- the look: green, the hexagon, the face cut out.

A row already there is never changed, except that a row with neither a colour
nor a shape gets the green hexagon. The three ag_setting rows are left as they
are; nothing reads them once the row exists.

The app's start makes the same row through the same function
(database.agent_db.settle_builtin_bot), so either may run first.

This migration is idempotent - safe to run multiple times. Nothing is deleted.

Usage:
    cd upgrade
    uv run migrate_agent_builtin_bot.py           # Apply migration
    uv run migrate_agent_builtin_bot.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402

TABLE = "ag_builtin_bot"
NEEDED_TABLE = "ag_setting"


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


def tables(engine: Engine) -> set[str]:
    """The tables the database has now.

    Returns:
        set[str]: Their names.
    """
    from sqlalchemy import inspect

    return set(inspect(engine).get_table_names())


def stored_row() -> dict[str, Any] | None:
    """The built-in bot's row as the app reads it, or None when there is none.

    Returns:
        dict | None: Its fields by name.
    """
    from database import agent_db

    row = agent_db.db_session.query(agent_db.AgBuiltinBot).filter_by(id=1).first()
    return agent_db.bot_to_dict(row) if row is not None else None


def describe(values: dict[str, Any]) -> str:
    """One line of what the row says.

    Returns:
        str: Name, look, skills, switches.
    """
    skills = ", ".join(values.get("skills") or []) or "none"
    automations = "on" if values.get("automations_on") else "off"
    trades = "may place orders" if values.get("may_trade") else "may not place orders"
    look = f"{values.get('color')} {values.get('shape') or 'candle'}"
    tools = _chosen(values.get("toolkits"), "every tool", "tools")
    connectors = _chosen(values.get("connectors"), "every connector", "connectors")
    model = values.get("model_id")
    runs_on = "the default model" if model is None else f"model {model}"
    return (
        f"name {values.get('name')!r}, look {look}, skills {skills}, automations "
        f"{automations}, {trades}, {tools}, {connectors}, {runs_on}"
    )


def _chosen(keys: list[str] | None, every: str, label: str) -> str:
    if keys is None:
        return every
    return f"{label} {', '.join(keys) or 'none'}"


def _has_look(row: dict[str, Any] | None) -> bool:
    return row is not None and (row.get("color") is not None or row.get("shape") is not None)


def _status(present: set[str], row: dict[str, Any] | None) -> int:
    """Say what a run would change, and change nothing.

    Returns:
        int: 0.
    """
    from database import agent_db

    if TABLE not in present:
        print(f"  Would add the {TABLE} table.")
    if row is None:
        values = agent_db.builtin_bot_values(agent_db.kept_builtin_settings())
        print(f"  Would add its row: {describe(values)}.")
    else:
        print("  Would give its row the green hexagon look.")
    return 0


def _apply(engine: Engine, present: set[str]) -> int:
    """Add the table and the row, or give a row with no look the green hexagon.

    Returns:
        int: 0 on success, 1 on failure.
    """
    from database import agent_db

    if TABLE not in present:
        agent_db.Base.metadata.tables[TABLE].create(bind=engine, checkfirst=True)
        print(f"  [OK] Added the {TABLE} table")
    done = agent_db.settle_builtin_bot()
    settled = stored_row()
    if settled is None:
        print("  [FAIL] The built-in bot's row is still missing")
        return 1
    if done == agent_db.BUILTIN_BOT_MADE:
        print(f"  [OK] Added its row: {describe(settled)}")
    elif done == agent_db.BUILTIN_BOT_LOOK_GIVEN:
        print(f"  [OK] Gave its row the green hexagon look: {describe(settled)}")
    else:
        print(f"  Already there: {describe(settled)}. Nothing to do.")
    print("-" * 62)
    print("Migration complete.")
    return 0


def main() -> int:
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(
        description="The built-in agent bot gets a row of its own, like every other bot"
    )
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
        print("Migration: the built-in agent bot gets a row of its own")
        print("=" * 62)
        present = tables(engine)
        if NEEDED_TABLE not in present:
            print(f"  [FAIL] Run migrate_agent.py first. Missing: {NEEDED_TABLE}")
            return 0 if args.status else 1
        row = stored_row() if TABLE in present else None
        if _has_look(row):
            print(f"  Already there: {describe(row or {})}. Nothing to do.")
            return 0
        return _status(present, row) if args.status else _apply(engine, present)
    except SQLAlchemyError as exc:
        print(f"  [FAIL] {type(exc).__name__}: {exc}")
        return 1
    finally:
        from database import agent_db

        agent_db.db_session.remove()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
