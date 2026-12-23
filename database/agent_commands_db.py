"""Where a bot's command settings, saved commands and command record are kept.

A bot keeps its settings on its own row, ``ag_bot`` or, for the built-in bot,
``ag_builtin_bot``. Saved commands are ``ag_command_rule`` rows and the record
is ``ag_command_run``. ``bot_id`` None is the built-in bot throughout.

Every read that gates a command fails closed: a settings read that fails reads
as off, and a saved-command lookup that fails matches nothing.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, case, literal, not_, or_
from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_db import (
    COMMAND_LEVELS,
    AgBot,
    AgBotChange,
    AgBuiltinBot,
    AgCommandRule,
    AgCommandRun,
    AgConversation,
)
from utils.logging import get_logger

logger = get_logger(__name__)

#: The level a bot starts at once the trader turns commands on.
START_LEVEL = "ask"
#: The level a stored value outside COMMAND_LEVELS is read as.
UNKNOWN_LEVEL = "ask"
#: The level that runs every command with no approval card.
FULL_LEVEL = "full"
MAX_RULES_PER_BOT = 200
RUNS_KEPT_PER_BOT = 1000
CHANGE_ACTOR = "person"


@dataclass(frozen=True)
class StoredCommands:
    """A bot's command settings and approval level as stored.

    Attributes:
        on: Commands are on for the bot.
        level: One of COMMAND_LEVELS, the level its commands run at.
        folder: The folder the trader chose, None for the bot's own.
        approval: The level every other tool asks at, one of COMMAND_LEVELS; None
            on a bot saved before approval levels.
    """

    on: bool
    level: str
    folder: str | None
    approval: str | None = None


OFF = StoredCommands(on=False, level=START_LEVEL, folder=None)
#: The fields of :class:`StoredCommands`.
COMMAND_FIELDS = ("on", "level", "folder", "approval")


@dataclass(frozen=True)
class CommandRule:
    """One saved command."""

    id: int
    engine: str
    folder: str
    command: str
    created_at: str


@dataclass(frozen=True)
class CommandRun:
    """One command as the record keeps it."""

    user_id: str
    bot_id: int | None
    conversation_id: int | None
    run_id: str | None
    engine: str
    command: str
    folder: str
    level: str
    approved_by: str
    outcome: str
    exit_code: int | None = None
    duration_ms: int | None = None


class BotNotFound(LookupError):
    """No such bot for this trader."""


class FullAccessReached(Exception):
    """A write the trader has not confirmed would bring the bot's commands to Full access."""


def level_of(value: object) -> str:
    """A stored level, with any value outside COMMAND_LEVELS read as ``ask``."""
    return value if isinstance(value, str) and value in COMMAND_LEVELS else UNKNOWN_LEVEL


def _row_of(bot_id: int | None, user_id: str) -> tuple[Any, tuple[Any, ...]]:
    """The model and filter of bot ``bot_id``'s row, the built-in bot's for None."""
    if bot_id is None:
        return AgBuiltinBot, (AgBuiltinBot.id == agent_db.BUILTIN_BOT_ROW,)
    return AgBot, (AgBot.id == bot_id, AgBot.user_id == user_id)


