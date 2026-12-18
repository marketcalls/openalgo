#!/usr/bin/env python3
"""
Migration: the OpenAlgo updates alert group on channels saved before it existed

A newer OpenAlgo release is announced through the alert channels, in the
"OpenAlgo updates" group (openalgo_updates). A channel nobody has changed on
the /alerts page receives every group, so it needs nothing. A channel whose
groups were saved before this group existed would never hear of a release, so
this script ticks the group on it once:

- every saved channel that is on and has not been offered the group yet
  (Telegram, WhatsApp, Slack, Discord) gets it added, and is recorded as
  offered it;
- a channel that is off is left alone;
- a channel saved since the group existed was offered it when it was saved,
  so its choice stands.

It records each channel it offers the group to in alert_channel_offers, a
table it creates when the app has not yet, so a second run, or a run after the
trader unticks the group, changes nothing. A new install has no saved channel
and nothing to change.

This migration is idempotent - safe to run multiple times.

Usage:
    cd upgrade
    uv run migrate_alert_openalgo_updates.py           # Apply migration
    uv run migrate_alert_openalgo_updates.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402

GROUP = "openalgo_updates"
CHANNELS_TABLE = "alert_channels"


def resolve_sqlite_path(db_url: str) -> str:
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


def _split(categories: str | None) -> list[str]:
    return [name for name in (categories or "").split(",") if name]


def plan(session: Session, *, offers_table: bool = True) -> dict[str, list[str]]:
    """What the migration would change.

    Args:
        session: A session on the main database.
        offers_table: Whether alert_channel_offers exists yet. Without it no
            channel has been offered the group.

    Returns:
        dict: ``add`` (channels that get the group), ``record`` (channels to
        record as offered it: those in ``add``, and those on that have it
        already).
    """
    from database.alert_channels_db import AlertChannelOffer, AlertChannelRow

    offered: set[str] = set()
    if offers_table:
        offered = {
            str(row.channel)
            for row in session.query(AlertChannelOffer.channel)
            .filter(AlertChannelOffer.category == GROUP)
            .all()
        }
    add: list[str] = []
    record: list[str] = []
    rows: list[Any] = session.query(AlertChannelRow).order_by(AlertChannelRow.channel).all()
    for row in rows:
        name = str(row.channel)
        if not row.enabled or name in offered:
            continue
        if GROUP not in _split(row.categories):
            add.append(name)
        record.append(name)
    return {"add": add, "record": record}


def apply(session: Session, planned: dict[str, list[str]]) -> None:
    """Make the changes :func:`plan` found, in one transaction."""
    from database.alert_channels_db import AlertChannelOffer, AlertChannelRow

    now = datetime.now(UTC).replace(tzinfo=None)
    for name in planned["add"]:
        row: Any = session.get(AlertChannelRow, name)
        row.categories = ",".join([*_split(row.categories), GROUP])
        row.updated_at = now
    for name in planned["record"]:
        session.add(AlertChannelOffer(channel=name, category=GROUP, offered_at=now))
    session.commit()


def migrate(engine: Engine, *, status: bool = False) -> dict[str, list[str]]:
    """Find, and unless ``status``, make the change on ``engine``'s database.

    Returns:
        dict: What :func:`plan` found.
    """
    from sqlalchemy import inspect
    from sqlalchemy.orm import Session

    from database.alert_channels_db import AlertChannelOffer

    tables = set(inspect(engine).get_table_names())
    if CHANNELS_TABLE not in tables:
        return {"add": [], "record": []}
    if not status:
        # The schema has one source: the model the app itself uses.
        AlertChannelOffer.__table__.create(engine, checkfirst=True)
    offers_table = not status or AlertChannelOffer.__tablename__ in tables
    with Session(engine) as session:
        planned = plan(session, offers_table=offers_table)
        if not status and planned["record"]:
            apply(session, planned)
        return planned


def main() -> int:
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(
        description="Tick the OpenAlgo updates alert group on channels saved before it existed"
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

    # The database modules build their engines from DATABASE_URL at import.
    os.environ["DATABASE_URL"] = db_url
    from sqlalchemy.exc import SQLAlchemyError

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        print("=" * 62)
        print("Migration: OpenAlgo updates alert group")
        print("=" * 62)
        planned = migrate(engine, status=args.status)
        if not planned["record"]:
            print("  Up to date. Nothing to do.")
            return 0
        verb = "Would tick" if args.status else "Ticked"
        print(f"  {verb} OpenAlgo updates on: {', '.join(planned['add']) or 'none'}")
        if args.status:
            return 0
        print("  [OK] Applied")
        print("-" * 62)
        print("Migration complete.")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not add the group: {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
