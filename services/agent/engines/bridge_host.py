"""The OpenAlgo bridge's host: the one MCP server an engine reaches, inside OpenAlgo.

An engine turn opens a :class:`BridgeSession` with the turn's ``ToolContext``
before its CLI starts, mounts :attr:`BridgeSession.mcp_server` under
:attr:`BridgeSession.name`, allows :attr:`BridgeSession.allowed_tools`, and
closes the session in its ``finally``. The CLI starts ``bridge_child.py``,
which connects here over loopback TCP and proves the session's token.

Threads, all real and module-level, started on the first session and stopped
by the shutdown hook:

- ``engine-bridge`` accepts on ``127.0.0.1:0`` and reads and writes every
  connection through the unpatched ``select`` and ``socket``. It answers
  ``tools/list`` itself and counts every ``tools/call`` against the session's
  cap before handing it on.
- ``engine-bridge-call-1`` to ``-4`` run the calls, so calls on one connection
  run in parallel and a slow one never holds up a read. A toolkit reaches the
  service layer through ``call_service`` and ``run_on_hub`` exactly as on an
  agno run. One session runs at most :data:`MAX_CALLS_IN_FLIGHT` at once, so
  another turn always finds a free worker.

A gated call, an order tool, ``request_mcp_action``, ``routine_code`` or
``routine_resume``, is parked instead of run: the worker opens an ``approvals``
request, queues its ``engine_request`` frame for the turn, and goes back to the
pool. The trader's answer, the request's expiry (checked by ``engine-bridge``
on every tick) or the session closing queues the call again with its decision,
and a worker writes the audit row and then runs the tool on allow or answers
the denial. One request may wait per session at a time.

Security invariant: any local process can connect to the port, so nothing a
peer sends before it proves a token may cost more than one small frame, and no
peer can end the loop. A connection that has not proved a token may send one
frame of at most :data:`HELLO_MAX_BYTES`; at most :data:`MAX_UNPROVEN` such
connections are kept (the oldest goes first) and :data:`MAX_CONNECTIONS` in
all, which keeps ``select.select`` on Windows well below its 512 sockets.

A session opened with ``http=True`` also listens on a loopback port of its
own for an engine that takes MCP servers only by URL (``bridge_http``): every
request must name that address in ``Host`` and carry the session's bearer
token, and the port closes with the session. An unproven request may send one
head of at most ``bridge_http.HEAD_MAX_BYTES`` and no body.

No greenlet ever waits here: opening and closing a session hold the real lock
for bookkeeping only, and a closed session's connections are closed by the
``engine-bridge`` thread.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import struct
import sys
import time
import uuid
from collections import Counter, deque
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from services.agent import prompts, routine_trading, viz_sink, web_sources
from services.agent.builder import DEFAULT_TOOL_CALL_LIMIT
from services.agent.engines import (
    announced,
    answer_parts,
    approvals,
    bridge_http,
    file_references,
)
from services.agent.engines.approvals import RequestKind, Source
from services.agent.engines.bridge_tools import (
    ALWAYS_LOAD_META,
    TOOL_FAILED,
    BridgeTools,
    ExtraTool,
    ToolOutcome,
    ask_for,
    engine_tools,
)
from services.agent.frames import Frame, Question
from services.agent.tools import ToolContext
from utils import real_threading, runtime
from utils.db_sessions import remove_all_scoped_sessions
from utils.logging import get_logger

logger = get_logger(__name__)

_socket = runtime.original("socket")
_select = runtime.original("select")

ENGINE_BRIDGE_WORKERS = 4
LOOPBACK = "127.0.0.1"
ADDR_ENV = "OA_BRIDGE_ADDR"
TOKEN_ENV = "OA_BRIDGE_TOKEN"
CHILD_PATH = Path(__file__).resolve().with_name("bridge_child.py")
BRIDGE_PREFIX = "oa_"
#: Seconds the slowest toolkit call allows itself: a hub crossing of 60 s and
#: web research that can take as long again. The CLI's own MCP tool timeout is
#: set above it.
LONGEST_CALL_S = 180.0
MCP_TOOL_TIMEOUT_MS = int((LONGEST_CALL_S + 60.0) * 1000)
MAX_FRAME_BYTES = 4 * 1024 * 1024
#: The most an HTTP connection may have sent and not yet been served: one request.
MAX_HTTP_INBOX_BYTES = bridge_http.HEAD_MAX_BYTES + MAX_FRAME_BYTES
#: The largest frame a connection may send before it proves a token; a hello is
#: about 90 bytes.
HELLO_MAX_BYTES = 256
MAX_UNPROVEN = 16
MAX_CONNECTIONS = 64
MAX_CALLS_IN_FLIGHT = 2
#: Failed waits in a row after which the loop gives up and the next session
#: starts a fresh host.
MAX_SELECT_FAILURES = 3
PEER_WARNING_EVERY_S = 60.0
HANDSHAKE_LIMIT_S = 10.0
SELECT_SLICE_S = 0.5
READ_CHUNK = 64 * 1024
STOP_JOIN_S = 10.0

CALL_LIMIT_TEXT = (
    "This reply has used all {limit} of its tool calls, so {name} was not run. Answer from "
    "what the earlier calls returned, and say what is missing."
)
CLOSED_TEXT = "This reply has ended, so {name} was not run."
TOOLS_UNAVAILABLE = "OpenAlgo could not prepare its tools for this reply. Try again."
MISSING_TEXT = (
    "{name} is missing {missing}, so the trader was not asked. Call it again with every "
    "required argument."
)
UNSHOWN_TEXT = (
    "{name} was not run and the trader was not asked: its {missing} cannot be shown to the "
    "trader whole (missing, too long, of the wrong type, holding a character that reorders "
    "how it reads, writing out a credential, or a routine this chat does not own). Call it "
    "again with that fixed."
)
ONE_AT_A_TIME_TEXT = {
    RequestKind.ORDER: "Wait for the trader to answer the order already waiting.",
    RequestKind.CONNECTOR: "Wait for the trader to answer the connector request already waiting.",
    RequestKind.CONFIRMATION: "Wait for the trader to answer the request already waiting.",
}
NO_TRADER_TEXT = "OpenAlgo cannot ask the trader here, so {name} was not run."
NO_PROGRESS_TEXT = (
    "{name} needs the trader's answer, and this call would stop waiting before it came, so "
    "{name} was not run and the trader was not asked."
)
ASKED_TEXT = (
    "You asked the trader, so {name} was not run: this turn ends with your questions. "
    "End your turn now; their answer arrives as their next message."
)
TRADING_OFF_TEXT = (
    "Trading was switched off in OpenAlgo before this could run, so nothing was sent to the broker."
)
CONNECTORS_OFF_TEXT = (
    "The connectors were switched off in OpenAlgo before this could run, so nothing was sent."
)

_HEADER = struct.Struct(">I")
_TOKEN_HEX_CHARS = 64


class BridgeUnavailable(Exception):
    """A session could not be opened. ``sentence`` is for the trader."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def can_ask_trader(mcp_call_timeout: float | None) -> bool:
    """Whether a CLI that gives up on an MCP call after ``mcp_call_timeout`` seconds can
    wait for the trader: through a whole approval and then the longest call."""
    return (
        mcp_call_timeout is not None
        and mcp_call_timeout >= approvals.ENGINE_REQUEST_TIMEOUT_S + LONGEST_CALL_S
    )


def waits_only_with_progress(mcp_call_timeout: float | None) -> bool:
    """Whether a CLI waits on an MCP call without limit only while progress comes
    (``mcp_call_timeout`` is ``math.inf``), so a gated call that asked for no progress
    cannot wait for the trader."""
    return mcp_call_timeout == math.inf


def bridge_name(key: int | str) -> str:
    """The reserved bridge name for a conversation: ``oa_`` and 8 hex characters.

    Stable across a conversation's turns, so a resumed CLI session finds the
    tools under the names it used before, and never ``openalgo``.
    """
    return BRIDGE_PREFIX + hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:8]


