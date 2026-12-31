"""What a chat's prompt says about its bot, held steady between its turns.

A provider caches the prompt it was sent, and any change to it makes the next
request write the cached copy again, which costs twice what reading it does.
A bot's name, its learned skills and its notes change as it works: it saves a
note, learns a skill or renames itself, and the tool's reply already tells it
what changed. So a chat keeps the copy its first turn read for as long as it
stays active, and reads them again after an hour without a turn, when the
provider's cache has expired anyway, or on a new day, when notes kept until
the day before drop out. A change the trader makes from a bot's panel is
meant to apply at once, so it drops that bot's copies.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from services.agent import prompts
from utils.thread_safe_cache import LockedTTLCache

QUIET_SECONDS = 3600
MAX_CHATS = 2048


@dataclass(frozen=True)
class BotContext:
    """The parts of a bot's prompt that its own tools change.

    Attributes:
        name: The bot's name.
        skills: The index of its learned skills, or None when it has none.
        notes: Its notes, or None when it has none.
    """

    name: str
    skills: prompts.PromptSection | None
    notes: prompts.PromptSection | None


_held: LockedTTLCache = LockedTTLCache(maxsize=MAX_CHATS, ttl=QUIET_SECONDS)
#: Bumped by :func:`release`; a copy read under an older one is never kept.
_generation: dict[tuple[str, int], int] = {}


def held(
    user_id: str,
    conversation_id: int,
    bot_key: int,
    read: Callable[[], BotContext],
    today: date | None = None,
) -> BotContext:
    """The bot's context as this chat first read it today, or ``read()`` after an hour's quiet.

    Every turn starts the hour again, and a new day reads it again. A copy read
    while :func:`release` ran is used for this turn but not kept.

    Args:
        user_id: The trader whose chat this is.
        conversation_id: The chat.
        bot_key: The bot whose context it is (``memory.owner_bot`` of its id).
        read: Reads the bot's context now.
        today: The day the notes are shown for; the notes' own default when None.

    Returns:
        The context this turn's prompt uses.
    """
    key = (user_id, conversation_id, bot_key)
    owner = (user_id, bot_key)
    day = today or date.today()
    with _held.lock:
        generation = _generation.get(owner, 0)
        entry = _held.get(key)
    if entry is not None and entry[:2] == (generation, day):
        context: BotContext = entry[2]
    else:
        context = read()
    with _held.lock:
        if _generation.get(owner, 0) == generation:
            _held[key] = (generation, day, context)
    return context


def release(user_id: str, bot_key: int) -> None:
    """Make every chat of a bot read its context again on its next turn."""
    owner = (user_id, bot_key)
    with _held.lock:
        _generation[owner] = _generation.get(owner, 0) + 1


def _reset_for_tests() -> None:
    """Forget every held context; each test's database is a file of its own."""
    with _held.lock:
        _held.clear()
        _generation.clear()
