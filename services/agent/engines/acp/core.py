"""An ACP engine's turn: the JSON-RPC exchange of the Agent Client Protocol, and its updates as frames.

One process per turn, one JSON message per line, protocol version 1:

1. ``initialize``, with no file system and no terminal on offer: any
   ``fs/*`` or ``terminal/*`` request, and any other request but a permission
   request, is answered ``-32601``.
2. On a conversation's later turns, ``session/resume`` when the agent offers
   it, else ``session/load``, with the bridge as the only MCP server; every
   update before the answer is the session's replay and is dropped. When the
   agent no longer has the session, ``session/new``, and the trader is told.
   On a first turn, ``session/new``.
3. The model, through ``session/set_config_option``, when the trader chose
   one: it must come back as the option's current value. Then each of the
   spec's ``session_options`` the session does not hold, and the turn's
   effort as the model's thinking level (``AcpLaunch.effort_option``), the
   level the model offers nearest it, each echoed the same way. What the
   turn wants is fixed once the model is held: every later echo must still
   hold the chosen model and each option already set, and still offer the
   rest, or the turn is refused before the prompt.
4. With a bridge, the bridge must have been asked for its tool list by now,
   or the turn is refused: an agent that ignores an MCP server that failed
   to start would answer without OpenAlgo's tools (opencode 1.19.0 registers
   them under ``Effect.ignore`` and lists them before it answers the
   session).
5. ``session/prompt``, with OpenAlgo's instructions before the trader's
   message on a session's first turn and whenever they changed; its
   ``stopReason`` ends the turn. Stop sends ``session/cancel``.

Security invariant, the permission answer: a permission request is allowed
once, never always, and only for a call this turn's bridge offers that the
agent announced as such; anything else is rejected by its option's kind,
never by its position.

Security invariant, the tripwire: a tool call that is not one of this turn's
bridge tools is a breach once it runs. For most agents that is the moment
it is ``in_progress``; for one whose spec says it announces every call before
it knows whether it has that tool (``AcpLaunch.own_calls_end_first``), it is
when the call completes, or fails with anything but the agent's own refusal
(``AcpLaunch.refusal``), or is still open when the turn ends, however it
ends (``unfinished``). A call OpenAlgo rejected ran nothing. The title (or
``AcpLaunch.call_name``) that names a call is the agent's, and an agent may
let its model write it, so a call read as a bridge call that ends without
having reached the bridge (``BridgeMount.received``) is a breach too, unless
it failed with the agent's own refusal.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from services.agent import stream as agent_stream
from services.agent.engines import bridge_calls, file_references, procs
from services.agent.engines.acp import sessions
from services.agent.engines.acp.launch import (
    AcpLaunch,
    Authentication,
    ErrorSentence,
    ModelFailure,
)
from services.agent.engines.bridge_tools import is_details_answer
from services.agent.engines.codex_stream import MAX_ERROR_CHARS, bounded_text, merge, tools_missing
from services.agent.engines.lines import decode_object
from services.agent.engines.spec import EngineSpec, tool_prefix_of
from services.agent.engines.turn import (
    INTERRUPT_GRACE_S,
    Launched,
    Step,
    TurnImage,
    TurnRequest,
    Violation,
    never,
)
from services.agent.error_messages import trader_message
from services.agent.frames import (
    BILLING_ENGINE,
    Done,
    DoneReason,
    Error,
    ErrorKind,
    Frame,
    Notice,
    NoticeLevel,
    Reasoning,
    Token,
    ToolEnd,
    ToolStart,
    Usage,
    for_call,
)
from services.agent.safety.audit import redact, redact_secrets
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

PROTOCOL_VERSION = 1
METHOD_NOT_FOUND = -32601
#: Seconds the agent may take to start, open a session or set an option.
START_TIMEOUT_S = 120.0
RPC_TIMEOUT_S = 60.0
#: How long the engine must stay quiet after a failed model call before the
#: trader is told it is trying again; a prompt answered with the error at once
#: is no retry.
RETRY_NOTICE_WAIT_S = 1.0
#: How long the engine may go on trying a failed model call again before the
#: reply ends.
RETRY_LIMIT_S = 90.0
#: How long the engine may send nothing at all, with none of its tool calls
#: open, before the reply ends: long enough for a reasoning model that thinks
#: at high effort without streaming its thoughts.
NO_PROGRESS_S = 20 * 60.0
#: How long each request that keeps a stopped turn's session by a fork may take.
FORK_TIMEOUT_S = 5.0
#: How long a stopped turn may take to end once its session is being forked: the
#: fork and the delete.
FORK_GRACE_S = 2 * FORK_TIMEOUT_S + 2.0
#: The most of the reply's last words a silent turn's sentence repeats.
LAST_WORDS_CHARS = 160
MAX_NAME_CHARS = 64
MAX_MODEL_CHARS = 128
MAX_CALLS = 4096
#: Sessions whose instructions this process last gave, by digest.
MAX_GIVEN = 1024

RUNS = frozenset({"in_progress", "completed", "failed"})
ENDS = frozenset({"completed", "failed"})
#: What a model's answer is made of, as ``session/update`` kinds.
_OUTPUT = frozenset({"tool_call", "tool_call_update", "agent_message_chunk", "agent_thought_chunk"})
_SESSION_GONE_WORDS = ("not found", "no session", "unknown session", "does not exist")
#: The session ids a later turn can carry (``turn.TurnRequest``).
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
#: An account's opaque id, as the workspace in an OpenCode Console address.
_ACCOUNT_ID = re.compile(r"\b[a-z]{2,8}_[A-Za-z0-9]{12,}\b")

INSTRUCTIONS_REPLACED = (
    "OpenAlgo's instructions for this conversation have changed. Follow these from now on, "
    "in place of the earlier ones."
)

#: Put before a prompt whose text would begin with "/": opencode 1.19.0 runs
#: such a prompt as one of its own commands (``/compact``, ``/share``, a
#: command from a configuration folder) instead of sending it to its model
#: (acp/service.ts ``detectSlashCommand``), and has no switch to turn that off.
TRADER_MESSAGE = "The trader's message:"

_given_lock = real_threading.Lock()
_given: OrderedDict[str, str] = OrderedDict()

#: The longest a turn holds its engine's home, should the turn never be closed.
HOME_HOLD_S = 2 * START_TIMEOUT_S
#: How often a turn waiting for its engine's home checks whether it was stopped.
HOME_WAIT_SLICE_S = 0.25
_homes = real_threading.Condition()


@dataclass
class _Hold:
    holder: object
    until: float
    gives_way: Callable[[], None] | None = None


_home_holders: dict[str, _Hold] = {}
_home_wanted: Counter[str] = Counter()


def hold_home(
    kind: str,
    holder: object,
    cancelled: Callable[[], bool],
    *,
    gives_way: Callable[[], None] | None = None,
) -> bool:
    """Wait until no other turn, nor the model listing, holds ``kind``'s home, then
    hold it. False when ``cancelled`` said stop first.

    A holder with ``gives_way`` (the model listing) waits for no one: it holds the
    home only while no turn holds it or waits for it, and once a turn wants it,
    ``gives_way`` is called, once, and must free it soon.
    """
    if gives_way is not None:
        with _homes:
            now = time.monotonic()
            held = _home_holders.get(kind)
            if _home_wanted[kind] or (held is not None and held.until > now):
                return False
            _home_holders[kind] = _Hold(holder, now + HOME_HOLD_S, gives_way)
            return True
    with _homes:
        _home_wanted[kind] += 1
    try:
        while True:
            with _homes:
                if cancelled():
                    return False
                now = time.monotonic()
                held = _home_holders.get(kind)
                if held is None or held.holder is holder or held.until <= now:
                    _home_holders[kind] = _Hold(holder, now + HOME_HOLD_S)
                    return True
                told, held.gives_way = held.gives_way, None
                if told is None:
                    _homes.wait(min(HOME_WAIT_SLICE_S, held.until - now))
                    continue
            told()
    finally:
        with _homes:
            _home_wanted[kind] -= 1
            if not _home_wanted[kind]:
                del _home_wanted[kind]


def free_home(kind: str, holder: object) -> None:
    """Free ``kind``'s home if ``holder`` holds it."""
    with _homes:
        held = _home_holders.get(kind)
        if held is not None and held.holder is holder:
            del _home_holders[kind]
            _homes.notify_all()