@dataclass(frozen=True)
class BridgeCall:
    """One ``tools/call`` the host accepted.

    Attributes:
        seq: Its place among this session's accepted calls, from 1.
        tool: The bare tool name.
        arguments: The arguments as the engine sent them.
    """

    seq: int
    tool: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class BridgeHooks:
    """Called on the ``engine-bridge-call-<n>`` worker running the call, synchronously.

    A hook must not block and must not touch the stream's queue. It may use
    the database: the worker removes its scoped sessions after every call. An
    exception is logged and the call goes on.

    Attributes:
        on_call_start: Before the tool runs.
        on_call_end: After it ran, with its outcome.
    """

    on_call_start: Callable[[BridgeCall], None] | None = None
    on_call_end: Callable[[BridgeCall, ToolOutcome], None] | None = None


class _SharedSink(viz_sink.VizSink):
    """The viz sink of a session whose calls run on several workers at once.

    Each entry is kept with the worker thread that queued it. A worker runs one
    call at a time and every rendering tool queues on the thread it runs on, so
    :meth:`take_own` takes exactly the frames of the call that worker just ran.
    The session is one turn, so its chart count is the turn's.
    """

    def __init__(self) -> None:
        super().__init__()
        self._sink_lock = real_threading.Lock()
        self._owners: list[int] = []

    def append(self, item: Any) -> None:
        with self._sink_lock:
            super().append(item)
            self._owners.append(real_threading.get_ident())

    def pop(self, index: Any = -1) -> Any:
        with self._sink_lock:
            self._owners.pop(index)
            return super().pop(index)

    def clear(self) -> None:
        with self._sink_lock:
            super().clear()
            self._owners.clear()

    def take_own(self) -> list[Frame]:
        """The frames the calling worker queued, oldest first; the others stay."""
        me = real_threading.get_ident()
        with self._sink_lock:
            entries = list(zip(self, self._owners, strict=True))
            own = [entry.frame for entry, owner in entries if owner == me]
            self[:] = [entry for entry, owner in entries if owner != me]
            self._owners[:] = [owner for owner in self._owners if owner != me]
        return own


def _arguments_key(arguments: object) -> str:
    return json.dumps(arguments or {}, sort_keys=True, separators=(",", ":"), default=str)


def _declared(listing: Iterable[Mapping[str, Any]]) -> dict[str, frozenset[str]]:
    """Each listed tool's declared argument names, for a tool whose schema names them."""
    declared = {}
    for tool in listing:
        properties = (tool.get("inputSchema") or {}).get("properties")
        if isinstance(properties, Mapping):
            declared[str(tool["name"])] = frozenset(str(name) for name in properties)
    return declared


@dataclass(frozen=True, eq=False)
class _CallFrames:
    """The frames one finished call produced, waiting for the engine to report its result."""

    tool: str
    arguments: str
    frames: tuple[Frame, ...]


@dataclass(eq=False)
class _Endpoint:
    """A session's own HTTP listener and the connections it accepted."""

    session: BridgeSession
    sock: Any
    port: int
    conns: set[_Conn] = field(default_factory=set)


@dataclass(eq=False)
class _Conn:
    sock: Any
    deadline: float
    inbox: bytearray = field(default_factory=bytearray)
    outbox: bytearray = field(default_factory=bytearray)
    session: BridgeSession | None = None
    closed: bool = False
    endpoint: _Endpoint | None = None
    request_id: Any = None
    answering: bool = False
    close_after: bool = False
    #: The session whose token this connection proved, while it waits for a
    #: place under the session's ``connection_limit``.
    waiting_for: BridgeSession | None = None


