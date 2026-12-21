"""One engine turn: its process, its two threads, and the registry of running turns.

The chat route calls :func:`claim_turn` before it stores the question and
opens the stream: that is where a busy conversation (409), full engine slots
(429) or a missing engine (409) is refused. The trader's turns share
:data:`MAX_ENGINE_PROCESSES` slots; a turn the server started on its own
(``TurnRequest.background``) takes one of the background run queue's engine
slots instead (``run_queue.MAX_ENGINE_TURNS_PER_KIND`` per engine and
``run_queue.MAX_ENGINE_TURNS`` in all), so neither kind ever takes the
other's. ``stream.stream_engine_turn(run)``
then starts the run and drains it as SSE, read to its end on the server (see
``services/agent/live_turns.py``). The route wires ``run.cancel(page_left=True)``
to the turn being given up, when nobody is left following a turn that needs
them, and ``run.recorded`` to the end of the stream, after the turn is stored.

Each started run has two real threads:

- ``engine-<kind>-out`` writes the run folder, spawns the CLI, reads its
  stdout and stderr, maps each line through the protocol module, enforces the
  launch check, the tripwire, the output cap and :data:`MAX_ENGINE_TURN_SECONDS`,
  calls the hooks, kills and reaps the process tree, deletes the run folder,
  and only then releases its engine slot.
- ``engine-<kind>-in`` owns the CLI's stdin: it writes the queued lines and
  closes stdin once the turn's result has arrived.

A protocol may ask for one relaunch (Codex does, to switch off MCP servers its
own configuration adds): the first process is killed and reaped, with its
``-in`` thread, before the second starts. On Stop, a protocol with an
interrupt request gets its ``interrupt_grace_s`` to end the turn itself before
the tree is killed.

No green code waits on either: cancelling sets a real Event, and the frames
reach the hub on the pump's real queue. The ``-out`` thread never waits for
the page while the CLI runs: frames the queue has no room for wait in the
run, so every stdout line is checked as soon as it arrives, and a page that
stops reading ends the turn once :data:`MAX_PENDING_FRAMES` are waiting.
"""

from __future__ import annotations

import os
import shutil
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from services.agent import run_queue
from services.agent.engines import discovery, egress, procs
from services.agent.engines.acp.core import AcpStream, masked
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.bridge_host import TOKEN_ENV
from services.agent.engines.claude_stream import ClaudeStream
from services.agent.engines.codex_stream import CodexStream
from services.agent.engines.lines import LineReader, OutputOverflow
from services.agent.engines.spec import EngineSpec, base_spec
from services.agent.engines.turn import (
    BridgeMount,
    Launched,
    PumpHandle,
    Step,
    TurnImage,
    TurnProtocol,
    TurnRequest,
    Violation,
)
from services.agent.frames import Done, DoneReason, Error, ErrorKind, Frame, Start
from utils import real_threading, runtime
from utils.db_sessions import remove_all_scoped_sessions
from utils.logging import get_logger

logger = get_logger(__name__)

_os = runtime.original("os")

MAX_ENGINE_PROCESSES = 2
MAX_ENGINE_TURN_SECONDS = 900.0
LEFT_BEHIND_AFTER_S = 2 * MAX_ENGINE_TURN_SECONDS
#: Bytes one turn's stdout may hold before the turn ends incomplete.
MAX_ENGINE_OUTPUT_BYTES = 64 * 1024 * 1024
#: Bytes of engine stderr kept per engine per day in ``<LOG_DIR>/engines``.
ENGINE_LOG_CAP_BYTES = 8 * 1024 * 1024
READ_POLL_S = 0.02
#: Frames a running turn may hold for a page that is not reading them before
#: the turn is stopped. The pump's own queue holds as many again.
MAX_PENDING_FRAMES = 4096
#: How long the last frames of an ended turn wait for the page to read them.
DELIVER_LIMIT_S = 30.0
#: How long a CLI may take to exit on its own once its result has arrived.
EXIT_WAIT_S = 5.0
#: How long a killed tree is polled for after ``kill_tree`` gives up, before
#: the claim is released anyway.
REAP_LIMIT_S = 30.0
#: How long a reaped turn's conversation waits for its stream to store the
#: turn before another turn may take the conversation anyway.
RECORD_WAIT_LIMIT_S = 60.0
FEED_JOIN_S = 5.0
STOP_ALL_WAIT_S = 20.0
#: How long a page's message waits for the turn's reader to hand it to the CLI.
STEER_WAIT_S = 2.0
#: Processes one turn may start: the first, and one relaunch the protocol asks for.
MAX_LAUNCHES = 2

TURN_END = "turn_end"
DISCONNECT = "disconnect"

BUSY = "A reply is still running in this conversation"
SLOTS_FULL = "Two engine replies are already running. Try again when one finishes."
TURN_TOO_LONG = "This reply ran past 15 minutes and was stopped."
PAGE_STALLED = (
    "The page stopped reading this reply, so OpenAlgo stopped it. Send your message again."
)
#: Seconds between two reads of a turn's memory, for a spec with ``memory_cap_mb``.
MEMORY_CHECK_S = 2.0


def memory_sentence(title: str, cap_mb: int) -> str:
    return (
        f"{title} used more than {cap_mb / 1024:g} GB of memory, so OpenAlgo stopped this reply "
        "to keep the machine responsive. Try again, or choose another model."
    )


def memory_unread_sentence(title: str) -> str:
    return (
        f"OpenAlgo could not read how much memory {title} was using, so it stopped this reply. "
        "Try again."
    )


def breach_sentence(title: str) -> str:
    return (
        f"{title} used one of its own tools, which OpenAlgo does not allow. "
        "It has been switched off."
    )


def kept_off_sentence(title: str) -> str:
    return f"{title} used one of its own tools, so OpenAlgo keeps it switched off for chats."


class TurnRefused(Exception):
    """An engine turn refused before its stream opens. ``sentence`` is for the trader."""

    status_code = 409

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


class ConversationBusy(TurnRefused):
    """A turn of this conversation is still running or still being reaped."""

    def __init__(self) -> None:
        super().__init__(BUSY)


class EngineSlotsFull(TurnRefused):
    """Every engine slot of the turn's kind, the trader's or the background's, is taken
    by a turn running or being reaped."""

    status_code = 429

    def __init__(self) -> None:
        super().__init__(SLOTS_FULL)


class EngineUnavailable(TurnRefused):
    """The engine is not checked, not installed, outdated, has no runner, or
    broke confinement in this process."""