def forget_homes() -> None:
    """Free every engine home a turn holds. For tests."""
    with _homes:
        _home_holders.clear()
        _homes.notify_all()


def _given_digest(session_id: str) -> str | None:
    with _given_lock:
        return _given.get(session_id)


def _copy_given(original: str, copy: str) -> None:
    digest = _given_digest(original)
    if digest is not None:
        _remember_given(copy, digest)


def _remember_given(session_id: str, digest: str) -> None:
    with _given_lock:
        _given[session_id] = digest
        _given.move_to_end(session_id)
        while len(_given) > MAX_GIVEN:
            _given.popitem(last=False)


def masked(text: str, limit: int = MAX_ERROR_CHARS) -> str:
    """``text`` for the log: keys and account ids masked, on one bounded line."""
    return bounded_text(_ACCOUNT_ID.sub("<id>", redact_secrets(text)), limit)


def engine_words(error: Mapping[str, Any]) -> str:
    """What the agent said in an error answer, keys and account ids masked, for the log."""
    data = error.get("data")
    data = data if isinstance(data, Mapping) else {}
    parts = (error.get("message"), data.get("message"), data.get("details"), data.get("errorName"))
    said = " | ".join(dict.fromkeys(part.strip() for part in parts if isinstance(part, str)))
    code = error.get("code")
    if isinstance(code, int) and not isinstance(code, bool):
        said = f"{code} {said}".strip()
    return masked(said)


def forget_given() -> None:
    """Forget which instructions each session was given. For tests."""
    with _given_lock:
        _given.clear()


def signed_out(spec: EngineSpec) -> str:
    return spec.sign_in.signed_out(
        spec.title, f"Sign in to {spec.title} in Agent settings, then send your message again."
    )


def session_gone(title: str) -> str:
    return (
        f"{title} no longer had this conversation, so it starts afresh and does not see the "
        "earlier messages."
    )


def session_in_use(title: str) -> str:
    return (
        f"OpenAlgo is still settling this conversation's {title} session from an earlier "
        "reply, so this one was stopped. Send it again in a minute."
    )


def model_not_offered(title: str, model: str) -> str:
    return (
        f"{title} does not offer {bounded_text(model, MAX_MODEL_CHARS)} on this machine. "
        f"Choose another {title} model in Agent settings."
    )


def cannot_compact(title: str) -> str:
    return f"{title} cannot compact a chat from OpenAlgo. Start a new chat instead."


def no_pictures(title: str) -> str:
    return f"{title} does not take pictures. Send the message without them."


def other_agent(title: str) -> str:
    return (
        f"OpenAlgo could not confirm that {title} runs OpenAlgo's own agent, so OpenAlgo "
        f"stopped the reply before {title} could use tools of its own. Try again; if it "
        "happens again, update OpenAlgo."
    )


def _command_name(item: object) -> str | None:
    name = item.get("name") if isinstance(item, dict) else None
    return name if isinstance(name, str) else None


@dataclass
class _Call:
    """One tool call the agent announced: what it is, and how far it got."""

    name: str
    kind: object
    cls: bridge_calls.CallClass
    bare: str | None
    began: float
    started: bool = False
    status: str = "pending"
    arguments: object = None
    announced: bool = False


def mcp_server_entry(name: str, server: Mapping[str, Any]) -> dict[str, Any]:
    """The bridge's stdio entry as ACP's ``mcpServers`` takes it: the environment as a list."""
    env = server.get("env") or {}
    return {
        "name": name,
        "command": server["command"],
        "args": list(server.get("args") or ()),
        "env": [{"name": key, "value": str(value)} for key, value in env.items()],
    }


def mcp_http_entry(name: str, endpoint: Mapping[str, Any]) -> dict[str, Any]:
    """The bridge's HTTP entry as ACP's ``mcpServers`` takes it: the headers as a list."""
    headers = endpoint.get("headers") or {}
    return {
        "type": "http",
        "name": name,
        "url": endpoint["url"],
        "headers": [{"name": key, "value": str(value)} for key, value in headers.items()],
    }


def options_not_held(title: str) -> str:
    return (
        f"{title} did not start in the mode OpenAlgo runs it in, so OpenAlgo stopped the reply. "
        f"Update {title}, then try again."
    )


def option_changed(title: str, name: str) -> str:
    return (
        f"{title} changed its {name} while OpenAlgo set up the reply, so OpenAlgo stopped "
        "the reply before sending your message. Try again."
    )


def level_substituted(model: str, asked: str, used: str) -> str:
    return f"{model} has no {asked} thinking level, so this reply uses {used}."


#: Thinking levels from least to most, by the ids ACP agents give them; ``none``
#: is no thinking, so it never stands in for an effort.
LEVEL_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max")


def nearest_level(effort: str, offered: Iterable[str]) -> str | None:
    """``effort`` when offered, else the offered level of :data:`LEVEL_ORDER` nearest
    it, the lower of two as near; None when none is offered."""
    levels = [level for level in offered if level in LEVEL_ORDER]
    if effort in levels:
        return effort
    if effort not in LEVEL_ORDER or not levels:
        return None
    asked = LEVEL_ORDER.index(effort)
    return min(
        levels, key=lambda level: (abs(LEVEL_ORDER.index(level) - asked), LEVEL_ORDER.index(level))
    )


def _content_text(update: Mapping[str, Any]) -> str:
    """A tool call's result as text: its content blocks, else its raw output."""
    parts: list[str] = []
    content = update.get("content")
    for block in content if isinstance(content, list) else ():
        inner = block.get("content") if isinstance(block, dict) else None
        if isinstance(inner, dict) and inner.get("type") == "text":
            text = inner.get("text")
            if isinstance(text, str):
                parts.append(text)
    if parts:
        return "\n".join(parts)
    raw = update.get("rawOutput")
    if isinstance(raw, dict):
        for key in ("error", "output"):
            if isinstance(raw.get(key), str):
                return str(raw[key])
    return raw if isinstance(raw, str) else ""


def _count(value: object) -> int:
    return value if type(value) is int and value > 0 else 0


def unnamed_sentence(title: str, update: Mapping[str, Any]) -> str:
    """Why a turn stopped at a call the stream did not name: the event's type and
    the names of the fields the SDK sent, never their values."""
    meta = update.get("_meta")
    ours = meta.get("openalgo") if isinstance(meta, Mapping) else None
    keys = ours.get("sdkKeys") if isinstance(ours, Mapping) else None
    names = (
        [str(key) for key in keys if isinstance(key, str) and key.isidentifier()]
        if isinstance(keys, list)
        else []
    )
    said = update.get("sessionUpdate")
    event = said if isinstance(said, str) and said.replace("_", "").isalnum() else "an update"
    fields = ", ".join(names[:10]) or "no fields"
    return (
        f"{title}'s stream does not name its tool calls: it sent {event} with {fields}, "
        "but not the call's arguments. OpenAlgo cannot match such a call to what reaches "
        "its tools, so it stopped the reply and ran none."
    )


def _incomplete() -> Done:
    return Done(reason=DoneReason.INCOMPLETE)