class BridgeSession:
    """One turn's tools, token and connections. Made by :func:`open_session`.

    Every attribute below is fixed when the session opens. ``close`` may be
    called from any thread, any number of times, and never blocks. ``context``
    carries the session's own viz sink under ``viz_sink.SINK_KEY`` and the
    turn's web page record under ``web_sources.KEY``.
    """

    def __init__(
        self,
        *,
        name: str,
        tools: BridgeTools,
        hooks: BridgeHooks,
        call_limit: int,
        port: int,
        context: ToolContext,
        defer_tools: bool = False,
        engine_defers: bool = False,
        needs_progress: bool = False,
        announced_only: bool = False,
        answer_bytes: int = 0,
        connection_limit: int | None = None,
    ) -> None:
        self.id = uuid.uuid4().hex
        self.connection_limit = connection_limit
        self._queued: deque[_Conn] = deque()
        self.announced_only = announced_only
        self._parts = answer_parts.Parts(answer_bytes) if answer_bytes else None
        self._announcements: announced.Announcements[_Job] = announced.Announcements()
        self._endpoint: _Endpoint | None = None
        self._http_token = secrets.token_urlsafe(32)
        self.name = name
        self.port = port
        self.call_limit = call_limit
        self.needs_progress = needs_progress
        self.tool_names = tools.names
        self.listing = tools.listing(defer=defer_tools, surface=context.surface)
        self._unsent = _unsent(self.listing, engine_defers=engine_defers)
        self._declared = _declared(self.listing)
        self._detailed: set[str] = set()
        self.user_id = str(context.user_id or "")
        self.conversation_id = context.conversation_id
        self._context = context
        self._token = secrets.token_bytes(32)
        self._tools = tools
        self._hooks = hooks
        self._sink: _SharedSink = context.extras[viz_sink.SINK_KEY]
        self._pages: web_sources.WebPageLog = context.extras[web_sources.KEY]
        self._calls = 0
        self._closed = False
        self._connections: set[_Conn] = set()
        self._frames: deque[_CallFrames] = deque()
        self._declined: deque[tuple[str, str]] = deque(maxlen=MAX_CONNECTIONS)
        self._in_flight = 0
        self._waiting: deque[_Job] = deque()
        self._turn: tuple[str, str] | None = None
        self._request: tuple[str, RequestKind] | None = None
        self._parked: dict[str, _Job] = {}
        self._live: deque[Frame] = deque()
        self._asked = False
        self._listed = False
        self._cancelled: set[tuple[_Conn, int]] = set()
        self._received: Counter[str] = Counter()

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        """Every tool as the CLI names it, ``mcp__<name>__<tool>``, for ``--allowedTools``."""
        return tuple(f"mcp__{self.name}__{tool}" for tool in self.tool_names)

    @property
    def mcp_server(self) -> dict[str, Any]:
        """The stdio server entry to mount under :attr:`name`.

        Security invariant: the environment carries the host's port and this
        session's token, and nothing else from OpenAlgo.
        """
        return {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-I", str(CHILD_PATH)],
            "env": {ADDR_ENV: f"{LOOPBACK}:{self.port}", TOKEN_ENV: self._token.hex()},
        }

    @property
    def mcp_http(self) -> dict[str, Any]:
        """The HTTP endpoint to mount under :attr:`name`, for a session opened with ``http``.

        Raises:
            ValueError: The session has no HTTP endpoint.
        """
        if self._endpoint is None:
            raise ValueError("this bridge session has no HTTP endpoint")
        return {
            "url": f"http://{LOOPBACK}:{self._endpoint.port}{bridge_http.PATH}",
            "headers": {"Authorization": f"Bearer {self._http_token}"},
        }

    @property
    def closed(self) -> bool:
        with _lock:
            return self._closed

    @property
    def listed(self) -> bool:
        """Whether the engine has asked for the tool list. Recorded before the
        list goes out, so an engine that waits for it before it answers sees it set."""
        with _lock:
            return self._listed

    def note_listed(self) -> None:
        with _lock:
            self._listed = True

    def received(self, tool: str) -> int:
        """How many calls of ``tool`` reached the host, refused ones included. Counted
        before the call is answered, so an engine reports its end only after this saw it."""
        with _lock:
            return self._received[tool]

    @property
    def calls_made(self) -> int:
        """Calls accepted so far, the refused ones over the cap not counted."""
        with _lock:
            return self._calls

    def bare_name(self, qualified: str) -> str | None:
        """The bridge tool ``qualified`` names as ``mcp__<name>__<tool>``, or None."""
        prefix = f"mcp__{self.name}__"
        if not qualified.startswith(prefix):
            return None
        tool = qualified[len(prefix) :]
        return tool if tool in self.tool_names else None

    def call_key(self, tool: str, arguments: object) -> str:
        """``arguments`` as ``tool`` takes them: the key a finished call is filed
        under and an engine's report of it is looked up by.

        Only the names ``tool``'s input schema declares count, on both sides.
        An engine may add names of its own to the call it reports (agy 1.5.30
        and 1.5.31 add ``toolSummary`` to every call's ``args`` and
        ``rawInput`` and call the tool without it), and a toolkit tool refuses
        a call with a name it does not declare, so such a name never tells two
        calls that ran apart.
        """
        declared = self._declared.get(tool)
        if declared is not None and isinstance(arguments, Mapping):
            arguments = {name: value for name, value in arguments.items() if name in declared}
        return _arguments_key(arguments)

    def take_frames(self, tool: str, arguments: object) -> list[Frame]:
        """The viz, ui and media frames of one finished call. Never blocks.

        The engine names a call by its own id, which the bridge never sees, so
        the call is found by what both sides see: the oldest finished call of
        ``tool`` with the same :meth:`call_key`. Every other call's frames stay
        until its own result is taken; the frames no result took are dropped
        when the session closes.
        """
        key = self.call_key(tool, arguments)
        with _lock:
            found = next(
                (call for call in self._frames if call.tool == tool and call.arguments == key),
                None,
            )
            if found is None:
                return []
            self._frames.remove(found)
        return list(found.frames)

    def take_declined(self, tool: str, arguments: object) -> bool:
        """Whether the finished call of ``tool`` with ``arguments`` ran nothing
        because its request was declined, expired or ended unanswered. Found like
        :meth:`take_frames`, and answered once. Never blocks."""
        key = (tool, self.call_key(tool, arguments))
        with _lock:
            if key not in self._declined:
                return False
            self._declined.remove(key)
        return True

    def note_declined(self, call: BridgeCall) -> None:
        """Remember that ``call``'s request ended without the trader's yes."""
        with _lock:
            self._declined.append((call.tool, self.call_key(call.tool, call.arguments)))

    def attach(self, run_id: str, engine_kind: str) -> None:
        """Name the turn this session serves, so its gated calls can ask the trader
        and its toolkits' audit rows carry the run id."""
        self._tools.name_run(run_id)
        with _lock:
            self._turn = (run_id, engine_kind)

    def take_live_frames(self) -> list[Frame]:
        """The ``engine_request`` and ``engine_request_resolved`` frames not yet taken,
        oldest first. Never blocks."""
        with _lock:
            frames = list(self._live)
            self._live.clear()
        return frames

    def note_web(self, urls: Iterable[str]) -> None:
        """Record pages the engine's own web steps returned or opened this turn, so
        ``render_ui`` may cite them. Never blocks."""
        self._pages.note(urls)

    def gate(self, tool: str) -> RequestKind | None:
        """The request ``tool`` needs before it runs, or None."""
        return self._tools.gate(tool)

    def refusal_after_asking(self, tool: str) -> ToolOutcome | None:
        """The refusal of any call once the turn showed the trader questions, or None.

        The questions end the turn as ``ask_trader`` ends an API model's run:
        nothing runs on the trader's behalf before they pick.
        """
        with _lock:
            asked = self._asked
        return ToolOutcome(ASKED_TEXT.format(name=tool[:80]), is_error=True) if asked else None

    @property
    def paper(self) -> bool:
        """Whether this turn's orders go to the sandbox because its bot trades on paper."""
        return self._context.paper

    def close(self, source: str = Source.TURN_END) -> None:
        """Revoke the token and close every connection; a later call is refused.

        A request still waiting for the trader is denied with ``source``.
        """
        _revoke(self, Source(source))

    def __enter__(self) -> BridgeSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def announce(self, tool: str, arguments: object) -> None:
        """The turn's stream announced a call of ``tool`` with ``arguments``: run
        the call held for it, or let the next such call run. Never blocks."""
        if not self.announced_only:
            return
        try:
            key = announced.key_of(tool, arguments)
        except file_references.Unmatchable:
            return
        with _lock:
            if self._closed:
                return
            job = self._announcements.heard(key)
            host = _host
        if job is not None and host is not None:
            _admit(host, job)

    def _part_key(self, call: BridgeCall) -> Hashable:
        try:
            return announced.key_of(call.tool, call.arguments)
        except file_references.Unmatchable:
            return (call.tool, call.seq)

    def next_part(self, call: BridgeCall) -> ToolOutcome | None:
        """The next part of an answer this same call is being sent in, or None."""
        if self._parts is None:
            return None
        with _lock:
            text = self._parts.next_part(call.tool, self._part_key(call))
        return None if text is None else ToolOutcome(text)

    def shaped(self, call: BridgeCall, outcome: ToolOutcome) -> ToolOutcome:
        """``outcome`` as an engine with ``answer_bytes`` reads it (:mod:`answer_parts`)."""
        if self._parts is None:
            return outcome
        key = self._part_key(call)
        text = answer_parts.without_local_paths(outcome.text)
        with _lock:
            if outcome.is_error:
                text = self._parts.failed(key, text)
            else:
                self._parts.succeeded(key)
            text = self._parts.first(call.tool, key, text)
        return replace(outcome, text=text)

    def claim_call(self) -> tuple[int, str | None]:
        """Count one ``tools/call``: ``(seq, None)``, or ``(0, refusal)`` past the cap or after close."""
        with _lock:
            if self._closed:
                return 0, CLOSED_TEXT
            if self._calls >= self.call_limit:
                return 0, CALL_LIMIT_TEXT
            self._calls += 1
            return self._calls, None

    def run_allowed(self, call: BridgeCall, request: approvals.PendingRequest) -> ToolOutcome:
        """Run a gated call the trader allowed, once trading or the connectors, read
        afresh, still allow it.

        SECURITY: a routine's confirmation runs under the card the trader
        approved (``routines.approved_cards``), and the tool refuses it unless the
        card it builds from its own read of the routine, the one it writes from,
        is that card. Any other confirmation runs the parked call as parked.
        """
        from services.agent import builder

        switches = builder.effective_tool_switches(self._context)
        if request.kind is RequestKind.ORDER and not switches.trading:
            return ToolOutcome(TRADING_OFF_TEXT, is_error=True)
        if request.kind is RequestKind.CONNECTOR and not switches.mcp:
            return ToolOutcome(CONNECTORS_OFF_TEXT, is_error=True)
        from services.agent.tools.routines import APPROVAL_VIEWS, approved_cards

        if request.kind is RequestKind.CONFIRMATION and call.tool in APPROVAL_VIEWS:
            with approved_cards([(call.tool, request.args)]):
                return self.run_call(call)
        return self.run_call(call)

    def run_call(self, call: BridgeCall) -> ToolOutcome:
        """Run ``call`` on the calling worker, with the hooks around it."""
        if self.closed:
            return ToolOutcome(CLOSED_TEXT.format(name=call.tool), is_error=True)
        _call_hook(self._hooks.on_call_start, call)
        try:
            outcome = self._tools.run(call.tool, dict(call.arguments))
        finally:
            frames = self._sink.take_own()
        if outcome.names_refused and self._first_details(call.tool):
            outcome = self._tools.details(call.tool, outcome.text) or outcome
        asked = any(isinstance(frame, Question) for frame in frames)
        if frames and not outcome.is_error:
            key = self.call_key(call.tool, call.arguments)
            finished = _CallFrames(call.tool, key, tuple(frames))
            with _lock:
                late = self._closed
                if not late:
                    self._frames.append(finished)
                if asked:
                    self._asked = True
            if late:
                _untaken_warning(Counter((call.tool,)))
            if asked:
                approvals.end_session(self.id, Source.ASKED)
        _call_hook(self._hooks.on_call_end, call, outcome)
        return outcome

    def _first_details(self, tool: str) -> bool:
        """Whether ``tool``'s schema answers a guess at it: the engine was not sent
        it, and this session has not answered one yet. Marks it answered."""
        if tool not in self._unsent:
            return False
        with _lock:
            first = tool not in self._detailed
            self._detailed.add(tool)
        return first

    def _matches(self, token: bytes) -> bool:
        return hmac.compare_digest(self._token, token)


