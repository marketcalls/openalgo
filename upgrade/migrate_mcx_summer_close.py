#!/usr/bin/env python3
"""Store the 23:30 close MCX and NCO keep while the US is on daylight saving time.

MCX and NSE commodity derivatives (NCO) trade 09:00 to 23:30 from the Indian
trading day after US daylight saving time starts (second Sunday of March) and
09:00 to 23:55 from the trading day after it ends (first Sunday of November):
SEBI circulars SEBI/HO/CDMRD/DMP/CIR/P/2018/146 and
SEBI/HO/CDMRD/DMP/CIR/P/2017/55, and every MCX contract specification, for
example circular MCX/TRD/241/2024 ("9.00 a.m. to 11.30 / 11.55 p.m. Based on
US daylight saving time").

The market timings table holds one close per exchange, 23:55 for both. This
script stores the summer close beside it (market_timing_seasons), and on a date
in US daylight saving time the day then ends at the earlier of the two, so a
close an admin set earlier on the Market Timings page still holds. A summer
close already stored is left alone and reported. So is an MCX or NCO close an
admin set to 23:30 by hand, the old workaround: it now holds in winter too, and
the report says how to set it back to 23:55.

The app makes the same change at startup (database.market_calendar_db.
seed_season_closes), so restarting OpenAlgo alone is enough; this script is
for installs upgraded with migrate_all.py and for checking with --status.

Idempotent, and safe to re-run.

Usage:
    cd upgrade
    uv run migrate_mcx_summer_close.py
    uv run migrate_mcx_summer_close.py --status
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
    "insert": "{exchange:<4} {close} while the US is on daylight saving time",
    "current": "{exchange:<4} {stored}, already stored",
    "custom": "{exchange:<4} {stored}, stored by an admin, left alone (the exchange close is {close})",
}
#: The close of MCX and NCO outside US daylight saving time, 23:55.
WINTER_CLOSE_MS = 86_100_000
HAND_SET = (
    "{exchange} close set by hand to {close}: this now holds in winter too; set it back to "
    "{default} under Admin, Market Timings to follow the season"
)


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
    """An offset from midnight in milliseconds as HH:MM, or "none"."""
    if offset_ms is None:
        return "none"
    return f"{offset_ms // 3600000:02d}:{offset_ms % 3600000 // 60000:02d}"


def report(calendar: ModuleType, steps: list[tuple[str, str]]) -> None:
    """Print the plan, one line per exchange.

    Args:
        calendar: The database.market_calendar_db module.
        steps: The plan.
    """
    stored = {}
    if season_table_exists(calendar):
        stored = {
            row.exchange_code: row.end_offset
            for row in calendar.MarketTimingSeason.query.filter_by(
                season=calendar.US_DAYLIGHT_SAVING
            )
        }
    for exchange, action in steps:
        line = ACTIONS[action].format(
            exchange=exchange,
            stored=_clock(stored.get(exchange)),
            close=_clock(calendar.SEASON_CLOSES[exchange]),
        )
        print(f"  {line}")


def hand_set_summer_closes(calendar: ModuleType) -> list[str]:
    """A line for each exchange whose year-round close an admin set to its summer close.

    The workaround before the summer close was stored was to set MCX to 23:30
    on the Market Timings page. The earlier of the two closes wins, so such a
    close now holds in winter too. The admin's row is left as it is.

    Args:
        calendar: The database.market_calendar_db module.

    Returns:
        One line per such exchange, in SEASON_CLOSES order.
    """
    stored = {
        row.exchange_code: row.end_offset
        for row in calendar.MarketTiming.query.filter(
            calendar.MarketTiming.exchange_code.in_(list(calendar.SEASON_CLOSES))
        )
    }
    return [
        HAND_SET.format(exchange=exchange, close=_clock(summer), default=_clock(WINTER_CLOSE_MS))
        for exchange, summer in calendar.SEASON_CLOSES.items()
        if stored.get(exchange) == summer
    ]


def report_hand_set(calendar: ModuleType) -> None:
    """Print a line for each close an admin set by hand to the summer close."""
    for line in hand_set_summer_closes(calendar):
        print(f"  [NOTE] {line}")


def _tables(calendar: ModuleType) -> set[str]:
    from sqlalchemy import inspect

    return set(inspect(calendar.engine).get_table_names())


def timings_stored(calendar: ModuleType) -> bool:
    """Whether the market timings table exists yet.

    Args:
        calendar: The database.market_calendar_db module.

    Returns:
        False on an install the app has not started since the calendar was
        added; the app creates it and stores the summer close on its next start.
    """
    return calendar.MarketTiming.__tablename__ in _tables(calendar)


def season_table_exists(calendar: ModuleType) -> bool:
    """Whether the table for the summer close exists yet."""
    return calendar.MarketTimingSeason.__tablename__ in _tables(calendar)


def plan(calendar: ModuleType) -> list[tuple[str, str]]:
    """The plan, with every close to insert when the table is not there yet."""
    if not season_table_exists(calendar):
        return [(exchange, "insert") for exchange in calendar.SEASON_CLOSES]
    return calendar.plan_season_closes()


def _pending(steps: list[tuple[str, str]]) -> int:
    return sum(1 for _exchange, action in steps if action == "insert")


def _apply(calendar: ModuleType) -> int:
    print("=" * 62)
    print("Migration: MCX and NCO close at 23:30 in US daylight saving time")
    print("=" * 62)
    before = plan(calendar)
    report(calendar, before)
    report_hand_set(calendar)
    calendar.MarketTimingSeason.__table__.create(calendar.engine, checkfirst=True)
    calendar.seed_season_closes()
    calendar.db_session.remove()
    if _pending(calendar.plan_season_closes()):
        print("  [FAIL] The summer close was not stored. See log/errors.jsonl.")
        print("-" * 62)
        print("Migration failed. See the messages above.")
        return 1
    changed = _pending(before)
    if changed:
        print(f"  [OK] Stored it for {changed} exchange(s). Restart OpenAlgo to apply it.")
    else:
        print("  [OK] Nothing to change.")
    print("-" * 62)
    print("Migration complete.")
    return 0


def _status(calendar: ModuleType) -> int:
    print("MCX and NCO close in US daylight saving time (23:30) status")
    print("-" * 62)
    steps = plan(calendar)
    report(calendar, steps)
    report_hand_set(calendar)
    pending = _pending(steps)
    print(f"Would change {pending} exchange(s)." if pending else "Nothing to change.")
    return 0


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(
        description="Store the MCX and NCO close in US daylight saving time"
    )
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        # Connecting would create an empty file; the app seeds a new one.
        print("No database yet. The app stores the summer close on first start.")
        return 0

    # database.market_calendar_db builds its engine from DATABASE_URL at import.
    os.environ["DATABASE_URL"] = db_url
    from sqlalchemy.exc import SQLAlchemyError

    from database import market_calendar_db as calendar

    try:
        if not timings_stored(calendar):
            print("No market timings stored yet. The app stores the summer close")
            print("when it next starts.")
            return 0
        if args.status:
            return _status(calendar)
        return _apply(calendar)
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not store the summer close: {type(exc).__name__}: {exc}")
        return 1
    finally:
        calendar.db_session.remove()
        calendar.engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
