"""Calls waiting on the trader's approval, offered as buttons in a paired chat app.

Each waiting call is held under a random token that its buttons carry. A press
is taken once, and only for the trader the call belongs to.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

LIFE_SECONDS = 24 * 3600.0
LIMIT = 64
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


def _reset_for_tests() -> None:
    _held.clear()