def _unsent(listing: Iterable[Mapping[str, Any]], *, engine_defers: bool) -> frozenset[str]:
    """The tools a model may call before it has their schema: every one when the
    engine defers them itself, otherwise the ones the listing sends by name."""
    return frozenset(
        str(tool["name"])
        for tool in listing
        if engine_defers or (tool.get("_meta") or {}).get(ALWAYS_LOAD_META) is False
    )


def _call_hook(hook: Callable[..., None] | None, *args: object) -> None:
    if hook is None:
        return
    try:
        hook(*args)
    except Exception:
        logger.exception("An engine bridge hook failed")


EVENT_READ = 1
EVENT_WRITE = 2


@dataclass(frozen=True, eq=False)
class _Key:
    sock: Any
    events: int
    data: Any


class _Poller:
    """``selectors``' register, modify, unregister and select on the unpatched ``select``.

    Under eventlet 0.41.2, ``eventlet.patcher.original("selectors")`` is
    imported over the patched ``select`` module: its ``DefaultSelector`` is a
    ``SelectSelector`` that calls eventlet's green ``select``, which raises
    ``TypeError`` on Linux and must never run on a real thread anywhere.
    ``poll`` is used where the platform has it, because ``select.select``
    refuses a descriptor numbered 1024 or more on Linux; Windows has only
    ``select.select``. Used by the ``engine-bridge`` thread alone once started.
    """

    def __init__(self) -> None:
        self._keys: dict[int, _Key] = {}
        self._poll: Any = _select.poll() if hasattr(_select, "poll") else None

    def register(self, sock: Any, events: int, data: Any) -> None:
        fd = sock.fileno()
        if fd in self._keys:
            raise KeyError(fd)
        if self._poll is not None:
            self._poll.register(fd, _poll_flags(events))
        self._keys[fd] = _Key(sock, events, data)

    def modify(self, sock: Any, events: int, data: Any) -> None:
        fd = self._fd_of(sock)
        if self._poll is not None:
            self._poll.modify(fd, _poll_flags(events))
        self._keys[fd] = _Key(sock, events, data)

    def unregister(self, sock: Any) -> None:
        fd = self._fd_of(sock)
        del self._keys[fd]
        if self._poll is not None:
            self._poll.unregister(fd)

    def select(self, timeout: float) -> list[tuple[_Key, int]]:
        ready: dict[int, int] = {}
        if self._poll is not None:
            for fd, flags in self._poll.poll(math.ceil(timeout * 1000)):
                ready[fd] = ready.get(fd, 0) | _events_of(flags)
        else:
            readers = [fd for fd, key in self._keys.items() if key.events & EVENT_READ]
            writers = [fd for fd, key in self._keys.items() if key.events & EVENT_WRITE]
            readable, writable, _ = _select.select(readers, writers, [], timeout)
            for fd in readable:
                ready[fd] = EVENT_READ
            for fd in writable:
                ready[fd] = ready.get(fd, 0) | EVENT_WRITE
        found = []
        for fd, events in ready.items():
            key = self._keys.get(fd)
            if key is not None and events & key.events:
                found.append((key, events & key.events))
        return found

    def close(self) -> None:
        self._keys.clear()
        self._poll = None

    def _fd_of(self, sock: Any) -> int:
        for fd, key in self._keys.items():
            if key.sock is sock:
                return fd
        raise KeyError(sock)


def _poll_flags(events: int) -> int:
    flags = 0
    if events & EVENT_READ:
        flags |= _select.POLLIN
    if events & EVENT_WRITE:
        flags |= _select.POLLOUT
    return int(flags)


def _events_of(flags: int) -> int:
    """A hang-up or an error reads as both, so the next read or write sees it."""
    events = 0
    if flags & ~_select.POLLOUT:
        events |= EVENT_READ
    if flags & ~_select.POLLIN:
        events |= EVENT_WRITE
    return events


@dataclass(eq=False)
class _Host:
    listener: Any
    selector: Any
    wake_reader: Any
    wake_writer: Any
    port: int
    calls: Any
    stopping: bool = False
    thread: Any = None
    workers: list[Any] = field(default_factory=list)
    conns: set[_Conn] = field(default_factory=set)
    dirty: set[_Conn] = field(default_factory=set)
    to_close: set[_Conn] = field(default_factory=set)
    listen: set[_Endpoint] = field(default_factory=set)
    unlisten: set[_Endpoint] = field(default_factory=set)
    endpoints: set[_Endpoint] = field(default_factory=set)
    warned_at: float = -math.inf


@dataclass(frozen=True)
class _Job:
    """A call for the workers."""

    conn: _Conn
    session: BridgeSession
    seq: int
    call: BridgeCall
    progress: bool = False


@dataclass(frozen=True)
class _Decided:
    """A request that ended, for the workers: its audit row, then its parked call, if
    one is still parked, run on allow or answered with the denial."""

    session: BridgeSession
    decision: approvals.Decision
    parked: _Job | None


@dataclass
class _Parking:
    """One request whose call is still being parked, and a decision that ended it meanwhile.

    Its request's own callback carries it, so only that request's decision is
    held, from the moment the request is registered.
    """

    parked: bool = False
    early: approvals.Decision | None = None


_lock = real_threading.Lock()
_host: _Host | None = None
_sessions: dict[str, BridgeSession] = {}


def open_session(
    context: ToolContext,
    *,
    name_key: int | str | None = None,
    hooks: BridgeHooks | None = None,
    extra_tools: Iterable[ExtraTool] = (),
    call_limit: int = DEFAULT_TOOL_CALL_LIMIT,
    ask_trader: bool = False,
    defer_tools: bool = False,
    engine_defers: bool = False,
    tool_prefix: str = "",
    needs_progress: bool = False,
    http: bool = False,
    announced_only: bool = False,
    answer_bytes: int = 0,
    connection_limit: int | None = None,
) -> BridgeSession:
    """Open the bridge for one turn, or for the confinement Test.

    Builds the turn's tools on the calling thread, so call it where an agno
    agent would be built: on the request, before the stream opens. The
    context's viz sink is replaced by the session's own.

    Args:
        context: The chat surface's ``ToolContext`` for the turn.
        name_key: What the bridge name is derived from; the context's
            ``conversation_id`` when None.
        hooks: Called around every call, on its worker.
        extra_tools: Offered beside the toolkits.
        call_limit: ``tools/call`` accepted per session.
        ask_trader: Offer the gated tools, which ask the trader through the
            turn's stream. Only for a turn whose CLI waits long enough
            (:func:`can_ask_trader`), and that calls :meth:`BridgeSession.attach`.
        defer_tools: Send the tools outside ``bridge_tools.always_loaded`` by
            name, for an engine whose own lookup loads them (``Confinement.lookup_tools``).
        engine_defers: The engine keeps every tool's schema from its model until
            the model looks it up (``Confinement.defers_mcp_tools``).
        tool_prefix: What the engine's tool list puts before each tool's name,
            ``{server}`` standing for the bridge's name (``MissingTools.prefix``).
            A tool's result that names a tool names it the same way.
        needs_progress: Refuse a gated call that asked for no progress, unasked,
            for a CLI that waits only while progress comes
            (:func:`waits_only_with_progress`).
        http: Also listen for the engine's MCP client over HTTP on a loopback
            port of the session's own (:attr:`BridgeSession.mcp_http`).
        announced_only: Run a call only once the turn's stream announced it
            (:mod:`announced`, ``Confinement.calls_announced``).
        answer_bytes: Send each answer in parts of at most this many UTF-8
            bytes, without local paths (:mod:`answer_parts`); 0 for whole.
        connection_limit: The most connections that proved the session's token
            it holds at once; a further one waits for a free place. None for
            only the host's own limit (``Confinement.connections_per_chat``).

    Raises:
        ValueError: Neither ``name_key`` nor a conversation id was given.
        BridgeUnavailable: The tools could not be built or the host could not
            listen.
    """
    key = name_key if name_key is not None else context.conversation_id
    if key is None:
        raise ValueError("a bridge session needs a conversation id or a name key")
    name = bridge_name(key)
    sink = _SharedSink()
    pages = web_sources.log_of(context)
    if pages is None:
        pages = web_sources.WebPageLog()
    tool_context = replace(
        context,
        extras={
            **context.extras,
            viz_sink.SINK_KEY: sink,
            web_sources.KEY: pages,
            prompts.TOOL_PREFIX_KEY: tool_prefix.format(server=name),
        },
    )
    try:
        tools = engine_tools(tool_context, extra_tools, approvals=ask_trader)
    except Exception:
        logger.exception("Could not build the engine bridge's tools")
        raise BridgeUnavailable(TOOLS_UNAVAILABLE) from None
    with _lock:
        host = _host if _host is not None else _start_locked()
        session = BridgeSession(
            name=name,
            tools=tools,
            hooks=hooks or BridgeHooks(),
            call_limit=call_limit,
            port=host.port,
            context=tool_context,
            defer_tools=defer_tools,
            engine_defers=engine_defers,
            needs_progress=needs_progress,
            announced_only=announced_only,
            answer_bytes=answer_bytes,
            connection_limit=connection_limit,
        )
        if http:
            session._endpoint = _listen_for(host, session)
        _sessions[session.id] = session
    if http:
        _wake(host)
    return session