@dataclass(frozen=True)
class SessionReport:
    """The engine reported the session this conversation now resumes from; ""
    when its session is gone and the next turn starts a new one."""

    engine_kind: str
    conversation_id: int | str
    run_id: str
    session_id: str


@dataclass(frozen=True)
class Breach:
    """The engine showed a tool of its own; its tree is already killed.

    ``reason`` is ``init_tools``, ``init_mcp``, ``no_init``, ``tool_use``,
    ``content_block``, ``tool_result``, ``subagent``, ``hook``, ``task``,
    ``local_command``, ``mcp``, ``tool``, ``files``, ``plugin``, ``memory``,
    ``tool_progress``, ``tool_use_summary`` or ``control_request``. ``names``
    are tool, server, block or event names only, bounded, safe for an audit
    row.
    """

    engine_kind: str
    conversation_id: int | str
    run_id: str
    reason: str
    names: tuple[str, ...]
    sentence: str


@dataclass(frozen=True)
class TurnHooks:
    """Called on the run's ``engine-<kind>-out`` real thread, synchronously.

    A hook may use the database: the thread's scoped sessions are removed
    before the claim is released. An exception is logged and the turn goes on.

    Attributes:
        on_session: The engine reported a session id this conversation has
            not stored: the first turn's, once ``init`` confirms it.
        on_breach: The launch check failed or the tripwire fired. Called after
            the tree is killed and the engine is marked tripped in this
            process (see :func:`tripped`), and before the error frame is sent.
        on_tools: The engine reported the tools its model is offered, and
            none is its own. Called with the engine's kind.
    """

    on_session: Callable[[SessionReport], None] | None = None
    on_breach: Callable[[Breach], None] | None = None
    on_tools: Callable[[str], None] | None = None


ProtocolFactory = Callable[[EngineSpec, TurnRequest], TurnProtocol]

#: The runner for each ``EngineSpec.protocol``.
PROTOCOLS: Mapping[str, ProtocolFactory] = {
    "claude_stream": ClaudeStream,
    "codex_app_server": CodexStream,
    "acp": AcpStream,
}


def protocol_for(spec: EngineSpec) -> ProtocolFactory | None:
    """The runner for ``spec``, or None. An ACP engine runs only once its spec has an
    :class:`~services.agent.engines.acp.launch.AcpLaunch`: its confinement is built."""
    if spec.protocol == "acp" and not isinstance(spec.launch, AcpLaunch):
        return None
    return PROTOCOLS.get(spec.protocol)


_lock = real_threading.Lock()
_runs: dict[str, EngineRun] = {}
_conversations: dict[str, EngineRun] = {}
#: Security invariant: an engine whose tripwire fired, or that failed its safety
#: Test, in this process answers no turn here until that is saved, so a failed
#: write cannot leave it on. Maps the kind to the reason to save.
_tripped: dict[str, str] = {}
#: Trips per kind since this process started, so a safety Test can tell that
#: one landed while it ran.
_trips: dict[str, int] = {}


def _conversation_key(conversation_id: int | str) -> str:
    return str(conversation_id)


def wait_released(conversation_id: int | str, timeout: float) -> bool:
    """Wait up to ``timeout`` for the turn holding ``conversation_id`` to let it go.
    True once no turn holds it."""
    with _lock:
        holder = _conversations.get(_conversation_key(conversation_id))
    return holder is None or real_threading.wait_for(holder.released, timeout)


def trip(kind: str, reason: str) -> int:
    """Keep ``kind`` off in this process until :func:`clear_trip`, with the reason to save.

    Returns:
        :func:`trip_count` after this trip.
    """
    with _lock:
        _tripped[kind] = reason
        count = _trips[kind] = _trips.get(kind, 0) + 1
        return count


def tripped(kind: str) -> bool:
    """Whether ``kind`` broke confinement in this process and that is not saved yet."""
    with _lock:
        return kind in _tripped


def trip_reason(kind: str) -> str | None:
    """The reason the unsaved trip of ``kind`` saves with, or None when there is none."""
    with _lock:
        return _tripped.get(kind)


def trip_count(kind: str) -> int:
    """How many times ``kind`` tripped in this process, saved or not."""
    with _lock:
        return _trips.get(kind, 0)


def clear_trip(kind: str, saved_at: int | None = None) -> None:
    """The trip of ``kind`` is saved; the saved switch refuses its turns from now on.

    Args:
        kind: The engine kind.
        saved_at: The :func:`trip_count` read before the save. A trip after it
            is kept, so its own save is not lost. None clears any trip.
    """
    with _lock:
        if saved_at is None or _trips.get(kind, 0) == saved_at:
            _tripped.pop(kind, None)


def _checked(kind: str) -> tuple[EngineSpec, discovery.EngineState | None]:
    """``kind``'s spec for the program its last check found, with that check's
    state, both read once."""
    base = base_spec(kind)
    state = discovery.current_state(base.kind)
    return base.at_version(state.version if state is not None else None), state


def _program(spec: EngineSpec, state: discovery.EngineState | None) -> tuple[str, ...]:
    never = discovery.never_runs_here(spec)
    if never is not None:
        raise EngineUnavailable(never)
    title = spec.title
    if state is None:
        raise EngineUnavailable(
            f"OpenAlgo has not checked {title} yet. Choose Check again in Agent settings, "
            "then try once more."
        )
    if not state.available:
        raise EngineUnavailable(state.reason or f"{title} is not available on this server.")
    if state.installed is not True or not state.argv:
        raise EngineUnavailable(
            f"{title} is not installed on the machine running OpenAlgo. Install it, choose "
            "Check again in Agent settings, then try once more."
        )
    if state.outdated:
        raise EngineUnavailable(
            f"{title} {state.version} is older than {spec.min_version}, the version OpenAlgo "
            f"needs. Update {title} on the machine running OpenAlgo, then try again."
        )
    return tuple(state.argv)


def unavailable_sentence(spec: EngineSpec) -> str | None:
    """Why ``spec`` could not start a turn now, in :func:`claim_turn`'s words, or None.

    Not checked yet, not available, not installed, outdated, or no runner.
    Sign-in is not part of it: the turn itself reports a signed-out CLI.
    """
    if protocol_for(spec) is None:
        return f"OpenAlgo cannot run {spec.title} replies yet."
    try:
        _program(*_checked(spec.kind))
    except EngineUnavailable as exc:
        return exc.sentence
    return None


