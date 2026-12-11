"""The trader's inbox: what each turn nobody watched did, and what could not start.

A check-back's, a routine's or a watch's turn leaves one line when its answer
is stored: what it found, or that it waits on the trader's approval. A
check-back or a routine run that could not start leaves one saying why, and an
engine whose safety Test after an update did not pass leaves one saying what to
do. The page lists them with the unread ones counted, and opening a chat reads
its lines. Each line also goes out as a bot report, to the alert channels the
trader routed "Bot reports" to on the /alerts page. A report carries the
answer as plain text laid out for a phone, its tables as lines rather than
pipes, where the page's line is the answer on one line.
"""

from __future__ import annotations

import re

from database import agent_db
from events.agent_events import BotReportEvent
from services.agent import bots, chat_markdown, events
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)

PREVIEW_CHARS = 600
SUBJECT_CHARS = 200
ENGINE_ORIGIN = "engine"
#: Who an engine's line is from: no bot, but the engines' safety test.
ENGINE_SENDER = "Engine safety test"
NO_ANSWER = "The turn ended without an answer."
WAITS = "It waits on your approval of a call in the chat."
COMMAND_WAITS = "A command waits on your approval in the chat: {command}"
REPORT_CUT = "The rest of the answer is in the chat in OpenAlgo."

_MARKER = re.compile(r"^\[[^\]\n]{1,20}\]\s*")


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else f"{flat[: limit - 3].rstrip()}..."


def _report_of(answer: str) -> str:
    """An answer as a bot report carries it: plain text laid out for a phone, cut between rows."""
    first, *rest = chat_markdown.messages(answer, PREVIEW_CHARS, chat_markdown.PLAIN) or [""]
    return f"{first}\n\n{REPORT_CUT}" if rest else first


def subject_of(opening: str) -> str:
    """The opening a turn started with, without its ``[Routine]`` style marker."""
    return _one_line(_MARKER.sub("", str(opening or "").strip(), count=1), SUBJECT_CHARS)


def _bot_of(conversation_id: int, user_id: str) -> int | None:
    row = agent_db.get_conversation(conversation_id, user_id)
    bot_id = None if row is None else row.bot_id
    return None if bot_id is None else int(bot_id)


def _bot_name(bot_id: int | None, user_id: str) -> str:
    try:
        found = bots.by_id(bot_id, user_id)
    except bots.BotUnreadable:
        return ""
    return "" if found is None else found.name


def _add(
    user_id: str,
    bot_id: int | None,
    conversation_id: int | None,
    line: agent_db.NewInboxLine,
    report: str,
) -> None:
    if agent_db.add_inbox_line(user_id, bot_id, conversation_id, line) is None:
        return
    events.inbox_changed()
    sender = ENGINE_SENDER if line.origin == ENGINE_ORIGIN else _bot_name(bot_id, user_id)
    bus.publish(
        BotReportEvent(
            username=user_id,
            bot=sender,
            kind=line.kind,
            origin=line.origin,
            subject=line.subject,
            text=report,
        )
    )


def turn_ended(
    user_id: str,
    conversation_id: int,
    origin: str,
    opening: str,
    *,
    paused: bool,
    answer: str,
    link: str | None = None,
) -> None:
    """Leave the line of an unattended turn whose answer was just stored. Never raises.

    Args:
        link: An OpenAlgo page the line points to, such as a connector the
            turn found needing a sign-in.
    """
    try:
        text = _one_line(answer, PREVIEW_CHARS)
        report = _report_of(answer)
        if paused:
            text = f"{text} {WAITS}".strip()
            report = f"{report}\n\n{WAITS}".strip()
        _add(
            user_id,
            _bot_of(conversation_id, user_id),
            conversation_id,
            agent_db.NewInboxLine(
                kind="approval" if paused else "result",
                origin=origin,
                subject=subject_of(opening),
                text=text or NO_ANSWER,
                link=link,
            ),
            report or NO_ANSWER,
        )
    except Exception:
        logger.exception("Could not leave the inbox line of an unattended turn")


def command_waits(
    user_id: str, conversation_id: int, origin: str, opening: str, frame: dict
) -> None:
    """Leave the line of a command card an unattended turn waits on. Never raises."""
    try:
        args = frame.get("args") if isinstance(frame.get("args"), dict) else {}
        said = COMMAND_WAITS.format(command=str(args.get("command") or ""))
        _add(
            user_id,
            _bot_of(conversation_id, user_id),
            conversation_id,
            agent_db.NewInboxLine(
                kind="approval",
                origin=origin,
                subject=subject_of(opening),
                text=_one_line(said, PREVIEW_CHARS),
            ),
            said,
        )
    except Exception:
        logger.exception("Could not leave the inbox line of a waiting command")


def engine_notice(user_id: str, subject: str, text: str, link: str) -> None:
    """Leave the line of an engine that needs the trader, with no chat or bot. Never raises."""
    try:
        _add(
            user_id,
            None,
            None,
            agent_db.NewInboxLine(
                kind="result",
                origin=ENGINE_ORIGIN,
                subject=_one_line(subject, SUBJECT_CHARS),
                text=_one_line(text, PREVIEW_CHARS),
                link=link,
            ),
            text,
        )
    except Exception:
        logger.exception("Could not leave the inbox line of an engine")


def start_failed(
    user_id: str,
    conversation_id: int | None,
    origin: str,
    subject: str,
    reason: str,
    bot_id: int | None = None,
) -> None:
    """Leave the line of a check-back or a run that could not start. Never raises."""
    try:
        if conversation_id is not None:
            bot_id = _bot_of(conversation_id, user_id)
        line = agent_db.NewInboxLine(
            kind="failed",
            origin=origin,
            subject=_one_line(subject, SUBJECT_CHARS),
            text=_one_line(reason, PREVIEW_CHARS) or "It could not start.",
        )
        _add(user_id, bot_id, conversation_id, line, line.text)
    except Exception:
        logger.exception("Could not leave the inbox line of a start that failed")