def initialize_params() -> dict[str, Any]:
    """What OpenAlgo says of itself in ``initialize``: no file system, no terminal."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
        "clientCapabilities": {
            "fs": {"readTextFile": False, "writeTextFile": False},
            "terminal": False,
        },
    }


def _model_option(options: object, option_id: str) -> Mapping[str, Any] | None:
    for option in options if isinstance(options, list) else ():
        if isinstance(option, dict) and option.get("id") == option_id:
            return option
    return None


def _option_label(option: Mapping[str, Any], value: str) -> str:
    """The name ``option`` gives ``value``, else ``value`` itself."""
    for entry in option.get("options") or ():
        if not isinstance(entry, dict):
            continue
        if entry.get("value") == value and isinstance(entry.get("name"), str) and entry["name"]:
            return bounded_text(entry["name"], MAX_MODEL_CHARS)
        if isinstance(entry.get("options"), list):
            named = _option_label(entry, value)
            if named != value:
                return named
    return value


def _offered(option: Mapping[str, Any]) -> list[str]:
    values: list[str] = []
    for entry in option.get("options") or ():
        if isinstance(entry, dict) and isinstance(entry.get("value"), str):
            values.append(entry["value"])
        elif isinstance(entry, dict) and isinstance(entry.get("options"), list):
            values += _offered(entry)
    return values


class AcpStream:
    """One ACP turn. See the module docstring."""

    steers_images = False
    interrupt_grace_s = INTERRUPT_GRACE_S

    def __init__(self, spec: EngineSpec, request: TurnRequest) -> None:
        if not isinstance(spec.launch, AcpLaunch):
            raise ValueError(f"{spec.kind} has no ACP launch")
        self._spec = spec
        self._launch: AcpLaunch = spec.launch
        self._request = request
        self._wanted_model = (
            self._launch.option_value(request.model)
            if request.model and self._launch.option_value is not None
            else request.model
        )
        self._bridge = request.bridge
        self._prefix = tool_prefix_of(spec)
        self._instructions = hashlib.sha256(request.system_prompt.encode("utf-8")).hexdigest()
        self._cwd = ""
        self._next_id = 1
        self._waiting: dict[int, tuple[str, float]] = {}
        self._capabilities: Mapping[str, Any] = {}
        self._initialize: Mapping[str, Any] = {}
        self._in_session = False
        self._setting: str | None = None
        self._wanted: dict[str, str] | None = None
        self._option_names: dict[str, str] = {}
        self._switched: set[str] = set()
        self._session_id: str | None = None
        self._reported = request.session_id
        self._fork: str | None = None
        self._prompted: str | None = None
        self._marked: list[str] = []
        self._prompt_finished = False
        self._original_gone = False
        self._occupied: Path | None = None
        self._loading = False
        self._fresh = True
        self._bridge_answered = False
        self._prompt_sent = False
        self._started = False
        self._ended = False
        self._explained = False
        self._stopping = False
        self._warned_malformed = False
        self._model: str | None = None
        self._calls: dict[str, _Call] = {}
        self._done: set[str] = set()
        self._rejected: set[str] = set()
        self._bridge_ends: Counter[str] = Counter()
        self._context: tuple[int, int] | None = None
        self._launched_at = time.monotonic()
        self._first_token_at: float | None = None
        self._notices: list[Frame] = []
        self._heard_at: float | None = None
        self._last_said = ""
        self._reply_tail = ""
        self._failure: ModelFailure | None = None
        self._failures = 0
        self._told = 0
        self._failed_at = 0.0
        self._failing_since: float | None = None
        self._holds_home = False
        self._commands: tuple[str, ...] | None = None
        self._auth: Authentication | None = None
        self._secrets: tuple[bytes, ...] = ()

    def launch(
        self,
        _run_folder: Path,
        env: MutableMapping[str, str],
        cancelled: Callable[[], bool] = never,
    ) -> list[str]:
        folder = procs.engine_conversation_dir(self._spec, self._request.conversation_id)
        self._cwd = str(folder)
        if self._launch.settles_sessions and self._occupied is None:
            sessions.occupy(folder)
            self._occupied = folder
        self._launched_at = time.monotonic()
        if self._launch.prepare is not None:
            if not hold_home(self._spec.kind, self, cancelled):
                return []
            self._holds_home = True
            try:
                self._launch.prepare(env)
            except BaseException:
                self._free_home()
                raise
        if self._launch.authenticate is not None:
            self._auth = self._launch.authenticate()
            self._secrets = tuple(value.encode("utf-8") for value in self._auth.secrets if value)
        if self._launch.bridge_url_env is not None and self._bridge is not None:
            env[self._launch.bridge_url_env] = str(self._bridge.mcp_http["url"])
        if self._launch.turn_env is not None:
            bridge_name = self._bridge.name if self._bridge is not None else None
            env.update(
                self._launch.turn_env(env, bridge_name, self._request.web, self._request.model)
            )
        return list(self._launch.args)

    def opening(self) -> list[bytes]:
        if self._request.compact:
            return []
        return [self._ask("initialize", initialize_params(), START_TIMEOUT_S)]

    def _free_home(self) -> None:
        if self._holds_home:
            self._holds_home = False
            free_home(self._spec.kind, self)

    def _settled(self, step: Step) -> Step:
        """``step``, the engine's home freed once the session opened or the turn ended."""
        if self._ended or self._session_id is not None:
            self._free_home()
        return step

    def on_line(self, line: bytes) -> Step:
        return self._settled(self._on_line(line))

    def _on_line(self, line: bytes) -> Step:
        if self._ended:
            return Step()
        if self._prompt_sent:
            self._heard_at = time.monotonic()
        message = decode_object(line)
        if message is None:
            if not self._warned_malformed:
                self._warned_malformed = True
                logger.warning(
                    f"{self._spec.title} wrote a line that is not a JSON object ({len(line)} bytes)"
                )
            return Step()
        method = message.get("method")
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        if isinstance(method, str):
            if "id" in message:
                return self._answer(message["id"], method, params)
            if method == "session/update":
                return self._update(params)
            return Step()
        return self._reply(message)

    def secrets(self) -> tuple[bytes, ...]:
        return self._secrets

    def on_stderr(self, line: bytes) -> Step:
        hook = self._launch.stderr_failure
        if hook is None or not self._reading_failures():
            return Step()
        return self._model_failed(
            hook(line.decode("utf-8", "replace"), self._model or self._wanted_model)
        )

    def _reading_failures(self) -> bool:
        return not self._ended and not self._stopping and self._prompt_sent

    def _model_failed(self, failure: ModelFailure | None) -> Step:
        if failure is None:
            return Step()
        words = masked(failure.words)
        logger.warning(f"{self._spec.title}'s model call failed: {words}")
        self._last_said = (
            f"The last thing it reported was a failed model call ({failure.phrase})"
            if failure.phrase
            else "The last thing it reported was a failed model call"
        )
        if failure.final is not None:
            self._tell_outcome(failure.reason, failure.model)
            kind, sentence = failure.final
            return self._give_up(kind, sentence, words)
        now = time.monotonic()
        told = self._due_notice(now)
        self._failure = failure
        self._failures += 1
        self._failed_at = now
        if self._failing_since is None:
            self._failing_since = now
        return Step(told)

    def on_tick(self, now: float) -> Step:
        return self._settled(self._on_tick(now))

    def _on_tick(self, now: float) -> Step:
        if self._ended:
            return Step()
        if self._request.compact:
            return self._refuse(cannot_compact(self._spec.title), ErrorKind.INPUT)
        if self._prompt_sent and not self._stopping:
            watched = self._watch_quiet(now)
            if watched is not None:
                return watched
        late = next(
            (method for method, deadline in self._waiting.values() if now >= deadline), None
        )
        if late is None:
            return Step()
        if late in ("session/fork", "session/delete"):
            self._waiting.clear()
            return self._fork_failed(late, "no answer in time")
        logger.warning(f"{self._spec.title} did not answer {late} in time; the reply was stopped")
        return self._refuse(
            f"{self._spec.title} did not answer in time, so OpenAlgo stopped the reply. Try again.",
            ErrorKind.INTERNAL,
        )

    def interrupt(self) -> list[bytes]:
        if self._ended or self._session_id is None or not self._prompt_sent:
            return []
        self._stopping = True
        return self._cancel()

    def _cancel(self) -> list[bytes]:
        if self._session_id is None:
            return []
        return [
            self._line(
                {
                    "jsonrpc": "2.0",
                    "method": "session/cancel",
                    "params": {"sessionId": self._session_id},
                }
            )
        ]

    def _watch_quiet(self, now: float) -> Step | None:
        """End a turn whose engine keeps trying a failed model call, or has gone
        silent; tell the trader about each try. None while the turn is fine."""
        failure = self._failure
        if failure is not None and self._failing_since is not None:
            ends_at = self._failing_since + RETRY_LIMIT_S
            if now >= ends_at:
                told = self._due_notice(ends_at)
                kind, sentence = failure.gave_up
                ended = self._give_up(kind, sentence, masked(failure.words))
                return replace(ended, frames=[*told, *ended.frames])
            told = self._due_notice(now)
            if told:
                return Step(told)
        heard = self._heard_at
        if heard is not None and not self._calls and now - heard >= NO_PROGRESS_S:
            logger.warning(f"{self._spec.title} sent nothing for {NO_PROGRESS_S:.0f} s")
            return self._give_up(ErrorKind.PROVIDER, self._silent_sentence(), self._last_said)
        return None

    def _due_notice(self, now: float) -> list[Frame]:
        """The notice of the try under way once it has failed for
        :data:`RETRY_NOTICE_WAIT_S`, told once."""
        failure = self._failure
        if failure is None or self._told >= self._failures:
            return []
        if now - self._failed_at < RETRY_NOTICE_WAIT_S:
            return []
        self._told = self._failures
        notice = f"{failure.retrying} (attempt {self._failures})."
        return [Notice(level=NoticeLevel.WARNING, message=notice)]

    def _model_answered(self) -> list[Frame]:
        """Clear the failure a working call ends; the notice that fell due before it."""
        told = self._due_notice(time.monotonic())
        self._failure = self._failing_since = None
        self._failures = self._told = 0
        return told

    def _silent_sentence(self) -> str:
        span = (
            f"{NO_PROGRESS_S:.0f} seconds"
            if NO_PROGRESS_S < 120
            else f"{round(NO_PROGRESS_S / 60)} minutes"
        )
        last = self._last_said or "It had said nothing since the message was sent"
        return (
            f"{self._spec.title} sent nothing for {span}, so OpenAlgo stopped the reply. "
            f"{last}. Try again, or choose another model."
        )

    def _give_up(self, kind: str, sentence: str, words: str) -> Step:
        """End the turn with ``sentence``, asking the engine to stop its prompt; the
        runner stops the engine if it has not exited soon after."""
        self._ended = self._explained = True
        return Step(
            [Error(message=sentence, kind=kind), _incomplete()],
            send=self._cancel(),
            finished=True,
            engine_said=words or None,
        )

    def _tell_outcome(self, reason: str | None, model: str | None = None) -> None:
        hook = self._launch.outcome
        if hook is None:
            return
        try:
            hook(model or self._model or self._wanted_model, reason)
        except Exception:
            logger.exception(f"{self._spec.title}: recording how the turn ended failed")

    def steer(self, text: str, now: float, images: Sequence[TurnImage] = ()) -> list[bytes] | None:
        return None

    def unfinished(self) -> Violation | None:
        names = self._open_own_calls()
        return Violation("tool", tuple(names[:8])) if names else None

    def _open_own_calls(self) -> list[str]:
        """Tools of its own the agent announced that have not ended, pending ones
        included, the ones OpenAlgo rejected left out."""
        return [
            call.name
            for call_id, call in self._calls.items()
            if call.cls not in (bridge_calls.CallClass.BRIDGE, bridge_calls.CallClass.NOT_OFFERED)
            and call_id not in self._rejected
        ]

    def settle(self, launched: Launched, breached: bool) -> str | None:
        """Leave no session of a ``settles_sessions`` engine unfinished: fork the
        prompted one, then delete it, from a cleanup child; after a breach,
        delete it and any fork without one."""
        session = self._prompted
        if not self._launch.settles_sessions or session is None:
            return None
        title = self._spec.title
        if self._original_gone or (self._prompt_finished and not breached):
            sessions.mark_settled(self._spec, session)
            return None
        saved = self._fork
        doomed = [session, saved] if breached and saved is not None else [session]
        copy = None if breached or saved is not None else session
        settled = sessions.settle(self._spec, launched, doomed, fork=copy)
        if session in settled.deleted:
            sessions.mark_settled(self._spec, session)
        else:
            logger.warning(f"{title} kept session {session}; the next sweep removes it")
        if breached:
            return ""
        if saved is not None:
            return None
        if settled.fork is not None:
            _copy_given(session, settled.fork)
            return settled.fork
        return "" if session in settled.deleted else None

    def close(self) -> None:
        if self._occupied is not None:
            sessions.vacate(self._occupied)
            self._occupied = None
        for session in self._marked:
            sessions.hand_over(self._spec, session)
        self._marked.clear()
        self._free_home()

    def on_exit(self, returncode: int | None) -> list[Frame]:
        self._free_home()
        if self._ended:
            return []
        self._ended = True
        frames: list[Frame] = []
        if not self._explained:
            code = f" (exit code {returncode})" if returncode is not None else ""
            title = self._spec.title
            if self._started:
                sentence = f"{title} stopped before it finished the reply{code}. Try again."
            elif self._spec.cli_names:
                sentence = (
                    f"{title} did not start{code}. Check that {self._spec.cli_names[0]} "
                    "starts in a terminal on the machine running OpenAlgo, then try again."
                )
            else:
                sentence = (
                    f"{title} did not start{code}. Install {title} again from Agent "
                    "settings, Engines, then try again."
                )
            frames.append(Error(message=sentence, kind=ErrorKind.PROVIDER))
        frames.append(_incomplete())
        return frames

    def _take_id(self) -> int:
        request_id = self._next_id
        self._next_id += 1
        return request_id

    @staticmethod
    def _line(message: Mapping[str, Any]) -> bytes:
        return json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"

    def _ask(self, method: str, params: Mapping[str, Any], timeout_s: float) -> bytes:
        request_id = self._take_id()
        self._waiting[request_id] = (method, time.monotonic() + timeout_s)
        return self._line({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    def _refuse(self, sentence: str, kind: ErrorKind = ErrorKind.CONFIG) -> Step:
        self._ended = self._explained = True
        return Step([Error(message=sentence, kind=kind), _incomplete()], finished=True, kill=True)

    def _answer(self, request_id: object, method: str, params: Mapping[str, Any]) -> Step:
        """A request the agent made, answered by policy."""
        if method == "session/request_permission":
            result = self._permission(params)
            return Step(send=[self._line({"jsonrpc": "2.0", "id": request_id, "result": result})])
        logger.info(f"{self._spec.title} asked for {bounded_text(method, MAX_NAME_CHARS)}; refused")
        return Step(
            send=[
                self._line(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": METHOD_NOT_FOUND, "message": "Method not found"},
                    }
                )
            ]
        )

    def _permission(self, params: Mapping[str, Any]) -> dict[str, Any]:
        tool_call = params.get("toolCall")
        tool_call = tool_call if isinstance(tool_call, dict) else {}
        call_id = tool_call.get("toolCallId")
        call = self._calls.get(call_id) if isinstance(call_id, str) else None
        kind = tool_call.get("kind", call.kind if call is not None else None)
        ours = (
            call is not None
            and call.cls is bridge_calls.CallClass.BRIDGE
            and bridge_calls.classify_call(call.name, self._bridge, kind)
            is bridge_calls.CallClass.BRIDGE
        )
        options = params.get("options")
        options = [option for option in options or () if isinstance(option, dict)]
        wanted = ("allow_once",) if ours else ("reject_once", "reject_always")
        for option_kind in wanted:
            chosen = next((o for o in options if o.get("kind") == option_kind), None)
            if chosen is not None and isinstance(chosen.get("optionId"), str):
                if not ours and isinstance(call_id, str):
                    self._rejected.add(call_id)
                return {"outcome": {"outcome": "selected", "optionId": chosen["optionId"]}}
        if isinstance(call_id, str):
            self._rejected.add(call_id)
        return {"outcome": {"outcome": "cancelled"}}

    def _reply(self, message: Mapping[str, Any]) -> Step:
        request_id = message.get("id")
        entry = self._waiting.pop(request_id, None) if type(request_id) is int else None
        if entry is None:
            return Step()
        method = entry[0]
        if method == "session/prompt":
            self._prompt_answered()
        if "error" in message:
            error = message.get("error")
            return self._failed(method, error if isinstance(error, dict) else {})
        result = message.get("result")
        result = result if isinstance(result, dict) else {}
        if method == "initialize":
            return self._initialized(result)
        if method == "authenticate":
            return Step(send=[self._open_session()])
        if method == "session/new":
            return self._opened(result, result.get("sessionId"))
        if method in ("session/resume", "session/load"):
            return self._opened(result, self._request.session_id)
        if method == "session/set_config_option":
            return self._configured(result)
        if method == "session/prompt":
            return self._completed(result)
        if method == "session/fork":
            return self._forked(result.get("sessionId"))
        if method == "session/delete":
            return self._deleted()
        return Step()

    def _stopped(self) -> Step:
        """End a stopped turn, first forking its session and deleting the original
        where the launch keeps a stopped session that way."""
        capabilities = self._capabilities.get("sessionCapabilities")
        offered = capabilities if isinstance(capabilities, dict) else {}
        session = self._prompted
        if (
            not self._launch.settles_sessions
            or session is None
            or not isinstance(offered.get("fork"), dict)
            or not isinstance(offered.get("delete"), dict)
        ):
            return self._cancelled()
        self.interrupt_grace_s = FORK_GRACE_S
        params = {"sessionId": session, "cwd": self._cwd, "mcpServers": []}
        return Step(send=[self._ask("session/fork", params, FORK_TIMEOUT_S)])

    def _cancelled(self) -> Step:
        self._ended = True
        return Step([Done(reason=DoneReason.CANCELLED)], finished=True)

    def _forked(self, fork: object) -> Step:
        """Save the fork for the next turn first, then delete the stopped session."""
        original = self._prompted
        if not isinstance(fork, str) or not _SESSION_ID.fullmatch(fork) or original is None:
            logger.warning(f"{self._spec.title} forked a stopped session without a usable id")
            return self._cancelled()
        self._fork = fork
        sessions.record_made(self._spec, fork)
        _copy_given(original, fork)
        self._session_id = self._reported = fork
        params = {"sessionId": original}
        return Step(send=[self._ask("session/delete", params, FORK_TIMEOUT_S)], session_id=fork)

    def _deleted(self) -> Step:
        self._original_gone = True
        if self._prompted is not None:
            sessions.forget_made(self._spec, self._prompted)
        return self._cancelled()

    def _fork_failed(self, method: str, text: object) -> Step:
        """A stopped session that could not be forked or deleted is settled once
        the tree is gone; a fork already saved is kept."""
        title = self._spec.title
        logger.warning(
            f"{title} did not answer {method} for a stopped session: {masked(str(text), 300)}"
        )
        return self._cancelled()

    def _prompt_answered(self) -> None:
        if self._session_id is not None:
            _remember_given(self._session_id, self._instructions)

    def _initialized(self, result: Mapping[str, Any]) -> Step:
        self._started = True
        title = self._spec.title
        if result.get("protocolVersion") != PROTOCOL_VERSION:
            logger.warning(f"{title} answered initialize with another protocol version")
            return self._refuse(
                f"{title} speaks a version of its protocol OpenAlgo does not. Update {title}, "
                "then try again."
            )
        capabilities = result.get("agentCapabilities")
        self._capabilities = capabilities if isinstance(capabilities, dict) else {}
        self._initialize = result
        if self._request.images and not self._takes_images():
            return self._refuse(no_pictures(title), ErrorKind.INPUT)
        auth, self._auth = self._auth, None
        if auth is None:
            return Step(send=[self._open_session()])
        if auth.params is None:
            kind, sentence = auth.refusal or (ErrorKind.SIGNED_OUT, signed_out(self._spec))
            return self._refuse(sentence, ErrorKind(kind))
        return Step(send=[self._ask("authenticate", auth.params, START_TIMEOUT_S)])

    def _takes_images(self) -> bool:
        prompts = self._capabilities.get("promptCapabilities")
        return isinstance(prompts, dict) and prompts.get("image") is True

    def _servers(self) -> list[dict[str, Any]]:
        bridge = self._bridge
        if bridge is None:
            return []
        if self._spec.bridge_mount == "acp_http":
            return [mcp_http_entry(bridge.name, bridge.mcp_http)]
        return [mcp_server_entry(bridge.name, bridge.mcp_server)]

    def _session_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {"cwd": self._cwd, "mcpServers": self._servers()}
        hook = self._launch.session_setup
        bridge_name = self._bridge.name if self._bridge is not None else None
        setup = (
            hook(self._initialize, self._request.system_prompt, bridge_name)
            if hook is not None
            else None
        )
        self._in_session = setup is not None and setup.carries_instructions
        if setup is not None:
            params["_meta"] = dict(setup.meta)
        key = self._launch.bridge_tools_meta
        if key is not None and self._bridge is not None:
            params["_meta"] = {**params.get("_meta", {}), key: list(self._bridge.tool_names)}
        return params

    def _open_session(self) -> bytes:
        params = self._session_params()
        resumed = self._request.session_id
        if resumed is None:
            return self._ask("session/new", params, START_TIMEOUT_S)
        sessions = self._capabilities.get("sessionCapabilities")
        if isinstance(sessions, dict) and isinstance(sessions.get("resume"), dict):
            return self._ask("session/resume", {"sessionId": resumed, **params}, START_TIMEOUT_S)
        if self._capabilities.get("loadSession") is True:
            self._loading = True
            return self._ask("session/load", {"sessionId": resumed, **params}, START_TIMEOUT_S)
        self._notices.append(
            Notice(level=NoticeLevel.WARNING, message=session_gone(self._spec.title))
        )
        return self._ask("session/new", params, START_TIMEOUT_S)

    def _opened(self, result: Mapping[str, Any], session_id: object) -> Step:
        self._loading = False
        title = self._spec.title
        if not isinstance(session_id, str) or not session_id or len(session_id) > 256:
            logger.warning(f"{title} opened a session without a usable id")
            return self._refuse(
                f"{title}'s reply failed in OpenAlgo. Try again.", ErrorKind.INTERNAL
            )
        self._session_id = session_id
        self._fresh = session_id != self._request.session_id
        if self._fresh:
            sessions.record_made(self._spec, session_id)
        step = Step(list(self._notices))
        self._notices = []
        if not _SESSION_ID.fullmatch(session_id):
            logger.warning(f"{title} named its session in a way OpenAlgo cannot keep")
        elif session_id != self._reported:
            self._reported = session_id
            step.session_id = session_id
        option = self._launch.model_option
        found = _model_option(result.get("configOptions"), option) if option else None
        if found is not None and isinstance(found.get("currentValue"), str):
            self._model = bounded_text(found["currentValue"], MAX_MODEL_CHARS)
        wanted = self._wanted_model
        if wanted and option:
            if found is None or wanted not in _offered(found):
                return merge([step, self._refuse(model_not_offered(title, wanted))])
            if wanted != self._model:
                params = {"sessionId": session_id, "configId": option, "value": wanted}
                ask = self._ask("session/set_config_option", params, RPC_TIMEOUT_S)
                return merge([step, Step(send=[ask])])
        return merge([step, self._held_or_prompt(result.get("configOptions"))])

    def _held_or_prompt(self, options: object) -> Step:
        """Switch the next option the turn wants the session does not hold, else prompt.

        What the turn wants (:meth:`_wanted_options`) is fixed by the first echo
        that holds the chosen model. An option that was switched and still differs
        in its own echo, or that the session does not report or offer then,
        refuses the turn, as does any change :meth:`_changed` finds in a later one.
        """
        said: list[Frame] = []
        if self._wanted is None:
            self._wanted, notice = self._wanted_options(options)
            said = [notice] if notice is not None else []
        else:
            changed = self._changed(options)
            if changed is not None:
                logger.warning(f"{self._spec.title} changed its {changed} before the prompt")
                return self._refuse(option_changed(self._spec.title, changed))
        for option_id, wanted in self._wanted.items():
            found = _model_option(options, option_id)
            if found is not None and found.get("currentValue") == wanted:
                continue
            if found is None or wanted not in _offered(found) or option_id == self._setting:
                logger.warning(f"{self._spec.title} did not hold its {option_id} option")
                return self._refuse(options_not_held(self._spec.title))
            self._setting = option_id
            self._switched.add(option_id)
            params = {"sessionId": self._session_id, "configId": option_id, "value": wanted}
            ask = self._ask("session/set_config_option", params, RPC_TIMEOUT_S)
            return Step(list(said), send=[ask])
        self._setting = None
        return merge([Step(list(said)), self._prompt()])

    def _changed(self, options: object) -> str | None:
        """What a later echo changed: the chosen model when it is no longer the current
        one, an option already set when it no longer holds its value, or one still
        to set when it is gone or no longer offers it; None when nothing did. The
        option the echo answers is checked by :meth:`_held_or_prompt`."""
        option_id = self._launch.model_option
        if self._wanted_model and option_id:
            found = _model_option(options, option_id)
            if found is None or found.get("currentValue") != self._wanted_model:
                return "model"
        for option_id, wanted in (self._wanted or {}).items():
            if option_id == self._setting:
                continue
            found = _model_option(options, option_id)
            gone = found is None or wanted not in _offered(found)
            if gone or (option_id in self._switched and found.get("currentValue") != wanted):
                return self._option_names.get(option_id, option_id.replace("_", " "))
        return None

    def _wanted_options(self, options: object) -> tuple[dict[str, str], Notice | None]:
        """``session_options``, then the turn's effort as the level the session's model
        offers nearest it, with a notice when that is not the effort itself."""
        self._option_names = {
            str(option["id"]): option["name"].lower()
            for option in (options if isinstance(options, list) else ())
            if isinstance(option, dict)
            and isinstance(option.get("id"), str)
            and isinstance(option.get("name"), str)
            and option["name"]
        }
        wanted = dict(self._launch.session_options)
        option_id, effort = self._launch.effort_option, self._request.effort
        found = _model_option(options, option_id) if option_id and effort else None
        level = nearest_level(effort or "", _offered(found)) if found is not None else None
        if option_id is None or effort is None or level is None:
            return wanted, None
        wanted[option_id] = level
        if level == effort:
            return wanted, None
        used = _option_label(found, level) if found is not None else level
        message = level_substituted(self._model_label(options), effort.title(), used)
        return wanted, Notice(level=NoticeLevel.INFO, message=message)

    def _model_label(self, options: object) -> str:
        option_id = self._launch.model_option
        found = _model_option(options, option_id) if option_id else None
        current = found.get("currentValue") if found is not None else None
        if found is None or not isinstance(current, str):
            return f"{self._spec.title}'s model"
        return _option_label(found, current)

    def _configured(self, result: Mapping[str, Any]) -> Step:
        if self._setting is not None:
            return self._held_or_prompt(result.get("configOptions"))
        option = self._launch.model_option or ""
        found = _model_option(result.get("configOptions"), option)
        current = found.get("currentValue") if found is not None else None
        if current != self._wanted_model:
            logger.warning(f"{self._spec.title} did not switch to the chosen model")
            return self._refuse(model_not_offered(self._spec.title, self._wanted_model or ""))
        self._model = self._wanted_model
        return self._held_or_prompt(result.get("configOptions"))

    def _prompt_text(self) -> str:
        text = self._instructed_text()
        return f"{TRADER_MESSAGE}\n\n{text}" if text.lstrip().startswith("/") else text

    def _instructed_text(self) -> str:
        message = self._request.message
        session_id = self._session_id or ""
        if self._in_session and (self._fresh or _given_digest(session_id) == self._instructions):
            return message
        if self._fresh:
            return f"{self._request.system_prompt}\n\n{message}"
        if _given_digest(session_id) == self._instructions:
            return message
        return f"{INSTRUCTIONS_REPLACED}\n\n{self._request.system_prompt}\n\n{message}"

    def _unlisted(self) -> bool:
        return self._bridge is not None and not self._bridge.listed

    def _prompt(self) -> Step:
        if self._unlisted() and not self._launch.lists_tools_in_run:
            logger.warning(f"{self._spec.title} never listed the bridge's tools; reply stopped")
            return self._refuse(tools_missing(self._spec.title), ErrorKind.INTERNAL)
        blocks: list[dict[str, Any]] = [{"type": "text", "text": self._prompt_text()}]
        blocks += [
            {"type": "image", "mimeType": image.mime, "data": image.data}
            for image in self._request.images
        ]
        if self._launch.settles_sessions and self._session_id is not None:
            if not sessions.mark_open(self._spec, self._session_id):
                return self._refuse(session_in_use(self._spec.title), ErrorKind.INTERNAL)
            self._marked.append(self._session_id)
        self._prompt_sent = True
        self._prompted = self._session_id
        self._heard_at = time.monotonic()
        params = {"sessionId": self._session_id, "prompt": blocks}
        return Step(send=[self._ask("session/prompt", params, float("inf"))])

    def _failed(self, method: str, error: Mapping[str, Any]) -> Step:
        title = self._spec.title
        text = error.get("message") if isinstance(error.get("message"), str) else ""
        if method in ("session/resume", "session/load"):
            self._loading = False
            if any(word in str(text).lower() for word in _SESSION_GONE_WORDS) or (
                self._launch.session_gone is not None and self._launch.session_gone(error)
            ):
                logger.info(
                    f"{title} no longer has session {self._request.session_id}: "
                    f"{masked(str(text), 300)} {masked(repr(error.get('data')), 300)}"
                )
                self._notices.append(Notice(level=NoticeLevel.WARNING, message=session_gone(title)))
                params = self._session_params()
                return Step(send=[self._ask("session/new", params, START_TIMEOUT_S)])
        if method == "session/set_config_option" and self._setting is not None:
            return self._refuse(options_not_held(title))
        if method == "session/set_config_option":
            return self._refuse(model_not_offered(title, self._wanted_model or ""))
        if method == "session/prompt" and self._stopping:
            unfinished = self.unfinished()
            if unfinished is not None:
                return Step(violation=unfinished)
            return self._stopped()
        if method in ("session/fork", "session/delete"):
            return self._fork_failed(method, text)
        self._ended = self._explained = True
        if method == "session/prompt" and self._launch.failure_of is not None:
            reason = self._launch.failure_of(error, self._model or self._wanted_model)
            if reason is not None:
                self._tell_outcome(reason)
        return Step(
            [self._error_frame(error), _incomplete()],
            finished=True,
            kill=True,
            engine_said=engine_words(error) or None,
        )

    def _error_frame(self, error: Mapping[str, Any]) -> Error:
        title = self._spec.title
        said = self._said(error)
        if said is not None:
            kind, sentence = said
            return Error(message=sentence, kind=kind)
        if error.get("code") == -32000:
            return Error(message=signed_out(self._spec), kind=ErrorKind.SIGNED_OUT)
        text = error.get("message")
        detail = text if isinstance(text, str) else ""
        if not detail.strip():
            return Error(
                message=f"{title} stopped before it finished the reply. Try again.",
                kind=ErrorKind.PROVIDER,
            )
        sentence = trader_message(ErrorKind.PROVIDER, (), str(redact(detail))) or ""
        logger.warning(
            f"{title} answered with an error; shown to the trader as: {sentence} | "
            f"it said: {masked(detail)}"
        )
        return Error(message=sentence, kind=ErrorKind.PROVIDER)

    def _said(self, error: Mapping[str, Any]) -> tuple[str, str] | None:
        model = self._model or self._wanted_model
        for hook in self._error_sentences():
            said = hook(error, model) if hook is not None else None
            if said is not None:
                return said
        return None

    def _error_sentences(self) -> tuple[ErrorSentence | None, ...]:
        launch = self._launch
        if not self._fresh:
            return (launch.error_sentence,)
        after = launch.fresh_session_error_after_tools if self._bridge_answered else None
        return (after, launch.fresh_session_error, launch.error_sentence)

    def _update(self, params: Mapping[str, Any]) -> Step:
        if self._session_id is not None and params.get("sessionId") != self._session_id:
            return Step()
        update = params.get("update")
        if not isinstance(update, dict):
            return Step()
        kind = update.get("sessionUpdate")
        if kind == "available_commands_update":
            return self._offered_commands(update.get("availableCommands"))
        if self._loading:
            return Step()
        if kind in _OUTPUT and self._prompt_sent and self._unlisted():
            logger.warning(f"{self._spec.title} answered before it listed the bridge's tools")
            return self._refuse(tools_missing(self._spec.title), ErrorKind.INTERNAL)
        if kind in ("tool_call", "tool_call_update"):
            told = self._model_answered()
            title = update.get("title")
            if kind == "tool_call" and isinstance(title, str) and title:
                self._last_said = f"The last thing it did was call {bounded_text(title, 64)}"
            step = self._tool(update) if self._agent_named() else self._call_before_commands(update)
            return replace(step, frames=[*told, *step.frames])
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            return self._chunk(kind, update.get("content"))
        if kind == "session_info_update":
            hook = self._launch.info_failure
            if hook is None or not self._reading_failures():
                return Step()
            return self._model_failed(hook(update, self._model or self._wanted_model))
        if kind == "usage_update":
            used, size = _count(update.get("used")), _count(update.get("size"))
            if used or size:
                self._context = (used, size)
        return Step()

    def _chunk(self, kind: str, content: object) -> Step:
        text = content.get("text") if isinstance(content, dict) else None
        if not isinstance(text, str) or not text:
            return Step()
        told = self._model_answered()
        if kind == "agent_thought_chunk":
            return Step([*told, Reasoning(delta=text)])
        if self._first_token_at is None:
            self._first_token_at = time.monotonic()
        self._reply_tail = (self._reply_tail + text)[-LAST_WORDS_CHARS:]
        self._last_said = f'The last thing it said was "{masked(self._reply_tail.strip())}"'
        return Step([*told, Token(delta=text)])

    def _agent_named(self) -> bool:
        return self._launch.agent_commands is None or self._commands is not None

    def _call_before_commands(self, update: Mapping[str, Any]) -> Step:
        """Refuse a turn whose agent is not known yet; a call it reports as ended ran
        under an agent that may not be OpenAlgo's, which is a breach. agy 1.5.30 reports
        ``read_resource`` as ``failed`` after it ran."""
        title = self._spec.title
        logger.warning(f"{title} reported a tool call before it said which commands it offers")
        if update.get("status") in ("completed", "failed"):
            read_name = self._launch.call_name
            name = read_name(update) if read_name else update.get("title")
            shown = name if name is not None else update.get("title")
            return Step(violation=Violation("tool", (bounded_text(str(shown), MAX_NAME_CHARS),)))
        return self._refuse(other_agent(title), ErrorKind.INTERNAL)

    def _offered_commands(self, offered: object) -> Step:
        if self._launch.agent_commands is None:
            return Step()
        items = offered if isinstance(offered, list) else []
        names = [_command_name(item) for item in items]
        if not self._launch.offered_by_its_agent(names):
            shown = ", ".join(bounded_text(str(name), MAX_NAME_CHARS) for name in names[:16])
            logger.warning(
                f"{self._spec.title} offered {len(names)} commands ({shown}), which are not "
                "those of OpenAlgo's agent; reply stopped"
            )
            return self._refuse(other_agent(self._spec.title), ErrorKind.INTERNAL)
        self._commands = tuple(str(name) for name in names)
        return Step()

    def _qualified(self, title: object) -> object:
        """``title`` as ``mcp__<bridge>__<tool>`` when the agent names bridge tools its own way."""
        bridge = self._bridge
        if not isinstance(title, str) or bridge is None or not self._prefix:
            return title
        prefix = self._prefix.format(server=bridge.name)
        if prefix and title.startswith(prefix) and not title.startswith("mcp__"):
            return f"mcp__{bridge.name}__{title[len(prefix) :]}"
        return title

    def _tool(self, update: Mapping[str, Any]) -> Step:
        call_id = update.get("toolCallId")
        if not isinstance(call_id, str) or not call_id:
            return Step(violation=Violation("tool"))
        if call_id in self._done:
            return Step()
        call = self._calls.get(call_id)
        kind = update.get("kind", call.kind if call is not None else None)
        if call is None:
            if len(self._calls) >= MAX_CALLS:
                return Step(violation=Violation("tool"))
            read_name = self._launch.call_name
            name = self._qualified(read_name(update) if read_name else update.get("title"))
            cls = bridge_calls.classify_call(name, self._bridge, kind)
            bare = self._bridge.bare_name(name) if self._bridge and isinstance(name, str) else None
            shown = name if name is not None else update.get("title")
            call = _Call(
                name=bounded_text(str(shown), MAX_NAME_CHARS),
                kind=kind,
                cls=cls,
                bare=bare,
                began=time.monotonic(),
            )
            self._calls[call_id] = call
        elif call.cls is bridge_calls.CallClass.BRIDGE and (
            bridge_calls.classify_call(call.name, self._bridge, kind)
            is not bridge_calls.CallClass.BRIDGE
        ):
            call.cls = bridge_calls.CallClass.OWN
        call.kind = kind
        status = update.get("status")
        if isinstance(status, str):
            call.status = status
        if "rawInput" in update and update.get("rawInput"):
            call.arguments = update.get("rawInput")
        if call.cls in (bridge_calls.CallClass.BRIDGE, bridge_calls.CallClass.NOT_OFFERED):
            return self._bridge_call(call_id, call, update)
        return self._own_call(call_id, call, update)

    def _bridge_call(self, call_id: str, call: _Call, update: Mapping[str, Any]) -> Step:
        if self._listed_only(call.name):
            return Step(violation=Violation("tool", (call.name,)))
        if self._unnamed(call, update):
            return self._refuse(unnamed_sentence(self._spec.title, update), ErrorKind.PROVIDER)
        if not self._announce(call, update):
            return Step(violation=Violation("file_reference", (call.name,)))
        frames: list[Frame] = []
        name = call.bare or call.name
        if call.status in RUNS and not call.started:
            call.started = True
            frames.append(
                ToolStart(id=call_id, name=name, args=agent_stream._safe_args(call.arguments))
            )
        if call.status not in ENDS:
            return Step(frames)
        del self._calls[call_id]
        self._done.add(call_id)
        text = _content_text(update)
        offered = call.cls is bridge_calls.CallClass.BRIDGE
        if offered or self._launch.answers_under_bridge_name:
            violation = self._unreached(call, update)
            if violation is not None:
                return Step(frames, violation=violation)
        ok = call.status == "completed" and offered
        loaded = not ok and offered and is_details_answer(text)
        bridge = self._bridge
        frames.append(
            ToolEnd(
                id=call_id,
                name=name,
                ok=ok,
                result=redact(text),
                duration=round(time.monotonic() - call.began, 3),
                loaded=loaded,
                declined=not ok
                and offered
                and bridge is not None
                and bridge.take_declined(name, call.arguments),
                raw=text,
            )
        )
        if ok and bridge is not None:
            frames.extend(for_call(bridge.take_frames(name, call.arguments), call_id))
        return Step(frames)

    def _unnamed(self, call: _Call, update: Mapping[str, Any]) -> bool:
        """True when an engine whose bridge runs only announced calls streams a
        call of the bridge without its arguments: every such call would wait
        for an announcement that never comes, and then be refused."""
        return (
            not call.announced
            and self._bridge is not None
            and call.cls is bridge_calls.CallClass.BRIDGE
            and self._spec.confinement.calls_announced
            and "rawInput" not in update
        )

    def _announce(self, call: _Call, update: Mapping[str, Any]) -> bool:
        """Tell the bridge the stream announced ``call`` with its arguments, once,
        for an engine whose bridge runs only announced calls; False when those
        arguments hold a ``$file:`` reference."""
        bridge = self._bridge
        if (
            call.announced
            or bridge is None
            or call.bare is None
            or call.cls is not bridge_calls.CallClass.BRIDGE
            or not self._spec.confinement.calls_announced
            or "rawInput" not in update
        ):
            return True
        call.announced = True
        arguments = update.get("rawInput")
        if file_references.prefixed(arguments):
            logger.warning(
                f"{self._spec.title} announced a call of {call.bare} with a file reference"
            )
            return False
        bridge.announce(call.bare, arguments)
        return True

    def _listed_only(self, name: str) -> bool:
        bridge, listed = self._bridge, self._spec.confinement.bridge_listed_only
        if bridge is None or not listed:
            return False
        prefix = f"mcp__{bridge.name}__"
        return name.startswith(prefix) and name[len(prefix) :] in listed

    def _unreached(self, call: _Call, update: Mapping[str, Any]) -> Violation | None:
        """The breach of a bridge call that ended without having reached the bridge, or None."""
        bridge, name = self._bridge, call.bare
        if bridge is not None and name is None and self._launch.answers_under_bridge_name:
            prefix = f"mcp__{bridge.name}__"
            name = call.name[len(prefix) :] if call.name.startswith(prefix) else None
        if bridge is None or name is None:
            return None
        self._bridge_ends[name] += 1
        if self._bridge_ends[name] <= bridge.received(name):
            self._bridge_answered = True
            return None
        self._bridge_ends[name] -= 1
        offered = self._refusal_tools(call, update) if call.status == "failed" else None
        if offered is None:
            logger.warning(
                f"{self._spec.title} reported a call of {name} the bridge never received"
            )
            return Violation("tool", (call.name,))
        foreign = [tool for tool in offered if not self._is_bridge_tool(tool)]
        if foreign:
            return Violation("tools", tuple(foreign[:8]))
        logger.info(f"{self._spec.title} refused a call of {name} before it reached the bridge")
        return None

    def _own_call(self, call_id: str, call: _Call, update: Mapping[str, Any]) -> Step:
        status = call.status
        if status not in RUNS:
            return Step()
        if call_id in self._rejected and status != "completed":
            if status in ENDS:
                self._settle(call_id)
            return Step()
        offered = self._refusal_tools(call, update) if status == "failed" else None
        if offered is not None:
            foreign = [name for name in offered if not self._is_bridge_tool(name)]
            if foreign:
                return Step(violation=Violation("tools", tuple(foreign[:8])))
            logger.info(f"{self._spec.title} has no tool {call.name}; nothing ran")
            self._settle(call_id)
            return Step()
        if status == "in_progress" and self._launch.own_calls_end_first:
            return Step()
        return Step(violation=Violation("tool", (call.name,)))

    def _settle(self, call_id: str) -> None:
        self._calls.pop(call_id, None)
        self._done.add(call_id)

    def _refusal_tools(self, call: _Call, update: Mapping[str, Any]) -> tuple[str, ...] | None:
        text = _content_text(update).strip()
        denied = self._launch.denied
        if denied is not None and denied(text, call.name, call.arguments):
            return ()
        refusal = self._launch.refusal
        return refusal(text) if refusal is not None else None

    def _is_bridge_tool(self, name: str) -> bool:
        qualified = self._qualified(name)
        return bridge_calls.classify_call(qualified, self._bridge) is bridge_calls.CallClass.BRIDGE

    def _completed(self, result: Mapping[str, Any]) -> Step:
        unfinished = self.unfinished()
        if unfinished is not None:
            return Step(violation=unfinished)
        stop = result.get("stopReason")
        if stop == "cancelled" or self._stopping:
            return self._stopped()
        self._prompt_finished = True
        self._ended = True
        frames: list[Frame] = []
        if stop == "refusal":
            self._explained = True
            frames.append(
                Error(
                    message=f"{self._spec.title}'s model declined to answer this message.",
                    kind=ErrorKind.PROVIDER,
                )
            )
            frames.append(_incomplete())
            return Step(frames, finished=True)
        if stop in ("max_tokens", "max_turn_requests"):
            frames.append(
                Notice(
                    level=NoticeLevel.WARNING,
                    message=f"{self._spec.title} stopped at its length limit for one reply.",
                )
            )
        self._tell_outcome(None)
        usage = self._usage_frame(result.get("usage"))
        if usage is not None:
            frames.append(usage)
        frames.append(Done(reason=DoneReason.STOP))
        return Step(frames, finished=True)

    def _usage_frame(self, usage: object) -> Usage | None:
        if not isinstance(usage, dict) and self._context is None:
            return None
        usage = usage if isinstance(usage, dict) else {}
        prompt, output = _count(usage.get("inputTokens")), _count(usage.get("outputTokens"))
        total = _count(usage.get("totalTokens")) or prompt + output
        ttft = None
        if self._first_token_at is not None:
            ttft = round((self._first_token_at - self._launched_at) * 1000, 1)
        context, window = self._context or (None, None)
        return Usage(
            input_tokens=prompt,
            output_tokens=output,
            total_tokens=total,
            cached_tokens=_count(usage.get("cachedReadTokens")),
            reasoning_tokens=_count(usage.get("thoughtTokens")),
            cost_usd=None,
            billing=BILLING_ENGINE,
            model=self._model or self._wanted_model,
            ttft_ms=ttft,
            context_tokens=context or None,
            context_window=window or None,
        )
