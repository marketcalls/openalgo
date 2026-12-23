"""What the agent's store from an earlier release is given when the app starts.

``git pull`` and a restart run no script in ``upgrade/``, so
:func:`database.agent_db.init_db` calls :func:`start` before any chat or chat app
reads the store. The scripts call the same functions, so either may run first.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from database import agent_db, agent_vault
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


@dataclass(frozen=True)
class Step:
    """One thing a start does to the store, safe to do again while chats run.

    Attributes:
        what: What it does, in the words that follow "could not".
        run: Does it, or raises.
        raises: False for one that keeps its failure to itself, so it is done
            again whenever another failed.
    """

    what: str
    run: Callable[[Engine], object]
    raises: bool = True


def _make_tables(engine: Engine) -> None:
    from database.db_init_helper import init_db_with_logging

    init_db_with_logging(agent_db.Base, engine, "Agent DB", logger)


def _add_levels(engine: Engine) -> None:
    for part in add_approval_levels(engine):
        logger.info("Agent DB: added the column %s", part)


def _settle_places(engine: Engine) -> None:
    for table, count in settle_send_places(engine).items():
        logger.info("Agent DB: %s in %s keep sending to their alert channel", count, table)
    found = unplaced_sends(engine)
    if found:
        logger.warning("Agent DB: %s", unplaced_line(found))


def _keep_the_highest_id(_engine: Engine) -> None:
    agent_db.settle_conversation_id_floor()


def _add_usage_source(engine: Engine) -> None:
    from database.agent_usage_db import settle_source_column

    if settle_source_column(engine):
        logger.info("Agent DB: the usage ledger now keeps who started the work")


def _add_connector_rows(engine: Engine) -> None:
    from services.agent.mcp.store import seed_connector_rows

    seed_connector_rows(engine)


def _put_back_steered(_engine: Engine) -> None:
    agent_db.unsteer_all_queued()


def _seal_keys(_engine: Engine) -> None:
    """Sealed by the app as the user it runs as, never by an upgrade script: an update may
    run those as root, and a key file root makes is one the web server cannot read."""
    try:
        agent_db.reseal_secrets()
    except agent_vault.VaultUnavailable as exc:
        logger.warning(
            "Agent DB: %s did not answer, so the saved agent keys stay as they are for now",
            exc.where,
        )


def _make_the_builtin_bot(_engine: Engine) -> None:
    agent_db.settle_builtin_bot()


def _ask_about_skills(_engine: Engine) -> None:
    from services.agent.skills.offer import settle_install

    settle_install()


def _rename_uploaded_skills(_engine: Engine) -> None:
    from services.agent.skills.catalog import settle_uploaded_names

    settle_uploaded_names()


def _turn_on_engines(_engine: Engine) -> None:
    from services.agent.engines.chat import turn_on_passed_engines

    for kind in turn_on_passed_engines():
        logger.info("Agent DB: engine %s passed its safety test, so it is on now", kind)


def _hide_saved_keys(_engine: Engine) -> None:
    agent_db.hold_secrets_for_masking()
    if agent_vault.masking_unread():
        raise RuntimeError("The saved keys could not be read")


#: The other steps need the tables, but the keys: what cannot be hidden must be known.
TABLES = Step("make the agent's tables", _make_tables)
KEYS = Step("read the saved keys it hides", _hide_saved_keys)

#: Everything a start does, in order.
STEPS = (
    TABLES,
    Step("add the approval levels", _add_levels),
    Step("record where Also send to Slack or Discord goes", _settle_places),
    Step("keep the highest conversation id", _keep_the_highest_id),
    Step("add who started the work to the usage ledger", _add_usage_source),
    Step("add the connectors' rows", _add_connector_rows),
    Step("put the messages of ended turns back to wait", _put_back_steered),
    Step("seal the saved keys", _seal_keys),
    Step("make the built-in bot's row", _make_the_builtin_bot),
    Step("decide whether to ask about skills", _ask_about_skills, raises=False),
    Step("settle the names of the uploaded skills", _rename_uploaded_skills, raises=False),
    Step("turn on the engines that passed their safety test", _turn_on_engines),
    KEYS,
)


def start(engine: Engine) -> None:
    """Do every step; what a locked store refuses is tried again in the background."""
    left, failed = _do(engine, STEPS)
    if not left:
        return
    logger.warning(
        "Agent DB: the start could not %s. Chats may not open until that is done; OpenAlgo "
        "tries again by itself.",
        _named(failed),
        exc_info=next(iter(failed.values())),
    )
    spawn_background(lambda: _keep_trying(engine, left), "AgentStoreStart")


def _do(engine: Engine, steps: Sequence[Step]) -> tuple[list[Step], dict[Step, Exception]]:
    """Do ``steps`` in order: those still to do, and why each that failed did."""
    failed: dict[Step, Exception] = {}
    for step in steps:
        if TABLES in failed and step is not KEYS:
            continue
        try:
            step.run(engine)
        except Exception as exc:  # noqa: BLE001 - the caller tells it
            agent_db.db_session.rollback()
            failed[step] = exc
    agent_db.db_session.remove()
    if TABLES in failed:
        return list(steps), failed
    return [step for step in steps if step in failed or (failed and not step.raises)], failed


def _keep_trying(engine: Engine, left: Sequence[Step]) -> None:
    missing = "finish what the start left"
    failed: dict[Step, Exception] = {}
    try:
        for wait in RETRY_SECONDS:
            time.sleep(wait)
            left, failed = _do(engine, left)
            if not left:
                logger.info("Agent DB: everything the start could not do is done now")
                return
            missing = _named(failed)
        raise next(iter(failed.values()))
    except Exception:
        logger.exception(
            "Agent DB: OpenAlgo still could not %s. Close any other program that holds the "
            "database, then restart OpenAlgo.",
            missing,
        )


def _named(failed: Mapping[Step, Exception]) -> str:
    return ", ".join(f"{step.what} ({type(exc).__name__})" for step, exc in failed.items())
