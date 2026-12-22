#!/usr/bin/env python3
"""
Migration: where a saved "Also send to" Slack or Discord goes

A routine, a check-back or a watch that also sends to Slack or Discord now keeps
where it was chosen to reach the trader (``options.send_places``): ``direct``,
their direct message with the bot, or ``webhook``, the alert channel. Until this
release those two were always the alert channel's webhook, so each one saved
without a place is recorded as ``webhook`` and keeps going where it did.

Two are not: a trader who already paired that app here gets ``direct``, and one
whose app was connected here but is not paired is left without a place, so its
reports are refused with the reason until the trader chooses again.

Only the missing place is added: nothing else in the options, and no other row,
is changed. What undo holds for a routine is given its place the same way.

This migration is idempotent: safe to run more than once.

Usage:
    cd upgrade
    uv run migrate_agent_send_places.py           # Apply migration
    uv run migrate_agent_send_places.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from typing import Any

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# The app's SQLite pragmas, so this waits for a write lock as the running app does.
import _pragmas  # noqa: E402,F401
from sqlalchemy import inspect  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

APPS = ("slack", "discord")


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    The documented invocation runs from upgrade/, and DATABASE_URL is relative
    by default ("sqlite:///db/openalgo.db"). Left relative it would point at
    upgrade/db/openalgo.db, which SQLAlchemy creates empty on connect.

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
    """The database this instance uses, from .env, with the project default."""
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend."""
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


class Places:
    """Where each trader's Slack and Discord went until now, from what is saved here."""

    def __init__(self, session: Session, tables: set[str]) -> None:
        from database.agent_db import AgChannel, AgSecret, AgSetting

        self._paired: set[tuple[str, str]] = set()
        self._connected: set[str] = set()
        if "ag_channel" in tables:
            rows = session.query(AgChannel.user_id, AgChannel.kind).filter(AgChannel.kind.in_(APPS))
            self._paired = {(str(user), str(kind)) for user, kind in rows}
        for app in APPS:
            if (
                "ag_setting" in tables
                and session.query(AgSetting.key).filter(AgSetting.key == f"chat_app_{app}").first()
            ):
                self._connected.add(app)
            if (
                "ag_secret" in tables
                and session.query(AgSecret.name)
                .filter(AgSecret.name.startswith(f"chat_app:{app}:", autoescape=True))
                .first()
            ):
                self._connected.add(app)

    def of(self, user_id: str, app: str) -> str | None:
        """The place to record, or None when it cannot be told."""
        if (user_id, app) in self._paired:
            return "direct"
        return None if app in self._connected else "webhook"


def with_places(options: Any, user_id: str, places: Places) -> dict[str, Any] | None:
    """``options`` with its missing places, or None when there is nothing to add."""
    if not isinstance(options, Mapping) or not isinstance(options.get("send_to"), list):
        return None
    stored = options.get("send_places")
    known = dict(stored) if isinstance(stored, Mapping) else {}
    added = {
        app: place
        for app in APPS
        if app in options["send_to"] and app not in known
        if (place := places.of(user_id, app)) is not None
    }
    return {**options, "send_places": {**known, **added}} if added else None


def apply(engine: Engine, *, dry_run: bool = False) -> dict[str, int]:
    """Record every missing place in one transaction: how many rows of each table changed."""
    from database.agent_db import AgCheckBack, AgRoutine, AgWatch

    schema = inspect(engine)
    tables = set(schema.get_table_names())

    def has(table: str, column: str) -> bool:
        return table in tables and any(
            found["name"] == column for found in schema.get_columns(table)
        )

    changed: dict[str, int] = {}
    with Session(engine) as session:
        places = Places(session, tables)
        for model in (AgRoutine, AgCheckBack, AgWatch):
            if not has(model.__tablename__, "options"):
                continue
            for row_id, user_id, options in session.query(
                model.id, model.user_id, model.options
            ).all():
                found = with_places(options, str(user_id), places)
                if found is not None:
                    session.query(model).filter(model.id == row_id).update(
                        {"options": found}, synchronize_session=False
                    )
                    changed[model.__tablename__] = changed.get(model.__tablename__, 0) + 1
        if has("ag_routine", "undo"):
            for row_id, user_id, undo in session.query(
                AgRoutine.id, AgRoutine.user_id, AgRoutine.undo
            ).all():
                before = undo.get("before") if isinstance(undo, Mapping) else None
                if not isinstance(before, Mapping):
                    continue
                found = with_places(before.get("options"), str(user_id), places)
                if found is not None:
                    kept = {**undo, "before": {**before, "options": found}}
                    session.query(AgRoutine).filter(AgRoutine.id == row_id).update(
                        {"undo": kept}, synchronize_session=False
                    )
                    changed["ag_routine.undo"] = changed.get("ag_routine.undo", 0) + 1
        if dry_run:
            session.rollback()
        else:
            session.commit()
    return changed


def main() -> int:
    """Entry point.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="Record where Also send to Slack or Discord goes")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No database yet. The app creates these on first start.")
        return 0

    os.environ["DATABASE_URL"] = db_url
    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        print("Migration: where a saved Also send to Slack or Discord goes")
        changed = apply(engine, dry_run=args.status)
        if not changed:
            print("  [SKIP] Nothing to change.")
        for table, count in changed.items():
            print(f"  {'Would change' if args.status else '[OK] Changed'} {count} in {table}")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] Could not record where they go: {type(exc).__name__}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