def claim_turn(
    request: TurnRequest,
    hooks: TurnHooks | None = None,
    *,
    wait: float = 0.0,
    until_recorded: bool = False,
) -> EngineRun:
    """Claim the conversation and an engine slot for one turn. Never spawns.

    Args:
        request: The turn.
        hooks: Called on the turn's ``-out`` thread; see :class:`TurnHooks`.
        wait: Seconds to wait for this conversation's previous turn when it is
            already stopping or has sent its last frame, so a message sent
            right after Stop waits for the reap instead of being refused.
            Polled with ``real_threading.wait_for``, so a greenlet may wait.
        until_recorded: Keep the conversation claimed after the reap until
            :meth:`EngineRun.recorded` says the turn is stored, so the next
            turn's question is stored after this turn's answer.

    Raises:
        UnknownEngine: ``request.engine_kind`` names no engine.
        EngineUnavailable: The engine has no runner, has not been checked, is
            not installed, is outdated, or broke confinement in this process
            (409).
        ConversationBusy: A turn of this conversation is still running, being
            reaped or being stored (409).
        EngineSlotsFull: Every slot of the turn's kind is taken (429): the
            trader's :data:`MAX_ENGINE_PROCESSES`, or the background's.
    """
    spec, state = _checked(request.engine_kind)
    factory = protocol_for(spec)
    if factory is None:
        raise EngineUnavailable(f"OpenAlgo cannot run {spec.title} replies yet.")
    program = _program(spec, state)
    run = EngineRun(
        spec,
        request,
        hooks or TurnHooks(),
        program,
        factory(spec, request),
        until_recorded=until_recorded,
    )
    key = _conversation_key(request.conversation_id)
    deadline = time.monotonic() + wait
    while True:
        holder, displaced = _try_claim(run, key)
        if displaced is not None:
            logger.warning(
                f"{spec.title} reply {displaced.run_id} was never stored; its conversation "
                "is taken by the next reply"
            )
        if holder is None:
            return run
        remaining = deadline - time.monotonic()
        if not holder.finishing or remaining <= 0:
            raise ConversationBusy()
        real_threading.wait_for(holder.released, remaining)


def _try_claim(run: EngineRun, key: str) -> tuple[EngineRun | None, EngineRun | None]:
    """Claim ``key`` and a slot for ``run`` under the registry lock.

    Returns:
        ``(holder, displaced)``: the run still holding ``key``, or None once
        ``run`` holds it; and a reaped run whose stream never stored it within
        :data:`RECORD_WAIT_LIMIT_S`, which ``run`` replaced.
    """
    displaced = None
    with _lock:
        if run.spec.kind in _tripped:
            raise EngineUnavailable(kept_off_sentence(run.spec.title))
        holder = _conversations.get(key)
        if holder is not None and holder.record_overdue(time.monotonic()):
            displaced, holder = holder, None
        if holder is not None:
            return holder, None
        if not _slot_free(run):
            raise EngineSlotsFull()
        _runs[run.run_id] = run
        _conversations[key] = run
    if displaced is not None:
        displaced.released.set()
    return None, displaced


def _slot_free(run: EngineRun) -> bool:
    """Whether ``run`` may take a slot of its kind. Under ``_lock``."""
    background = run.request.background
    held = [other for other in _runs.values() if other.request.background == background]
    if not background:
        return len(held) < MAX_ENGINE_PROCESSES
    same = sum(other.spec.kind == run.spec.kind for other in held)
    return len(held) < run_queue.MAX_ENGINE_TURNS and same < run_queue.MAX_ENGINE_TURNS_PER_KIND


def _release(run: EngineRun, *, recorded: bool = False) -> None:
    """Free ``run``'s engine slot once its tree is reaped, and its conversation
    too unless the turn still has to be stored (``until_recorded``)."""
    key = _conversation_key(run.request.conversation_id)
    with _lock:
        if _runs.get(run.run_id) is run:
            del _runs[run.run_id]
        run.reaped_at = time.monotonic()
        if recorded:
            run.awaiting_record = False
        free = not run.awaiting_record
        if free and _conversations.get(key) is run:
            del _conversations[key]
    if free:
        run.released.set()


def _record(run: EngineRun) -> None:
    key = _conversation_key(run.request.conversation_id)
    with _lock:
        run.awaiting_record = False
        free = run.reaped_at is not None
        if free and _conversations.get(key) is run:
            del _conversations[key]
    if free:
        run.released.set()


def cancel_run(run_id: str) -> bool:
    """Stop a running engine turn. False when ``run_id`` is no engine turn."""
    with _lock:
        run = _runs.get(run_id)
    if run is None:
        return False
    run.cancel()
    return True


def steer_run(run_id: str, text: str, images: Sequence[TurnImage] = ()) -> bool:
    """Give a running engine turn a message to take in. False when it cannot take it now."""
    with _lock:
        run = _runs.get(run_id)
    return run is not None and run.steer(text, images)


def steers_images(run_id: str) -> bool:
    """Whether the engine turn ``run_id`` can take pictures in a message sent mid-answer."""
    with _lock:
        run = _runs.get(run_id)
    return run is not None and run.steers_images


def answering_on(run_id: str) -> str | None:
    """The engine kind of the turn ``run_id`` while it still answers; None once it is
    finishing, and for no engine turn."""
    with _lock:
        run = _runs.get(run_id)
    return run.spec.kind if run is not None and not run.finishing else None


def is_engine_run(run_id: str) -> bool:
    """Whether ``run_id`` is an engine turn still running or being reaped."""
    with _lock:
        return run_id in _runs


def running() -> list[EngineRun]:
    """Every claimed turn, started or not."""
    with _lock:
        return list(_runs.values())


def holds(conversation_id: int | str) -> bool:
    """Whether an engine turn of ``conversation_id`` is claimed and not yet reaped and
    stored (:func:`claim_turn`)."""
    with _lock:
        return _conversation_key(conversation_id) in _conversations


#: Held by ``-out`` threads only, across the size check and the append, so
#: turns that run at once share one day's :data:`ENGINE_LOG_CAP_BYTES`.
_log_lock = real_threading.Lock()


#: The longest stderr line kept whole. Of a longer one only its first piece is
#: logged, and the protocol reads that piece and the line's last
#: :data:`STDERR_TAIL_BYTES`.
MAX_STDERR_LINE_BYTES = 64 * 1024
STDERR_TAIL_BYTES = 16 * 1024
#: The characters a key can be written in: the first piece never ends inside a
#: run of them, so masking sees every key it logs whole.
_KEY_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.+/=-")


def _piece_end(held: bytes) -> int:
    """Where the first piece of an over-long line ends: before the run of key
    characters that reaches the bound, unless the whole piece is one run."""
    cut = MAX_STDERR_LINE_BYTES
    while cut > 0 and held[cut - 1] in _KEY_BYTES:
        cut -= 1
    return cut or MAX_STDERR_LINE_BYTES


