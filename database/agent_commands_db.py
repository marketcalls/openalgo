"""Where a bot's command settings, saved commands and command record are kept.

A bot with a row keeps its settings in ``ag_bot``; the built-in bot, which has
none, keeps them in ``ag_setting``. Saved commands are ``ag_command_rule`` rows
and the record is ``ag_command_run``. ``bot_id`` None is the built-in bot
throughout.

Every read that gates a command fails closed: a settings read that fails reads
as off, and a saved-command lookup that fails matches nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_db import (
    COMMAND_LEVELS,
    AgBot,
    AgBotChange,
    AgCommandRule,
    AgCommandRun,
    AgConversation,
)
from utils.logging import get_logger

logger = get_logger(__name__)

#: The level a bot starts at once the trader turns commands on.
START_LEVEL = "full"
#: The level a stored value outside COMMAND_LEVELS is read as.
UNKNOWN_LEVEL = "ask"
MAX_RULES_PER_BOT = 200
RUNS_KEPT_PER_BOT = 1000
CHANGE_ACTOR = "person"


@dataclass(frozen=True)
class StoredCommands:
    """A bot's command settings as stored.

    Attributes:
        on: Commands are on for the bot.
        level: One of COMMAND_LEVELS.
        folder: The folder the trader chose, None for the bot's own.
    """

    on: bool
    level: str
    folder: str | None


OFF = StoredCommands(on=False, level=START_LEVEL, folder=None)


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


def level_of(value: object) -> str:
    """A stored level, with any value outside COMMAND_LEVELS read as ``ask``."""
    return value if isinstance(value, str) and value in COMMAND_LEVELS else UNKNOWN_LEVEL


_BUILTIN_ON = "builtin_commands_on"
_BUILTIN_LEVEL = "builtin_command_level"
_BUILTIN_FOLDER = "builtin_command_folder"


def builtin_commands() -> StoredCommands:
    """The built-in bot's command settings: the one read of where they are kept."""
    on = agent_db.get_setting(_BUILTIN_ON) == "1"
    level = agent_db.get_setting(_BUILTIN_LEVEL)
    folder = agent_db.get_setting(_BUILTIN_FOLDER)
    return StoredCommands(
        on=on, level=START_LEVEL if level is None else level_of(level), folder=folder or None
    )


def save_builtin_commands(stored: StoredCommands) -> bool:
    """Store the built-in bot's command settings: the one write of where they are kept."""
    pairs = (
        (_BUILTIN_ON, "1" if stored.on else "0"),
        (_BUILTIN_LEVEL, stored.level),
        (_BUILTIN_FOLDER, stored.folder or ""),
    )
    return all(agent_db.set_setting(key, value) for key, value in pairs)


def stored_commands(bot_id: int | None, user_id: str) -> StoredCommands:
    """A bot's command settings; :data:`OFF` when they cannot be read.

    Raises:
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
    """
    if bot_id is None:
        return builtin_commands()
    try:
        row = (
            agent_db.db_session.query(AgBot.commands_on, AgBot.command_level, AgBot.command_folder)
            .filter_by(id=bot_id, user_id=user_id)
            .first()
        )
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not read the command settings of agent bot %s", bot_id)
        return OFF
    if row is None:
        raise BotNotFound(bot_id)
    return StoredCommands(on=row[0] is True, level=level_of(row[1]), folder=row[2] or None)


def save_commands(
    bot_id: int | None, user_id: str, stored: StoredCommands, changes: list[agent_db.BotChange]
) -> bool:
    """Store a bot's command settings, with its history rows for a bot with a row.

    Returns:
        True when stored.

    Raises:
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
    """
    if bot_id is None:
        return save_builtin_commands(stored)
    try:
        now = agent_db.utcnow()
        updated = (
            agent_db.db_session.query(AgBot)
            .filter_by(id=bot_id, user_id=user_id)
            .update(
                {
                    AgBot.commands_on: stored.on,
                    AgBot.command_level: stored.level,
                    AgBot.command_folder: stored.folder,
                    AgBot.updated_at: now,
                },
                synchronize_session=False,
            )
        )
        if not updated:
            agent_db.db_session.rollback()
            raise BotNotFound(bot_id)
        for change in changes:
            agent_db.db_session.add(
                AgBotChange(
                    user_id=user_id,
                    bot_id=bot_id,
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
    """A chat's own level (None follows its bot) and the bot it belongs to."""

    level: str | None
    bot_id: int | None


def chat_level(conversation_id: int, user_id: str) -> ChatLevel | None:
    """A chat's own level and its bot; None when there is no such chat.

    Raises:
        SQLAlchemyError: The read failed.
    """
    try:
        row = (
            agent_db.db_session.query(AgConversation.command_level, AgConversation.bot_id)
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
    )


def set_conversation_level(conversation_id: int, user_id: str, level: str | None) -> bool:
    """Store a chat's own level, None to follow its bot. False when there is no such chat.

    Raises:
        SQLAlchemyError: The write failed.
    """
    try:
        updated = (
            agent_db.db_session.query(AgConversation)
            .filter_by(id=conversation_id, user_id=user_id)
            .update({AgConversation.command_level: level}, synchronize_session=False)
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
