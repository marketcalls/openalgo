"""The agent SSE wire contract.

Every byte the `/agent` stream writes is produced here, and this module is the
only definition of what the browser may receive. Two rules keep it useful:

    **No agno import, direct or transitive.** This is the transport contract and
    nothing else. `stream.py` translates agno's events into these frames; the
    frames themselves know nothing about the library that produced them, so the
    blueprint, the tests and the client-side contract stay importable with agno
    absent or not yet installed.

    **No I/O.** No database, no logging, no clock, no network. A frame is built
    on a real OS thread, handed across a real queue and serialised on a
    greenlet, so it has to be a plain value with no hidden dependency on which
    world it was created in.

Wire format
-----------

One frame is one SSE data event::

    data: {"type": "token", "delta": "hel"}\\n\\n

There is deliberately **no** `event:` line. Every frame is discriminated on its
`type` field, which lets the client run one switch over an open union and lets
the request carry a JSON body, since it is read with `fetch` plus a
`ReadableStream` reader rather than `EventSource`.

:func:`heartbeat` emits an SSE comment, not a frame. A comment keeps an idle
connection out of a reverse proxy's read timeout without the client having to
know or ignore a keepalive message type.

Typical use
-----------

    from services.agent.frames import DoneReason, Done, Token, sse

    yield sse(Token(delta=chunk))
    yield sse(Done(reason=DoneReason.STOP))
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import InitVar, dataclass, field, fields, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any, ClassVar

# Response headers for the streaming routes. `X-Accel-Buffering` is what stops
# nginx holding a frame back until its buffer fills, which turns a token stream
# into one long pause followed by the whole answer at once.
#
# `Connection` is deliberately absent. It is a hop-by-hop header, which PEP 3333
# forbids a WSGI application from setting, and the server owns it: HTTP/1.1 is
# persistent by default, so asking for keep-alive buys nothing, while a
# chunked stream that the server means to close ends up answering
# `Connection: keep-alive, close` - both tokens, merged, contradicting each
# other. A client that reads the first token keeps the socket in its pool and
# the server has already closed it, so the next request on that connection gets
# no reply at all and sits out its whole timeout. Measured against the dev
# server: every call made after a finished turn on the same connection timed
# out, while the same call on a fresh connection answered in milliseconds.
SSE_HEADERS: Mapping[str, str] = MappingProxyType(
    {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
)

#: ``Usage.billing`` for a turn an engine (the operator's own coding-agent
#: CLI) ran: it came out of that CLI's own sign-in, so ``cost_usd`` is None.
BILLING_ENGINE = "engine"
#: :attr:`Compaction.by` when an engine condensed its own session.
COMPACTED_BY_ENGINE = "engine"


class DoneReason(StrEnum):
    """Why a run ended.

    A run that pauses for a confirmation ends its stream with a
    :class:`Confirm` frame and **no** :class:`Done`, so the absence of a done
    frame is not by itself a failure. See `docs/design/55-agent/README.md`.
    """

    STOP = "stop"
    CANCELLED = "cancelled"
    INCOMPLETE = "incomplete"


class NoticeLevel(StrEnum):
    """Severity of an out-of-band message shown beside the conversation."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ErrorKind(StrEnum):
    """Which layer failed, so the client can suggest the right fix.

    The field is typed as a plain string and any value is carried through
    untouched; these are the values this module ships, and using one of them
    keeps the client's handling of a common failure predictable.

    Attributes:
        CONFIG: No usable model is configured, or the named one is disabled.
        INPUT: The request itself was malformed or rejected before the run.
        PROVIDER: The upstream model provider refused or failed the call.
        TOOL: A tool raised in a way the run could not recover from.
        INTERNAL: Anything else, including a bug in this module.
        LIMIT: An engine's plan reached its usage limit, so it cannot answer
            until the limit resets.
        SIGNED_OUT: An engine is not signed in on the machine running OpenAlgo.
    """

    CONFIG = "config"
    INPUT = "input"
    PROVIDER = "provider"
    TOOL = "tool"
    INTERNAL = "internal"
    LIMIT = "limit"
    SIGNED_OUT = "signed_out"


