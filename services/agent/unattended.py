"""A turn the server starts in a chat with no page following it: a check-back's, a
routine's, or one a chat app asked for."""

from __future__ import annotations

from collections.abc import Callable, Iterable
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


@dataclass(frozen=True)
class FollowedTurn:
    """A turn a chat app asked for, and its frames while it runs.

    ``frames`` is None when the turn did not start. Otherwise it yields the
    turn's ``data:`` frames to its end, and must be closed: until it is, the
    turn counts as followed, so a call that waits on the trader keeps it going.
    """

    start: TurnStart
    frames: Iterable[str] | None


#: Starts a turn of the trader's own words sent from a chat app, as
#: ``(user_id, conversation_id, message, trading)``.
ChannelTurnStarter = Callable[[str, int, str, bool], FollowedTurn]


@dataclass(frozen=True)
class ChannelResume:
    """The trader's answer, pressed in a chat app, to an API run paused on approval.

    ``calls`` are the paused run's ``(tool call id, tool name)`` pairs; the one
    answer applies to all of them.
    """

    run_id: str
    session_id: str
    calls: tuple[tuple[str, str], ...]
    approved: bool


#: Resumes a paused run with a chat app's answer, as
#: ``(user_id, conversation_id, resume, trading)``.
ChannelResumeStarter = Callable[[str, int, ChannelResume, bool], FollowedTurn]
