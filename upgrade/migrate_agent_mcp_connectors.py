#!/usr/bin/env python3
"""
Migration: MCP connectors (the Connectors section of /agent/config)

Adds ``ag_mcp_server``, one row per MCP connector the agent may reach, and the
rows themselves (``ag_secret`` too, where a connector's keys are saved, when
migrate_agent.py has not created it yet):

- one row per server of every connector module under ``mcp_connectors/``.
  NSE's two servers (``nse_bhavcopy`` and ``nse_cm_market``) are added as
  ``builtin`` and switched on; any other module's servers are added as
  ``module`` and switched off;
- nothing for custom connectors, which the trader adds from the page.

It also writes the per-tool permissions (allow, ask first or blocked) of every
row saved before they existed, from the row's trusted tools: a ticked tool is
allowed and the other tools its last test listed ask first; with nothing
ticked every tool takes the default, allow. A converted row is never converted
again, so a second run changes nothing.

A column the table gained in a later release is added to a table made before
it, without a default and without touching a row: ``show_views``, the switch
"Show its views in chat", is empty in every existing row, which reads as on.

A row is only ever added, never reset: a trader who switched NSE off keeps it
off. A row whose module (or server) has been removed from the release is
deleted together with its saved key. A module that is still present but fails
validation keeps its row and key.

The DDL is read from the ORM metadata in database/agent_db.py through the
helpers of migrate_agent.py, and the rows are added by the same function the
app runs at start (``services.agent.mcp.store.seed_connector_rows``), so these
arrival orders all end with the same rows:

1. Fresh install: creates the table and adds the rows.
2. App started first: ``ensure_agent_tables_exists`` already did both.
3. migrate_agent.py ran first: it created the table; this adds the rows.
4. Run twice: nothing to do the second time.

Usage:
    cd upgrade
    uv run migrate_agent_mcp_connectors.py           # Apply migration
    uv run migrate_agent_mcp_connectors.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

UPGRADE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, UPGRADE_DIR)

import migrate_agent
from sqlalchemy import MetaData, Row, create_engine, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

if TYPE_CHECKING:
    from services.agent.mcp.modules import ConnectorModule
    from services.agent.mcp.store import SeedReport

CONNECTOR_TABLES = ("ag_secret", "ag_mcp_server")

#: What reading the models, the modules or the database raises on a broken or
#: half-finished install: a missing package, ``database.auth_db`` refusing to
#: load without ``API_KEY_PEPPER``, an unreadable folder, or the database itself.
_INSTALL_ERRORS = (ImportError, RuntimeError, OSError, SQLAlchemyError)


class _Pending(NamedTuple):
    """What a run would change: tables, schema drift and connector rows."""

    absent: list[str]
    columns: list[Any]
    indexes: list[Any]
    rebuilds: list[Any]
    to_add: list[dict[str, Any]]
    to_remove: list[str]
    to_convert: list[str]

    def nothing(self) -> bool:
        """True when the table and the rows are already current."""
        return not any(self)


def missing_tables(engine: Engine) -> list[str]:
    """The connector tables not in the database yet."""
    present = set(inspect(engine).get_table_names())
    return [table for table in CONNECTOR_TABLES if table not in present]


def _modules() -> tuple[ConnectorModule, ...]:
    from services.agent.mcp.modules import load_modules

    return load_modules()


def _existing_rows(engine: Engine) -> Sequence[Row[Any]]:
    table = migrate_agent.load_metadata().tables["ag_mcp_server"]
    with engine.connect() as connection:
        return connection.execute(select(table.c.key, table.c.source, table.c.module_slug)).all()


def _pending(engine: Engine, modules: Sequence[ConnectorModule] | None) -> _Pending:
    from services.agent.mcp.store import legacy_permission_keys, plan_seed

    found = _modules() if modules is None else modules
    absent = missing_tables(engine)
    columns, indexes, rebuilds = (
        ([], [], []) if absent else migrate_agent.schema_drift(engine, CONNECTOR_TABLES)
    )
    existing = [] if absent else _existing_rows(engine)
    to_add, to_remove = plan_seed(existing, found)
    to_convert = [] if absent else legacy_permission_keys(engine)
    return _Pending(absent, columns, indexes, rebuilds, to_add, to_remove, to_convert)


def _print_schema_work(pending: _Pending) -> None:
    if pending.absent:
        print(f"Migration needed. Would create {len(pending.absent)} table(s):")
        for table in pending.absent:
            print(f"  {table}")
    if pending.columns:
        print(f"Migration needed. Would add {len(pending.columns)} column(s):")
        for table, name, _clause in pending.columns:
            print(f"  {table}.{name}")
    if pending.indexes:
        print(f"Migration needed. Would create {len(pending.indexes)} index(es):")
        for table, name, _ddl in pending.indexes:
            print(f"  {name} on {table}")
    if pending.rebuilds:
        print(f"Cannot be applied in place ({len(pending.rebuilds)}); the table needs rebuilding:")
        for table, what, reason in pending.rebuilds:
            print(f"  {table}: {what} - {reason}")


def _print_row_work(pending: _Pending) -> None:
    if pending.to_add:
        print(f"Would add {len(pending.to_add)} connector row(s):")
        for row in pending.to_add:
            state = "on" if row["enabled"] else "off"
            print(f"  {row['key']} ({row['source']}, {state})")
    if pending.to_remove:
        print(f"Would remove {len(pending.to_remove)} row(s) of removed modules, with their keys:")
        for key in pending.to_remove:
            print(f"  {key}")
    if pending.to_convert:
        print(
            f"Would write the per-tool permissions of {len(pending.to_convert)} connector(s) "
            "from their trusted tools:"
        )
        for key in pending.to_convert:
            print(f"  {key}")


def status(engine: Engine, db_url: str, modules: Sequence[ConnectorModule] | None = None) -> bool:
    """Report what would change, without changing anything.

    Returns:
        True when the schema and the rows are up to date, False when work is
        pending.
    """
    print("\nMCP connector table status")
    print("-" * 46)

    path = migrate_agent.sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        for table in CONNECTOR_TABLES:
            print(f"  {table:<22} MISSING")
        print("-" * 46)
        print("Database file does not exist yet. Not created: --status changes nothing.")
        print(f"Migration needed. Would create {len(CONNECTOR_TABLES)} table(s) and add its rows.")
        return False

    try:
        pending = _pending(engine, modules)
    except _INSTALL_ERRORS as exc:
        print("-" * 46)
        print(f"Could not read the agent models or modules: {type(exc).__name__}: {exc}")
        print("Nothing was changed. Fix the installation and run --status again.")
        return False

    for table in CONNECTOR_TABLES:
        print(f"  {table:<22} {'MISSING' if table in pending.absent else 'present'}")
    print("-" * 46)

    if pending.nothing():
        print("Up to date. Nothing to do.")
        return True
    _print_schema_work(pending)
    _print_row_work(pending)
    return False


def _create_tables(engine: Engine, metadata: MetaData, absent: list[str]) -> bool:
    try:
        metadata.create_all(
            bind=engine,
            tables=[metadata.tables[name] for name in absent],
            checkfirst=True,
        )
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not create the connector tables: {exc}")
        return False
    still_missing = missing_tables(engine)
    if still_missing:
        print(f"  [FAIL] These tables were not created: {', '.join(still_missing)}")
        return False
    for table in absent:
        print(f"  [OK] Created {table}")
    return True


def _print_rebuild_needed(rebuilds: list[Any]) -> None:
    print("  [FAIL] The models expect changes SQLite cannot apply in place:")
    for table, what, reason in rebuilds:
        print(f"         {table}: {what} - {reason}")
    print("         Rebuild the table in its own migration script and backfill from")
    print("         the rows themselves. See upgrade/migrate_sandbox_trigger_pending.py.")


def _seed_rows(engine: Engine, modules: Sequence[ConnectorModule] | None) -> SeedReport | None:
    try:
        from services.agent.mcp.store import seed_connector_rows

        return seed_connector_rows(engine, _modules() if modules is None else modules)
    except _INSTALL_ERRORS as exc:
        print(f"  [FAIL] Could not add the connector rows: {type(exc).__name__}: {exc}")
        return None


def apply(engine: Engine, modules: Sequence[ConnectorModule] | None = None) -> bool:
    """Create the table if missing, repair drift, then add the connector rows.

    Returns:
        True on success, False when the table is still missing, the drift
        needs a rebuild, or the rows or their per-tool permissions could not
        be written.
    """
    try:
        metadata = migrate_agent.load_metadata()
        absent = missing_tables(engine)
    except _INSTALL_ERRORS as exc:
        print(f"  [FAIL] Could not read the agent models: {type(exc).__name__}: {exc}")
        return False

    if absent and not _create_tables(engine, metadata, absent):
        return False

    columns, indexes, rebuilds = migrate_agent.schema_drift(engine, CONNECTOR_TABLES)
    if rebuilds:
        _print_rebuild_needed(rebuilds)
        return False
    if (columns or indexes) and not migrate_agent.apply_drift(engine, columns, indexes):
        return False

    report = _seed_rows(engine, modules)
    if report is None:
        return False
    for key in report.added:
        print(f"  [OK] Added connector {key}")
    for key in report.removed:
        print(f"  [OK] Removed connector {key}, whose module is gone, and its saved key")
    for key in report.converted:
        print(f"  [OK] Wrote the per-tool permissions of connector {key} from its trusted tools")
    if report.unconverted:
        print("  [FAIL] Could not write the per-tool permissions of the saved connectors")
        return False
    if not (absent or columns or indexes or report.added or report.removed or report.converted):
        print("  MCP connector table and rows already present and current. Nothing to do.")
    return True


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 when the migration could not be applied.
    """
    parser = argparse.ArgumentParser(description="MCP connectors schema migration")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Report what would change without changing anything",
    )
    args = parser.parse_args()

    db_url = migrate_agent.get_database_url()
    shown = db_url if not db_url.startswith("sqlite") else "sqlite://..."
    print("\nMCP Connectors Migration")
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