@dataclass(frozen=True)
class StderrLine:
    """One line of a child's stderr, without its line end.

    Of a line longer than :data:`MAX_STDERR_LINE_BYTES`, ``head`` is its first
    piece, ``tail`` its last :data:`STDERR_TAIL_BYTES` at most, and ``dropped``
    counts the bytes between them, which are never kept.
    """

    head: bytes
    tail: bytes = b""
    dropped: int = 0

    @property
    def not_kept(self) -> int:
        """The bytes past ``head``, which the engines log never holds."""
        return self.dropped + len(self.tail)

    def read(self) -> bytes:
        """What the protocol reads of the line: of an over-long one, its first
        piece and its end on two lines, so no field read spans the cut."""
        return self.head + b"\n" + self.tail if self.not_kept else self.head


class _StderrLines:
    """A child's stderr chunks as lines, an over-long one cut to its first piece
    and its end as it arrives, so it is never held whole."""

    def __init__(self) -> None:
        self._held = b""
        self._head: bytes | None = None
        self._dropped = 0

    def feed(self, chunk: bytes) -> list[StderrLine]:
        lines: list[StderrLine] = []
        parts = chunk.split(b"\n")
        for index, part in enumerate(parts):
            self._add(part)
            if index < len(parts) - 1:
                lines.append(self._end())
        return lines

    def rest(self) -> list[StderrLine]:
        if not self._held and self._head is None:
            return []
        return [self._end()]

    def _add(self, part: bytes) -> None:
        held, head = self._held + part, self._head
        if head is None and len(held) > MAX_STDERR_LINE_BYTES:
            cut = _piece_end(held)
            head, held = held[:cut], held[cut:]
        over = max(0, len(held) - STDERR_TAIL_BYTES) if head is not None else 0
        self._held, self._head, self._dropped = held[over:], head, self._dropped + over

    def _end(self) -> StderrLine:
        held = self._held.rstrip(b"\r")
        if self._head is None:
            line = StderrLine(held)
        else:
            line = StderrLine(self._head, held, self._dropped)
        self._held, self._head, self._dropped = b"", None, 0
        return line


HIDDEN = b"[hidden]"


def hidden_values(spec: EngineSpec, bridge: BridgeMount | None) -> tuple[bytes, ...]:
    """What the turn's stderr log must never hold: the token of the bridge's stdio
    server, the bearer of an HTTP bridge, which the engine was handed and may
    print, and the secrets the spec's ``secrets`` hook names."""
    own = spec.hooks.get("secrets")
    hidden = [str(value) for value in own()] if own is not None else []
    if bridge is not None:
        env = bridge.mcp_server.get("env") or {}
        hidden.append(str(env.get(TOKEN_ENV) or ""))
        if spec.bridge_mount == "acp_http":
            headers = bridge.mcp_http.get("headers") or {}
            hidden += [str(value).split(" ")[-1] for value in headers.values()]
    return tuple(value.encode("utf-8") for value in hidden if value)


class _Hider:
    """A child's raw stderr with each of ``hide`` replaced by :data:`HIDDEN`,
    before anything reads or masks it. A read that ends in the first bytes of
    one keeps them back until the next read, so a value split across reads is
    hidden too; bytes still held when the stream ends read :data:`HIDDEN`."""

    def __init__(self, hide: tuple[bytes, ...]) -> None:
        self._hide = tuple(value for value in hide if value)
        self._held = b""

    def feed(self, chunk: bytes) -> bytes:
        if not self._hide:
            return chunk
        chunk = self._held + chunk
        for value in self._hide:
            chunk = chunk.replace(value, HIDDEN)
        keep = self._started(chunk)
        self._held = chunk[len(chunk) - keep :] if keep else b""
        return chunk[: len(chunk) - keep]

    def rest(self) -> bytes:
        held, self._held = self._held, b""
        return HIDDEN if held else b""

    def _started(self, chunk: bytes) -> int:
        """How many of the last bytes of ``chunk`` could begin a hidden value."""
        kept = 0
        for value in self._hide:
            for size in range(min(len(value) - 1, len(chunk)), kept, -1):
                if chunk.endswith(value[:size]):
                    kept = size
                    break
        return kept


class _StderrLog:
    """A turn's stderr, appended to ``<LOG_DIR>/engines/<kind>-<date>.log``.

    At most :data:`ENGINE_LOG_CAP_BYTES` a day per engine, however many turns
    write to it at once.
    """

    def __init__(self, kind: str, run_id: str) -> None:
        self._kind = kind
        self._run_id = run_id
        self._handle: Any = None
        self._full = False

    def write(self, chunk: bytes) -> None:
        if self._handle is None and not self._full:
            self._open()
        self._put(chunk)

    def _put(self, chunk: bytes) -> None:
        if self._full or self._handle is None:
            return
        try:
            with _log_lock:
                room = max(0, ENGINE_LOG_CAP_BYTES - _os.fstat(self._handle.fileno()).st_size)
                kept = chunk[:room]
                self._handle.write(kept)
                self._handle.flush()
        except OSError:
            self._full = True
            logger.warning(f"Could not write the {self._kind} stderr log")
            return
        if len(kept) < len(chunk):
            self._full = True
            logger.warning(
                f"The {self._kind} stderr log reached {ENGINE_LOG_CAP_BYTES} bytes today; "
                "the rest of this turn's stderr was dropped"
            )

    def _open(self) -> None:
        folder = Path(os.getenv("LOG_DIR", "log")) / "engines"
        path = folder / f"{self._kind}-{date.today().isoformat()}.log"
        flags = _os.O_WRONLY | _os.O_CREAT | _os.O_APPEND | getattr(_os, "O_BINARY", 0)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            fd = _os.open(path, flags, 0o600)
            self._handle = open(fd, "ab")
        except OSError:
            self._full = True
            logger.warning(f"Could not open the {self._kind} stderr log in {folder}")
            return
        stamp = datetime.now().isoformat(timespec="seconds")
        self._put(f"--- {stamp} run {self._run_id}\n".encode())

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None


