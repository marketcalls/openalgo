#!/usr/bin/env python3
"""Move the NFO and BFO close to 15:45, the session in force from 7 December 2026.

SEBI's circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026,
NSE circular NSE/FAOP/77356 (6 November 2026) and BSE notice 20261125-25
(25 November 2026) change the equity derivatives close from Monday
7 December 2026:

    Contract                                   Until 4 Dec 2026   From 7 Dec 2026
    Index futures and options, not expiring    15:40              15:45
    Stock futures and options, expiry day too  15:40              15:45
    Index futures and options on expiry day    15:40              15:30

The first two are the exchange close this script stores. The third depends on
the contract, so the app applies it to each contract on its expiry day and it
needs nothing stored.

A new install is seeded with 15:45. An existing install keeps the close it was
seeded with, because the seed loads only into an empty table, so this script
moves a row that still holds a close OpenAlgo seeded before: 15:40, or 15:30,
the close until the Closing Auction Session of 3 August 2026. It replaces the
15:30 to 15:40 step migrate_gtt_sandbox.py used to carry. A close an admin set
to anything else on the Market Timings page is left alone and reported.

The app makes the same change at startup (database.market_calendar_db.
migrate_fo_close_dec_2026), so restarting OpenAlgo alone is enough; this script
is for installs upgraded with migrate_all.py and for checking with --status.

Idempotent, and safe to re-run.

Usage:
    cd upgrade
    uv run migrate_fo_close_dec_2026.py
    uv run migrate_fo_close_dec_2026.py --status
"""

import argparse
import os
import sys
from types import ModuleType

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402

ACTIONS = {
    "update": "{exchange:<4} {stored} -> {close}",
    "current": "{exchange:<4} {stored}, already set",
    "custom": "{exchange:<4} {stored}, set by an admin, left alone (the exchange close is {close})",
}


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    The documented invocation runs from upgrade/, and DATABASE_URL is relative
    by default ("sqlite:///db/openalgo.db"). Left relative it would point at
    upgrade/db/openalgo.db, which SQLAlchemy creates empty on connect, and the
    migration would report success against a database the app never opens.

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
    """The database this instance uses.

    Returns:
        The SQLAlchemy URL.
    """
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend.

    Args:
        db_url: The database URL.

    Returns:
        The file path.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def _clock(offset_ms: int | None) -> str:
    """An offset from midnight in milliseconds as HH:MM, or "no close"."""
    if offset_ms is None:
        return "no close"
    return f"{offset_ms // 3600000:02d}:{offset_ms % 3600000 // 60000:02d}"


def report(calendar: ModuleType, steps: list[tuple[str, str]] | None) -> None:
    """Print the plan, one line per exchange.

    Args:
        calendar: The database.market_calendar_db module.
        steps: The plan, or None when no F&O timing is stored.
    """
    if steps is None:
        print("  No NFO or BFO timing is stored; the app uses its 15:45 default.")
        return
    stored = {
        row.exchange_code: row.end_offset
        for row in calendar.MarketTiming.query.filter(
            calendar.MarketTiming.exchange_code.in_(calendar.FO_CLOSE_EXCHANGES)
        )
    }
    for exchange, action in steps:
        line = ACTIONS[action].format(
            exchange=exchange,
            stored=_clock(stored.get(exchange)),
            close=_clock(calendar.FO_CLOSE),
        )
        print(f"  {line}")


def timings_stored(calendar: ModuleType) -> bool:
    """Whether the market timings table exists yet.

    Args:
        calendar: The database.market_calendar_db module.

    Returns:
        False on an install the app has not started since the table was
        added; the app creates it and seeds 15:45 on its next start.
    """
    from sqlalchemy import inspect

    return calendar.MarketTiming.__tablename__ in set(inspect(calendar.engine).get_table_names())


def _pending(steps: list[tuple[str, str]] | None) -> int:
    return sum(1 for _exchange, action in steps or () if action == "update")


def _apply(calendar: ModuleType) -> int:
    print("=" * 62)
    print("Migration: NFO and BFO close at 15:45 (7 December 2026)")
    print("=" * 62)
    before = calendar.plan_fo_close_dec_2026()
    report(calendar, before)
    calendar.migrate_fo_close_dec_2026()
    calendar.db_session.remove()
    if _pending(calendar.plan_fo_close_dec_2026()):
        print("  [FAIL] The close was not moved. See log/errors.jsonl.")
        print("-" * 62)
        print("Migration failed. See the messages above.")
        return 1
    changed = _pending(before)
    if changed:
        print(f"  [OK] Moved {changed} exchange(s). Restart OpenAlgo to apply them.")
    else:
        print("  [OK] Nothing to change.")
    print("-" * 62)
    print("Migration complete.")
    return 0


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Move the NFO and BFO close to 15:45")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        # Connecting would create an empty file; the app seeds a new one.
        print("No database yet. The app seeds the 15:45 close on first start.")
        return 0

    # database.market_calendar_db builds its engine from DATABASE_URL at import.
    os.environ["DATABASE_URL"] = db_url
    from sqlalchemy.exc import SQLAlchemyError

    from database import market_calendar_db as calendar

    try:
        if not timings_stored(calendar):
            print("No market timings stored yet. The app seeds the 15:45 close")
            print("when it next starts.")
            return 0
        if args.status:
            print("NFO and BFO close (15:45 from 7 December 2026) status")
            print("-" * 62)
            steps = calendar.plan_fo_close_dec_2026()
            report(calendar, steps)
            pending = _pending(steps)
            print(f"Would change {pending} exchange(s)." if pending else "Nothing to change.")
            return 0
        return _apply(calendar)
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not move the F&O close: {type(exc).__name__}: {exc}")
        return 1
    finally:
        calendar.db_session.remove()
        calendar.engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
