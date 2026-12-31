#!/usr/bin/env python3
"""
Migration: the agent's Inbox as "Needs you", and routine results in the bot's chat

Run after migrate_agent.py, which adds the new columns and indexes from the
models, and after migrate_alert_channels.py. It changes data only:

1. Alert groups: every alert channel whose saved groups include the old
   "Bot reports" group (bot_reports) now has "Needs you" (needs_you) in its
   place, still ticked. Nothing else on the channel changes.
2. Routines: each routine that has no "Also send to" yet gets the channels
   the Bot reports group reached: a channel that had the group ticked and was
   on, and a channel nobody changed on the Alerts page (it receives every
   group), when it is set up (a Telegram bot token, a paired WhatsApp device,
   a saved Slack or Discord webhook). So nobody silently loses the routine
   results they were getting.
3. Run chats: each chat a routine run opened is marked as the run's own, so
   the sidebar leaves it out and the routine card opens it.
4. Runs that already have a chat are marked as reported, so a later message
   in an old run's chat does not report into the bot's chat.

Old Inbox lines need nothing: the new state column's database default is
settled, so they never count as waiting on the trader. Nothing is deleted.

This migration is idempotent - safe to run multiple times. A routine that has
"Also send to" (even none) is never changed again, so a channel the trader
removes stays removed.

Usage:
    cd upgrade
    uv run migrate_agent_needs_you.py           # Apply migration
    uv run migrate_agent_needs_you.py --status  # Check status without changing anything
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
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

OLD_GROUP = "bot_reports"
NEW_GROUP = "needs_you"
CHANNELS = ("telegram", "whatsapp", "slack", "discord")
#: Channels a trader who never opened the Alerts page receives every group on.
ON_UNTOUCHED = ("telegram", "whatsapp")
WEBHOOKS = ("slack", "discord")
NEEDED_COLUMNS = {
    "ag_inbox": ("state",),
    "ag_conversation": ("kind", "routine_id"),
    "ag_routine_run": ("report",),
}


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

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


def missing_columns(engine: Engine) -> list[str]:
    """The columns this migration needs that migrate_agent.py has not added yet.

    Returns:
        list[str]: ``table.column`` for each one missing.
    """
    from sqlalchemy import inspect

    found = inspect(engine)
    tables = set(found.get_table_names())
    missing: list[str] = []
    for table, columns in NEEDED_COLUMNS.items():
        present = (
            {column["name"] for column in found.get_columns(table)} if table in tables else set()
        )
        missing.extend(f"{table}.{column}" for column in columns if column not in present)
    return missing


def _split(categories: str | None) -> list[str]:
    return [name for name in (categories or "").split(",") if name]


def _count(engine: Engine, table: str, where: str) -> int:
    """Rows of ``table`` matching ``where``; 0 when the table is not there."""
    from sqlalchemy import inspect, text

    if table not in set(inspect(engine).get_table_names()):
        return 0
    with engine.connect() as connection:
        return int(
            connection.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {where}")).scalar() or 0
        )


def set_up(engine: Engine, stored: Mapping[str, Any]) -> set[str]:
    """The channels set up enough to send, as the database shows them.

    Args:
        engine: The database.
        stored: The saved alert channel rows, by channel.

    Returns:
        set[str]: Channel names.
    """
    found = set()
    if _count(engine, "bot_config", "token IS NOT NULL AND token != ''"):
        found.add("telegram")
    if _count(engine, "whatsapp_config", "is_paired"):
        found.add("whatsapp")
    for name in WEBHOOKS:
        row = stored.get(name)
        if row is not None and row.webhook_url:
            found.add(name)
    return found


def plan(session: Session, engine: Engine) -> dict[str, Any]:
    """What the migration would change.

    Returns:
        dict: ``groups`` (channels whose old group is renamed), ``send_to`` (the
        channels routines get), ``routines`` (ids with no Also send to yet),
        ``run_chats`` (chats to mark), ``runs`` (runs to mark reported).
    """
    from sqlalchemy import inspect

    from database.agent_db import AgConversation, AgRoutine, AgRoutineRun

    stored: dict[str, Any] = {}
    if "alert_channels" in set(inspect(engine).get_table_names()):
        from database.alert_channels_db import AlertChannelRow

        rows: list[Any] = session.query(AlertChannelRow).all()
        stored = {str(row.channel): row for row in rows}
    groups = [name for name, row in stored.items() if OLD_GROUP in _split(row.categories)]
    reached = {name for name in groups if stored[name].enabled}
    reached |= {name for name in ON_UNTOUCHED if name not in stored}
    ready = set_up(engine, stored)
    send_to = [name for name in CHANNELS if name in reached and name in ready]
    routines = [
        row.id
        for row in session.query(AgRoutine).order_by(AgRoutine.id).all()
        if "send_to" not in (row.options or {})
    ]
    runs_with_chats = (
        session.query(AgRoutineRun.conversation_id, AgRoutineRun.routine_id)
        .filter(AgRoutineRun.conversation_id.is_not(None))
        .all()
    )
    unmarked = {
        row.id
        for row in session.query(AgConversation.id).filter(AgConversation.kind.is_(None)).all()
    }
    run_chats = {chat: routine for chat, routine in runs_with_chats if chat in unmarked}
    runs = [
        row.id
        for row in session.query(AgRoutineRun.id)
        .filter(AgRoutineRun.conversation_id.is_not(None), AgRoutineRun.report.is_(None))
        .all()
    ]
    return {
        "groups": groups,
        "send_to": send_to,
        "routines": routines,
        "run_chats": run_chats,
        "runs": runs,
        "stored": stored,
    }


def needed(planned: Mapping[str, Any]) -> bool:
    """Whether :func:`plan` found anything to change."""
    return bool(planned["groups"] or planned["routines"] or planned["run_chats"] or planned["runs"])


def apply(session: Session, planned: Mapping[str, Any]) -> None:
    """Make the changes :func:`plan` found, in one transaction."""
    from database.agent_db import AgConversation, AgRoutine, AgRoutineRun

    for name in planned["groups"]:
        row = planned["stored"][name]
        groups = []
        for group in _split(row.categories):
            renamed = NEW_GROUP if group == OLD_GROUP else group
            if renamed not in groups:
                groups.append(renamed)
        row.categories = ",".join(groups)
    chosen: list[Any] = session.query(AgRoutine).filter(AgRoutine.id.in_(planned["routines"])).all()
    for routine in chosen:
        routine.options = {**(routine.options or {}), "send_to": list(planned["send_to"])}
    for chat, routine_id in planned["run_chats"].items():
        session.query(AgConversation).filter(
            AgConversation.id == chat, AgConversation.kind.is_(None)
        ).update({"kind": "run", "routine_id": routine_id}, synchronize_session=False)
    if planned["runs"]:
        session.query(AgRoutineRun).filter(
            AgRoutineRun.id.in_(planned["runs"]), AgRoutineRun.report.is_(None)
        ).update({"report": "none"}, synchronize_session=False)
    session.commit()


def report(planned: Mapping[str, Any]) -> None:
    """Print what :func:`plan` found."""
    print(f"  Alert channels with Bot reports to rename: {', '.join(planned['groups']) or 'none'}")
    print(
        f"  Routines to give Also send to: {len(planned['routines'])} "
        f"({', '.join(planned['send_to']) or 'no channel'})"
    )
    print(f"  Run chats to mark: {len(planned['run_chats'])}")
    print(f"  Earlier runs to mark reported: {len(planned['runs'])}")


def main() -> int:
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description="The agent's Needs you Inbox and routine reports")
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        print("No database yet. Nothing to migrate.")
        return 0

    os.environ["DATABASE_URL"] = db_url
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from database.engine_factory import create_db_engine

    engine = create_db_engine(db_url)
    try:
        missing = missing_columns(engine)
        print("=" * 62)
        print("Migration: Agent Inbox as Needs you, routine results in chat")
        print("=" * 62)
        if missing:
            print(f"  [FAIL] Run migrate_agent.py first. Missing: {', '.join(missing)}")
            return 0 if args.status else 1
        with Session(engine) as session:
            planned = plan(session, engine)
            if not needed(planned):
                print("  Up to date. Nothing to do.")
                return 0
            report(planned)
            if args.status:
                return 0
            apply(session, planned)
        print("  [OK] Applied")
        print("-" * 62)
        print("Migration complete.")
        return 0
    except SQLAlchemyError as exc:
        print(f"  [FAIL] {type(exc).__name__}: {exc}")
        return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