def stored_commands(bot_id: int | None, user_id: str) -> StoredCommands:
    """A bot's command settings; :data:`OFF` when they cannot be read.

    Raises:
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
    """
    model, where = _row_of(bot_id, user_id)
    try:
        if bot_id is None:
            agent_db.builtin_bot()
        row = (
            agent_db.db_session.query(
                *(getattr(model, field) for field in agent_db.COMMAND_BOT_FIELDS)
            )
            .filter(*where)
            .first()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not read the command settings of agent bot %s", bot_id)
        return OFF
    if row is None:
        raise BotNotFound(bot_id)
    stored = dict(zip(agent_db.COMMAND_BOT_FIELDS, row, strict=True))
    return StoredCommands(
        on=stored["commands_on"] is True,
        level=level_of(stored["command_level"]),
        folder=stored["command_folder"] or None,
        approval=None if stored["approval_level"] is None else level_of(stored["approval_level"]),
    )


def save_commands(
    bot_id: int | None,
    user_id: str,
    stored: StoredCommands,
    changes: list[agent_db.BotChange],
    *,
    written: Collection[str] = COMMAND_FIELDS,
    unconfirmed: bool = False,
) -> bool:
    """Store a bot's command settings, with its history rows, in one conditional write.

    Args:
        written: The fields of ``stored`` the request changes. SECURITY: every other
            keeps what it holds as the write runs, so a save never undoes a level
            lowered meanwhile.
        unconfirmed: Write only where the bot's commands are on at Full access as the
            write runs, or do not come to it by the write.

    Returns:
        True when stored.

    Raises:
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
        FullAccessReached: ``unconfirmed``, and the write would bring them there.
    """
    model, where = _row_of(bot_id, user_id)
    is_on, is_full = (
        model.commands_on.is_(True),
        model.command_level.is_not_distinct_from(FULL_LEVEL),
    )
    comes_on = literal(stored.on) if "on" in written else is_on
    comes_full = literal(stored.level == FULL_LEVEL) if "level" in written else is_full
    stays_or_stops_short = or_(and_(is_on, is_full), not_(and_(comes_on, comes_full)))
    held = (stays_or_stops_short,) if unconfirmed else ()
    values = {
        "on": (model.commands_on, stored.on),
        "level": (model.command_level, stored.level),
        "folder": (model.command_folder, stored.folder),
        "approval": (model.approval_level, stored.approval),
    }
    still_counts = model.approval_level == model.command_level
    try:
        if bot_id is None:
            agent_db.builtin_bot()
        now = agent_db.utcnow()
        updated = (
            agent_db.db_session.query(model)
            .filter(*where, *held)
            .update(
                {
                    model.approval_level: case((still_counts, model.approval_level), else_=None),
                    **dict(values[field] for field in written),
                    model.updated_at: now,
                },
                synchronize_session=False,
            )
        )
        if not updated:
            agent_db.db_session.rollback()
            if held and agent_db.db_session.query(model.id).filter(*where).first() is not None:
                raise FullAccessReached(bot_id)
            raise BotNotFound(bot_id)
        for change in changes:
            agent_db.db_session.add(
                AgBotChange(
                    user_id=user_id,
                    bot_id=agent_db.bot_key(bot_id),
                    at=now,
                    actor=CHANGE_ACTOR,
                    field=change.field,
                    summary=change.summary[:300],
                    before=change.before,
                    after=change.after,
                    restorable=False,
                )
            )
        agent_db.db_session.commit()
        return True
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not store the command settings of agent bot %s", bot_id)
        return False


@dataclass(frozen=True)
class ChatLevel:
    """A chat's own levels (None follows its bot) and the bot it belongs to.

    ``level`` is its commands' level and ``approval`` every other tool's; a chat
    whose level was set before approval levels has only ``level``.
    """

    level: str | None
    bot_id: int | None
    approval: str | None = None


def chat_level(conversation_id: int, user_id: str) -> ChatLevel | None:
    """A chat's own level and its bot; None when there is no such chat.

    Raises:
        SQLAlchemyError: The read failed.
    """
    try:
        row = (
            agent_db.db_session.query(
                AgConversation.command_level, AgConversation.bot_id, AgConversation.approval_level
            )
            .filter_by(id=conversation_id, user_id=user_id)
            .first()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise
    if row is None:
        return None
    return ChatLevel(
        level=None if row.command_level is None else level_of(row.command_level),
        bot_id=None if row.bot_id is None else int(row.bot_id),
        approval=None if row.approval_level is None else level_of(row.approval_level),
    )


def set_conversation_level(
    conversation_id: int,
    user_id: str,
    level: str | None,
    change: agent_db.BotChange | None = None,
    *,
    from_full: bool | None = None,
) -> bool:
    """Store a chat's own level, None to follow its bot, with ``change`` in its bot's
    history, in one conditional write. The level is its commands' and every other
    tool's alike.

    Args:
        from_full: True writes only a chat whose own level is Full access as the
            write runs, False only one whose own level is not; None any chat.

    Returns:
        False when no chat matched.

    Raises:
        SQLAlchemyError: The write failed.
    """
    chat = agent_db.db_session.query(AgConversation).filter_by(id=conversation_id, user_id=user_id)
    matched = chat
    if from_full is True:
        matched = chat.filter(AgConversation.command_level == FULL_LEVEL)
    elif from_full is False:
        matched = chat.filter(
            or_(AgConversation.command_level.is_(None), AgConversation.command_level != FULL_LEVEL)
        )
    try:
        updated = matched.update(
            {AgConversation.command_level: level, AgConversation.approval_level: level},
            synchronize_session=False,
        )
        if updated and change is not None:
            bot_id = chat.with_entities(AgConversation.bot_id).scalar()
            agent_db.db_session.add(
                AgBotChange(
                    user_id=user_id,
                    bot_id=agent_db.bot_key(None if bot_id is None else int(bot_id)),
                    at=agent_db.utcnow(),
                    actor=CHANGE_ACTOR,
                    field=change.field,
                    summary=change.summary[:300],
                    before=change.before,
                    after=change.after,
                    restorable=False,
                )
            )
        agent_db.db_session.commit()
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise
    return bool(updated)


def _of_bot(column: Any, bot_id: int | None) -> Any:
    return column.is_(None) if bot_id is None else column == bot_id


def _rule(row: AgCommandRule) -> CommandRule:
    return CommandRule(
        id=int(row.id),
        engine=str(row.engine),
        folder=str(row.folder),
        command=str(row.command),
        created_at=row.created_at.replace(tzinfo=UTC).isoformat(),
    )


def list_rules(user_id: str, bot_id: int | None) -> list[CommandRule]:
    """A bot's saved commands, oldest first.

    Raises:
        SQLAlchemyError: The read failed.
    """
    try:
        rows = (
            agent_db.db_session.query(AgCommandRule)
            .filter(AgCommandRule.user_id == user_id, _of_bot(AgCommandRule.bot_id, bot_id))
            .order_by(AgCommandRule.id)
            .all()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise
    return [_rule(row) for row in rows]


class TooManyRules(ValueError):
    """The bot has :data:`MAX_RULES_PER_BOT` saved commands already."""


def add_rule(
    user_id: str, bot_id: int | None, engine: str, folder: str, command: str
) -> CommandRule:
    """Save one exact command; the rule already saved for the same three is returned.

    Raises:
        TooManyRules: The bot has :data:`MAX_RULES_PER_BOT` already.
        SQLAlchemyError: The write failed.
    """
    try:
        owned = agent_db.db_session.query(AgCommandRule).filter(
            AgCommandRule.user_id == user_id, _of_bot(AgCommandRule.bot_id, bot_id)
        )
        same = owned.filter(
            AgCommandRule.engine == engine,
            AgCommandRule.folder == folder,
            AgCommandRule.command == command,
        ).first()
        if same is not None:
            return _rule(same)
        if owned.count() >= MAX_RULES_PER_BOT:
            raise TooManyRules(f"A bot may save at most {MAX_RULES_PER_BOT} commands.")
        row = AgCommandRule(
            user_id=user_id, bot_id=bot_id, engine=engine, folder=folder, command=command
        )
        agent_db.db_session.add(row)
        agent_db.db_session.commit()
        return _rule(row)
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise


def remove_rule(user_id: str, bot_id: int | None, rule_id: int) -> bool:
    """Remove one saved command; False when the bot has no such rule.

    Raises:
        SQLAlchemyError: The write failed.
    """
    try:
        removed = (
            agent_db.db_session.query(AgCommandRule)
            .filter(
                AgCommandRule.id == rule_id,
                AgCommandRule.user_id == user_id,
                _of_bot(AgCommandRule.bot_id, bot_id),
            )
            .delete(synchronize_session=False)
        )
        agent_db.db_session.commit()
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise
    return bool(removed)


def rule_matches(user_id: str, bot_id: int | None, engine: str, folder: str, command: str) -> bool:
    """Whether exactly this command in exactly this folder is saved for the bot and engine.

    Strings are compared whole: no prefix, no wildcard, no normalising. False
    when the rules cannot be read.
    """
    try:
        found = (
            agent_db.db_session.query(AgCommandRule.id)
            .filter(
                AgCommandRule.user_id == user_id,
                _of_bot(AgCommandRule.bot_id, bot_id),
                AgCommandRule.engine == engine,
                AgCommandRule.folder == folder,
                AgCommandRule.command == command,
            )
            .first()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not read the saved commands of agent bot %s", bot_id)
        return False
    return found is not None


def record_run(run: CommandRun) -> None:
    """Add one command to the record, keeping the bot's latest :data:`RUNS_KEPT_PER_BOT`.

    Never raises: a record that cannot be written is logged.
    """
    try:
        agent_db.db_session.add(
            AgCommandRun(
                user_id=run.user_id,
                bot_id=run.bot_id,
                conversation_id=run.conversation_id,
                run_id=run.run_id,
                engine=run.engine,
                command=run.command,
                folder=run.folder,
                level=run.level,
                approved_by=run.approved_by,
                outcome=run.outcome,
                exit_code=run.exit_code,
                duration_ms=run.duration_ms,
                started_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )
        agent_db.db_session.flush()
        stale = [
            run_id
            for (run_id,) in agent_db.db_session.query(AgCommandRun.id)
            .filter(AgCommandRun.user_id == run.user_id, _of_bot(AgCommandRun.bot_id, run.bot_id))
            .order_by(AgCommandRun.id.desc())
            .offset(RUNS_KEPT_PER_BOT)
        ]
        if stale:
            agent_db.db_session.query(AgCommandRun).filter(AgCommandRun.id.in_(stale)).delete(
                synchronize_session=False
            )
        agent_db.db_session.commit()
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not record a command of agent bot %s", run.bot_id)


def list_runs(user_id: str, bot_id: int | None, limit: int) -> list[dict[str, object]]:
    """A bot's latest commands, newest first.

    Raises:
        SQLAlchemyError: The read failed.
    """
    try:
        rows = (
            agent_db.db_session.query(AgCommandRun)
            .filter(AgCommandRun.user_id == user_id, _of_bot(AgCommandRun.bot_id, bot_id))
            .order_by(AgCommandRun.id.desc())
            .limit(limit)
            .all()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        raise
    return [
        {
            "id": row.id,
            "conversation_id": row.conversation_id,
            "engine": row.engine,
            "command": row.command,
            "folder": row.folder,
            "level": row.level,
            "approved_by": row.approved_by,
            "outcome": row.outcome,
            "exit_code": row.exit_code,
            "duration_ms": row.duration_ms,
            "started_at": row.started_at.replace(tzinfo=UTC).isoformat(),
        }
        for row in rows
    ]
