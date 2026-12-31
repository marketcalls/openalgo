"""The media addresses connectors answered with in each chat, for the bot to choose from.

A connector's answer that names an image, video or audio clip by address, in
its text or its ``structuredContent``, shows nothing by itself: a model's
schema, a search result or a history listing names sample and thumbnail
addresses beside the real output, and only the bot knows which one the
operator asked for. The addresses are recorded here per chat, and
``show_media`` (:mod:`services.agent.tools.mcp_media`) shows the one the bot
picks.

Security invariants
-------------------

* **Only a connector's answer adds an address.** :func:`record` takes what
  :func:`services.agent.media_found.links_in_answer` found in a ``tools/call``
  answer, which already leaves out every address the call's own arguments
  named.
* **The bot chooses, it never adds.** :func:`find` answers only an address
  recorded for that chat, character for character, so an address the model
  writes, or a recorded one with a query it changed, is never fetched.
* **Bounded.** At most :data:`MAX_PER_CHAT` addresses per chat, the newest
  kept, for at most :data:`MAX_CHATS` chats, each dropped :data:`KEEP_S`
  seconds after its last answer that named one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from services.agent.media_found import MediaRef
from utils.thread_safe_cache import LockedTTLCache

__all__ = ["KEEP_S", "MAX_CHATS", "MAX_PER_CHAT", "Offered", "find", "forget", "record"]

MAX_PER_CHAT = 64
MAX_CHATS = 512
KEEP_S = 24 * 3600


@dataclass(frozen=True, slots=True)
class Offered:
    """One address a connector answered with.

    Attributes:
        ref: The address and the type its ending implies.
        alt: Its description unless the bot gives a caption: the call's
            prompt, else what and whose it is.
    """

    ref: MediaRef
    alt: str


_offered: LockedTTLCache = LockedTTLCache(maxsize=MAX_CHATS, ttl=KEEP_S)


def record(conversation_id: int, offered: Sequence[Offered]) -> None:
    """Add one answer's addresses to its chat's record, newest last.

    An address recorded before moves to the end with its new description.
    """
    if not offered:
        return
    fresh = {item.ref.url for item in offered}
    with _offered.lock:
        before: tuple[Offered, ...] = _offered.get(conversation_id, ())
        kept = (*(item for item in before if item.ref.url not in fresh), *offered)
        _offered[conversation_id] = kept[-MAX_PER_CHAT:]


def find(conversation_id: int, url: str) -> Offered | None:
    """The address a connector answered with in this chat, exactly ``url``, or None."""
    recorded: tuple[Offered, ...] = _offered.get(conversation_id, ())
    return next((item for item in reversed(recorded) if item.ref.url == url), None)


def forget(conversation_id: int) -> None:
    """Drop a chat's record, when the chat is deleted."""
    _offered.pop(conversation_id)


def _reset_for_tests() -> None:
    """Forget every chat's record; each test's chats are its own."""
    _offered.clear()
