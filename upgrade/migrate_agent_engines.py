#!/usr/bin/env python3
"""
Migration: Agent engines (the Engines section of /agent/config)

Adds two tables:

- ``ag_engine``: one row per coding-agent CLI the operator has saved something
  for, such as a program path override or the chat switch. An engine with no
  row uses the automatic search, is off and is untested.
- ``ag_engine_session``: the engine a conversation runs on, written by its
  first engine turn, with the session id the engine resumes from.

What discovery finds (installed, version, sign-in) is kept in memory and asked
of the CLI again on every refresh, so nothing here is backfilled.

The DDL is read from the ORM metadata in database/agent_db.py through the
helpers of migrate_agent.py, which creates and repairs every agent table this
way, these two included. ``ag_engine_session`` references ``ag_conversation``,
which PostgreSQL needs to exist first, so a missing table they reference is
created with them. Arrival orders, all of which this survives:

1. Fresh install: creates the tables, and ``ag_conversation`` before them.
2. App started first: ``ensure_agent_tables_exists`` already created them.
3. migrate_agent.py ran first: it already created them.
4. Run twice: nothing to do the second time.

A column added to the model later is added in place when SQLite allows it, and
refused with a message otherwise, exactly as migrate_agent.py does.

Usage:
    cd upgrade
    uv run migrate_agent_engines.py           # Apply migration
    uv run migrate_agent_engines.py --status  # Check status without changing anything
"""

import argparse
import os
import sys

UPGRADE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, UPGRADE_DIR)

import migrate_agent
from sqlalchemy import MetaData, create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

ENGINE_TABLES = ("ag_engine", "ag_engine_session")
#: What reading the agent models raises on a half-finished install: importing
#: them needs every package and a valid API_KEY_PEPPER (RuntimeError), and
#: builds an engine from DATABASE_URL; the database itself may be unreadable.
MODEL_READ_ERRORS = (ImportError, RuntimeError, OSError, SQLAlchemyError)

#: ``(table, name, detail)`` rows, as ``migrate_agent.schema_drift`` reports them.
type DriftRows = list[tuple[str, str, str]]


def missing_tables(engine: Engine) -> list[str]:
    """The engine tables not in the database yet, in :data:`ENGINE_TABLES` order."""
    present = set(inspect(engine).get_table_names())
    return [table for table in ENGINE_TABLES if table not in present]


def tables_to_create(metadata: MetaData, absent: list[str], present: set[str]) -> list[str]:
    """``absent`` and every table they reference that is not in ``present``, parents first."""
    wanted: set[str] = set()
    pending = list(absent)
    while pending:
        name = pending.pop()
        if name in wanted or name in present:
            continue
        wanted.add(name)
        pending.extend(key.column.table.name for key in metadata.tables[name].foreign_keys)
    return [table.name for table in metadata.sorted_tables if table.name in wanted]


def _to_create(engine: Engine) -> list[str]:
    present = set(inspect(engine).get_table_names())
    absent = [table for table in ENGINE_TABLES if table not in present]
    return tables_to_create(migrate_agent.load_metadata(), absent, present)


def status(engine: Engine, db_url: str) -> bool:
    """Report what would change, without changing anything.

    Returns:
        True when the schema is already up to date, False when work is pending.
    """
    print("\nAgent engine table status")
    print("-" * 46)

    path = migrate_agent.sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        _report_no_database_file()
        return False

    try:
        absent = missing_tables(engine)
        to_create = _to_create(engine)
        columns, indexes, rebuilds = migrate_agent.schema_drift(engine, ENGINE_TABLES)
    except MODEL_READ_ERRORS as exc:
        print("-" * 46)
        print(f"Could not read the agent models: {type(exc).__name__}: {exc}")
        print("Nothing was changed. Fix the installation and run --status again.")
        return False

    for table in ENGINE_TABLES:
        print(f"  {table:<22} {'MISSING' if table in absent else 'present'}")
    print("-" * 46)

    if not to_create and not columns and not indexes and not rebuilds:
        print("Up to date. Nothing to do.")
        return True
    _report_pending(to_create, columns, indexes, rebuilds)
    return False


def _report_no_database_file() -> None:
    for table in ENGINE_TABLES:
        print(f"  {table:<22} MISSING")
    print("-" * 46)
    print("Database file does not exist yet. Not created: --status changes nothing.")
    print("Migration needed. Would create the engine tables and the tables they reference.")


def _report_pending(
    absent: list[str], columns: DriftRows, indexes: DriftRows, rebuilds: DriftRows
) -> None:
    if absent:
        print(f"Migration needed. Would create {len(absent)} table(s):")
        for table in absent:
            print(f"  {table}")
    if columns:
        print(f"Migration needed. Would add {len(columns)} column(s):")
        for table, name, _clause in columns:
            print(f"  {table}.{name}")
    if indexes:
        print(f"Migration needed. Would create {len(indexes)} index(es):")
        for table, name, _ddl in indexes:
            print(f"  {name} on {table}")
    if rebuilds:
        print(f"Cannot be applied in place ({len(rebuilds)}); the table needs rebuilding:")
        for table, what, reason in rebuilds:
            print(f"  {table}: {what} - {reason}")


def apply(engine: Engine) -> bool:
    """Create the engine tables that are missing and repair what has drifted.

    Returns:
        True on success, False when a table is still missing or the drift
        needs a rebuild.
    """
    try:
        metadata = migrate_agent.load_metadata()
        absent = _to_create(engine)
    except MODEL_READ_ERRORS as exc:
        print(f"  [FAIL] Could not read the agent models: {type(exc).__name__}: {exc}")
        return False

    if absent:
        try:
            metadata.create_all(
                bind=engine,
                tables=[metadata.tables[name] for name in absent],
                checkfirst=True,
            )
        except SQLAlchemyError as exc:
            print(f"  [FAIL] Could not create the agent engine tables: {exc}")
            return False
        still_missing = _to_create(engine)
        if still_missing:
            print(f"  [FAIL] These tables were not created: {', '.join(still_missing)}")
            return False
        for table in absent:
            print(f"  [OK] Created {table}")

    columns, indexes, rebuilds = migrate_agent.schema_drift(engine, ENGINE_TABLES)
    if rebuilds:
        print("  [FAIL] The models expect changes SQLite cannot apply in place:")
        for table, what, reason in rebuilds:
            print(f"         {table}: {what} - {reason}")
        print("         Rebuild the table in its own migration script and backfill from")
        print("         the rows themselves. See upgrade/migrate_sandbox_trigger_pending.py.")
        return False

    if not absent and not columns and not indexes:
        print("  Agent engine tables already present and current. Nothing to do.")
        return True

    return migrate_agent.apply_drift(engine, columns, indexes)


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 when the migration could not be applied.
    """
    parser = argparse.ArgumentParser(description="Agent engines schema migration")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Report what would change without changing anything",
    )
    args = parser.parse_args()

    db_url = migrate_agent.get_database_url()
    shown = db_url if not db_url.startswith("sqlite") else "sqlite://..."
    print("\nAgent Engines Migration")
    print("-" * 46)
    print(f"Database: {shown}")

    engine = create_engine(db_url, poolclass=NullPool)
    try:
        if args.status:
            status(engine, db_url)
            return 0

        print("\nApplying migration...")
        ok = apply(engine)
        print("-" * 46)
        if ok:
            print("Migration complete.")
            return 0
        print("Migration failed. See the messages above.")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
