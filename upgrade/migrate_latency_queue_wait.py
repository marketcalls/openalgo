#!/usr/bin/env python3
"""
Migration: Latency monitor, time spent waiting for the broker's request limit

Adds queue_wait_ms and broker_calls to order_latency. Existing records keep
every value they have and read as "not measured" in the new columns, because
the wait was not recorded when they were written.

The app adds the same columns at startup, so this script is not required: a
failure here never stops an upgrade.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_latency_queue_wait.py           # Apply migration
    uv run migrate_latency_queue_wait.py --status  # Check status without changing anything
"""

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
# A migration then waits as long for a write lock the running app holds as the
# app does, instead of the sqlite3 default of 5s.
import _pragmas  # noqa: F401,E402  registers the app's SQLite pragmas

SQLITE = "sqlite:///"


def database_url() -> str:
    """The latency database, with a relative SQLite path taken from the project root."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    url = os.getenv("LATENCY_DATABASE_URL", "sqlite:///db/latency.db")
    if not url.startswith(SQLITE):
        return url
    return SQLITE + os.path.join(PROJECT_ROOT, url.removeprefix(SQLITE))


def main() -> int:
    """Add the columns, or report them with --status. Returns the exit status."""
    parser = argparse.ArgumentParser(description="Add the latency monitor's queue wait columns")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    status_only = parser.parse_args().status

    url = database_url()
    if url.startswith(SQLITE) and not os.path.exists(url.removeprefix(SQLITE)):
        print("  [SKIP] No latency database yet. The app creates it on first start.")
        return 0

    # The model's module builds its engine from this at import.
    os.environ["LATENCY_DATABASE_URL"] = url
    from database.latency_db import add_missing_columns, latency_engine

    missing = add_missing_columns(latency_engine, dry_run=status_only)
    if not missing:
        print("  [SKIP] The latency columns already exist")
    else:
        print(f"  [{'TODO' if status_only else 'OK'}] {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
