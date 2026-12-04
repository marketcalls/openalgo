"""What one engine turn is given, and what a protocol module hands back.

A protocol module (``claude_stream.py``) turns a :class:`TurnRequest` into a
spawn line and opening stdin lines, and each stdout line into a :class:`Step`.
``run.py`` owns the process, the threads and the registry around it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from services.agent.frames import Frame

_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,127}")
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


@dataclass(frozen=True)
class TurnRequest:
    """One engine turn, as the chat route asks for it.

    Attributes:
        engine_kind: The spec kind, ``claude_code``.
        conversation_id: The ``ag_conversation`` row.
        message: The trader's text for this turn.
        system_prompt: ``prompts.build_engine_system_prompt(...)``.
        user_message_id: The stored ``ag_message`` row of ``message``, carried
            on the ``start`` frame.
        model: The engine's model id, or None for the CLI's own default.
        effort: The composer's reasoning effort (``off``, ``low``, ``medium``,
            ``high``) or None.
        session_id: The engine session id stored for this conversation, or
            None on its first turn.
        sign_in_command: The sign-in command the Engines panel shows, named in
            the not-signed-in error.
        confinement: The engine's saved confinement state when the turn was
            claimed, for the start log.

    Raises:
        ValueError: A model or session id that could be read as a flag.
    """

    engine_kind: str
    conversation_id: int | str
    message: str
    system_prompt: str
    user_message_id: int | str = ""
    model: str | None = None
    effort: str | None = None
    session_id: str | None = None
    sign_in_command: str | None = None
    confinement: str = "untested"

    def __post_init__(self) -> None:
        if self.model is not None and not _MODEL_ID.fullmatch(self.model):
            raise ValueError("bad engine model id")
        if self.session_id is not None and not _SESSION_ID.fullmatch(self.session_id):
            raise ValueError("bad engine session id")


@dataclass(frozen=True)
class Violation:
    """The engine showed a tool of its own. ``names`` are tool or server names only."""

    reason: str
    names: tuple[str, ...] = ()


@dataclass
class Step:
    """What one stdout line means.

    Attributes:
        frames: Frames for the trader, in order.
        session_id: The engine's session id, when this line reported a new one.
        violation: Set when the line breaks confinement; nothing else in the
            step is used.
        finished: The turn's terminal frames are in ``frames``; stdin closes.
    """

    frames: list[Frame] = field(default_factory=list)
    session_id: str | None = None
    violation: Violation | None = None
    finished: bool = False


class TurnProtocol(Protocol):
    """One engine's wire protocol for one turn. Called only on the turn's ``-out`` thread."""

    def launch(self, run_folder: Path, env: Mapping[str, str]) -> list[str]:
        """Write the run files into ``run_folder`` and return the arguments after the program."""
        ...

    def opening(self) -> list[bytes]:
        """The stdin lines sent once the child has started."""
        ...

    def on_line(self, line: bytes) -> Step:
        """One stdout line, without its newline."""
        ...

    def on_exit(self, returncode: int | None) -> list[Frame]:
        """The terminal frames for a child that exited before its turn finished."""
        ...


class PumpHandle(Protocol):
    """The facts ``stream._pump`` reads about a running turn."""

    run_id: str
    finished: bool
