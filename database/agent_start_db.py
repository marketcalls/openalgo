"""What the agent's store from an earlier release is given when the app starts.

``git pull`` and a restart run no script in ``upgrade/``, so
:func:`database.agent_db.init_db` calls :func:`bring_forward` before any chat or
chat app reads the store. The scripts call the same functions, so either may run
first.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from database.agent_db import (
    CHECK_BACK_ACTIVE,
    WATCH_ACTIVE,
    AgCheckBack,
    AgRoutine,
    AgSetting,
    AgWatch,
    send_places_of,
    send_to_of,
)
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

APPROVAL_LEVEL = "approval_level"
#: Each table that gains the column, with the DDL that adds it, valid on SQLite and
#: PostgreSQL.
ADD_APPROVAL_LEVEL = {
    "ag_bot": "ALTER TABLE ag_bot ADD COLUMN approval_level VARCHAR(8)",
    "ag_builtin_bot": "ALTER TABLE ag_builtin_bot ADD COLUMN approval_level VARCHAR(8)",
    "ag_conversation": "ALTER TABLE ag_conversation ADD COLUMN approval_level VARCHAR(8)",
}

#: The waits before each further try at what a start could not do, in seconds.
RETRY_SECONDS = (5.0, 15.0, 45.0, 120.0)

#: The channels whose place ``options.send_places`` keeps.
PLACED = ("slack", "discord")
#: The setting that says the places of an earlier release were recorded.
PLACES_SETTLED = "send_places_settled"


def _columns(engine: Engine) -> dict[str, set[str]]:
    schema = inspect(engine)
    return {
        table: {column["name"] for column in schema.get_columns(table)}
        for table in schema.get_table_names()
        if table.startswith("ag_")
    }


def missing_approval_levels(engine: Engine) -> list[str]:
    """The approval level columns this store lacks, as ``table.column`` names.

    A column of a table the store does not have yet is not listed: the app
    creates that table whole, with the column.
    """
    held = _columns(engine)
    return [
        f"{table}.{APPROVAL_LEVEL}"
        for table in ADD_APPROVAL_LEVEL
        if table in held and APPROVAL_LEVEL not in held[table]
    ]


def add_approval_levels(engine: Engine) -> list[str]:
    """Add every missing approval level column, empty, so each bot and chat asks as it did.

    Returns:
        What was added here; a column another worker added meanwhile is not listed.

    Raises:
        SQLAlchemyError: A column is still missing.
    """
    added: list[str] = []
    for part in missing_approval_levels(engine):
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(ADD_APPROVAL_LEVEL[part.partition(".")[0]])
        except SQLAlchemyError:
            if part in missing_approval_levels(engine):
                raise
        else:
            added.append(part)
    return added


def unplaced(options: Any) -> list[str]:
    """The Slack and Discord of ``options.send_to`` with no place on record."""
    places = send_places_of(options)
    return [name for name in send_to_of(options) if name in PLACED and name not in places]


def _on_the_webhook(options: Any) -> dict[str, Any] | None:
    missing = unplaced(options)
    if not missing:
        return None
    places = {**send_places_of(options), **dict.fromkeys(missing, "webhook")}
    return {**options, "send_places": places}


def _undo_on_the_webhook(undo: Any) -> dict[str, Any] | None:
    before = undo.get("before") if isinstance(undo, dict) else None
    if not isinstance(before, dict):
        return None
    found = _on_the_webhook(before.get("options"))
    return None if found is None else {**undo, "before": {**before, "options": found}}


#: Each stored value that names channels, as ``(model, column, what settles it)``.
_SETTLED: tuple[tuple[Any, str, Callable[[Any], dict[str, Any] | None]], ...] = (
    (AgRoutine, "options", _on_the_webhook),
    (AgCheckBack, "options", _on_the_webhook),
    (AgWatch, "options", _on_the_webhook),
    (AgRoutine, "undo", _undo_on_the_webhook),
)


def settle_send_places(engine: Engine, *, dry_run: bool = False) -> dict[str, int]:
    """Record the webhook for each Slack or Discord an earlier release chose to send to.

    Until places were kept those two were always the alert channel's webhook,
    and every choice made since is saved with its place, so one without a place
    came from an earlier release, whether or not the trader has paired that app
    meanwhile. What undo holds for a routine is given its place the same way.

    SECURITY: done once in a store's life. After it a missing place is never
    taken for the webhook, where others may read.

    Args:
        dry_run: Count without changing anything.

    Returns:
        How many rows of each table changed; empty when it was done before.

    Raises:
        SQLAlchemyError: Nothing was recorded, so the next start tries again.
    """
    held = _columns(engine)
    if AgSetting.__tablename__ not in held:
        return {}
    with Session(engine) as session:
        if session.get(AgSetting, PLACES_SETTLED) is not None:
            return {}
    changed: dict[str, int] = {}
    with Session(engine) as session:
        # Written before the rows are read: SQLite then holds its one write lock
        # until the commit, so a change made meanwhile is not lost.
        session.add(AgSetting(key=PLACES_SETTLED, value="true"))
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            return {}
        for model, column, settled in _SETTLED:
            table = model.__tablename__
            if column not in held.get(table, ()):
                continue
            stored = getattr(model, column)
            for row_id, value in session.query(model.id, stored).with_for_update().all():
                found = settled(value)
                if found is None:
                    continue
                session.query(model).filter(model.id == row_id).update(
                    {stored: found}, synchronize_session=False
                )
                part = table if column == "options" else f"{table}.{column}"
                changed[part] = changed.get(part, 0) + 1
        if dry_run:
            session.rollback()
        else:
            session.commit()
    return changed


#: The rows that still send, as ``(what they are called, model, statuses)``.
_SENDING: tuple[tuple[str, Any, tuple[str, ...]], ...] = (
    ("routine", AgRoutine, ()),
    ("check-back", AgCheckBack, CHECK_BACK_ACTIVE),
    ("watch", AgWatch, WATCH_ACTIVE),
)


def unplaced_sends(engine: Engine) -> dict[str, list[int]]:
    """The routines, and the check-backs and watches still waiting, whose Slack or Discord has
    no place on record, so nothing is sent there for them: ids under what they are called."""
    held = _columns(engine)
    found: dict[str, list[int]] = {}
    with Session(engine) as session:
        for called, model, statuses in _SENDING:
            if "options" not in held.get(model.__tablename__, ()):
                continue
            rows = session.query(model.id, model.options).order_by(model.id)
            if statuses:
                rows = rows.filter(model.status.in_(statuses))
            ids = [int(row_id) for row_id, options in rows if unplaced(options)]
            if ids:
                found[called] = ids
    return found


def unplaced_line(found: dict[str, list[int]]) -> str:
    """:func:`unplaced_sends` as the log and the upgrade script say it."""
    named = "; ".join(
        f"{called} {', '.join(str(number) for number in ids)}" for called, ids in found.items()
    )
    return (
        "It is not on record whether these go to a Slack or Discord direct message or to its "
        f"alert channel, so nothing is sent there: {named}. In OpenAlgo, turn that channel off "
        "in Also send to, save, then turn it on again."
    )


def bring_forward(engine: Engine) -> None:
    """Give a store from an earlier release what this one needs.

    What a locked or unreadable store refuses is tried again in the background
    (:func:`try_again`), and at the next start.
    """
    failure = _forward(engine)
    if failure is None:
        _tell_unplaced(engine)
        return
    logger.warning(
        "Agent DB: the store could not be brought forward from its last release, so chats may "
        "not open yet. OpenAlgo tries again by itself.",
        exc_info=failure,
    )
    try_again(engine)


def try_again(engine: Engine) -> None:
    """Try :func:`bring_forward`'s work a few more times, alongside the caller."""
    spawn_background(lambda: _keep_trying(engine), "AgentStoreForward")


