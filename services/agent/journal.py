"""A bot's journal: what it did on one IST day.

The day's tool calls that change something, each with how it ended and whether
it ran on paper, and those brought from another OpenAlgo with an agent file;
the answers it gave, each cut to a line; and what its model
calls spent. Read from the trade audit, the chats and the usage ledger, never
written: deleting a chat takes its answers out of the journal and leaves its
calls and spend, as it leaves them in the audit and the month's usage.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from database import agent_db, agent_transfer_db
from services.agent import memory
from utils.logging import get_logger

logger = get_logger(__name__)

DAY_ZONE = ZoneInfo("Asia/Kolkata")
ROWS = 300
REPLY_CHARS = 240
TOOLS_SHOWN = 6
ARGS_SHOWN = 8
ARG_CHARS = 40
FIRST_ARGS = ("action", "quantity", "symbol", "exchange", "price_type", "price", "trigger_price")

DONE = "done"
FAILED = "failed"
BLOCKED = "blocked"
APPROVED = "approved"
DECLINED = "declined"


@dataclass(frozen=True, slots=True)
class Call:
    """A tool call that changes something, or the trader's answer to one."""

    id: int
    at: datetime
    tool: str
    line: str
    outcome: str
    paper: bool | None
    order_ids: list[str]
    conversation_id: int | None
    chat: str | None
    chat_deleted: bool
    #: Brought from another OpenAlgo with an agent file: ``chat`` is its chat's
    #: title there, and nothing here links to it.
    imported: bool = False


@dataclass(frozen=True, slots=True)
class Reply:
    """One answer, cut to :data:`REPLY_CHARS`, with the tools it used."""

    id: int
    at: datetime
    conversation_id: int
    chat: str | None
    text: str
    tools: list[str]


@dataclass(frozen=True, slots=True)
class Day:
    """One IST day of a bot's journal; ``next`` is None on today."""

    day: date
    previous: date
    next: date | None
    calls: list[Call]
    more_calls: bool
    replies: list[Reply]
    more_replies: bool
    spend: list[agent_db.JournalSpend]


def today() -> date:
    return datetime.now(DAY_ZONE).date()


def parse_day(text: str | None) -> date | None:
    """The day ``text`` names (``YYYY-MM-DD``), today when it is empty; None when it is not
    a date or is after today."""
    if not text:
        return today()
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    return None if day > today() else day


def bounds(day: date) -> tuple[datetime, datetime]:
    """``day`` in IST as ``[start, end)`` in naive UTC, as the tables store time."""
    start = datetime.combine(day, time.min, tzinfo=DAY_ZONE).astimezone(UTC).replace(tzinfo=None)
    return start, start + timedelta(days=1)


def outcome(call: agent_db.JournalCall) -> str:
    if call.phase == "decision":
        return APPROVED if call.ok else DECLINED
    if (call.risk_verdict or "").startswith("block:"):
        return BLOCKED
    return DONE if call.ok else FAILED


def args_line(args: Any) -> str:
    """The arguments a call was made with, order fields first, empty ones left out."""
    if not isinstance(args, dict):
        return ""
    keys = [key for key in FIRST_ARGS if key in args]
    keys += [key for key in args if key not in FIRST_ARGS]
    shown = []
    for key in keys:
        value = args[key]
        if value is None or value == "" or value == 0 or isinstance(value, dict | list):
            continue
        text = memory.clean(str(value))
        if len(text) > ARG_CHARS:
            text = text[:ARG_CHARS] + agent_db.ELLIPSIS
        shown.append(f"{key}={text}")
        if len(shown) == ARGS_SHOWN:
            break
    return " ".join(shown)


def excerpt(content: str) -> str:
    text = memory.clean(content)
    return text if len(text) <= REPLY_CHARS else text[:REPLY_CHARS] + agent_db.ELLIPSIS


