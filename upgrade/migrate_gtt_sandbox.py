#!/usr/bin/env python
"""
Sandbox GTT Migration Script for OpenAlgo

Covers two schema changes that ship together with sandbox GTT support:

1. ``sandbox_gtt_legs.trigger_direction`` - which way the market must move for
   a leg to fire. Direction is a property of the trigger's role, not of the
   leg's action: ``triggerprice_sl`` sits below the last price and fires on a
   fall, ``triggerprice_tg`` sits above and fires on a rise. Existing legs are
   backfilled from their trigger price relative to the price recorded when the
   GTT was placed, rather than all defaulting to one direction - a target leg
   labelled "below" would fire on the wrong side.

2. ``sandbox_orders.gtt_leg_id`` plus a unique index - the durable link from a
   child order back to the GTT leg that placed it, written in the same INSERT
   as the order. Recovery reads this rather than a flag set in a later commit,
   so a process that dies between the two cannot re-arm a GTT that already
   fired. The index is unique so a replayed claim cannot create a second order.

Both are also applied automatically at startup, so an installation that
simply restarts is upgraded. This script exists so the change can be applied
and inspected on its own, the way the rest of the upgrade tooling works.

Every step is idempotent: running it twice changes nothing the second time.

The NFO and BFO close is not moved here: migrate_fo_close_dec_2026.py moves
every close OpenAlgo has seeded before, 15:30 included, to the current one.

Usage:
    cd upgrade
    uv run migrate_gtt_sandbox.py           # Apply migration
    uv run migrate_gtt_sandbox.py --status  # Check status without changing

Migration: 006
Created: 2026-08-04
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402
from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

load_dotenv()

SANDBOX_DATABASE_URL = os.getenv("SANDBOX_DATABASE_URL", "sqlite:///db/sandbox.db")


def _columns(conn, table):
    """Column names of ``table``, or an empty set when it does not exist."""
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


def _table_exists(conn, table):
    return bool(
        conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name=:t"),
            {"t": table},
        ).fetchone()
    )


def check_status():
    """Report what is already applied, without changing anything."""
    print("\nSandbox GTT migration status\n" + "=" * 44)
    applied = True

    sandbox = create_engine(SANDBOX_DATABASE_URL)
    with sandbox.connect() as conn:
        if not _table_exists(conn, "sandbox_gtt_legs"):
            print("  sandbox_gtt_legs      : table absent (created on first startup)")
        else:
            has = "trigger_direction" in _columns(conn, "sandbox_gtt_legs")
            print(f"  trigger_direction     : {'present' if has else 'MISSING'}")
            applied = applied and has

        if not _table_exists(conn, "sandbox_orders"):
            print("  sandbox_orders        : table absent (created on first startup)")
        else:
            has = "gtt_leg_id" in _columns(conn, "sandbox_orders")
            print(f"  gtt_leg_id            : {'present' if has else 'MISSING'}")
            applied = applied and has

    print("=" * 44)
    print("All changes applied." if applied else "Migration needed.")
    return applied


def migrate_sandbox_columns():
    """Add the two sandbox columns and backfill trigger_direction."""
    engine = create_engine(SANDBOX_DATABASE_URL)
    changed = False

    with engine.connect() as conn:
        if _table_exists(conn, "sandbox_gtt_legs"):
            if "trigger_direction" not in _columns(conn, "sandbox_gtt_legs"):
                conn.execute(
                    text(
                        "ALTER TABLE sandbox_gtt_legs ADD COLUMN trigger_direction "
                        "VARCHAR(5) NOT NULL DEFAULT 'below'"
                    )
                )
                # Backfilled from the data, not left at the column default: a
                # leg whose trigger sits above the price recorded when the GTT
                # was placed is a rise trigger, and calling it a fall trigger
                # would fire it on the wrong side.
                result = conn.execute(
                    text(
                        "UPDATE sandbox_gtt_legs SET trigger_direction = 'above' "
                        "WHERE gtt_id IN (SELECT gtt_id FROM sandbox_gtt) "
                        "AND trigger_price > ("
                        "  SELECT last_price FROM sandbox_gtt "
                        "  WHERE sandbox_gtt.gtt_id = sandbox_gtt_legs.gtt_id)"
                    )
                )
                conn.commit()
                changed = True
                print(
                    f"  Added trigger_direction; backfilled {result.rowcount} "
                    "leg(s) as rise triggers"
                )
            else:
                print("  trigger_direction already present")

        if _table_exists(conn, "sandbox_orders"):
            if "gtt_leg_id" not in _columns(conn, "sandbox_orders"):
                conn.execute(text("ALTER TABLE sandbox_orders ADD COLUMN gtt_leg_id INTEGER"))
                # SQLite cannot add a UNIQUE column by ALTER, so the constraint
                # is a partial index: every non-GTT order leaves this NULL and
                # many NULLs must remain allowed.
                conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_sandbox_orders_gtt_leg "
                        "ON sandbox_orders(gtt_leg_id) WHERE gtt_leg_id IS NOT NULL"
                    )
                )
                conn.commit()
                changed = True
                print("  Added gtt_leg_id and its unique index")
            else:
                print("  gtt_leg_id already present")

    return changed


def main():
    parser = argparse.ArgumentParser(description="Sandbox GTT migration")
    parser.add_argument(
        "--status", action="store_true", help="Report status without changing anything"
    )
    args = parser.parse_args()

    if args.status:
        return check_status()

    print("\nSandbox GTT migration\n" + "=" * 44)
    print(f"  Sandbox DB : {SANDBOX_DATABASE_URL}\n")

    try:
        changed = migrate_sandbox_columns()
    except Exception as e:
        print(f"\nMigration failed: {e}")
        return False

    print("=" * 44)
    print("Migration complete." if changed else "Nothing to do; already up to date.")
    return True


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
