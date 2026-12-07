"""A turn the server starts in a chat with no page following it: a check-back's or a
routine's."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class TurnStart:
    """How asking for an unattended turn went.

    ``busy`` is a chat already answering, or every stream slot taken: worth
    asking again soon. Otherwise a turn that did not start says why in
    ``reason``, in words the trader reads.
    """

    started: bool = False
    busy: bool = False
    reason: str = ""


#: Starts a turn as ``(user_id, conversation_id, message, options, origin)``.
#: The message is stored with ``origin`` (``agent_db.MESSAGE_ORIGINS``), never
#: as the trader's words.
TurnStarter = Callable[[str, int, str, dict, str], TurnStart]
