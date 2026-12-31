#!/usr/bin/env python3
"""
Migration: Chart sync

Adds what the chart setup store needs to the main database:

- chart_sync_state: one row per user with what the web's /trading last saved
  for devices to read: the on-screen chart grid, the interval favourites, the
  custom indicator ids, a revision and a store id.
- chart_sync_drawings: one row per drawings document, by context (the preset
  grid or a named workspace), chart pane and instrument.
- The columns added since the tables were first built (custom_ids,
  custom_ids_sha, scrub_version, contexts_pruned), to tables an earlier build
  created. A row written before scrub_version existed records rule 1, so its
  secrets are checked again with the current rule before a device reads it.
- ix_chart_sync_drawings_user_changed (eviction and pruning) and
  ix_chart_sync_drawings_user_empty_bytes (the stored drawings total).

They are new tables, so there is nothing to backfill and no existing value to
preserve: each browser uploads what it already holds the next time /trading
opens. The app also creates every part at startup, so this script is not
required: a failure here never stops an upgrade or a Docker start, and chart
sync answers "Restart OpenAlgo to finish its update" until the parts exist.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_chart_sync.py           # Apply migration
    uv run migrate_chart_sync.py --status  # Check status without changing anything
"""

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402


def resolve_sqlite_path(db_url):
    """Make a relative sqlite:/// path absolute against the project root.

    The documented invocation runs from upgrade/, and DATABASE_URL is relative
    by default ("sqlite:///db/openalgo.db"). Left relative it would point at
    upgrade/db/openalgo.db, which SQLAlchemy creates empty on connect, and the
    migration would report success against a database the app never opens.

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


def get_database_url():
    """The database this instance uses.

    Returns:
        str: The SQLAlchemy URL.
    """
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url):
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


def main():
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Add the chart sync tables")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        # Connecting would create an empty file; the app creates the tables on
        # its first start.
        print("No database yet. The app creates these tables on first start.")
        return 0

    # The database modules build their engines from DATABASE_URL at import.
    os.environ["DATABASE_URL"] = db_url
    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        # The schema has one source: the module the app itself uses.
        from database.chart_sync_db import ensure_schema, schema_parts

        missing = schema_parts(engine)
        if args.status:
            print("Chart sync tables")
            print("-" * 62)
            for name, absent in missing.items():
                print(f"  {name:<48} {'missing' if absent else 'present'}")
            count = sum(missing.values())
            print(f"Would create {count} part(s)." if count else "Nothing to change.")
            return 0

        print("=" * 62)
        print("Migration: Chart sync")
        print("=" * 62)
        if not any(missing.values()):
            print("  [SKIP] The tables, their columns and their indexes already exist")
            return 0

        created = ensure_schema(engine)

        still_missing = [name for name, absent in schema_parts(engine).items() if absent]
        if still_missing:
            print(f"  [FAIL] Could not create {', '.join(still_missing)}")
            return 1
        for name in created:
            print(f"  [OK] Created {name}")
        print("-" * 62)
        print("Migration complete.")
        return 0
    except Exception as exc:
        print(f"  [FAIL] Could not create the chart sync tables: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