def tool_names(tools: Any) -> list[str]:
    names: list[str] = []
    for step in tools if isinstance(tools, list) else []:
        name = step.get("name") if isinstance(step, dict) else None
        if isinstance(name, str) and name and name not in names:
            names.append(name)
        if len(names) == TOOLS_SHOWN:
            break
    return names


def _own(call: agent_db.JournalCall, titles: dict[int, str | None]) -> Call:
    return Call(
        id=call.id,
        at=call.at,
        tool=call.tool,
        line=args_line(call.args),
        outcome=outcome(call),
        paper=call.paper,
        order_ids=[str(order_id) for order_id in call.order_ids or []],
        conversation_id=call.conversation_id,
        chat=titles.get(call.conversation_id) if call.conversation_id else None,
        chat_deleted=call.conversation_id is not None and call.conversation_id not in titles,
    )


def _imported(row: agent_db.AgImportedCall) -> Call:
    return Call(
        id=row.id,
        at=row.at,
        tool=row.tool,
        line=row.line,
        outcome=row.outcome,
        paper=row.paper,
        order_ids=[str(order_id) for order_id in row.order_ids or []],
        conversation_id=None,
        chat=row.chat,
        chat_deleted=False,
        imported=True,
    )


def read(user_id: str, bot_id: int | None, day: date) -> Day | None:
    """The journal of ``bot_id`` (None: the built-in bot) on ``day``; None when the store
    cannot be read."""
    start, end = bounds(day)
    try:
        calls = agent_db.journal_calls(user_id, bot_id, start, end, ROWS + 1)
        brought = agent_transfer_db.imported_calls(
            user_id, bot_id, start=start, end=end, limit=ROWS + 1
        )
        replies = agent_db.journal_replies(user_id, bot_id, start, end, ROWS + 1)
        spend = agent_db.journal_spend(user_id, bot_id, start, end)
        titles = agent_db.conversation_titles(
            user_id, (call.conversation_id for call in calls if call.conversation_id is not None)
        )
    except Exception:
        agent_db.db_session.rollback()
        logger.exception("Could not read the journal of bot %s", bot_id)
        return None
    shown = sorted(
        [*(_own(call, titles) for call in calls), *map(_imported, brought)],
        key=lambda call: call.at,
    )
    return Day(
        day=day,
        previous=day - timedelta(days=1),
        next=None if day >= today() else day + timedelta(days=1),
        calls=shown[:ROWS],
        more_calls=len(shown) > ROWS,
        replies=[
            Reply(
                id=reply.id,
                at=reply.at,
                conversation_id=reply.conversation_id,
                chat=reply.title,
                text=excerpt(reply.content),
                tools=tool_names(reply.tools),
            )
            for reply in replies[:ROWS]
        ],
        more_replies=len(replies) > ROWS,
        spend=spend,
    )


def _utc(at: datetime) -> str:
    return at.replace(tzinfo=UTC).isoformat()


def to_dict(day: Day) -> dict[str, Any]:
    return {
        "day": day.day.isoformat(),
        "previous": day.previous.isoformat(),
        "next": day.next.isoformat() if day.next else None,
        "calls": [
            {
                "id": call.id,
                "at": _utc(call.at),
                "tool": call.tool,
                "line": call.line,
                "outcome": call.outcome,
                "paper": call.paper,
                "order_ids": call.order_ids,
                "conversation_id": None if call.chat_deleted else call.conversation_id,
                "chat": call.chat,
                "chat_deleted": call.chat_deleted,
                "imported": call.imported,
            }
            for call in day.calls
        ],
        "more_calls": day.more_calls,
        "replies": [
            {
                "id": reply.id,
                "at": _utc(reply.at),
                "conversation_id": reply.conversation_id,
                "chat": reply.chat,
                "text": reply.text,
                "tools": reply.tools,
            }
            for reply in day.replies
        ],
        "more_replies": day.more_replies,
        "spend": [
            {
                "kind": row.kind,
                "billing": row.billing,
                "calls": row.calls,
                "unpriced": row.unpriced,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "cost_usd": row.cost_usd,
            }
            for row in day.spend
        ],
    }