@dataclass(frozen=True, slots=True)
class Frame:
    """Base for every frame on the wire.

    Frozen because a frame crosses a thread boundary: it is built on the real
    OS thread running the agent and serialised on the greenlet draining the
    queue. Nothing may mutate it in between.

    Attributes:
        FRAME_TYPE: The value written to the `type` key. Set by each subclass.
    """

    FRAME_TYPE: ClassVar[str] = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a JSON-ready dict.

        Returns:
            The frame's fields in declaration order, preceded by a `type` key
            carrying this class's :attr:`FRAME_TYPE`. Values are returned by
            reference and are not copied.
        """
        payload: dict[str, Any] = {"type": self.FRAME_TYPE}
        for spec in fields(self):
            payload[spec.name] = getattr(self, spec.name)
        return payload


@dataclass(frozen=True, slots=True)
class Start(Frame):
    """First frame of every run, sent before any model output.

    Attributes:
        run_id: Agno's run identifier, needed to cancel or resume this run.
        session_id: Agno's session identifier, carried by a confirm resume.
        conversation_id: The `ag_conversation` row this run belongs to.
    """

    FRAME_TYPE: ClassVar[str] = "start"

    run_id: str
    session_id: str
    conversation_id: int | str
    #: The stored ``ag_message`` row for the question that opened this run, or
    #: an empty string on a surface that stores nothing. The client needs it to
    #: edit that question later: its own message ids are local counters, and
    #: truncation addresses rows by their database id.
    user_message_id: int | str = ""


@dataclass(frozen=True, slots=True)
class Token(Frame):
    """One chunk of assistant prose.

    Attributes:
        delta: The new characters only. The client appends; it never replaces.
    """

    FRAME_TYPE: ClassVar[str] = "token"

    delta: str


@dataclass(frozen=True, slots=True)
class ToolStart(Frame):
    """A tool call has been dispatched.

    Attributes:
        id: The tool call id, matching the later :class:`ToolEnd`.
        name: The tool's registered name.
        args: The arguments the model supplied, already JSON-safe.
        writes: The call changes something the trader owns
            (:func:`services.agent.write_actions.writes`), so the chat shows
            it if it fails, with tool steps hidden too. Worked out from
            ``name`` and ``args`` when not given.
    """

    FRAME_TYPE: ClassVar[str] = "tool_start"

    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    writes: bool | None = None

    def __post_init__(self) -> None:
        if self.writes is None:
            from services.agent.write_actions import writes

            object.__setattr__(self, "writes", writes(self.name, self.args))


@dataclass(frozen=True, slots=True)
class ToolEnd(Frame):
    """A tool call has returned.

    Exactly one of these follows each :class:`ToolStart`. Agno reports a failed
    call twice, as a completed event carrying an error and then a separate error
    event; the translator suppresses the second so a single failure is not shown
    to the user as two.

    Attributes:
        id: The tool call id, matching the earlier :class:`ToolStart`.
        name: The tool's registered name.
        ok: False when the call raised or returned an error.
        result: The tool's return value, already JSON-safe and length-capped.
        duration: Wall-clock seconds the call took, or None when not measured.
        loaded: The call was made before the model had the tool's schema, so
            nothing ran and the result is that schema
            (:func:`~services.agent.engines.bridge_tools.details_answer`). The
            chat shows it as a neutral step, not a failure; ``ok`` stays False.
        misnamed: The engine's CLI refused the call, with exactly its own
            answer for a tool it does not have (an OpenAlgo tool called without
            its prefix, say), so nothing ran and the result says so. The chat
            shows it as a neutral step, not a failure; ``ok`` stays False.
        declined: The trader declined the call's approval, it expired
            unanswered, or the turn moved on while it waited, so nothing ran.
            The trader's choice, never a failure: the card already says so.
        failed: The call did not do what it was asked: it raised, the engine
            reported an error, or its toolkit marked the result failed, as
            every refusal and broker rejection of an order is
            (:func:`services.agent.write_actions.failed`). Worked out from
            ``ok`` and the result when not given; False for a ``loaded``,
            ``misnamed`` or ``declined`` call. The chat shows a failed call
            that writes (:attr:`ToolStart.writes`) with tool steps hidden too.
        reason: Why a failed call did not go through, in the words its result
            gives (:func:`services.agent.write_actions.failure_reason`), or None.
        raw: The result as the tool returned it, before ``result`` was masked
            and cut to length; ``failed`` and ``reason`` are read from it, so a
            long result keeps its mark. Not part of the frame.
    """

    FRAME_TYPE: ClassVar[str] = "tool_end"

    id: str
    name: str
    ok: bool
    result: Any = None
    duration: float | None = None
    loaded: bool = False
    misnamed: bool = False
    declined: bool = False
    failed: bool | None = None
    reason: str | None = None
    raw: InitVar[Any] = None

    def __post_init__(self, raw: Any) -> None:
        if self.failed is not None:
            return
        from services.agent.write_actions import failed, failure_reason

        said = self.result if raw is None else raw
        nothing_ran = self.loaded or self.misnamed or self.declined
        did_fail = not nothing_ran and failed(self.ok, said)
        object.__setattr__(self, "failed", did_fail)
        if did_fail and self.reason is None:
            object.__setattr__(self, "reason", failure_reason(said))


@dataclass(frozen=True, slots=True)
class ToolOutput(Frame):
    """Output a running tool wrote, sent while it runs: a command's stdout and stderr.

    The pieces of one call, appended in order, are what it wrote so far; the
    :class:`ToolEnd` that follows carries the result the model reads.

    Attributes:
        id: The tool call id, matching its :class:`ToolStart`.
        text: The next piece, appended to the ones before it.
    """

    FRAME_TYPE: ClassVar[str] = "tool_output"

    id: str
    text: str


@dataclass(frozen=True, slots=True)
class Reasoning(Frame):
    """One chunk of the model's reasoning trace.

    Attributes:
        delta: The new characters only, appended like a :class:`Token`.
    """

    FRAME_TYPE: ClassVar[str] = "reasoning"

    delta: str


@dataclass(frozen=True, slots=True)
class Ui(Frame):
    """One view `render_ui` drew: a whole OpenUI Lang program.

    Attributes:
        delta: The whole program.
        view: The view's id, unique within its answer. The client keeps each
            view as its own block and saves the view's picked values under it.
        pages: The web pages the view's ``WebSources`` cite, each address
            exactly as the markup writes it, in order and without repeats,
            after ``render_ui`` checked every one against this turn's web
            steps. Empty when the view cites none. Security invariant: the
            browser lists and opens only these addresses, whatever else the
            markup builds at runtime.
    """

    FRAME_TYPE: ClassVar[str] = "ui"

    delta: str
    view: str = ""
    pages: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Viz(Frame):
    """A complete chart the client renders with a purpose-built engine.

    This is the counterpart to :class:`Ui`, and the difference is the point.
    `Ui` streams OpenUI markup the model composes itself, so its numbers are
    whatever the model typed. A `Viz` frame carries a payload a **tool** built
    from a service call, so the model never types a price. That is what makes a
    price chart trustworthy: it cannot show a candle the platform did not
    return.

    It also keeps the data out of the model's context. The tool answers the
    model with a one line confirmation while the full series travels here, so
    charting five hundred candles costs the conversation nothing.

    `kind` selects the renderer, and the client ignores a kind it does not know
    rather than throwing, so a newer backend cannot break an older client
    mid-turn:

    * `candles` renders through `openalgo-charts`, the same engine as
      `/trading`, so an OHLC chart in chat is the chart the operator already
      knows, indicators included.
    * `plotly` renders through the shared `Plot2D` and `Plot3D` wrappers, the
      same ones `/strategybuilder` and the option analytics pages use. Its
      `spec` is a Plotly figure: `data`, and optionally `layout` and `config`.
    * `instrument` renders the instrument card built by
      `services/agent/tools/instrument.py`: the quote and the day's move, an
      intraday price and volume series, the 52 week range, the order book, and
      the operator's own position in that instrument. Every section beyond the
      quote is optional, and one that could not be read is absent from the spec
      and named in its `unavailable` mapping instead.
    * `connector_sign_in` is not a chart: it is the card that asks the trader
      to sign in to a connector a call found without a working sign-in, sent
      once a turn per connector by `services/agent/tools/mcp.py`. Its `spec`
      is `{key, title, state, page}`: `state` is `needs_sign_in` or `expired`,
      and `page` is the connector's page in Agent settings.
    * `setting_off` is not a chart either: it names a switch of the trader's
      that keeps what they asked for off, sent by `show_setting`
      (`services/agent/switches.py`). Its `spec` is
      `{switch, ability, name, where, path}`, and `path` is the page the
      switch is on, which the card's button opens. It changes no setting.

    Attributes:
        kind: Which renderer draws this. See above.
        spec: The renderer's payload. Self-contained; the client fetches
            nothing further to draw it.
        title: Heading shown above the chart. May be empty.
        source: What produced the data, for example `history_service`. Shown to
            the operator so the provenance of a number is never a guess.
    """

    FRAME_TYPE: ClassVar[str] = "viz"

    kind: str = ""
    spec: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    source: str = ""


@dataclass(frozen=True, slots=True)
class Media(Frame):
    """Images, videos or audio from a connector's answer, kept on this server.

    Sent right after the :class:`ToolEnd` of the call that showed them: the
    connector call whose answer marked them as media, or the bot's
    ``show_media`` call that chose an address a connector answered with. Each
    item's ``url`` is a path on this server (``/agent/api/media/...``), never
    the media's own host, so the browser asks nobody else for anything. The
    items come from a connector's answer only, never from the model's reply
    (``services/agent/tools/mcp_media.py``).

    Attributes:
        tool_id: The call that showed them. Set by :func:`for_call`.
        items: One ``MediaItem.as_dict()`` each: ``id``, ``kind``, ``mime``,
            ``alt``, ``state`` (``ready`` or ``too_large``), ``url`` and
            ``bytes``, plus ``limit_bytes`` when too large.
    """

    FRAME_TYPE: ClassVar[str] = "media"

    tool_id: str = ""
    items: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class McpApp(Frame):
    """A connector tool's own view, shown in the chat in place of the call's step.

    Sent right after the :class:`ToolEnd` of the connector call whose tool
    names a view (MCP Apps), only on a turn whose chat can show one. The page
    itself is not in the frame: it is kept for the chat and read from
    ``/agent/api/apps/<conversation id>/<page>`` (``blueprints/agent_apps.py``).

    Attributes:
        tool_id: The call that showed it. Set by :func:`for_call`.
        server: The connector's key.
        server_title: The connector's name, as the trader reads it.
        tool: The connector tool the call ran.
        tool_title: That tool's display title, else its name.
        page: The kept page's digest (``services/agent/mcp_app_store.py``).
        call: The digest of the arguments the tool ran with and its answer
            as an MCP ``CallToolResult``, cut to fit
            (``services/agent/mcp/apps.py``) and kept beside the page; read from
            ``/agent/api/apps/<conversation id>/calls/<call>``.
    """

    FRAME_TYPE: ClassVar[str] = "mcp_app"

    tool_id: str = ""
    server: str = ""
    server_title: str = ""
    tool: str = ""
    tool_title: str = ""
    page: str = ""
    call: str = ""


@dataclass(frozen=True, slots=True)
class ChartCommand(Frame):
    """Commands for the `/trading` terminal to apply.

    Attributes:
        commands: A list of chart commands, each a dict with an `op` key. The
            terminal ignores an unknown `op` rather than throwing, so a newer
            backend cannot break an older client mid-turn.
    """

    FRAME_TYPE: ClassVar[str] = "chart_command"

    commands: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Confirm(Frame):
    """The run has paused and needs the user to approve a mutating tool call.

    This frame **terminates the stream** with no :class:`Done` after it. The
    client resumes by posting `run_id` and `session_id` back with a decision per
    requirement; it must not treat the missing done frame as a failure.

    Attributes:
        run_id: The paused run, needed to resume it.
        session_id: The session the paused run belongs to.
        requirements: One entry per tool call awaiting a decision.
        level: The chat's approval level in words when the run paused.
    """

    FRAME_TYPE: ClassVar[str] = "confirm"

    run_id: str
    session_id: str
    requirements: list[dict[str, Any]] = field(default_factory=list)
    level: str | None = None


@dataclass(frozen=True, slots=True)
class EngineRequest(Frame):
    """An engine turn asks the trader to approve one call. The stream stays open.

    Unlike :class:`Confirm`, the turn is still running: the engine waits on the
    call until the trader answers through ``POST /chat/<run_id>/requests/<request_id>``,
    the request expires, or the turn ends, and an :class:`EngineRequestResolved`
    follows.

    Attributes:
        run_id: The engine turn.
        request_id: What the answer names.
        kind: ``order``, ``connector``, ``confirmation`` or ``command``.
        tool: The bare tool name, such as ``place_order``,
            ``request_mcp_action`` or ``routine_code``.
        server: The connector key for ``connector``, None otherwise.
        args: The arguments as the card shows them: redacted for an order, for
            a connector exactly as they would be sent, and for a confirmation
            as an API turn's confirm card shows them (a routine's whole code,
            or the routine as stored), and for a command the command whole,
            its folder, the bot, the model kind and whether it can be saved.
        summary: One plain sentence saying what approving does.
        missing: Arguments the call lacks; Approve stays disabled while any is named.
        expires_at: Epoch seconds after which the request is denied.
        paper: The order goes to the sandbox because the chat's bot trades on
            paper, whatever the platform's mode.
        answered_by: ``routine`` when the run is a routine's that trades on its
            own and the routine allowed the order before this frame was sent,
            ``level`` when the chat's Full access level allowed a strategy,
            OpenScript or flow save, so it waits on nobody and its resolved
            frame follows; None while it waits for the trader.
        level: The chat's approval level in words when the request was made.
    """

    FRAME_TYPE: ClassVar[str] = "engine_request"

    run_id: str
    request_id: str
    kind: str
    tool: str
    server: str | None
    args: dict[str, Any]
    summary: str
    missing: list[str]
    expires_at: float
    paper: bool = False
    answered_by: str | None = None
    level: str | None = None


@dataclass(frozen=True, slots=True)
class EngineRequestResolved(Frame):
    """How an :class:`EngineRequest` ended.

    Attributes:
        run_id: The engine turn.
        request_id: The request answered.
        decision: ``allow`` or ``deny``.
        source: ``user``, ``routine``, ``level``, ``timeout``, ``disconnect`` or
            ``turn_end``. Every source but ``user``, ``routine`` and ``level`` is
            a deny.
    """

    FRAME_TYPE: ClassVar[str] = "engine_request_resolved"

    run_id: str
    request_id: str
    decision: str
    source: str


@dataclass(frozen=True, slots=True)
class Notice(Frame):
    """An out-of-band message about the run rather than from the model.

    Attributes:
        level: One of :class:`NoticeLevel`.
        message: Human-readable text, safe to show verbatim.
    """

    FRAME_TYPE: ClassVar[str] = "notice"

    level: str
    message: str


@dataclass(frozen=True, slots=True)
class Status(Frame):
    """What the bot is doing now, in the trader's words, for the line under the answer.

    Live only: never stored, and a page that misses one shows the next.

    Attributes:
        phrase: Plain words, at most :data:`STATUS_PHRASE_MAX` characters, with
            secrets masked. Empty when the bot says nothing more specific than
            ``step``; the page then shows its own words for the step.
        step: The kind of step, one of :data:`STATUS_STEPS`. Never carries a
            symbol, a query or a file, so the sidebar may show it anywhere.
    """

    FRAME_TYPE: ClassVar[str] = "status"

    phrase: str
    step: str


#: The longest :attr:`Status.phrase`.
STATUS_PHRASE_MAX = 60

#: Every :attr:`Status.step`.
STATUS_STEPS: frozenset[str] = frozenset(
    {
        "thinking",
        "writing",
        "waiting",
        "asking",
        "prices",
        "options",
        "account",
        "orders",
        "charts",
        "analysis",
        "symbols",
        "web",
        "connector",
        "memory",
        "building",
        "planning",
        "reading",
        "working",
    }
)


@dataclass(frozen=True, slots=True)
class Usage(Frame):
    """What the turn has consumed so far, in tokens and money.

    Every usage frame carries the **running total for the turn**, not the delta
    since the last one, so a client renders the latest frame and discards the
    one before it. A single turn makes one model call per tool round trip, and a
    per-call frame would otherwise leave the client adding up numbers whose
    meaning depends on how many it happened to receive.

    Attributes:
        input_tokens: Prompt tokens billed, including cached ones.
        output_tokens: Completion tokens billed.
        total_tokens: The provider's own total where it reports one.
        cached_tokens: Prompt tokens served from the provider's cache.
        reasoning_tokens: Output tokens spent on a reasoning trace.
        cost_usd: Computed locally from LiteLLM's price table, or None when the
            model is absent from it. Showing tokens and admitting the price is
            unknown beats inventing a number. Always None when `billing` is
            `subscription` or `engine`: those tokens came out of a plan or the
            engine's own sign-in and have no per-token price, so any figure
            here would be a false one.
        billing: `metered` when the turn is billed per token, `subscription`
            when it came out of a ChatGPT plan, `engine` when an engine CLI ran
            it on its own sign-in (:data:`BILLING_ENGINE`). The first two are
            not distinguishable from `model` alone: eight of the ten
            subscription models share a bare name with an `openai` one, and a
            client rendering `$0.00` for a plan turn would be saying it was
            free. A client that does not know
            this field renders tokens and no cost, which is already correct.
        model: The model id the provider billed, as the provider reported it.
        ttft_ms: Milliseconds from the start of the run to its first token.
    """

    FRAME_TYPE: ClassVar[str] = "usage"

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None
    billing: str = "metered"
    model: str | None = None
    ttft_ms: float | None = None
    #: Tokens the turn's last model call read and wrote: how much of the
    #: model's context the conversation fills. None when no call reported any.
    context_tokens: int | None = None
    #: The model's input window from the catalog, or None when it is unknown.
    context_window: int | None = None


@dataclass(frozen=True, slots=True)
class Compaction(Frame):
    """Earlier turns of the conversation were condensed into a summary.

    Attributes:
        by: ``auto`` or ``manual`` for OpenAlgo's own summary,
            :data:`COMPACTED_BY_ENGINE` when an engine condensed its own session
            during the turn.
        message_id: The stored ``compaction`` row of OpenAlgo's summary, which
            the chat shows before the question it answers.
        summary: That row's text.
    """

    FRAME_TYPE: ClassVar[str] = "compaction"

    by: str
    message_id: int | str = ""
    summary: str = ""


@dataclass(frozen=True, slots=True)
class Steered(Frame):
    """The engine took in a message the trader sent while it answered.

    What came before it is the answer so far; what follows answers with the
    message in mind. The chat shows the message between the two.

    Attributes:
        content: The message as the trader wrote it.
        message_id: Its stored ``user`` row, once the turn's recorder stored it.
        answer_id: The stored ``assistant`` row of the answer before it, or
            empty when there was none.
    """

    FRAME_TYPE: ClassVar[str] = "steered"

    content: str
    message_id: int | str = ""
    answer_id: int | str = ""


@dataclass(frozen=True, slots=True)
class Question(Frame):
    """Questions the model put to the trader with ``ask_trader``; its turn ends with them.

    The trader answers with their next message, so nothing on the server waits
    for this frame to be answered.

    Attributes:
        id: Names this set of questions, for the client's keys.
        questions: Each with ``question`` and ``options`` (a ``label`` and an
            optional ``description``), and ``header`` and ``multiSelect`` when
            the model gave them.
    """

    FRAME_TYPE: ClassVar[str] = "question"

    id: str
    questions: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class QuickModel(Frame):
    """The provider's quick model answers this message, not the model chosen.

    Attributes:
        model: The quick model's name, as the picker shows it.
    """

    FRAME_TYPE: ClassVar[str] = "quick_model"

    model: str


@dataclass(frozen=True, slots=True)
class BackupModel(Frame):
    """The backup model answers this message because the chat's engine cannot.

    Attributes:
        model: The backup model's name, as the picker shows it.
        reason: The engine's own sentence for why it cannot answer: its usage
            limit, or that it is signed out.
    """

    FRAME_TYPE: ClassVar[str] = "backup_model"

    model: str
    reason: str


@dataclass(frozen=True, slots=True)
class Error(Frame):
    """The run failed. No further frames follow except a :class:`Done`.

    Attributes:
        message: A sentence for the trader. For a provider or internal failure
            it names the cause, when the failure itself states one, and the one
            thing to do next (`services/agent/error_messages.py`); an invalid
            key and an unknown model still read differently, but neither shows
            the provider's JSON, status code or key fragment, which go to the
            log instead. A tool, input or configuration failure carries the
            text this platform already wrote for the trader.
        kind: One of :class:`ErrorKind`, naming the layer that failed.
    """

    FRAME_TYPE: ClassVar[str] = "error"

    message: str
    kind: str = ErrorKind.INTERNAL


@dataclass(frozen=True, slots=True)
class Done(Frame):
    """Last frame of a run that reached an end.

    Attributes:
        reason: One of :class:`DoneReason`.
    """

    FRAME_TYPE: ClassVar[str] = "done"

    reason: str = DoneReason.STOP


# The closed set of frame classes, keyed by wire type. A translator building a
# frame by name and a test asserting the vocabulary both read this rather than
# repeating the list.
FRAME_CLASSES: Mapping[str, type[Frame]] = MappingProxyType(
    {
        Start.FRAME_TYPE: Start,
        Token.FRAME_TYPE: Token,
        ToolStart.FRAME_TYPE: ToolStart,
        ToolEnd.FRAME_TYPE: ToolEnd,
        ToolOutput.FRAME_TYPE: ToolOutput,
        Reasoning.FRAME_TYPE: Reasoning,
        Ui.FRAME_TYPE: Ui,
        Viz.FRAME_TYPE: Viz,
        Media.FRAME_TYPE: Media,
        McpApp.FRAME_TYPE: McpApp,
        ChartCommand.FRAME_TYPE: ChartCommand,
        Confirm.FRAME_TYPE: Confirm,
        EngineRequest.FRAME_TYPE: EngineRequest,
        EngineRequestResolved.FRAME_TYPE: EngineRequestResolved,
        Notice.FRAME_TYPE: Notice,
        Status.FRAME_TYPE: Status,
        Usage.FRAME_TYPE: Usage,
        Compaction.FRAME_TYPE: Compaction,
        Steered.FRAME_TYPE: Steered,
        QuickModel.FRAME_TYPE: QuickModel,
        BackupModel.FRAME_TYPE: BackupModel,
        Error.FRAME_TYPE: Error,
        Done.FRAME_TYPE: Done,
    }
)

FRAME_TYPES: tuple[str, ...] = tuple(FRAME_CLASSES)


def for_call(frames: Iterable[Frame], call_id: str) -> list[Frame]:
    """``frames``, each :class:`Media` or :class:`McpApp` frame that names no call addressed to ``call_id``.

    Args:
        frames: What a call left on the run's sink, taken right after its end.
        call_id: That call's id, as its :class:`ToolEnd` carries it.
    """
    return [
        replace(frame, tool_id=call_id)
        if isinstance(frame, (Media, McpApp)) and not frame.tool_id
        else frame
        for frame in frames
    ]


#: What separates the prose before a tool call from the prose after it.
PARAGRAPH_BREAK = "\n\n"


def prose_after_step(before: str, delta: str) -> str:
    """The first prose after a tool call, as the answer stores it.

    A model often ends a sentence, calls a tool, and starts the next one with no
    space between them. Where neither side has one, a paragraph break goes in,
    so the answer never reads "guesses.I've drawn". The client draws the same.

    Args:
        before: The answer so far.
        delta: The first characters after the call.

    Returns:
        ``delta``, after a paragraph break when the two would run together.
    """
    if before and delta and not before[-1].isspace() and not delta[0].isspace():
        return PARAGRAPH_BREAK + delta
    return delta


def sse(frame: Frame | Mapping[str, Any]) -> str:
    """Render one frame as an SSE data event.

    Serialisation is deliberately forgiving: `default=str` means a value the
    tool layer failed to normalise (a Decimal, a datetime, a numpy scalar)
    degrades to its string form instead of killing the stream mid-run with a
    TypeError. `ensure_ascii=False` keeps Indian symbol names and currency signs
    readable on the wire rather than escaping them.

    Args:
        frame: A :class:`Frame`, or a mapping already carrying a `type` key.

    Returns:
        The event text, `data: {json}\\n\\n`, with no `event:` line.

    Raises:
        ValueError: If a mapping is passed without a `type` key, which would
            reach the client as an undiscriminated frame it must drop.
    """
    if isinstance(frame, Frame):
        payload = frame.to_dict()
    else:
        payload = dict(frame)
        if "type" not in payload:
            raise ValueError("An SSE frame must carry a 'type' key")

    body = json.dumps(payload, default=str, ensure_ascii=False, separators=(",", ":"))
    return f"data: {body}\n\n"


def heartbeat() -> str:
    """Render an SSE comment that keeps an idle connection open.

    A comment rather than a frame, so the client needs no handling for it and
    no frame type is spent on a keepalive. Emit one when the queue has been
    empty for a while; a reverse proxy will otherwise close a stream that has
    gone quiet while the model thinks.

    Returns:
        The comment line, `: heartbeat\\n\\n`.
    """
    return ": heartbeat\n\n"
