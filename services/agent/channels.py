"""Chat apps: pairing the trader's account in one with a one-time code.

The trader makes a code on the Agent's settings page and sends it to the
OpenAlgo bot in the app, in a private chat, so the API key is never typed
there. Only a code's hash is kept; a code lasts ten minutes and pairs once.
An account that sends five wrong codes within five minutes is refused for
five minutes, which keeps a 12-symbol code out of reach of guessing.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import channel_approvals, events
from utils.logging import get_logger

logger = get_logger(__name__)

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LENGTH = 12
GROUP = 4
LIFE = timedelta(minutes=10)
TRIES = 5
TRY_WINDOW = timedelta(minutes=5)
LOCKED_FOR = timedelta(minutes=5)

WRONG = "That code is not right, or it has expired. Make a new one in OpenAlgo, then send it here."
LOCKED = "Too many wrong codes. Wait five minutes, then send a new one."
NOT_STORED = "OpenAlgo could not save the pairing. Try again in a moment."


@dataclass(frozen=True)
class Code:
    """A code made for the trader, as they type it, and when it stops working."""

    text: str
    expires_at: datetime


@dataclass(frozen=True)
class Pairing:
    """How sending a code went: the trader it paired with, or why it did not."""

    user_id: str | None
    refusal: str | None = None


@dataclass(frozen=True)
class _Open:
    user_id: str
    kind: str
    expires_at: datetime


_lock = threading.Lock()
_codes: dict[str, _Open] = {}
_wrong: dict[tuple[str, str], deque[datetime]] = {}
_locked: dict[tuple[str, str], datetime] = {}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalized(raw: str) -> str:
    """A typed code without spaces, dashes or case, as it was made."""
    return "".join(ch for ch in str(raw or "").upper() if ch.isalnum())


def _shown(text: str) -> str:
    return "-".join(text[i : i + GROUP] for i in range(0, len(text), GROUP))


def new_code(user_id: str, kind: str, now: datetime | None = None) -> Code:
    """A fresh code pairing ``kind`` with the trader; it replaces their earlier one."""
    if kind not in agent_db.CHANNEL_KINDS:
        raise ValueError(f"Unknown chat app {kind!r}")
    now = now or agent_db.utcnow()
    text = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    expires_at = now + LIFE
    with _lock:
        for digest in [
            d for d, held in _codes.items() if (held.user_id, held.kind) == (user_id, kind)
        ]:
            del _codes[digest]
        _codes[_digest(text)] = _Open(user_id, kind, expires_at)
    return Code(_shown(text), expires_at)


def _taken(account: ChannelAccount, raw: str, now: datetime) -> tuple[str | None, str | None]:
    """``(user_id, refusal)``: the code's trader, spent, or why it pairs nobody."""
    key = (account.kind, account.external_id)
    typed = _digest(normalized(raw))
    with _lock:
        for digest in [d for d, held in _codes.items() if held.expires_at <= now]:
            del _codes[digest]
        if _locked.get(key, now) > now:
            return None, LOCKED
        held = _codes.get(typed)
        if held is not None and held.kind == account.kind:
            del _codes[typed]
            _wrong.pop(key, None)
            _locked.pop(key, None)
            return held.user_id, None
        misses = _wrong.setdefault(key, deque())
        misses.append(now)
        while misses and misses[0] <= now - TRY_WINDOW:
            misses.popleft()
        if len(misses) >= TRIES:
            misses.clear()
            _locked[key] = now + LOCKED_FOR
            return None, LOCKED
        return None, WRONG


def burn(raw: str) -> bool:
    """Drop the code ``raw`` is, typed where others can read it: whether there was one."""
    with _lock:
        return _codes.pop(_digest(normalized(raw)), None) is not None


def pair(account: ChannelAccount, raw: str, now: datetime | None = None) -> Pairing:
    """Pair ``account`` with the trader whose code ``raw`` is."""
    user_id, refusal = _taken(account, raw, now or agent_db.utcnow())
    if user_id is None:
        return Pairing(None, refusal)
    if agent_db.pair_channel(user_id, account) is None:
        return Pairing(None, NOT_STORED)
    logger.info("A %s account paired with %s", account.kind, user_id)
    events.channels_changed()
    return Pairing(user_id)


def turn_on(user_id: str, account: ChannelAccount) -> dict | None:
    """Pair ``account`` with the trader with no code, for an app the trader linked to OpenAlgo.

    Returns:
        The pairing, or None when it could not be stored.
    """
    row = agent_db.pair_channel(user_id, account)
    if row is not None:
        logger.info("A %s account paired with %s", account.kind, user_id)
        events.channels_changed()
    return row


def unpair(user_id: str, kind: str) -> bool | None:
    """Remove the trader's pairing with ``kind``: whether there was one, None on failure."""
    removed = agent_db.unpair_channel(user_id, kind)
    if removed:
        channel_approvals.forget_question(kind, user_id)
        events.channels_changed()
    return removed


def still_paired(account: ChannelAccount) -> bool:
    """Whether ``account`` is paired now; False when that could not be read."""
    try:
        return agent_db.channel_link(account.kind, account.external_id, account.chat_id) is not None
    except SQLAlchemyError:
        logger.exception("Could not read whether a %s account is still paired", account.kind)
        return False


def set_trading(user_id: str, kind: str, trading: bool) -> bool | None:
    """Let the pairing with ``kind`` trade, or not: whether there was one, None on failure.

    It only narrows: a turn from the app trades when this and the agent's own
    trading setting are both on, and each order still waits on the trader.
    """
    changed = agent_db.set_channel_trading(user_id, kind, trading)
    if changed:
        events.channels_changed()
    return changed


def set_enabled(user_id: str, kind: str, enabled: bool) -> bool | None:
    """Let the pairing with ``kind`` answer, or pause it: whether there was one, None on failure.

    Off keeps the pairing; each message then gets one line saying the bot is paused there.
    """
    changed = agent_db.set_channel_enabled(user_id, kind, enabled)
    if changed:
        events.channels_changed()
    return changed


def unpair_account(kind: str, external_id: str) -> str | None:
    """Remove an account's pairing, as asked from the app: the trader it had, or None."""
    user_id = agent_db.unpair_account(kind, external_id)
    if user_id is not None:
        channel_approvals.forget_question(kind, user_id)
        events.channels_changed()
    return user_id


def _reset_for_tests() -> None:
    with _lock:
        _codes.clear()
        _wrong.clear()
        _locked.clear()