class _SteerAsk:
    """A page's message waiting for the turn's reader, and what became of it."""

    def __init__(self, text: str, images: Sequence[TurnImage] = ()) -> None:
        self.text = text
        self.images = tuple(images)
        self.answered = real_threading.Event()
        self.sent = False
        self._lock = real_threading.Lock()
        self._state = "waiting"

    def claim(self) -> bool:
        """Whether the reader may still send it. Once claimed it cannot be withdrawn."""
        with self._lock:
            if self._state != "waiting":
                return False
            self._state = "claimed"
            return True

    def answer(self, sent: bool) -> None:
        self.sent = sent
        self.answered.set()

    def withdraw(self) -> bool:
        """Withdraw it unless the reader claimed it; then say what the reader did."""
        with self._lock:
            if self._state == "waiting":
                self._state = "withdrawn"
                return False
        real_threading.wait_for(self.answered, STEER_WAIT_S)
        return self.sent


class EngineRun:
    """One claimed engine turn.

    Made by :func:`claim_turn`; started once by ``stream.stream_engine_turn``
    through :meth:`start`, or released unstarted by :meth:`abandon`.
    ``released`` is set once the conversation's claim is gone: for a started
    run, after its process tree is reaped and its run folder deleted, and for
    one claimed ``until_recorded`` also after :meth:`recorded`.
    ``reaped_at`` and ``awaiting_record`` are read and written under the
    registry lock only. ``engine_said`` is the engine's own words for the
    failure the turn ended on (:attr:`Step.engine_said`), set on the ``-out``
    thread before the turn's last frame is sent.
    """

    def __init__(
        self,
        spec: EngineSpec,
        request: TurnRequest,
        hooks: TurnHooks,
        program: Sequence[str],
        protocol: TurnProtocol,
        *,
        until_recorded: bool = False,
    ) -> None:
        self.run_id = uuid.uuid4().hex
        self.spec = spec
        self.request = request
        self.released = real_threading.Event()
        self.reaped_at: float | None = None
        self.awaiting_record = until_recorded
        self.engine_said: str | None = None
        self._hooks = hooks
        self._program = tuple(program)
        self._protocol = protocol
        self._question: int | str = request.user_message_id
        self._cancel = real_threading.Event()
        self._launched = False
        self._out_thread: Any = None
        self._feeder: Any = None
        self._outbox: Any = real_threading.Queue()
        self._proc: Any = None
        self._tree_stopped = False
        self._exited_at: float | None = None
        self._closing_at: float | None = None
        self._queue: Any = None
        self._stop: Any = None
        self._handle: PumpHandle | None = None
        self._pending: deque[Frame] = deque()
        self._deadline = 0.0
        self._ended = False
        self._breached = False
        self._run_folder: Path | None = None
        self._started_as: Launched | None = None
        self._guard: egress.Guard | None = None
        self._log = _StderrLog(spec.kind, self.run_id)
        self._hidden = hidden_values(spec, request.bridge)
        self._end_source = TURN_END
        self._relaunch_asked = False
        self._interrupted_at: float | None = None
        self._memory_read_at = 0.0
        self._steers: Any = real_threading.Queue()
        if request.bridge is not None:
            request.bridge.attach(self.run_id, spec.kind)
        if request.commands is not None:
            request.commands.attach(self.run_id)

    @property
    def out_thread(self) -> Any:
        """The ``engine-<kind>-out`` thread once started, else None."""
        return self._out_thread

    @property
    def cancelled(self) -> bool:
        """Stop was asked for: by the caller, a page that left, or OpenAlgo stopping."""
        return self._cancel.is_set()

    @property
    def finishing(self) -> bool:
        """Stop was asked for, or the last frame is sent: only the reap, and for a
        run claimed ``until_recorded`` storing the turn, are left."""
        return self._cancel.is_set() or self._ended

    @property
    def pid(self) -> int | None:
        """The CLI's process id once spawned."""
        proc = self._proc
        return None if proc is None else int(proc.pid)

    def record_overdue(self, now: float) -> bool:
        """Reaped, still waiting to be stored, past :data:`RECORD_WAIT_LIMIT_S`."""
        reaped_at = self.reaped_at
        return (
            self.awaiting_record
            and reaped_at is not None
            and now - reaped_at >= RECORD_WAIT_LIMIT_S
        )

    def set_question(self, user_message_id: int | str) -> None:
        """The stored question's id, for the ``start`` frame. Before the stream starts."""
        self._question = user_message_id

    def recorded(self) -> None:
        """The route stored this turn; once its tree is reaped too, the conversation is free."""
        _record(self)

    def start(self, queue: Any, stop: Any, handle: PumpHandle) -> Any:
        """Start the ``-out`` thread. Called once, from ``stream._pump``.

        Args:
            queue: The pump's real queue; frames go on it with back-pressure.
            stop: The pump's real stop event, set when the stream ends.
            handle: The pump's handle: ``run_id`` is set here and ``finished``
                once the terminal frame is queued.

        Returns:
            The thread, or None when it could not start; the error frames are
            then already queued and the claim released.
        """
        with _lock:
            if self._launched:
                raise RuntimeError("an engine run starts once")
            self._launched = True
        handle.run_id = self.run_id
        self._queue, self._stop, self._handle = queue, stop, handle
        thread = real_threading.Thread(
            target=self._main, name=f"engine-{self.spec.kind}-out", daemon=True
        )
        try:
            thread.start()
        except RuntimeError:
            logger.exception(f"Could not start the {self.spec.title} reply thread")
            for frame in (self._start_frame(), *self._failed()):
                queue.put_nowait(frame)
            handle.finished = True
            self._revoke_access()
            _release(self)
            return None
        self._out_thread = thread
        return thread

    def cancel(self, *, page_left: bool = False) -> None:
        """Ask the ``-out`` thread to kill the tree. Never blocks.

        Args:
            page_left: The page stopped reading; a request still waiting for the
                trader is denied as ``disconnect`` rather than ``turn_end``.
        """
        if page_left:
            self._end_source = DISCONNECT
        self._cancel.set()

    def abandon(self) -> None:
        """Release the claim of a run whose stream never started; else nothing."""
        with _lock:
            if self._launched:
                return
            self._launched = True
        self._revoke_access()
        _release(self, recorded=True)

    def _revoke_access(self) -> None:
        """Revoke the turn's bridge token and close its egress guard: a tool call
        after the turn ends is refused, a request still waiting for the trader is
        denied, and the program reaches nothing more on the web."""
        bridge = self.request.bridge
        if bridge is not None:
            bridge.close(self._end_source)
        commands = self.request.commands
        if commands is not None:
            commands.close(self._end_source)
        guard = self._guard
        if guard is not None:
            guard.close()

    def _live_frames(self) -> list[Frame]:
        bridge, commands = self.request.bridge, self.request.commands
        frames = bridge.take_live_frames() if bridge is not None else []
        if commands is not None:
            frames += commands.take_frames()
        return frames

    def _start_frame(self) -> Start:
        return Start(
            run_id=self.run_id,
            session_id="",
            conversation_id=self.request.conversation_id,
            user_message_id=self._question,
        )

    def _failed_sentence(self) -> str:
        return f"{self.spec.title}'s reply failed in OpenAlgo. Try again."

    def _failed(self) -> list[Frame]:
        return [
            Error(message=self._failed_sentence(), kind=ErrorKind.INTERNAL),
            Done(reason=DoneReason.INCOMPLETE),
        ]

    def _main(self) -> None:
        self._deadline = time.monotonic() + MAX_ENGINE_TURN_SECONDS
        try:
            self._emit(self._start_frame())
            self._drive()
        except Exception:
            logger.exception(f"{self.spec.title} reply {self.run_id} failed")
            self._kill()
            self._end(self._failed())
        finally:
            self._finish()

    def _emit(self, frame: Frame) -> None:
        self._pending.append(frame)
        self._flush()

    def _flush(self) -> bool:
        """Hand waiting frames to the pump while its queue has room; never waits.

        This thread is the queue's only producer, so ``full()`` then
        ``put_nowait()`` cannot race. Returns True once no frame waits; frames
        for a stream that has ended are dropped.
        """
        queue, stop, pending = self._queue, self._stop, self._pending
        if stop is None or stop.is_set():
            pending.clear()
            return True
        while pending and not queue.full():
            queue.put_nowait(pending.popleft())
        return not pending

    def _deliver_pending(self) -> None:
        """Once the tree is gone, wait up to :data:`DELIVER_LIMIT_S` for the page to
        take the last frames."""
        stop = self._stop
        give_up = time.monotonic() + DELIVER_LIMIT_S
        while not self._flush():
            if time.monotonic() >= give_up:
                logger.warning(
                    f"The page did not read the end of {self.spec.title} reply {self.run_id}"
                )
                return
            stop.wait(READ_POLL_S)

    def _end(self, frames: Sequence[Frame]) -> None:
        if self._ended:
            return
        if not self._breached:
            unfinished = self._protocol.unfinished()
            if unfinished is not None:
                self._breach(unfinished)
                return
        self._ended = True
        self._revoke_access()
        self._pending.extend(self._live_frames())
        self._pending.extend(frames)
        self._flush()
        if self._handle is not None:
            self._handle.finished = True

    def _drive(self) -> None:
        try:
            cwd = procs.conversation_dir(self.request.conversation_id)
            folder = procs.run_dir(self.run_id)
            self._run_folder = folder
            procs.remove_left_behind(folder.parent, older_than_s=LEFT_BEHIND_AFTER_S)
            tmp = folder / "tmp"
            tmp.mkdir(mode=0o700, exist_ok=True)
            env = discovery.env_for(self.spec, "turn", tmp_dir=tmp)
            refusal = discovery.turn_refusal(self.spec, self._program, tmp_dir=tmp)
        except procs.ScratchRootError as exc:
            self._end([Error(message=exc.sentence, kind=ErrorKind.CONFIG), _incomplete()])
            return
        except OSError:
            self._folder_failed()
            return
        if refusal is not None:
            self._end([Error(message=refusal, kind=ErrorKind.CONFIG), _incomplete()])
            return
        if self.request.web and not self._open_guard(env):
            return
        for launch in range(MAX_LAUNCHES):
            try:
                args = self._protocol.launch(folder, env, self._cancel.is_set)
            except OSError:
                self._folder_failed()
                return
            if self._cancel.is_set():
                self._end([Done(reason=DoneReason.CANCELLED)])
                return
            argv = [*self._program, *args]
            self._started_as = Launched(tuple(argv), dict(env), cwd)
            proc = self._spawn(argv, env=env, cwd=cwd)
            if proc is None or not self._watch(proc):
                return
            if launch + 1 < MAX_LAUNCHES:
                self._retire(proc)
        logger.warning(
            f"{self.spec.title} asked to start again more than once; the reply was stopped"
        )
        self._stop_with(Error(message=self._failed_sentence(), kind=ErrorKind.INTERNAL))

    def _open_guard(self, env: dict[str, str]) -> bool:
        """Start the turn's egress guard and point ``env`` at it; False when it ended the turn."""
        try:
            self._guard = egress.open_guard(self.spec.title, env)
        except OSError:
            logger.exception(f"Could not open the egress guard for {self.spec.title}")
            self._end(
                [
                    Error(
                        message=f"OpenAlgo could not open the web guard {self.spec.title} "
                        "searches through. Try again, or turn web search off for this chat.",
                        kind=ErrorKind.INTERNAL,
                    ),
                    _incomplete(),
                ]
            )
            return False
        egress.proxy_env(env, self._guard.url)
        return True

    def _folder_failed(self) -> None:
        title = self.spec.title
        logger.exception(f"Could not prepare the run folder for {title}")
        self._end(
            [
                Error(
                    message=f"OpenAlgo could not prepare a private folder for {title}. "
                    "Check the disk on the machine running OpenAlgo, then try again.",
                    kind=ErrorKind.CONFIG,
                ),
                _incomplete(),
            ]
        )

    def _retire(self, proc: Any) -> None:
        """Stop the process a relaunch replaces, its ``-in`` thread and pipes included."""
        self._kill()
        self._reap(proc)
        self._close_feeder()
        procs.close_pipes(proc)
        self._proc = None
        self._tree_stopped = False
        self._exited_at = self._closing_at = None
        self._relaunch_asked = False

    def _spawn(self, argv: list[str], *, env: Mapping[str, str], cwd: Path) -> Any:
        title = self.spec.title
        sentence = None
        try:
            proc = procs.spawn(
                argv,
                env=env,
                cwd=cwd,
                purpose="turn",
                stdio=procs.Stdio(stdin=procs.PIPE, stdout=procs.PIPE, stderr=procs.PIPE),
            )
        except FileNotFoundError:
            sentence = (
                f"{title} was not found. Choose Check again in Agent settings, then try once more."
            )
        except PermissionError:
            sentence = (
                f"OpenAlgo is not allowed to run {title}. Check that program's permissions, "
                "then try again."
            )
        except (OSError, procs.ArgvRefused):
            logger.exception(f"Could not start {title} for a reply")
            sentence = (
                f"OpenAlgo could not start {title}. Check that it starts in a terminal on the "
                "machine running OpenAlgo, then try again."
            )
        if sentence is not None:
            self._end([Error(message=sentence, kind=ErrorKind.CONFIG), _incomplete()])
            return None
        self._proc = proc
        self._log_start(argv)
        return proc

    def _log_start(self, argv: Sequence[str]) -> None:
        """The audit line every engine start writes. The argv holds paths, the model,
        the effort and the session id only; the message and the prompt never."""
        state = discovery.current_state(self.spec.kind)
        version = state.version if state is not None else None
        logger.info(
            f"Started {self.spec.kind} for reply {self.run_id}: version {version}, "
            f"confinement {self.request.confinement}, argv {list(argv)}"
        )

    def _watch(self, proc: Any) -> bool:
        """Read the CLI until the turn is over. True when the protocol asked for a relaunch."""
        self._start_feeder(proc)
        lines = LineReader(proc.stdout, output_cap=MAX_ENGINE_OUTPUT_BYTES)
        errors = procs.PipeReader(proc.stderr)
        hider = _Hider(self._hidden)
        error_lines = _StderrLines()
        while True:
            try:
                busy = lines.pull()
            except OutputOverflow:
                self._stop_with(
                    Error(
                        message=f"{self.spec.title} wrote more than OpenAlgo keeps for one "
                        "reply, so it was stopped.",
                        kind=ErrorKind.INTERNAL,
                    )
                )
                return False
            for frame in self._live_frames():
                self._emit(frame)
            self._take_steers(time.monotonic())
            if self._take_lines(lines) or self._take_step(self._protocol.on_tick(time.monotonic())):
                return self._relaunch_asked
            if len(self._pending) > MAX_PENDING_FRAMES:
                self._stop_with(Error(message=PAGE_STALLED, kind=ErrorKind.INTERNAL))
                return False
            self._flush()
            chunk = errors.read()
            if chunk:
                busy = True
                if self._take_stderr(error_lines.feed(hider.feed(chunk))):
                    return self._relaunch_asked
            if errors.eof and self._take_stderr(
                error_lines.feed(hider.rest()) + error_lines.rest()
            ):
                return self._relaunch_asked
            now = time.monotonic()
            if self._interrupted(now) or self._settled(proc, now, lines.eof and errors.eof):
                return False
            if self._over_memory(proc, now):
                return False
            if not busy:
                real_threading.sleep(READ_POLL_S)

    def _take_stderr(self, lines: list[StderrLine]) -> bool:
        """Log each stderr line, masked and cut to what the spec's ``stderr_logged``
        hook keeps of its first piece, and give it to the protocol. True when the
        watch is over."""
        keep = self.spec.hooks.get("stderr_logged")
        for line in lines:
            text = line.head.decode("utf-8", "replace")
            logged = str(keep(text)) if keep is not None else text
            if line.not_kept:
                logged += f" ({line.not_kept} bytes not kept)"
            self._log.write(masked(logged, MAX_STDERR_LINE_BYTES).encode("utf-8") + b"\n")
            if self._take_step(self._protocol.on_stderr(line.read())):
                return True
        return False

    def _settled(self, proc: Any, now: float, drained: bool) -> bool:
        """End the turn once the CLI has exited and its pipes are drained, or stop a CLI
        still running :data:`EXIT_WAIT_S` after its reply. True when the watch is over."""
        if proc.poll() is not None:
            if self._exited_at is None:
                self._exited_at = now
                self._kill()
            if drained or now - self._exited_at >= procs.EXIT_DRAIN_S:
                self._end(self._protocol.on_exit(proc.returncode))
                return True
        elif self._ended:
            if self._closing_at is None:
                self._closing_at = now
            if now - self._closing_at >= EXIT_WAIT_S:
                logger.warning(f"{self.spec.title} did not exit after its reply; stopping it")
                self._kill()
                return True
        return False

    def _start_feeder(self, proc: Any) -> None:
        outbox: Any = real_threading.Queue()
        feeder = real_threading.Thread(
            target=self._feed,
            args=(proc.stdin, outbox),
            name=f"engine-{self.spec.kind}-in",
            daemon=True,
        )
        feeder.start()
        self._outbox, self._feeder = outbox, feeder
        for line in self._protocol.opening():
            outbox.put(line)

    def _close_feeder(self) -> None:
        self._outbox.put(None)
        feeder = self._feeder
        if feeder is not None:
            feeder.join(FEED_JOIN_S)
            if feeder.is_alive():
                logger.warning(f"The {self.spec.title} stdin thread did not stop")
        self._feeder = None

    @property
    def steers_images(self) -> bool:
        """Whether a message steered into this turn may carry pictures."""
        return bool(getattr(self._protocol, "steers_images", False))

    def steer(self, text: str, images: Sequence[TurnImage] = ()) -> bool:
        """Give the running turn ``text`` to take in; False when it cannot take it now.

        Waits up to :data:`STEER_WAIT_S` for the turn's reader, the only thread
        that speaks to the CLI. A message it has not reached by then is
        withdrawn, so it is never both refused and sent.
        """
        ask = _SteerAsk(text, images)
        self._steers.put(ask)
        if real_threading.wait_for(ask.answered, STEER_WAIT_S):
            return ask.sent
        return ask.withdraw()

    def _take_steers(self, now: float) -> None:
        while True:
            try:
                ask = self._steers.get_nowait()
            except real_threading.Empty:
                return
            if not ask.claim():
                continue
            lines = None
            if not self._ended and not self._cancel.is_set():
                lines = self._protocol.steer(ask.text, now, ask.images)
            for line in lines or ():
                self._outbox.put(line)
            ask.answer(bool(lines))

    def _interrupted(self, now: float) -> bool:
        """Kill the tree and end the turn on Stop, once the protocol's interrupt had its
        grace, or past the turn cap."""
        if self._cancel.is_set():
            if self._interrupting(now):
                return False
            self._kill()
            self._end([Done(reason=DoneReason.CANCELLED)])
            return True
        if now >= self._deadline:
            self._stop_with(Error(message=TURN_TOO_LONG, kind=ErrorKind.INTERNAL))
            return True
        return False

    def _interrupting(self, now: float) -> bool:
        """Whether a stopped turn is still within the protocol's ``interrupt_grace_s``
        of its interrupt request, sending it the first time. The grace is read at
        every check, so a protocol may lengthen it while it ends the turn."""
        if self._ended:
            return False
        if self._interrupted_at is None:
            lines = self._protocol.interrupt()
            self._interrupted_at = now if lines else float("-inf")
            for line in lines:
                self._outbox.put(line)
        return now < self._interrupted_at + self._protocol.interrupt_grace_s

    def _over_memory(self, proc: Any, now: float) -> bool:
        """Stop the turn once its tree holds more than the spec's ``memory_cap_mb``,
        read every :data:`MEMORY_CHECK_S`. True when it was stopped."""
        cap = self.spec.memory_cap_mb
        if cap is None or self._ended or now - self._memory_read_at < MEMORY_CHECK_S:
            return False
        self._memory_read_at = now
        try:
            held = procs.tree_memory_bytes(proc.pid)
        except procs.MemoryUnreadable as exc:
            logger.warning(
                f"{self.spec.title} reply {self.run_id}: its memory could not be read ({exc}); "
                "stopping it"
            )
            self._stop_with(
                Error(message=memory_unread_sentence(self.spec.title), kind=ErrorKind.INTERNAL)
            )
            return True
        if held is None or held <= cap * 1024 * 1024:
            return False
        logger.warning(
            f"{self.spec.title} reply {self.run_id} held {held // (1024 * 1024)} MB, over its "
            f"{cap} MB cap; stopping it"
        )
        self._stop_with(
            Error(message=memory_sentence(self.spec.title, cap), kind=ErrorKind.INTERNAL)
        )
        return True

    def _stop_with(self, error: Error) -> None:
        self._kill()
        self._end([error, _incomplete()])

    def _take_lines(self, lines: LineReader) -> bool:
        """Map every whole line read so far. True when the watch is over."""
        while True:
            line = lines.take()
            if line is None:
                return False
            if line and self._take_step(self._protocol.on_line(line)):
                return True

    def _take_step(self, step: Step) -> bool:
        """Apply one step. True when the watch is over: a breach, or a relaunch asked for."""
        if step.violation is not None:
            self._breach(step.violation)
            return True
        self._apply(step)
        return self._relaunch_asked

    def _apply(self, step: Step) -> None:
        for line in step.send:
            self._outbox.put(line)
        if step.relaunch:
            self._relaunch_asked = True
            return
        if step.tools_reported:
            self._call_hook(self._hooks.on_tools, self.spec.kind)
        if step.session_id:
            self._call_hook(
                self._hooks.on_session,
                SessionReport(
                    engine_kind=self.spec.kind,
                    conversation_id=self.request.conversation_id,
                    run_id=self.run_id,
                    session_id=step.session_id,
                ),
            )
        if step.engine_said:
            self.engine_said = step.engine_said
        if step.finished:
            if step.kill or self._cancel.is_set():
                self._kill()
            self._end(step.frames)
            self._outbox.put(None)
            return
        if not self._ended:
            for frame in step.frames:
                self._emit(frame)

    def _breach(self, violation: Violation) -> None:
        self._breached = True
        title = self.spec.title
        sentence = breach_sentence(title)
        logger.warning(
            f"{title} broke confinement in reply {self.run_id}: {violation.reason} "
            f"{list(violation.names)}"
        )
        trip(self.spec.kind, sentence)
        self._kill()
        self._call_hook(
            self._hooks.on_breach,
            Breach(
                engine_kind=self.spec.kind,
                conversation_id=self.request.conversation_id,
                run_id=self.run_id,
                reason=violation.reason,
                names=violation.names,
                sentence=sentence,
            ),
        )
        self._end([Error(message=sentence, kind=ErrorKind.CONFIG), _incomplete()])

    def _call_hook(self, hook: Callable[[Any], None] | None, report: object) -> None:
        if hook is None:
            return
        try:
            hook(report)
        except Exception:
            logger.exception(f"An engine turn hook failed in reply {self.run_id}")

    @staticmethod
    def _feed(stdin: Any, outbox: Any) -> None:
        try:
            while True:
                line = outbox.get()
                if line is None:
                    break
                stdin.write(line)
                stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass

    def _kill(self) -> None:
        """Stop the CLI's process tree, once: all of it while the CLI runs, else what outlived it."""
        proc = self._proc
        if proc is None or self._tree_stopped:
            return
        if proc.poll() is None:
            procs.kill_tree(proc)
        else:
            procs.kill_leftover_group(proc)
        self._tree_stopped = True

    def _reap(self, proc: Any) -> None:
        deadline = time.monotonic() + REAP_LIMIT_S
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                logger.error(
                    f"{self.spec.title} process {proc.pid} did not exit; its conversation is "
                    "released anyway"
                )
                return
            real_threading.sleep(procs.REAP_POLL_S)

    def _finish(self) -> None:
        try:
            self._revoke_access()
            self._kill()
            self._end([_incomplete()])
            proc = self._proc
            if proc is not None:
                self._reap(proc)
            self._close_feeder()
            if proc is not None:
                procs.close_pipes(proc)
            self._log.close()
            self._settle()
            self._remove_run_folder()
        except Exception:
            logger.exception(f"Could not clean up {self.spec.title} reply {self.run_id}")
        finally:
            self._close_protocol()
            remove_all_scoped_sessions()
            _release(self)
            self._deliver_pending()

    def _settle(self) -> None:
        started_as = self._started_as
        if started_as is None:
            return
        session = self._protocol.settle(started_as, self._breached)
        if session is not None:
            self._call_hook(
                self._hooks.on_session,
                SessionReport(
                    engine_kind=self.spec.kind,
                    conversation_id=self.request.conversation_id,
                    run_id=self.run_id,
                    session_id=session,
                ),
            )

    def _close_protocol(self) -> None:
        try:
            self._protocol.close()
        except Exception:
            logger.exception(f"Could not close {self.spec.title} reply {self.run_id}")

    def _remove_run_folder(self) -> None:
        folder = self._run_folder
        if folder is None:
            return
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning(f"Could not delete the run folder {folder}")


def _incomplete() -> Done:
    return Done(reason=DoneReason.INCOMPLETE)


def stop_all(timeout: float = STOP_ALL_WAIT_S) -> None:
    """Cancel every turn, release the unstarted ones, and join the rest."""
    runs = running()
    for run in runs:
        run.cancel()
        run.abandon()
    deadline = time.monotonic() + timeout
    for run in runs:
        thread = run.out_thread
        remaining = max(0.0, deadline - time.monotonic())
        if thread is not None and not real_threading.join(thread, timeout=remaining):
            logger.warning(f"Engine reply {run.run_id} did not stop within {timeout} s")


def reset_state() -> None:
    """Stop every turn and forget them all. For tests."""
    stop_all()
    with _lock:
        _runs.clear()
        _conversations.clear()
        _tripped.clear()
        _trips.clear()


def _register_shutdown() -> None:
    from utils.shutdown import register_shutdown_hook

    register_shutdown_hook(stop_all, name="engine-turns", budget_s=STOP_ALL_WAIT_S + 1)


_register_shutdown()
