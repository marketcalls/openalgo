"""The agent tables an export reads and an import writes.

The tables are declared in ``database/agent_db.py`` with the others, so one
metadata creates and migrates them all, and these functions use its scoped
session at call time, so they share its release in ``utils/db_sessions.py``.

An import is one transaction: :func:`apply` adds every row in one session and
commits once, so a failure anywhere leaves nothing of the file behind.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_

from database import agent_db
from database.agent_db import (
    AgAudit,
    AgConversation,
    AgImportedCall,
    AgMessage,
    AgSkillChange,
    AgTransfer,
)
from utils.logging import get_logger

logger = get_logger(__name__)

#: The kinds of chat an export carries beside a person's own: a routine run's own
#: chat is left out, as its result is already in the chat it reported into.
EXPORTED_KINDS = ("main", "results")


def _of_bot(column: Any, bot_id: int | None) -> Any:
    return column.is_(None) if bot_id is None else column == bot_id


def _exported_kind(column: Any) -> Any:
    return or_(column.is_(None), column.in_(EXPORTED_KINDS))


@dataclass(frozen=True)
class SkillHistoryRow:
    name: str
    at: datetime
    actor: str
    summary: str
    before: str | None
    after: str | None


def skill_history(user_id: str, bot_key: int) -> list[SkillHistoryRow]:
    """Every kept change to a bot's learned skills, oldest first; ``bot_key`` 0 is the built-in bot.

    Raises:
        SQLAlchemyError: The read failed.
    """
    rows = (
        agent_db.db_session.query(AgSkillChange)
        .filter(AgSkillChange.user_id == user_id, AgSkillChange.bot_id == bot_key)
        .order_by(AgSkillChange.id)
        .all()
    )
    return [
        SkillHistoryRow(row.name, row.at, row.actor, row.summary, row.before, row.after)
        for row in rows
    ]


def bot_calls(user_id: str, bot_id: int | None, limit: int) -> list[agent_db.JournalCall]:
    """A bot's newest ``limit`` call outcomes and decisions, oldest first.

    Raises:
        SQLAlchemyError: The read failed.
    """
    rows = (
        agent_db.db_session.query(AgAudit)
        .filter(
            AgAudit.user_id == user_id,
            _of_bot(AgAudit.bot_id, bot_id),
            AgAudit.phase.in_(("result", "decision")),
        )
        .order_by(AgAudit.ts.desc(), AgAudit.id.desc())
        .limit(limit)
        .all()
    )
    return [
        agent_db.JournalCall(
            id=row.id,
            at=row.ts,
            phase=row.phase,
            tool=row.tool,
            args=row.args,
            risk_verdict=row.risk_verdict,
            ok=row.ok,
            paper=row.paper,
            order_ids=row.order_ids,
            conversation_id=row.conversation_id,
        )
        for row in reversed(rows)
    ]


def imported_calls(
    user_id: str,
    bot_id: int | None,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int,
) -> list[AgImportedCall]:
    """A bot's imported journal calls in ``[start, end)`` (naive UTC), oldest first.

    Raises:
        SQLAlchemyError: The read failed.
    """
    query = agent_db.db_session.query(AgImportedCall).filter(
        AgImportedCall.user_id == user_id, _of_bot(AgImportedCall.bot_id, bot_id)
    )
    if start is not None:
        query = query.filter(AgImportedCall.at >= start)
    if end is not None:
        query = query.filter(AgImportedCall.at < end)
    return query.order_by(AgImportedCall.at, AgImportedCall.id).limit(limit).all()


def bot_chats(
    user_id: str, bot_id: int | None
) -> Iterator[tuple[AgConversation, list[AgMessage]]]:
    """A bot's chats an export carries, oldest first, each with its messages oldest first.

    Raises:
        SQLAlchemyError: A read failed.
    """
    conversations = (
        agent_db.db_session.query(AgConversation)
        .filter(
            AgConversation.user_id == user_id,
            _of_bot(AgConversation.bot_id, bot_id),
            _exported_kind(AgConversation.kind),
        )
        .order_by(AgConversation.id)
        .all()
    )
    for conversation in conversations:
        messages = (
            agent_db.db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation.id)
            .order_by(AgMessage.id)
            .all()
        )
        yield conversation, messages


@dataclass(frozen=True)
class ChatTotals:
    chats: int
    messages: int
    bytes: int


def chat_totals(user_id: str, bot_id: int | None = None, *, every_bot: bool = True) -> ChatTotals:
    """How many chats an export would carry, their messages and about how many bytes.

    Raises:
        SQLAlchemyError: The read failed.
    """
    conversations = agent_db.db_session.query(AgConversation.id).filter(
        AgConversation.user_id == user_id, _exported_kind(AgConversation.kind)
    )
    if not every_bot:
        conversations = conversations.filter(_of_bot(AgConversation.bot_id, bot_id))
    ids = conversations.subquery()
    chats = agent_db.db_session.query(func.count()).select_from(ids).scalar() or 0
    messages, size = (
        agent_db.db_session.query(
            func.count(AgMessage.id), func.coalesce(func.sum(func.length(AgMessage.content)), 0)
        )
        .filter(AgMessage.conversation_id.in_(agent_db.db_session.query(ids.c.id)))
        .one()
    )
    return ChatTotals(int(chats), int(messages or 0), int(size or 0))


def transfer_of(user_id: str, sha256: str) -> AgTransfer | None:
    """The earlier import of the file with this digest, or None.

    Raises:
        SQLAlchemyError: The read failed.
    """
    return (
        agent_db.db_session.query(AgTransfer)
        .filter(AgTransfer.user_id == user_id, AgTransfer.sha256 == sha256)
        .first()
    )


def chat_keys(user_id: str, bot_id: int | None) -> set[tuple[str | None, datetime]]:
    """The title and start of each of a bot's chats, which find a chat imported before.

    Raises:
        SQLAlchemyError: The read failed.
    """
    rows = agent_db.db_session.query(AgConversation.title, AgConversation.created_at).filter(
        AgConversation.user_id == user_id, _of_bot(AgConversation.bot_id, bot_id)
    )
    return {(title, created_at) for title, created_at in rows}


def call_keys(user_id: str, bot_id: int | None) -> set[tuple[datetime, str]]:
    """The time and tool of each call in a bot's journal, its own and imported.

    Raises:
        SQLAlchemyError: The read failed.
    """
    own = agent_db.db_session.query(AgAudit.ts, AgAudit.tool).filter(
        AgAudit.user_id == user_id,
        _of_bot(AgAudit.bot_id, bot_id),
        AgAudit.phase.in_(("result", "decision")),
    )
    brought = agent_db.db_session.query(AgImportedCall.at, AgImportedCall.tool).filter(
        AgImportedCall.user_id == user_id, _of_bot(AgImportedCall.bot_id, bot_id)
    )
    return {(at, tool) for at, tool in own} | {(at, tool) for at, tool in brought}


def main_chat_id(user_id: str, bot_id: int | None) -> int | None:
    """A bot's main chat, or None when it has none yet.

    Raises:
        SQLAlchemyError: The read failed.
    """
    found = (
        agent_db.db_session.query(AgConversation.id)
        .filter(
            AgConversation.user_id == user_id,
            AgConversation.kind == "main",
            _of_bot(AgConversation.bot_id, bot_id),
        )
        .order_by(AgConversation.id)
        .first()
    )
    return None if found is None else int(found[0])
