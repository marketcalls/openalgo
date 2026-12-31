#!/usr/bin/env python3
"""
Migration: Short-option margin replaces option_sell_leverage

Sandbox used to block a short option's premium because every margin was
traded value / leverage and option_sell_leverage defaulted to 1. It now blocks
SPAN-style margin on the underlying notional, configured by
``option_sell_margin_percent`` (default 11.5).

This migration inserts ``option_sell_margin_percent`` when it is missing and
removes the retired ``option_sell_leverage`` row once the replacement exists.
A percentage the trader has already saved is never overwritten.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_sandbox_option_margin.py           # Apply migration
    uv run migrate_sandbox_option_margin.py --status  # Check status without changing anything
"""

import argparse
import os
import sys
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
import _pragmas  # noqa: F401,E402

from sandbox.margins import (  # noqa: E402
    DEFAULT_OPTION_SELL_MARGIN_PERCENT,
    OPTION_SELL_MARGIN_PERCENT_DESCRIPTION,
    OPTION_SELL_MARGIN_PERCENT_KEY,
)

LEGACY_CONFIG_KEY = "option_sell_leverage"
CONFIG_TABLE = "sandbox_config"


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root."""
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if not path or path == ":memory:" or os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path)


def get_database_url() -> str:
    """The sandbox database this instance uses."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("SANDBOX_DATABASE_URL", "sqlite:///db/sandbox.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend."""
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def planned_changes(engine: Any) -> dict[str, bool] | None:
    """What the migration would do, without changing anything.

    Returns:
        dict with ``insert`` (bool), ``delete`` (bool), or None when the
        sandbox_config table does not exist yet (the app seeds it on first start).
    """
    from sqlalchemy import inspect, text

    if CONFIG_TABLE not in set(inspect(engine).get_table_names()):
        return None
    with engine.connect() as conn:
        keys = {row[0] for row in conn.execute(text(f"SELECT config_key FROM {CONFIG_TABLE}"))}
    replace = LEGACY_CONFIG_KEY in keys
    return {
        "insert": OPTION_SELL_MARGIN_PERCENT_KEY not in keys,
        "delete": replace,
    }


def apply_changes(engine: Any, plan: dict[str, bool]) -> None:
    """Insert the replacement first, then remove the retired key in one transaction."""
    from sqlalchemy import text

    with engine.begin() as conn:
        if plan["insert"]:
            conn.execute(
                text(
                    f"INSERT INTO {CONFIG_TABLE} "
                    "(config_key, config_value, description, updated_at) "
                    "VALUES (:config_key, :config_value, :description, CURRENT_TIMESTAMP)"
                ),
                {
                    "config_key": OPTION_SELL_MARGIN_PERCENT_KEY,
                    "config_value": DEFAULT_OPTION_SELL_MARGIN_PERCENT,
                    "description": OPTION_SELL_MARGIN_PERCENT_DESCRIPTION,
                },
            )
        if plan["delete"]:
            conn.execute(
                text(f"DELETE FROM {CONFIG_TABLE} WHERE config_key = :config_key"),
                {"config_key": LEGACY_CONFIG_KEY},
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replace option_sell_leverage with notional short-option margin"
    )
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No sandbox database yet. The app creates it on first start.")
        return 0

    from sqlalchemy.exc import SQLAlchemyError

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        plan = planned_changes(engine)
        if plan is None:
            print("No sandbox_config table yet. The app creates it on first start.")
            return 0

        if args.status:
            print("Sandbox short-option margin")
            print("-" * 62)
            print(
                f"  {OPTION_SELL_MARGIN_PERCENT_KEY:<30} "
                + (
                    f"add default {DEFAULT_OPTION_SELL_MARGIN_PERCENT}"
                    if plan["insert"]
                    else "up to date"
                )
            )
            print(f"  {LEGACY_CONFIG_KEY:<30} " + ("remove" if plan["delete"] else "up to date"))
            if not plan["insert"] and not plan["delete"]:
                print("Nothing to change.")
            return 0

        print("=" * 62)
        print("Migration: Sandbox short-option margin")
        print("=" * 62)
        if not plan["insert"] and not plan["delete"]:
            print("  [SKIP] The setting is already replaced or absent")
            return 0

        apply_changes(engine, plan)
        if plan["insert"]:
            print(
                f"  [OK] {CONFIG_TABLE}: added {OPTION_SELL_MARGIN_PERCENT_KEY} "
                f"= {DEFAULT_OPTION_SELL_MARGIN_PERCENT}"
            )
        if plan["delete"]:
            print(f"  [OK] {CONFIG_TABLE}: removed {LEGACY_CONFIG_KEY}")
        print("-" * 62)
        print("Migration complete. Short options use notional margin from the next order.")
        return 0
    except (SQLAlchemyError, OSError, ValueError) as exc:
        print(f"  [FAIL] Could not update the sandbox database: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
