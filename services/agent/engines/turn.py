"""What one engine turn is given, and what a protocol module hands back.

A protocol module (``claude_stream.py``, ``codex_stream.py``) turns a
:class:`TurnRequest` into a spawn line and opening stdin lines, and each stdout
line into a :class:`Step`. ``run.py`` owns the process, the threads and the
registry around it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from services.agent.frames import Frame

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.commands.engine import EngineCommands

#: The longest model id a turn takes, whole: an engine's listing offers no
#: longer one (``model_id_ok``).
MAX_MODEL_ID_CHARS = 128
_MODEL_ID = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]{{0,{MAX_MODEL_ID_CHARS - 1}}}")
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def model_id_ok(model: str) -> bool:
    """Whether a turn takes ``model``: no flag lookalike, at most
    :data:`MAX_MODEL_ID_CHARS` characters."""
    return _MODEL_ID.fullmatch(model) is not None


class BridgeMount(Protocol):
    """The OpenAlgo bridge as one turn mounts it: ``bridge_host.BridgeSession``.

    The run closes it when the turn ends, so a call after that is refused.
    """

    name: str
    tool_names: tuple[str, ...]

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        """Every tool as the CLI names it, ``mcp__<name>__<tool>``."""
        ...

    @property
    def mcp_server(self) -> dict[str, Any]:
        """The stdio server entry mounted under :attr:`name`."""
        ...

    @property
    def mcp_http(self) -> dict[str, Any]:
        """The HTTP endpoint mounted under :attr:`name` for an ``acp_http`` engine:
        ``url`` and ``headers``, its bearer among them."""
        ...

    def bare_name(self, qualified: str) -> str | None:
        """The bridge tool ``qualified`` names, or None for anything else."""
        ...

    @property
    def listed(self) -> bool:
        """Whether the engine has asked this session for its tool list. Never blocks."""
        ...

    def announce(self, tool: str, arguments: object) -> None:
        """The turn's stream announced a call of ``tool`` with ``arguments``: with
        ``Confinement.calls_announced``, the bridge runs one such call. Never blocks."""
        ...

    def received(self, tool: str) -> int:
        """How many calls of ``tool`` reached the bridge this turn, refused ones
        included. Never blocks."""
        ...

    def take_frames(self, tool: str, arguments: object) -> list[Frame]:
        """The viz, ui and media frames of the finished call of ``tool`` with
        ``arguments``; every other call's frames stay. Never blocks."""
        ...

    def take_declined(self, tool: str, arguments: object) -> bool:
        """Whether the finished call of ``tool`` with ``arguments`` ran nothing
        because the trader declined it, it expired, or the turn moved on while it
        waited. Answers once per such call. Never blocks."""
        ...

    def attach(self, run_id: str, engine_kind: str) -> None:
        """Name the turn the bridge serves, so a gated call can ask the trader."""
        ...

    def take_live_frames(self) -> list[Frame]:
        """The ``engine_request`` and ``engine_request_resolved`` frames not yet taken.
        Never blocks."""
        ...

    def note_web(self, urls: Iterable[str]) -> None:
        """Record pages the engine's own web steps returned or opened this turn, so
        ``render_ui`` may cite them. Never blocks."""
        ...

    def close(self, source: str = "turn_end") -> None:
        """Revoke the token and deny any request still waiting with ``source``
        (``turn_end`` or ``disconnect``); idempotent and never blocks."""
        ...


@dataclass(frozen=True)
class TurnImage:
    """An image the trader attached, sent to the engine beside the message.

    Attributes:
        mime: The media type its bytes sniff as, such as ``image/png``.
        data: Its bytes, base64-encoded.
    """

    mime: str
    data: str


@dataclass(frozen=True)
class TurnDocument:
    """A PDF the trader attached, sent to the engine beside the message.

    Attributes:
        name: Its filename, a label the engine is shown.
        mime: ``application/pdf``.
        data: Its bytes, base64-encoded.
    """

    name: str
    mime: str
    data: str


@dataclass(frozen=True)
class TurnRequest:
    """One engine turn, as the chat route asks for it.

    Attributes:
        engine_kind: The spec kind, ``claude_code``.
        conversation_id: The ``ag_conversation`` row, or the safety Test's own
            id, which names no row.
        message: The trader's text for this turn, with the blocks of any
            text files attached to it.
        images: The images attached to the message, in order.
        documents: The PDFs attached to the message, in order.
        system_prompt: ``prompts.build_engine_system_prompt(...)``.
        user_message_id: The stored ``ag_message`` row of ``message``, carried
            on the ``start`` frame.
        model: The engine's model id, or None for the CLI's own default.
        effort: The composer's reasoning effort (``off``, ``low``, ``medium``,
            ``high``) or None.
        session_id: The engine session id stored for this conversation, or
            None on its first turn.
        sign_in_command: The sign-in command Agent settings shows, named in
            the not-signed-in error.
        confinement: The engine's saved confinement state when the turn was
            claimed, for the start log.
        bridge: The OpenAlgo bridge session the turn mounts, the only tool
            surface it has; None for a turn with no tools at all. The run
            owns it once claimed and closes it when the turn ends.
        web: The engine's own web tools (``Confinement.web_tools``) are on
            this turn, beside the bridge. The run then starts the program
            behind its own egress guard.
        compact: The turn only condenses the session it resumes, at the
            trader's request: no question, no tools, and ``message`` unused.
            The engine's own command for it is the only thing sent.
        background: The server started the turn on its own (a routine's run,
            a check-back, a safety Test after an update), so it takes a
            background engine slot, never one of the trader's (``engines.run``).
        commands: The commands the turn may run with the engine's own shell
            tool, and the cards that ask for them; None keeps the shell off.

    Raises:
        ValueError: A model or session id that could be read as a flag, or a
            compaction with no session to resume, with tools or with images.
    """

    engine_kind: str
    conversation_id: int | str
    message: str
    system_prompt: str
    images: tuple[TurnImage, ...] = ()
    documents: tuple[TurnDocument, ...] = ()
    user_message_id: int | str = ""
    model: str | None = None
    effort: str | None = None
    session_id: str | None = None
    sign_in_command: str | None = None
    confinement: str = "untested"
    bridge: BridgeMount | None = None
    web: bool = False
    compact: bool = False
    background: bool = False
    commands: EngineCommands | None = None

    def __post_init__(self) -> None:
        if self.model is not None and not model_id_ok(self.model):
            raise ValueError("bad engine model id")
        if self.session_id is not None and not _SESSION_ID.fullmatch(self.session_id):
            raise ValueError("bad engine session id")
        if self.compact and (
            self.session_id is None
            or self.bridge is not None
            or self.web
            or self.images
            or self.documents
        ):
            raise ValueError("a compaction resumes a session and has no tools or files")