def _keep_trying(engine: Engine) -> None:
    failure: SQLAlchemyError | None = None
    for wait in RETRY_SECONDS:
        time.sleep(wait)
        failure = _forward(engine)
        if failure is None:
            logger.info("Agent DB: the store is brought forward from its last release now")
            _tell_unplaced(engine)
            return
    logger.error(
        "Agent DB: the store still could not be brought forward from its last release. Close "
        "whatever holds the database, then restart OpenAlgo.",
        exc_info=failure,
    )


def _forward(engine: Engine) -> SQLAlchemyError | None:
    """Do what is left to do, each part whatever became of the other; the last failure."""
    failure: SQLAlchemyError | None = None
    try:
        for part in add_approval_levels(engine):
            logger.info("Agent DB: added the column %s", part)
    except SQLAlchemyError as exc:
        failure = exc
    try:
        for table, count in settle_send_places(engine).items():
            logger.info("Agent DB: %s in %s keep sending to their alert channel", count, table)
    except SQLAlchemyError as exc:
        failure = exc
    return failure


def _tell_unplaced(engine: Engine) -> None:
    try:
        found = unplaced_sends(engine)
    except SQLAlchemyError:
        logger.exception("Agent DB: could not read where Also send to Slack or Discord goes")
        return
    if found:
        logger.warning("Agent DB: %s", unplaced_line(found))
