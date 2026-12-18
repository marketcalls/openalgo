"""What waits on the trader in a paired chat app: calls to approve, and a report's question.

Each waiting call is held under a random token that its buttons carry. A press
is taken once, and only for the trader the call belongs to.

A routine's report that asks, sent to a chat app, is held for that app's next
message from the trader, which answers it in the chat the report is in. A
pairing switched off (:func:`answers`) is never asked and answers nothing.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

LIFE_SECONDS = 24 * 3600.0
LIMIT = 64
#: How long the next message in a chat app answers a report's question sent there.
QUESTION_LIFE_SECONDS = 30 * 60.0
TOKEN_BYTES = 9


@dataclass(frozen=True)
class Waiting:
    """A call waiting on the trader, as a chat app offers it.

    ``request_id`` names an engine turn's request. Without one the call is an
    API run paused on approval, resumed from ``session_id`` with ``calls``,
    its ``(tool call id, tool name)`` pairs. ``can_save`` offers Always allow,
    for a command shown whole that holds no key.
    """

    user_id: str
    conversation_id: int
    run_id: str
    text: str
    can_approve: bool
    trading: bool
    request_id: str | None = None
    session_id: str = ""
    calls: tuple[tuple[str, str], ...] = ()
    can_save: bool = False


_held: dict[str, tuple[Waiting, float]] = {}


def answers(link: Mapping[str, Any]) -> bool:
    """Whether a chat-app pairing answers: its switch (``enabled``) is on."""
    return link.get("enabled") is True


def hold(waiting: Waiting, now: float | None = None) -> str:
    """Hold ``waiting`` for its buttons: the token they carry."""
    now = time.monotonic() if now is None else now
    for token in list(_held):
        entry = _held.get(token)
        if entry is not None and now - entry[1] >= LIFE_SECONDS:
            _held.pop(token, None)
    for token in list(_held)[: max(0, len(_held) - LIMIT + 1)]:
        _held.pop(token, None)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    _held[token] = (waiting, now)
    return token


def peek(token: str, user_id: str, now: float | None = None) -> Waiting | None:
    """The call a press would answer, left held, and only for its own trader; None otherwise."""
    now = time.monotonic() if now is None else now
    entry = _held.get(token)
    if entry is None or entry[0].user_id != user_id or now - entry[1] >= LIFE_SECONDS:
        return None
    return entry[0]


def take(token: str, user_id: str, now: float | None = None) -> Waiting | None:
    """The call a press answers, once, and only for its own trader; None otherwise."""
    now = time.monotonic() if now is None else now
    entry = _held.get(token)
    if entry is None or entry[0].user_id != user_id:
        return None
    if _held.pop(token, None) is not entry:
        return None
    waiting, held_at = entry
    return waiting if now - held_at < LIFE_SECONDS else None


@dataclass(frozen=True)
class HeldQuestion:
    """A report's question a chat app's next message answers, and when it was first held."""

    request_id: str
    held_at: float


_questions: dict[tuple[str, str], HeldQuestion] = {}


def hold_question(kind: str, user_id: str, request_id: str, now: float | None = None) -> None:
    """Let the trader's next message in chat app ``kind`` answer the question of ``request_id``.

    A newer question replaces the one held before it.
    """
    _questions[(kind, user_id)] = HeldQuestion(request_id, time.monotonic() if now is None else now)


def take_question(kind: str, user_id: str, now: float | None = None) -> HeldQuestion | None:
    """The question this message answers, once; None when none is held or its life is over."""
    held = _questions.pop((kind, user_id), None)
    if held is None:
        return None
    now = time.monotonic() if now is None else now
    return held if now - held.held_at < QUESTION_LIFE_SECONDS else None


def give_back_question(kind: str, user_id: str, held: HeldQuestion) -> None:
    """Hold ``held`` again for the next message, with the life it had; a newer question held
    meanwhile stays."""
    _questions.setdefault((kind, user_id), held)


def is_held(token: str) -> bool:
    """Whether a press of ``token`` would still answer its call."""
    return token in _held


def give_back(token: str, waiting: Waiting, now: float | None = None) -> None:
    """Hold ``waiting`` under its token again, after a press that failed for a passing reason."""
    _held[token] = (waiting, time.monotonic() if now is None else now)


def _reset_for_tests() -> None:
    _held.clear()
    _questions.clear()