def _listen_for(host: _Host, session: BridgeSession) -> _Endpoint:
    """A loopback listener of ``session``'s own, for the host thread to register. Under ``_lock``."""
    try:
        sock, port = _bind_listener()
    except OSError:
        logger.exception("The engine bridge could not listen for a session on %s", LOOPBACK)
        raise BridgeUnavailable(TOOLS_UNAVAILABLE) from None
    endpoint = _Endpoint(session=session, sock=sock, port=port)
    host.listen.add(endpoint)
    return endpoint


def _revoke(session: BridgeSession, source: Source = Source.TURN_END) -> None:
    with _lock:
        if session._closed:
            return
        session._closed = True
        _sessions.pop(session.id, None)
        session._waiting.clear()
        session._announcements.clear()
        untaken = Counter(call.tool for call in session._frames)
        session._frames.clear()
        session._declined.clear()
        doomed = [*session._connections, *session._queued]
        session._connections.clear()
        session._queued.clear()
        host = _host
        endpoint = session._endpoint
        if host is not None:
            host.to_close.update(doomed)
            if endpoint is not None:
                host.unlisten.add(endpoint)
        elif endpoint is not None:
            endpoint.sock.close()
    approvals.end_session(session.id, source)
    if host is not None:
        _wake(host)
    if untaken:
        _untaken_warning(untaken)


def _untaken_warning(untaken: Counter[str]) -> None:
    """Log the tools whose cards no reported call took, never their arguments."""
    lost = ", ".join(f"{tool} ({count})" for tool, count in sorted(untaken.items()))
    logger.warning(
        "The engine reported no call that drew these cards, so the chat did not show them: %s",
        lost,
    )


def _bind(conn: _Conn, token: bytes) -> BridgeSession | None:
    """Bind ``conn`` to the open session whose token is ``token``, or queue it
    when the session has no free place (:func:`_take_place`), under the lock."""
    with _lock:
        found = None
        for session in _sessions.values():
            if session._matches(token):
                found = session
        if found is None or found._closed or conn.closed:
            return None
        _take_place(conn, found)
        return found


def _take_place(conn: _Conn, session: BridgeSession) -> bool:
    """Bind ``conn`` to ``session``, or, at its ``connection_limit``, queue it as
    proven until :func:`_close` frees a place. Under ``_lock``."""
    limit = session.connection_limit
    if limit is not None and len(session._connections) >= limit:
        if conn.waiting_for is not session:
            conn.waiting_for = session
            session._queued.append(conn)
        return False
    session._connections.add(conn)
    conn.session = session
    conn.waiting_for = None
    return True