@dataclass(frozen=True)
class Violation:
    """The engine showed a tool of its own. ``names`` are tool or server names only."""

    reason: str
    names: tuple[str, ...] = ()


@dataclass
class Step:
    """What one stdout line, or one tick, means.

    Attributes:
        frames: Frames for the trader, in order.
        session_id: The engine's session id, when this line reported a new one.
        violation: Set when the line breaks confinement; nothing else in the
            step is used.
        finished: The turn's terminal frames are in ``frames``; stdin closes.
        kill: With ``finished``: the launch check refused the turn, so the
            tree is killed before the frames are sent.
        send: Lines for the CLI's stdin, each ending in a newline, written in
            order before stdin closes.
        relaunch: Stop this process and start the CLI again with what
            :meth:`TurnProtocol.launch` returns next; the frames are dropped.
        engine_said: The engine's own words for the failure an error frame in
            ``frames`` explains, keys and account ids masked: for the log,
            never for the trader.
    """

    frames: list[Frame] = field(default_factory=list)
    session_id: str | None = None
    violation: Violation | None = None
    finished: bool = False
    kill: bool = False
    send: list[bytes] = field(default_factory=list)
    relaunch: bool = False
    engine_said: str | None = None


#: How long a stopped turn usually gets to end itself before its tree is killed.
INTERRUPT_GRACE_S = 0.75


def never() -> bool:
    """A Stop that never comes, for a launch outside a runner."""
    return False


@dataclass(frozen=True)
class Launched:
    """How a turn's program was started: its argv, environment and folder."""

    argv: tuple[str, ...]
    env: Mapping[str, str]
    cwd: Path


class TurnProtocol(Protocol):
    """One engine's wire protocol for one turn. Called only on the turn's ``-out`` thread."""

    def launch(
        self,
        run_folder: Path,
        env: MutableMapping[str, str],
        cancelled: Callable[[], bool] = never,
    ) -> list[str]:
        """Write the run files into ``run_folder`` and return the arguments after the program.

        Called again for a relaunch. ``env`` is the child's environment, to
        which a protocol may add the values its arguments name. ``cancelled``
        says whether the turn was stopped; a protocol that waits before it can
        launch stops waiting once it is true, and the runner then ends the turn
        without starting the program.
        """
        ...

    def opening(self) -> list[bytes]:
        """The stdin lines sent once the child has started."""
        ...

    def on_line(self, line: bytes) -> Step:
        """One stdout line, without its newline."""
        ...

    def on_tick(self, now: float) -> Step:
        """Called on every pass of the read loop, with ``time.monotonic()``."""
        ...

    def on_stderr(self, line: bytes) -> Step:
        """One stderr line, without its newline. The line is logged either way."""
        ...

    def secrets(self) -> tuple[bytes, ...]:
        """What the last :meth:`launch` handed the child that its stderr log must
        never hold."""
        ...

    def interrupt(self) -> list[bytes]:
        """The stdin lines that ask the CLI to stop its turn, sent on Stop before the
        kill; empty when it has no such request."""
        ...

    #: How long a stopped turn may take to end itself after :meth:`interrupt`
    #: before its tree is killed. Read at every check, so it may grow while the
    #: protocol ends the turn.
    interrupt_grace_s: float

    #: Whether :meth:`steer` passes pictures on; one that does not is never given any.
    steers_images: bool

    def steer(self, text: str, now: float, images: Sequence[TurnImage] = ()) -> list[bytes] | None:
        """The stdin lines that give the running turn ``text`` to take in, or None
        when it cannot take one now. A :class:`~services.agent.frames.Steered`
        frame follows once the CLI has taken it in."""
        ...

    def on_exit(self, returncode: int | None) -> list[Frame]:
        """The terminal frames for a child that exited before its turn finished."""
        ...

    def unfinished(self) -> Violation | None:
        """The breach of a tool of the CLI's own still running when the turn ended
        (Stop, a limit, an exit), or None. A protocol that judges each such call when
        it starts has none."""
        ...

    def settle(self, launched: Launched, breached: bool) -> str | None:
        """Called once the turn's tree is gone and before its conversation is
        released, with how the program was started.

        Security invariant: an engine that keeps its sessions where another
        program may take up one left unfinished (OpenCode 2.x, whose background
        service takes up a busy session) must leave none such behind. After a
        breach the session goes without a copy.

        Returns:
            The session the conversation goes on with, "" for none, or None
            when nothing changed.
        """
        ...

    def close(self) -> None:
        """Called once the turn is over, however it ended, even when the program never
        started: frees what :meth:`launch` took for the turn."""
        ...


class PumpHandle(Protocol):
    """The facts ``stream._pump`` reads about a running turn."""

    run_id: str
    finished: bool