def _bind_listener() -> tuple[Any, int]:
    sock = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    try:
        if hasattr(_socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((LOOPBACK, 0))
        sock.listen(16)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock, int(sock.getsockname()[1])


def _start_locked() -> _Host:
    """Start the listener, the ``engine-bridge`` thread and the workers. Under ``_lock``.

    Whatever fails, nothing it opened or started is left behind.
    """
    global _host
    try:
        listener, port = _bind_listener()
    except OSError:
        logger.exception("The engine bridge could not listen on %s", LOOPBACK)
        raise BridgeUnavailable(TOOLS_UNAVAILABLE) from None
    try:
        host = _new_host(listener, port)
    except OSError:
        listener.close()
        logger.exception("The engine bridge could not prepare its wake-up sockets")
        raise BridgeUnavailable(TOOLS_UNAVAILABLE) from None
    try:
        host.thread.start()
        for worker in host.workers:
            worker.start()
    except RuntimeError:
        logger.exception("The engine bridge could not start its threads")
        _abandon_start(host)
        raise BridgeUnavailable(TOOLS_UNAVAILABLE) from None
    _host = host
    logger.info("Engine bridge listening on %s:%s", LOOPBACK, port)
    return host


def _new_host(listener: Any, port: int) -> _Host:
    """The host for ``listener``, its threads made but not started.

    Raises:
        OSError: The wake-up pair could not be made; nothing of it is left open.
    """
    wake_reader, wake_writer = _socket.socketpair()
    try:
        wake_reader.setblocking(False)
        wake_writer.setblocking(False)
        selector = _Poller()
        selector.register(listener, EVENT_READ, "listener")
        selector.register(wake_reader, EVENT_READ, "wake")
    except OSError:
        wake_reader.close()
        wake_writer.close()
        raise
    host = _Host(
        listener=listener,
        selector=selector,
        wake_reader=wake_reader,
        wake_writer=wake_writer,
        port=port,
        calls=real_threading.Queue(),
    )
    host.thread = real_threading.Thread(
        target=_serve, args=(host,), name="engine-bridge", daemon=True
    )
    host.workers = [
        real_threading.Thread(
            target=_work, args=(host,), name=f"engine-bridge-call-{index}", daemon=True
        )
        for index in range(1, ENGINE_BRIDGE_WORKERS + 1)
    ]
    return host


def _abandon_start(host: _Host) -> None:
    """Undo a start that failed part way. Under ``_lock``.

    A loop that is running shuts the sockets itself once it sees ``stopping``;
    otherwise they are closed here. Every worker that started gets its stop.
    """
    host.stopping = True
    for _worker in host.workers:
        host.calls.put(None)
    if host.thread.is_alive():
        _wake(host)
        return
    for sock in (host.listener, host.wake_reader, host.wake_writer):
        sock.close()
    host.selector.close()


def _wake(host: _Host) -> None:
    try:
        host.wake_writer.send(b"\0")
    except OSError:
        pass


def _serve(host: _Host) -> None:
    failures = 0
    try:
        while True:
            with _lock:
                if host.stopping:
                    return
            try:
                ready = host.selector.select(SELECT_SLICE_S)
            except (OSError, ValueError):
                failures += 1
                if failures >= MAX_SELECT_FAILURES:
                    raise
                logger.exception("The engine bridge could not wait on its connections")
                _shed(host)
                continue
            failures = 0
            for key, mask in ready:
                _on_event(host, key, mask)
            _apply_requests(host)
            _expire_handshakes(host)
            _expire_unannounced(host)
            _expire_requests()
    except Exception:
        logger.exception("The engine bridge stopped")
    finally:
        _shut(host)
        _forget(host)


def _expire_requests() -> None:
    try:
        approvals.expire_due()
    except Exception:
        logger.exception("The engine bridge could not expire the requests waiting for the trader")


def _shed(host: _Host) -> None:
    """Close every connection that has not proved a token, or whose socket is gone."""
    for conn in list(host.conns):
        if conn.session is None or conn.sock.fileno() == -1:
            _close(host, conn)


def _warn_peer(host: _Host, message: str) -> None:
    """Log a refused peer at most once a minute, so a flood of them cannot flood the log."""
    now = time.monotonic()
    if now - host.warned_at >= PEER_WARNING_EVERY_S:
        host.warned_at = now
        logger.warning(message)


def _forget(host: _Host) -> None:
    """Let the next session start a fresh host when this one's loop ended on its own."""
    global _host
    with _lock:
        crashed = not host.stopping
        if _host is host:
            _host = None
    if crashed:
        for _worker in host.workers:
            host.calls.put(None)


def _on_event(host: _Host, key: Any, mask: int) -> None:
    if isinstance(key.data, _Endpoint):
        _accept(host, key.data)
    elif key.data == "listener":
        _accept(host)
    elif key.data == "wake":
        _drain_wake(host)
    else:
        conn = key.data
        try:
            if mask & EVENT_READ:
                _read(host, conn)
            if mask & EVENT_WRITE and not conn.closed:
                _flush(host, conn)
        except (OSError, ValueError):
            _close(host, conn)
        except Exception:
            logger.exception("The engine bridge closed a connection it could not serve")
            _close(host, conn)


def _accept(host: _Host, endpoint: _Endpoint | None = None) -> None:
    listener = endpoint.sock if endpoint is not None else host.listener
    while True:
        try:
            sock, _address = listener.accept()
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            logger.warning("The engine bridge could not accept a connection")
            return
        if len(host.conns) >= MAX_CONNECTIONS:
            _warn_peer(host, "The engine bridge refused connections over its limit")
            sock.close()
            continue
        unproven = [
            conn for conn in host.conns if conn.session is None and conn.waiting_for is None
        ]
        if len(unproven) >= MAX_UNPROVEN:
            _warn_peer(host, "The engine bridge dropped connections that had not proved a token")
            _close(host, min(unproven, key=lambda conn: conn.deadline))
        sock.setblocking(False)
        conn = _Conn(sock=sock, deadline=time.monotonic() + HANDSHAKE_LIMIT_S, endpoint=endpoint)
        host.conns.add(conn)
        if endpoint is not None:
            endpoint.conns.add(conn)
        host.selector.register(sock, EVENT_READ, conn)


def _drain_wake(host: _Host) -> None:
    try:
        while host.wake_reader.recv(4096):
            pass
    except (BlockingIOError, InterruptedError):
        return


def _read(host: _Host, conn: _Conn) -> None:
    try:
        data = conn.sock.recv(READ_CHUNK)
    except (BlockingIOError, InterruptedError):
        return
    if not data:
        _close(host, conn)
        return
    conn.inbox += data
    if conn.endpoint is not None:
        if len(conn.inbox) > MAX_HTTP_INBOX_BYTES:
            _warn_peer(host, "The engine bridge closed an HTTP connection that sent past a request")
            _close(host, conn)
            return
        _read_requests(host, conn, conn.endpoint)
        return
    while not conn.closed and len(conn.inbox) >= _HEADER.size:
        (size,) = _HEADER.unpack_from(conn.inbox)
        if size > (MAX_FRAME_BYTES if conn.session is not None else HELLO_MAX_BYTES):
            _close(host, conn)
            return
        end = _HEADER.size + size
        if len(conn.inbox) < end:
            return
        message = json.loads(bytes(conn.inbox[_HEADER.size : end]))
        del conn.inbox[:end]
        if not isinstance(message, dict):
            _close(host, conn)
            return
        _on_message(host, conn, message)


def _read_requests(host: _Host, conn: _Conn, endpoint: _Endpoint) -> None:
    """Serve the complete HTTP requests in ``conn``'s inbox, one at a time."""
    session = endpoint.session
    while not conn.closed and not conn.answering and not conn.close_after:
        try:
            head = bridge_http.parse_head(conn.inbox)
            if head is None:
                return
            bridge_http.check(head, endpoint.port, session._http_token)
            length = head.body_length
            if length > MAX_FRAME_BYTES:
                raise bridge_http.Refused(413)
        except bridge_http.Refused as refused:
            # Only the session's own client reaches a 405: its host, token and path
            # matched. The MCP Streamable HTTP client opens its event stream with a
            # GET and expects 405 from a server that has none (MCP 2025-06-18).
            if refused.status != 405:
                _warn_peer(host, "The engine bridge refused an HTTP request it does not serve")
            _answer_http(host, conn, bridge_http.refusal(refused.status), close=True)
            return
        if len(conn.inbox) < head.size + length:
            return
        if conn.session is None:
            bound = _bind_http(conn, session)
            if bound is None:
                _close(host, conn)
                return
            if not bound:
                return
        body = bytes(conn.inbox[head.size : head.size + length])
        del conn.inbox[: head.size + length]
        _on_request(host, conn, session, body)


def _bind_http(conn: _Conn, session: BridgeSession) -> bool | None:
    """True once bound, False while it waits for a place with its request kept,
    None when the session or the connection has closed."""
    with _lock:
        if session._closed or conn.closed:
            return None
        if conn.waiting_for is session:
            return False
        return _take_place(conn, session)


def _on_request(host: _Host, conn: _Conn, session: BridgeSession, body: bytes) -> None:
    routed = bridge_http.route(body)
    if isinstance(routed, bytes):
        _answer_http(host, conn, routed)
        return
    with _lock:
        conn.request_id = routed.request_id
        conn.answering = True
    if routed.kind == "list":
        _on_message(host, conn, {"type": "list", "id": 0})
    else:
        message = {"type": "call", "id": 0, "name": routed.name, "arguments": routed.arguments}
        _on_call(host, conn, session, message)


def _answer_http(host: _Host, conn: _Conn, data: bytes, *, close: bool = False) -> None:
    with _lock:
        if conn.closed:
            return
        conn.outbox += data
        conn.close_after = conn.close_after or close
        host.dirty.add(conn)


def _on_message(host: _Host, conn: _Conn, message: dict[str, Any]) -> None:
    session = conn.session
    if session is None:
        _handshake(host, conn, message)
        return
    kind, seq = message.get("type"), message.get("id")
    if not isinstance(seq, int):
        _close(host, conn)
    elif kind == "list":
        session.note_listed()
        _send(host, conn, {"type": "tools", "id": seq, "tools": session.listing})
    elif kind == "call":
        _on_call(host, conn, session, message)
    elif kind == "cancel":
        _on_cancel(conn, session, seq)
    else:
        _close(host, conn)


def _handshake(host: _Host, conn: _Conn, message: dict[str, Any]) -> None:
    token = message.get("token")
    raw = None
    if message.get("type") == "hello" and isinstance(token, str) and len(token) == _TOKEN_HEX_CHARS:
        try:
            raw = bytes.fromhex(token)
        except ValueError:
            raw = None
    if raw is None or _bind(conn, raw) is None:
        _warn_peer(host, "The engine bridge refused a connection that did not prove a live token")
        _close(host, conn)
        return
    if conn.session is not None:
        _send(host, conn, {"type": "welcome"})


def _on_call(host: _Host, conn: _Conn, session: BridgeSession, message: dict[str, Any]) -> None:
    seq, name, arguments = message["id"], message.get("name"), message.get("arguments")
    if not isinstance(name, str) or not isinstance(arguments, dict):
        _close(host, conn)
        return
    with _lock:
        session._received[name] += 1
    accepted, refusal = session.claim_call()
    if refusal is not None:
        text = refusal.format(name=name[:80], limit=session.call_limit)
        _send(host, conn, _result_frame(seq, ToolOutcome(text, is_error=True)))
        return
    call = BridgeCall(seq=accepted, tool=name, arguments=arguments)
    job = _Job(conn, session, seq, call, progress=message.get("progress") is True)
    if session.announced_only and name in session.tool_names:
        _admit_announced(host, job)
    else:
        _admit(host, job)


def _admit_announced(host: _Host, job: _Job) -> None:
    """Admit ``job`` once the turn's stream announced it (:mod:`announced`)."""
    call = job.call
    try:
        mentioned = file_references.mentioned(call.arguments)
        key = None if mentioned else announced.key_of(call.tool, call.arguments)
    except file_references.Unmatchable:
        mentioned, key = False, None
    if key is None:
        text = announced.FILE_TEXT if mentioned else announced.UNANNOUNCED_TEXT
        refusal = ToolOutcome(text.format(name=call.tool[:80]), is_error=True)
        _send(host, job.conn, _result_frame(job.seq, refusal))
        return
    with _lock:
        ready = job.session._announcements.take(key, job, time.monotonic())
    if ready:
        _admit(host, job)


def _expire_unannounced(host: _Host) -> None:
    now = time.monotonic()
    with _lock:
        late = [
            job
            for session in _sessions.values()
            if session.announced_only
            for job in session._announcements.expired(now)
        ]
    for job in late:
        name = job.call.tool[:80]
        logger.warning(f"The engine bridge refused a call of {name} its stream never announced")
        refusal = ToolOutcome(announced.UNANNOUNCED_TEXT.format(name=name), is_error=True)
        _send(host, job.conn, _result_frame(job.seq, refusal))


def _on_cancel(conn: _Conn, session: BridgeSession, seq: int) -> None:
    """The engine gave up on call ``seq``: drop it while it waits for a worker, or
    withdraw its request while it waits for the trader. A call already running runs on;
    one being parked is withdrawn as it parks."""
    with _lock:
        if session._announcements.drop(lambda job: job.conn is conn and job.seq == seq):
            return
        waiting = next(
            (job for job in session._waiting if job.conn is conn and job.seq == seq), None
        )
        if waiting is not None:
            session._waiting.remove(waiting)
            return
        request_id = next(
            (rid for rid, job in session._parked.items() if job.conn is conn and job.seq == seq),
            None,
        )
        if request_id is None:
            session._cancelled.add((conn, seq))
            return
    approvals.withdraw(request_id)


def _admit(host: _Host, job: _Job) -> None:
    """Hand ``job`` to the workers, or keep it until one of its session's calls ends."""
    session = job.session
    with _lock:
        if session._in_flight >= MAX_CALLS_IN_FLIGHT:
            session._waiting.append(job)
            return
        session._in_flight += 1
    host.calls.put(job)


def _call_ended(host: _Host, session: BridgeSession) -> None:
    """One of ``session``'s calls ended: hand on the next one it kept waiting."""
    with _lock:
        session._in_flight -= 1
        job = session._waiting.popleft() if session._waiting else None
        if job is not None:
            session._in_flight += 1
    if job is not None:
        host.calls.put(job)


def _result_frame(seq: int, outcome: ToolOutcome) -> dict[str, Any]:
    return {"type": "result", "id": seq, "result": outcome.to_mcp()}


def _send(host: _Host, conn: _Conn, message: dict[str, Any]) -> None:
    """Queue a frame for ``conn``, or the HTTP response to its open request; the
    ``engine-bridge`` thread writes it. Any thread."""
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    with _lock:
        if conn.closed:
            return
        if conn.endpoint is not None:
            conn.outbox += bridge_http.answer(conn.request_id, message)
            conn.request_id = None
            conn.answering = False
        else:
            conn.outbox += _HEADER.pack(len(body)) + body
        host.dirty.add(conn)
    _wake(host)


def _flush(host: _Host, conn: _Conn) -> None:
    with _lock:
        chunk = bytes(conn.outbox[:READ_CHUNK])
    try:
        sent = conn.sock.send(chunk) if chunk else 0
    except (BlockingIOError, InterruptedError):
        return
    with _lock:
        del conn.outbox[:sent]
        idle = not conn.outbox
    if idle and conn.close_after:
        _close(host, conn)
    elif idle:
        host.selector.modify(conn.sock, EVENT_READ, conn)
        if conn.endpoint is not None and conn.inbox:
            _read_requests(host, conn, conn.endpoint)


def _apply_requests(host: _Host) -> None:
    with _lock:
        dirty, host.dirty = host.dirty, set()
        doomed, host.to_close = host.to_close, set()
        listen, host.listen = host.listen, set()
        unlisten, host.unlisten = host.unlisten, set()
    for endpoint in listen - unlisten:
        host.selector.register(endpoint.sock, EVENT_READ, endpoint)
        host.endpoints.add(endpoint)
    for endpoint in unlisten:
        _unlisten(host, endpoint)
    for conn in doomed:
        _close(host, conn)
    for conn in dirty - doomed:
        if not conn.closed:
            host.selector.modify(conn.sock, EVENT_READ | EVENT_WRITE, conn)


def _unlisten(host: _Host, endpoint: _Endpoint) -> None:
    host.endpoints.discard(endpoint)
    try:
        host.selector.unregister(endpoint.sock)
    except (KeyError, ValueError, OSError):
        pass
    endpoint.sock.close()
    for conn in list(endpoint.conns):
        _close(host, conn)


def _expire_handshakes(host: _Host) -> None:
    now = time.monotonic()
    for conn in [
        c for c in host.conns if c.session is None and c.waiting_for is None and now >= c.deadline
    ]:
        _warn_peer(host, "The engine bridge closed a connection that never proved a token")
        _close(host, conn)


def _close(host: _Host, conn: _Conn) -> None:
    freed: _Conn | None = None
    with _lock:
        if conn.closed:
            return
        conn.closed = True
        conn.outbox.clear()
        session = conn.session
        if session is not None:
            session._connections.discard(conn)
            freed = _next_in_queue(session)
        elif conn.waiting_for is not None:
            try:
                conn.waiting_for._queued.remove(conn)
            except ValueError:
                pass
    host.conns.discard(conn)
    if conn.endpoint is not None:
        conn.endpoint.conns.discard(conn)
    try:
        host.selector.unregister(conn.sock)
    except (KeyError, ValueError, OSError):
        pass
    try:
        conn.sock.close()
    except OSError:
        pass
    if freed is not None:
        _admit_waiting(host, freed)


def _next_in_queue(session: BridgeSession) -> _Conn | None:
    """The first queued connection of ``session``, bound in the place just
    freed. Under ``_lock``."""
    while session._queued and not session._closed:
        waiting = session._queued.popleft()
        if not waiting.closed:
            _take_place(waiting, session)
            return waiting
    return None


def _admit_waiting(host: _Host, conn: _Conn) -> None:
    """Serve a connection that waited for a place: its kept HTTP request, or the
    welcome its handshake is owed."""
    if conn.endpoint is not None:
        _read_requests(host, conn, conn.endpoint)
    else:
        _send(host, conn, {"type": "welcome"})


def _work(host: _Host) -> None:
    while True:
        job = host.calls.get()
        if job is None:
            return
        if isinstance(job, _Decided):
            _finish_decided(host, job)
            continue
        call = job.call
        outcome: ToolOutcome | None
        try:
            outcome = job.session.next_part(call)
            if outcome is None:
                outcome = job.session.refusal_after_asking(call.tool)
                if outcome is not None:
                    outcome = job.session.shaped(call, outcome)
            if outcome is None:
                kind = job.session.gate(call.tool)
                if kind is None:
                    outcome = job.session.shaped(call, job.session.run_call(call))
                elif job.session.needs_progress and not job.progress:
                    outcome = ToolOutcome(
                        NO_PROGRESS_TEXT.format(name=call.tool[:80]), is_error=True
                    )
                else:
                    outcome = _park(host, job, kind)
        except Exception:
            logger.exception("Engine bridge call %s failed", call.tool)
            outcome = ToolOutcome(TOOL_FAILED.format(name=call.tool[:80]), is_error=True)
        finally:
            remove_all_scoped_sessions()
        try:
            if outcome is not None:
                _send(host, job.conn, _result_frame(job.seq, outcome))
        finally:
            _call_ended(host, job.session)


def _park(host: _Host, job: _Job, kind: RequestKind) -> ToolOutcome | None:
    """Open a request for a gated call and keep the call until it is decided.

    Returns None once parked, or the refusal the engine reads instead.
    """
    session, call = job.session, job.call
    ask = ask_for(
        call.tool, kind, call.arguments, paper=session.paper, chat=session.conversation_id
    )
    if ask.missing:
        refusal = UNSHOWN_TEXT if kind is RequestKind.CONFIRMATION else MISSING_TEXT
        hidden = ask.args.get("hidden")
        why = [str(sentence) for sentence in hidden] if isinstance(hidden, list) else []
        said = refusal.format(name=call.tool[:80], missing=", ".join(ask.missing))
        return ToolOutcome(" ".join([said, *why]), is_error=True)
    level, by_level = _level_decides(session, kind, ask)
    ask = replace(ask, level=level)
    with _lock:
        if session._closed:
            return ToolOutcome(CLOSED_TEXT.format(name=call.tool[:80]), is_error=True)
        turn = session._turn
        if turn is None:
            return ToolOutcome(NO_TRADER_TEXT.format(name=call.tool[:80]), is_error=True)
        if session._request is not None:
            return ToolOutcome(ONE_AT_A_TIME_TEXT[session._request[1]], is_error=True)
        session._request = ("", kind)
    try:
        asker = approvals.Asker(
            session_id=session.id,
            run_id=turn[0],
            user_id=session.user_id,
            conversation_id=session.conversation_id,
            engine_kind=turn[1],
        )
        parking = _Parking()
        request = approvals.open_request(
            asker, ask, lambda decision: _decided(host, session, decision, parking)
        )
    except BaseException:
        with _lock:
            session._request = None
        raise
    from services.agent import inbox

    try:
        allowance = routine_trading.allowance_for(request)
        frame = request.frame()
        if allowance is not None:
            frame = replace(frame, answered_by=str(Source.ROUTINE))
        elif by_level:
            frame = replace(frame, answered_by=str(Source.LEVEL))
        else:
            inbox.engine_request_opened(request)
    except BaseException:
        with _lock:
            parking.parked = True
            dropped = parking.early
            session._request = None
        if dropped is not None:
            host.calls.put(_Decided(session=session, decision=dropped, parked=None))
        raise
    with _lock:
        parking.parked = True
        early = parking.early
        closed = session._closed
        session._request = (request.request_id, kind) if early is None else None
        if early is None:
            session._parked[request.request_id] = job
        session._live.append(frame)
        if early is not None:
            session._live.append(early.frame())
        given_up = (job.conn, job.seq) in session._cancelled
        session._cancelled.discard((job.conn, job.seq))
    if early is not None:
        host.calls.put(_Decided(session=session, decision=early, parked=job))
    elif given_up:
        approvals.withdraw(request.request_id)
    if closed:
        approvals.end_session(session.id, Source.TURN_END)
    if allowance is not None and early is None:
        _allow_for_routine(request, allowance)
    elif by_level and early is None:
        _allow_by_level(request)
    logger.info(
        "Engine reply %s asks the trader about %s (request %s)",
        request.run_id,
        call.tool,
        request.request_id,
    )
    return None


def _level_decides(
    session: BridgeSession, kind: RequestKind, ask: approvals.Ask
) -> tuple[str, bool]:
    """The chat's approval level in words, read now, and whether it allows this call itself.

    Only Full access allows a call, and only a save its level runs
    (:mod:`services.agent.approval_levels`); an order, a connector call and a
    routine's code or delete never.
    """
    from services.agent import approval_levels

    levels = approval_levels.current(
        session.user_id, session._context.bot_id, session.conversation_id
    )
    label = approval_levels.LABELS[levels.level]
    if kind is not RequestKind.CONFIRMATION:
        return label, False
    tool_class = approval_levels.class_of(ask.tool)
    verdict = approval_levels.decide(levels.level, tool_class, approval_levels.API)
    return label, verdict is approval_levels.Verdict.RUN


def _allow_by_level(request: approvals.PendingRequest) -> None:
    """Allow a request the chat's Full access level approves, after its frame went out marked so."""
    from services.agent import approval_levels

    try:
        approvals.allow_by_level(
            request.run_id,
            request.request_id,
            user_id=request.user_id,
            note=approval_levels.APPROVED_BY_LEVEL,
        )
    except (approvals.UnknownRequest, approvals.AlreadyAnswered):
        logger.warning("A request the approval level allowed had already ended")


def _allow_for_routine(
    request: approvals.PendingRequest, allowance: routine_trading.Allowance
) -> None:
    """Allow an order request the run's routine took, after its frame went out marked so."""
    try:
        approvals.allow_for_routine(
            request.run_id,
            request.request_id,
            user_id=request.user_id,
            actor=allowance.actor,
            note=routine_trading.NOTE,
        )
    except (approvals.UnknownRequest, approvals.AlreadyAnswered):
        logger.warning("A routine's order request had already ended")


def _decided(
    host: _Host, session: BridgeSession, decision: approvals.Decision, parking: _Parking
) -> None:
    """A request ended: queue its resolved frame, and its parked call for a worker. Any thread.

    One that ends while its call is still being parked (answered the moment
    its Inbox item opened, or stopped) is held in ``parking`` for
    :func:`_park`, which hands it on with the call once parked, so the engine
    always gets its answer.
    """
    request_id = decision.request.request_id
    with _lock:
        if not parking.parked:
            parking.early = decision
            return
        job = session._parked.pop(request_id, None)
        if session._request is not None and session._request[0] == request_id:
            session._request = None
        session._live.append(decision.frame())
    host.calls.put(_Decided(session=session, decision=decision, parked=job))


def _finish_decided(host: _Host, decided: _Decided) -> None:
    """Write the decision's audit row, then run the allowed call or answer the denial."""
    from services.agent import inbox

    decision, job = decided.decision, decided.parked
    outcome: ToolOutcome | None = None
    try:
        inbox.engine_request_ended(decision)
        decision.record()
        if job is None:
            return
        if decision.allow:
            outcome = job.session.run_allowed(job.call, decision.request)
        else:
            job.session.note_declined(job.call)
            outcome = ToolOutcome(approvals.denial_text(decision), is_error=True)
    except Exception:
        logger.exception("Engine bridge call %s failed after its decision", decision.request.tool)
        outcome = ToolOutcome(TOOL_FAILED.format(name=decision.request.tool[:80]), is_error=True)
    finally:
        remove_all_scoped_sessions()
    if outcome is not None and job is not None:
        _send(host, job.conn, _result_frame(job.seq, job.session.shaped(job.call, outcome)))


def _shut(host: _Host) -> None:
    with _lock:
        pending = host.listen | host.unlisten
        host.listen, host.unlisten = set(), set()
    for endpoint in host.endpoints | pending:
        _unlisten(host, endpoint)
    for conn in list(host.conns):
        _close(host, conn)
    for sock in (host.listener, host.wake_reader, host.wake_writer):
        try:
            host.selector.unregister(sock)
        except (KeyError, ValueError, OSError):
            pass
        sock.close()
    host.selector.close()


def running() -> bool:
    """Whether the host is listening."""
    with _lock:
        return _host is not None


def open_sessions() -> list[BridgeSession]:
    """Every session not yet closed."""
    with _lock:
        return list(_sessions.values())


def stop(timeout: float = STOP_JOIN_S) -> None:
    """Close every session, stop the threads and the listener. A later session starts it again."""
    global _host
    with _lock:
        host, _host = _host, None
        sessions = list(_sessions.values())
    for session in sessions:
        _revoke(session)
    if host is None:
        return
    with _lock:
        host.stopping = True
    _wake(host)
    if host.thread is not None and not real_threading.join(host.thread, timeout=timeout):
        logger.warning("The engine bridge thread did not stop within %s s", timeout)
    for _worker in host.workers:
        host.calls.put(None)
    for worker in host.workers:
        if not real_threading.join(worker, timeout=timeout):
            logger.warning("An engine bridge worker did not stop within %s s", timeout)


def _register_shutdown() -> None:
    from utils.shutdown import register_shutdown_hook

    register_shutdown_hook(stop, name="engine-bridge", budget_s=2 * STOP_JOIN_S + 1)


_register_shutdown()
