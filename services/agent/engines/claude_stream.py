# Partly ported from OpenMausBot (server/drivers/claude.ts, server/drivers/claude-auth-recovery.ts, server/drivers/claude-background.ts, server/drivers/retry.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Claude Code's stream-json turn: the spawn line, the run files, and stdout as frames.

The only tools the turn has are the OpenAlgo bridge's. ``--tools ""`` turns
the built-in tools off, ``--strict-mcp-config`` with an ``mcp.json`` holding
only the bridge loads no other MCP server, ``--allowedTools`` lets each bridge
tool run without a prompt, and ``disableAllHooks`` in ``settings.json`` keeps
the operator's hooks, which are shell commands, from running. A turn whose
chat allows the web also has WebSearch and WebFetch (``Confinement.web_tools``)
in ``--tools`` and ``--allowedTools``; its program runs behind the egress
guard, and ``settings.json`` repeats the guard's proxy variables in its
``env`` so the operator's own settings cannot point them elsewhere. Three things the
CLI does with the trader's text outside its tool system are off too:
``--disable-slash-commands`` (a message starting with ``/`` would run a command
or skill from ``~/.claude``, a project or a plugin),
``disableSkillShellExecution`` (such a file's inline shell), and
``CLAUDE_CODE_DISABLE_FILE_MENTIONS`` in the spec's environment (an ``@path``
would be read into the prompt). ``CLAUDE_CODE_DISABLE_AUTO_MEMORY`` keeps the
CLI from reading or writing its memory files around the turn. A turn with no
bridge has no tools at all.

Security invariant: the ``init`` line must list exactly the bridge's tools, and
the turn's web tools if it has them and its tool lookup, and the bridge as the
only MCP server, connected, and after it only text and thinking content blocks
and bridge, web and lookup tool calls with their results may appear.
Any other block, and any hook, background task or agent, slash command, MCP,
tool, permission, file or memory event, is a
:class:`~services.agent.engines.turn.Violation`; ``bridge_calls.classify_call``
is the one test of a tool call. A call named under the bridge for a tool it
does not offer this turn (a resumed session remembers last turn's tools) is
shown as a failed call, not a violation: only the bridge answers that name.
``--include-hook-events`` makes every hook that runs show on stdout.

A turn whose bot runs commands (``TurnRequest.commands``) also has the CLI's
shell tool, set up and answered by :mod:`services.agent.commands.claude_turn`.
A shell call, its progress, its result and the ``permission_denied`` line of a
denied one are then part of the turn; a command asked to run in the background
is refused. Every other tool, task and hook stays a violation.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from pathlib import Path
from typing import Any

from services.agent import stream as agent_stream
from services.agent.catalog import input_window
from services.agent.commands import claude_turn
from services.agent.engines import bridge_calls, egress, limits, procs
from services.agent.engines.bridge_tools import is_details_answer
from services.agent.engines.lines import decode_object
from services.agent.engines.procs import write_private
from services.agent.engines.spec import EngineSpec
from services.agent.engines.turn import (
    INTERRUPT_GRACE_S,
    BridgeMount,
    Launched,
    Step,
    TurnDocument,
    TurnImage,
    TurnRequest,
    Violation,
    never,
)
from services.agent.error_messages import trader_message
from services.agent.frames import (
    BILLING_ENGINE,
    COMPACTED_BY_ENGINE,
    Compaction,
    Done,
    DoneReason,
    Error,
    ErrorKind,
    Frame,
    Notice,
    NoticeLevel,
    Reasoning,
    Steered,
    Token,
    ToolEnd,
    ToolStart,
    Usage,
    for_call,
)
from services.agent.safety.audit import redact
from utils.logging import get_logger

logger = get_logger(__name__)

MCP_FILE = "mcp.json"
#: In ``mcp.json``, a server Claude Code connects before the first request and
#: whose tools it sends whole unless a tool's own ``_meta`` mark defers it. With
#: tool search on and no such flag, 2.1.337 defers every tool of the server.
ALWAYS_LOAD = "alwaysLoad"
SETTINGS_FILE = "settings.json"
#: ``--setting-sources``: the operator's own settings, and no project or local
#: settings file. SECURITY: Claude Code 2.1.346 reads those from the folders a
#: turn works in, where a command can write one with allow rules, ``env``,
#: ``apiKeyHelper`` or hooks for the next turn.
USER_SETTINGS_ONLY = "user"
SYSTEM_FILE = "system.md"

#: The composer's efforts Claude Code takes as ``--effort``. ``off`` sends none.
EFFORTS: Mapping[str, str] = {"low": "low", "medium": "medium", "high": "high"}

#: The content blocks a turn may carry besides bridge tool calls.
TEXT_BLOCKS = frozenset({"text", "thinking", "redacted_thinking"})
TOOL_BLOCKS = frozenset({"tool_use", "server_tool_use", "mcp_tool_use"})
#: Line types that only a tool, a background task or a permission prompt writes.
TOOL_LINES = frozenset({"tool_progress", "tool_use_summary", "control_request"})
#: ``system`` subtypes, as Claude Code 2.1.257 writes them, that only a hook, a
#: background task or agent, a slash command, an MCP server, a tool, or a file
#: or memory read or write produces, with the violation reason each gives.
UNCONFINED_SUBTYPES: Mapping[str, str] = {
    "stop_hook_summary": "hook",
    "scheduled_task_fire": "task",
    "agents_killed": "subagent",
    "local_command": "local_command",
    "elicitation_complete": "mcp",
    "tool_host_result": "tool",
    "permission_denied": "tool",
    "permission_retry": "tool",
    "file_snapshot": "files",
    "code_change_published": "files",
    "plugin_install": "plugin",
    "memory_recall": "memory",
    "memory_saved": "memory",
}
#: Every ``system`` subtype with one of these prefixes, now or in a later version.
UNCONFINED_PREFIXES: Mapping[str, str] = {"hook_": "hook", "task_": "task"}
MAX_ERROR_CHARS = 400
MAX_NAMES = 16
MAX_NAME_CHARS = 64
MAX_MODEL_CHARS = 128

SESSION_GONE = "Claude Code no longer has this conversation. Start a new conversation."

#: What a compaction run sends, as its only message. ``--disable-slash-commands``
#: is off for that run alone, because Claude Code 2.1.337 refuses ``/compact``
#: with it on ("/compact isn't available in this environment").
COMPACT_COMMAND = (
    "/compact Keep the trader's requests and questions still open, and every symbol, "
    "order, position, level and number they may come back to."
)
#: The local command a compaction run's replayed message names; any other is a breach.
COMPACT_LOCAL_COMMAND = "compact"

#: How long after a ``result`` Claude Code may take to start the turn for a
#: message sent mid-answer; 2.1.337 starts it about 20 ms later, and reports
#: ``queued_turn_count`` 0 before it does.
STEERED_START_GRACE_S = 2.0

#: How long that turn may write nothing but its ``init`` and the replayed
#: message before the reply is closed; its first other line ends the wait.
STEERED_SILENCE_S = 30.0

NOT_TAKEN_IN = (
    "Claude Code finished before it read the message you sent mid-answer. It is sent next."
)
STEERED_SILENT = (
    "Claude Code began on the message you sent mid-answer, then went silent, so the reply "
    "was closed."
)
#: ``system/init`` ``mcp_servers[].status`` for a server Claude Code connected;
#: a server that could not start reads ``failed``.
CONNECTED = "connected"
#: Each web tool's shown name and the one input it is shown with. Claude Code
#: 2.1.337 calls WebSearch with ``{"query", "mode"}`` and WebFetch with
#: ``{"url", "prompt"}``.
WEB_CALLS: Mapping[str, tuple[str, str]] = {
    "WebSearch": (bridge_calls.WEB_SEARCH, "query"),
    "WebFetch": (bridge_calls.WEB_FETCH, "url"),
}
#: Claude Code 2.x writes a WebSearch result as text holding one or more
#: ``Links: [{"title": ..., "url": ...}]`` JSON arrays beside its summary.
_SEARCH_LINKS = "Links: "


def tools_missing(title: str) -> str:
    """The launch check's refusal when OpenAlgo's tools did not reach the CLI."""
    return f"OpenAlgo's tools did not start for {title}, so this reply was stopped. Try again."


# Claude Code 2.1.296 refuses a signed-out turn with an api-error assistant frame
# ("Not logged in · Please run /login", error "authentication_failed").
_AUTH_TEXT = re.compile(
    r"\b(?:40[13]|unauthorized|forbidden|invalid api key|missing bearer"
    r"|authentication required|not logged in|logged out)\b",
    re.I,
)
_OAUTH_EXPIRED = re.compile(r"\boauth\b(?!.{0,40}\bnot\b).{0,40}\b(?:expired|revoked)\b", re.I)
_SIGNED_OUT = re.compile(r"\bnot logged in\b|\blogged out\b", re.I)
_CONTROLS = re.compile(r"[\x00-\x1f\x7f]+")
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


def settings_for(
    spec: EngineSpec,
    env: Mapping[str, str],
    *,
    web: bool = False,
    asks: Sequence[str] = (),
) -> dict[str, Any]:
    """``settings.json``: hooks off, and the operator's personal instructions left out.

    With ``web``, its ``env`` holds the proxy variables of ``env``, which name
    the turn's egress guard: Claude Code 2.1.337 applies a settings ``env``
    over its own environment, and ``--settings`` comes before the operator's
    settings files.

    ``asks`` are ``permissions.ask`` rules. SECURITY: Claude Code 2.1.346 weighs
    deny over ask over allow across every settings file it loads, so an ask
    rule for the shell tools sends each command to the permission prompt
    whatever allow rules the operator's own settings hold. Its
    ``sandbox.autoAllowBashIfSandboxed`` would run a sandboxed command before
    that rule is weighed, so with ``asks`` it is pinned off, and the operator's
    own sandbox, if they turned it on, stays on.
    """
    folders = [procs.user_home(env) / ".claude"]
    config_dir = env.get(spec.home_env) if spec.home_env else None
    if config_dir:
        folders.append(Path(config_dir))
    excludes: list[str] = []
    for folder in folders:
        for pattern in (str(folder / "CLAUDE.md"), str(folder / "rules" / "**")):
            if pattern not in excludes:
                excludes.append(pattern)
    settings: dict[str, Any] = {
        "disableAllHooks": True,
        "disableSkillShellExecution": True,
        "claudeMdExcludes": excludes,
    }
    if web:
        names = (*egress.PROXY_VARIABLES, *(name.lower() for name in egress.PROXY_VARIABLES))
        settings["env"] = {name: env.get(name, "") for name in (*names, *egress.NO_PROXY_VARIABLES)}
    if asks:
        settings["permissions"] = {"ask": list(asks)}
        settings["sandbox"] = {"autoAllowBashIfSandboxed": False}
    return settings


def turn_args(
    request: TurnRequest,
    run_folder: Path,
    *,
    session_id: str,
    allowed_tools: Sequence[str] = (),
    web_tools: Sequence[str] = (),
    lookup_tools: Sequence[str] = (),
    command_tools: Sequence[str] = (),
) -> list[str]:
    """Every argument after the program, for one turn.

    Args:
        request: The turn.
        run_folder: Where ``mcp.json``, ``settings.json`` and ``system.md`` are.
        session_id: The new session's id, used when the turn resumes none.
        allowed_tools: The bridge's tools as the CLI names them; each runs
            without a permission prompt, and nothing else is allowed.
        web_tools: The built-in web tools the turn has; with ``lookup_tools``
            the only built-in tools turned on, and allowed like the bridge's.
        lookup_tools: The built-in tool lookup, for a turn with the bridge.
        command_tools: The CLI's shell tool, on a turn with commands on; never
            allowed up front, so the permission mode decides.
    """
    commands = request.commands if command_tools else None
    args = [
        "-p",
        "--output-format",
        "stream-json",
        "--input-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--replay-user-messages",
        "--permission-mode",
        claude_turn.permission_mode(commands),
        "--tools",
        ",".join((*lookup_tools, *web_tools, *command_tools)),
        *(() if request.compact else ("--disable-slash-commands",)),
        "--setting-sources",
        USER_SETTINGS_ONLY,
        "--include-hook-events",
        "--strict-mcp-config",
        "--mcp-config",
        str(run_folder / MCP_FILE),
    ]
    allowed = [*allowed_tools, *lookup_tools, *web_tools]
    if allowed:
        args += ["--allowedTools", ",".join(allowed)]
    args += claude_turn.command_args(commands)
    args += [
        "--settings",
        str(run_folder / SETTINGS_FILE),
        "--append-system-prompt-file",
        str(run_folder / SYSTEM_FILE),
    ]
    if request.model:
        args += ["--model", request.model]
    effort = EFFORTS.get(request.effort or "")
    if effort:
        args += ["--effort", effort]
    if request.session_id:
        # Claude Code 2.1.267 and later answer a resumed session with the system
        # prompt of its first turn unless this is off (checked on 2.1.337), so
        # trading, analyzer mode and the web would stay as they were then.
        args += ["--resume", request.session_id, "--system-prompt-snapshot", "off"]
        if request.compact:
            # The summary goes into a new session, so a compaction that fails or is
            # stopped leaves the one the chat resumes untouched.
            args.append("--fork-session")
    else:
        args += ["--session-id", session_id]
    return args


def user_message(
    text: str,
    ident: str | None = None,
    images: Sequence[TurnImage] = (),
    documents: Sequence[TurnDocument] = (),
) -> bytes:
    """One NDJSON user message for ``--input-format stream-json``.

    ``ident`` is the message's uuid, which ``--replay-user-messages`` repeats
    when a model call takes the message in. ``images`` follow the text as
    base64 ``image`` blocks and ``documents`` as base64 ``document`` blocks,
    both of which Claude Code 2.1.337 reads.
    """
    content: str | list[dict[str, Any]] = text
    if images or documents:
        content = [
            {"type": "text", "text": text},
            *(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": image.mime, "data": image.data},
                }
                for image in images
            ),
            *(
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": document.mime,
                        "data": document.data,
                    },
                    "title": document.name,
                }
                for document in documents
            ),
        ]
    message: dict[str, Any] = {"type": "user", "message": {"role": "user", "content": content}}
    if ident is not None:
        message["uuid"] = ident
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("ascii")


def result_error(message: Mapping[str, Any]) -> str:
    """What an error ``result`` says failed: its ``errors``, its text, else its kind."""
    errors = message.get("errors")
    if isinstance(errors, list):
        named = [item for item in errors if isinstance(item, str) and item.strip()]
        if named:
            return "; ".join(named)
    text = message.get("result")
    if isinstance(text, str) and text.strip():
        return text
    subtype = message.get("subtype")
    reason = subtype if subtype and subtype != "success" else message.get("terminal_reason")
    return f"Claude ended the turn with an error ({reason or 'unknown'})."


def auth_failure(message: Mapping[str, Any], text: str) -> bool:
    """An api-error assistant frame that means the CLI is not signed in."""
    if message.get("is_api_error_message") is not True and not isinstance(
        message.get("error"), str
    ):
        return False
    return (
        message.get("error") == "authentication_failed"
        or bool(_AUTH_TEXT.search(text))
        or bool(_OAUTH_EXPIRED.search(text))
    )


def bounded_text(text: str, limit: int = MAX_ERROR_CHARS) -> str:
    flat = " ".join(_CONTROLS.sub(" ", text).split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def tool_names(items: object) -> tuple[str, ...]:
    """Tool or server names from a list of names or ``{"name": ...}`` objects, bounded."""
    if not isinstance(items, list):
        return ()
    names: list[str] = []
    for item in items[:MAX_NAMES]:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            names.append(bounded_text(name, MAX_NAME_CHARS))
    return tuple(names)


def _count(value: object) -> int:
    return value if type(value) is int and value > 0 else 0


def _incomplete() -> Done:
    return Done(reason=DoneReason.INCOMPLETE)


_USAGE_COUNTS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def _begins_continuation(message: Mapping[str, Any]) -> bool:
    """The ``init`` and replayed message that open the turn for a message sent mid-answer."""
    if message.get("type") == "system":
        return message.get("subtype") == "init"
    return message.get("type") == "user" and message.get("isReplay") is True


def _counts(usage: object) -> dict[str, int]:
    """The token counts a usage object names."""
    if not isinstance(usage, dict):
        return {}
    return {key: _count(usage[key]) for key in _USAGE_COUNTS if key in usage}


def _prompt_tokens(usage: Mapping[str, Any]) -> int:
    """What a model call read: its new input and both cache counts."""
    return (
        _count(usage.get("input_tokens"))
        + _count(usage.get("cache_read_input_tokens"))
        + _count(usage.get("cache_creation_input_tokens"))
    )


def reported_window(message: Mapping[str, Any], model: str | None) -> int | None:
    """The context window a ``result`` line's ``modelUsage`` gives ``model``, or its only model.

    ``modelUsage`` can name a second model, such as the small one WebFetch reads a page
    with, so the turn's own model is looked up first.
    """
    usage = message.get("modelUsage")
    if not isinstance(usage, dict):
        return None
    entry = usage.get(model) if model else None
    if entry is None and len(usage) == 1:
        entry = next(iter(usage.values()))
    if not isinstance(entry, dict):
        return None
    return _count(entry.get("contextWindow")) or None


def _added(held: dict[str, int] | None, usage: object) -> dict[str, int] | None:
    """The token counts of two ``result`` lines of one reply, added."""
    if not isinstance(usage, dict):
        return held
    return {key: _count(usage.get(key)) + (held or {}).get(key, 0) for key in _USAGE_COUNTS}


def unconfined_reason(message: Mapping[str, Any]) -> str | None:
    """The violation reason of a ``system`` line that only a tool, hook or task writes."""
    subtype = message.get("subtype")
    if not isinstance(subtype, str):
        return None
    if subtype in UNCONFINED_SUBTYPES:
        return UNCONFINED_SUBTYPES[subtype]
    for prefix, reason in UNCONFINED_PREFIXES.items():
        if subtype.startswith(prefix):
            return reason
    if subtype == "background_tasks_changed" and message.get("tasks"):
        return "task"
    return None


def block_violation(blocks: Iterable[Mapping[str, Any]]) -> Violation | None:
    """A tool block, or any block that is not text or thinking, as a violation."""
    others = [block for block in blocks if block.get("type") not in TEXT_BLOCKS]
    if not others:
        return None
    tools = [block for block in others if block.get("type") in TOOL_BLOCKS]
    if tools:
        return Violation("tool_use", tool_names(tools))
    return Violation("content_block", tool_names([block.get("type") for block in others]))


def _blocks(message: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The message's content blocks; an entry that is not an object reads as a block of no type,
    which the tripwire refuses."""
    body = message.get("message")
    content = body.get("content") if isinstance(body, dict) else None
    if not isinstance(content, list):
        return []
    return [block if isinstance(block, dict) else {} for block in content]


def _text_of(blocks: Iterable[Mapping[str, Any]]) -> str:
    return "".join(
        block["text"]
        for block in blocks
        if block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def search_links(text: str) -> list[str]:
    """The result links a Claude Code WebSearch listed, and no address its summary mentions."""
    links: list[str] = []
    decoder = json.JSONDecoder()
    start = text.find(_SEARCH_LINKS)
    while start >= 0:
        at = start + len(_SEARCH_LINKS)
        try:
            listed, end = decoder.raw_decode(text, at)
        except ValueError:
            listed, end = None, at
        if isinstance(listed, list):
            links.extend(
                item["url"]
                for item in listed
                if isinstance(item, dict) and isinstance(item.get("url"), str)
            )
        start = text.find(_SEARCH_LINKS, end)
    return links


def _result_text(content: object) -> str:
    """The text of a ``tool_result`` block: a string, or a list of text blocks."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )


def _sole_text(content: object) -> str | None:
    """A ``tool_result``'s text when it is a string or exactly one text block; else None."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or len(content) != 1:
        return None
    (block,) = content
    if (
        isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    ):
        return block["text"]
    return None


def _names_of(items: Sequence[object]) -> list[str]:
    """Every name in a list of names or ``{"name": ...}`` objects; anything else reads as ``""``."""
    names: list[str] = []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else item
        names.append(name if isinstance(name, str) else "")
    return names


class ClaudeStream:
    """One Claude Code turn over stream-json. Used only on the turn's ``-out`` thread."""

    def __init__(self, spec: EngineSpec, request: TurnRequest) -> None:
        self._spec = spec
        self._request = request
        self._bridge = request.bridge
        self._web = spec.confinement.web_tools if request.web else ()
        self._lookup = spec.confinement.lookup_tools if request.bridge is not None else ()
        commands = request.commands if request.bridge is not None else None
        self._commands = None if commands is None else claude_turn.ClaudeCommands(commands)
        self._command_tools = () if self._commands is None else self._commands.tools
        self._missing = spec.confinement.missing_tools
        self._resuming = request.session_id is not None
        self._session_id = request.session_id or str(uuid.uuid4())
        self._reported = request.session_id
        self._named: str | None = None
        self._compacted = False
        self._saw_init = False
        self._explained = False
        self._limit_resets: float | None = None
        self._ended = False
        self._refused = False
        self._streamed = False
        self._warned_malformed = False
        self._model: str | None = None
        self._last_call: dict[str, int] = {}
        self._window: int | None = None
        self._launched_at = time.monotonic()
        # Messages sent mid-answer that no model call has taken in yet, by uuid.
        self._steers: dict[str, str] = {}
        self._held: dict[str, int] | None = None
        self._holding = False
        self._start_by: float | None = None
        self._silent_by: float | None = None
        self._first_token_at: float | None = None
        #: Bridge and web calls started and not answered yet: ``tool_use`` id to
        #: shown name and start.
        self._calls: dict[str, tuple[str, float]] = {}
        #: Bridge calls not answered yet: ``tool_use`` id to the arguments sent.
        self._arguments: dict[str, object] = {}
        self._call_ids: set[str] = set()
        self._web_ids: set[str] = set()
        #: WebFetch calls not answered yet: ``tool_use`` id to the page asked for.
        self._web_pages: dict[str, str] = {}
        #: Lookup calls started; they show no step.
        self._lookup_ids: set[str] = set()
        #: Bridge tools a lookup loaded the schema of, by their bare names.
        self._looked_up: set[str] = set()
        #: Calls named under the bridge for a tool it does not offer this turn,
        #: and calls by a name the CLI does not have.
        self._not_offered: set[str] = set()
        #: Calls by a name the CLI does not have (``CallClass.UNKNOWN``): id to that name.
        self._unknown: dict[str, str] = {}
        #: Those of them the CLI has answered with its own refusal.
        self._unknown_refused: set[str] = set()
        #: The tool each started call named, by ``tool_use`` id.
        self._call_names: dict[str, object] = {}
        #: Every tool the CLI's ``init`` reported, once the launch check passed.
        self._listed: frozenset[str] | None = None
        #: Content block indexes of bridge and web calls in the message streaming now.
        self._tool_blocks: set[int] = set()

    def launch(
        self,
        run_folder: Path,
        env: MutableMapping[str, str],
        _cancelled: Callable[[], bool] = never,
    ) -> list[str]:
        bridge = self._bridge
        servers = {} if bridge is None else {bridge.name: self._server_entry(bridge)}
        write_private(run_folder / MCP_FILE, json.dumps({"mcpServers": servers}))
        commands = None if self._commands is None else self._commands.commands
        settings = settings_for(
            self._spec, env, web=bool(self._web), asks=claude_turn.ask_rules(commands)
        )
        write_private(run_folder / SETTINGS_FILE, json.dumps(settings))
        write_private(run_folder / SYSTEM_FILE, self._request.system_prompt)
        self._launched_at = time.monotonic()
        return turn_args(
            self._request,
            run_folder,
            session_id=self._session_id,
            allowed_tools=bridge.allowed_tools if bridge is not None else (),
            web_tools=self._web,
            lookup_tools=self._lookup,
            command_tools=self._command_tools,
        )

    def opening(self) -> list[bytes]:
        if self._request.compact:
            return [user_message(COMPACT_COMMAND)]
        return [
            user_message(
                self._request.message,
                images=self._request.images,
                documents=self._request.documents,
            )
        ]

    def on_stderr(self, _line: bytes) -> Step:
        return Step()

    def secrets(self) -> tuple[bytes, ...]:
        return ()

    def on_tick(self, now: float) -> Step:
        answers = [] if self._commands is None else self._commands.answers()
        if answers:
            return Step(send=answers)
        if self._ended or not self._holding:
            return Step()
        if self._start_by is not None and now >= self._start_by:
            self._ended = True
            return Step(self._closing(None), finished=True)
        if self._silent_by is not None and now >= self._silent_by:
            self._ended = True
            self._explained = True
            frames: list[Frame] = []
            usage = self._usage(self._held)
            if usage is not None:
                frames.append(usage)
            frames += [Error(message=STEERED_SILENT, kind=ErrorKind.PROVIDER), _incomplete()]
            return Step(frames, finished=True)
        return Step()

    def interrupt(self) -> list[bytes]:
        return []

    steers_images = True
    interrupt_grace_s = INTERRUPT_GRACE_S

    def steer(self, text: str, now: float, images: Sequence[TurnImage] = ()) -> list[bytes] | None:
        if self._ended or self._refused or not self._saw_init:
            return None
        ident = str(uuid.uuid4())
        self._steers[ident] = text
        if self._start_by is not None:
            self._start_by = now + STEERED_START_GRACE_S
        return [user_message(text, ident, images)]

    def on_line(self, line: bytes) -> Step:
        if self._refused:
            return Step()
        message = decode_object(line)
        if message is None:
            if not self._warned_malformed:
                self._warned_malformed = True
                logger.warning(f"{self._spec.title} wrote a line that is not a JSON object")
            return Step()
        was_ended, was_explained = self._ended, self._explained
        step = self._read(message)
        if step.violation is not None:
            return step
        if was_ended:
            return Step()
        if self._silent_by is not None and not _begins_continuation(message):
            self._silent_by = None
        if was_explained:
            step.frames = [frame for frame in step.frames if isinstance(frame, Done)]
        return step

    def unfinished(self) -> Violation | None:
        return None

    def settle(self, _launched: Launched, _breached: bool) -> str | None:
        return None

    def close(self) -> None:
        return None

    def on_exit(self, returncode: int | None) -> list[Frame]:
        if self._ended:
            return []
        self._ended = True
        if self._resuming and not self._saw_init and not self._explained:
            # Claude Code refuses a --resume it no longer has either by exiting
            # before init or, as 2.1.295 does, with an error result.
            return [Error(message=SESSION_GONE, kind=ErrorKind.PROVIDER), _incomplete()]
        frames: list[Frame] = []
        if not self._explained:
            code = f" (exit code {returncode})" if returncode is not None else ""
            frames.append(
                Error(
                    message=f"{self._spec.title} stopped before it finished the reply{code}. "
                    "Try again.",
                    kind=ErrorKind.PROVIDER,
                )
            )
        frames.append(_incomplete())
        return frames

    def _read(self, message: dict[str, Any]) -> Step:
        if message.get("parent_tool_use_id"):
            if self._heartbeat(message):
                return Step()
            return Step(violation=Violation("subagent"))
        kind = message.get("type")
        if kind == "control_request" and self._commands is not None:
            return self._control(message)
        if kind in TOOL_LINES:
            return self._tool_line(str(kind), message)
        if kind == "system":
            return self._system(message)
        if kind == "stream_event":
            return self._stream_event(message)
        if kind == "assistant":
            return self._assistant(message)
        if kind == "user":
            ran = message.get("local_command_run")
            if ran is not None and not self._own_compaction(ran):
                command = ran.get("command") if isinstance(ran, dict) else None
                return Step(violation=Violation("local_command", tool_names([command])))
            if message.get("isReplay") is True:
                return self._replayed(message)
            return self._tool_results(message)
        if kind == "result":
            return self._result(message)
        if kind == "rate_limit_event":
            resets = limits.claude_refused(message.get("rate_limit_info"))
            if resets is not None:
                self._limit_resets = resets
        return Step()

    def _own_compaction(self, ran: object) -> bool:
        """Whether a local command is the ``/compact`` this compaction run sent."""
        return (
            self._request.compact
            and isinstance(ran, dict)
            and ran.get("command") == COMPACT_LOCAL_COMMAND
        )

    def _heartbeat(self, message: Mapping[str, Any]) -> bool:
        """Whether a line is Claude Code's heartbeat for one of this turn's bridge or web calls.

        Claude Code 2.1.336 writes a ``tool_progress`` line with ``heartbeat``
        true every 30 s while an MCP call runs, with the call as its
        ``parent_tool_use_id`` and ``<call id>-heartbeat-<n>`` as its own id.
        2.1.337 writes the same line for a WebFetch still waiting on its page.
        """
        parent = message.get("parent_tool_use_id")
        own_id = message.get("tool_use_id")
        if not (
            message.get("type") == "tool_progress"
            and message.get("heartbeat") is True
            and isinstance(parent, str)
            and isinstance(own_id, str)
            and own_id.startswith(f"{parent}-heartbeat-")
        ):
            return False
        name = message.get("tool_name")
        if parent in self._unknown:
            return False
        if parent in self._web_ids:
            return bridge_calls.classify_call(name, self._bridge, web=self._web) is (
                bridge_calls.CallClass.WEB
            )
        if parent in self._call_ids:
            return (
                bridge_calls.classify_call(name, self._bridge, commands=self._command_tools)
                is not bridge_calls.CallClass.OWN
            )
        return False

    def _tool_line(self, kind: str, message: Mapping[str, Any]) -> Step:
        """A tool's progress or summary line: allowed only about bridge, web and lookup
        calls, and a summary about a call the CLI has refused as a name it does not have."""
        ids: object = None
        if kind == "tool_progress":
            ids = [message.get("tool_use_id")]
        elif kind == "tool_use_summary":
            ids = message.get("preceding_tool_use_ids")
        if (
            isinstance(ids, list)
            and ids
            and all(isinstance(item, str) and self._may_mention(kind, item) for item in ids)
        ):
            return Step()
        return Step(violation=Violation(kind, tool_names([message.get("tool_name")])))

    def _control(self, message: Mapping[str, Any]) -> Step:
        """A permission request: one for a command becomes the trader's card or a saved
        command's allowance; any other is a violation, as on every turn."""
        answers = None if self._commands is None else self._commands.asked(message)
        if answers is None:
            asked = message.get("request")
            tool = asked.get("tool_name") if isinstance(asked, dict) else None
            return Step(violation=Violation("control_request", tool_names([tool])))
        return Step(send=answers)

    def _may_mention(self, kind: str, call_id: str) -> bool:
        """Whether a ``kind`` line may be about ``call_id``: a progress line about a call by
        a name the CLI does not have says it is running, and so does a summary before its
        refusal."""
        if call_id in self._unknown:
            return kind == "tool_use_summary" and call_id in self._unknown_refused
        return call_id in self._call_ids or call_id in self._lookup_ids

    def _system(self, message: dict[str, Any]) -> Step:
        subtype = message.get("subtype")
        if subtype == "permission_denied" and (
            self._web_denied(message)
            or (self._commands is not None and self._commands.owns(message.get("tool_use_id")))
        ):
            return Step()
        reason = unconfined_reason(message)
        if reason is not None:
            return Step(
                violation=Violation(reason, tool_names([subtype, message.get("hook_name")]))
            )
        if subtype == "compact_boundary":
            self._compacted = True
            return Step([Compaction(by=COMPACTED_BY_ENGINE)])
        if subtype != "init":
            return Step()
        refused = self._launch_check(message.get("tools"), message.get("mcp_servers"))
        if refused is not None:
            return refused
        self._saw_init = True
        self._listed = frozenset(_names_of(message["tools"]))
        if self._holding:
            self._start_by = None
            self._silent_by = time.monotonic() + STEERED_SILENCE_S
        model = message.get("model")
        if isinstance(model, str) and model.strip():
            self._model = bounded_text(model, MAX_MODEL_CHARS)
        session = message.get("session_id")
        if isinstance(session, str) and _SESSION_ID.fullmatch(session):
            self._named = session
        return Step(session_id=self._new_session())

    def _new_session(self) -> str | None:
        """The session ``init`` named, the first time it differs from the stored one.

        A compaction's fork is named before its ``compact_boundary``, and a refused
        ``/compact`` forks too, so a compaction's is given only by its ``result``,
        once a ``compact_boundary`` came and nothing broke confinement: the chat
        never moves to a fork holding no summary.
        """
        if self._request.compact:
            return None
        return self._take_named()

    def _take_named(self) -> str | None:
        session = self._named
        if session is None or session == self._reported:
            return None
        self._reported = session
        return session

    def _web_denied(self, message: Mapping[str, Any]) -> bool:
        """Whether a ``permission_denied`` line is about one of this turn's web calls.

        Claude Code 2.1.337 writes one when the operator's own settings deny a
        WebFetch domain, and then the call's failed ``tool_result``.
        """
        return message.get("tool_name") in self._web and message.get("tool_use_id") in self._web_ids

    def _server_entry(self, bridge: BridgeMount) -> dict[str, Any]:
        entry = dict(bridge.mcp_server)
        if self._lookup:
            entry[ALWAYS_LOAD] = True
        return entry

    def _launch_check(self, tools: object, servers: object) -> Step | None:
        """The ``init`` report against the mount: a breach, a refusal, or None when it holds.

        A tool or server that is not the bridge's, or one of the turn's web
        tools, is a breach. The bridge not connected, or not offering exactly
        its tools, refuses the turn: the trader's question would otherwise be
        answered without the tools. A web tool missing refuses nothing.
        """
        if not isinstance(tools, list):
            return Step(violation=Violation("init_tools"))
        if not isinstance(servers, list):
            return Step(violation=Violation("init_mcp"))
        listed = _names_of(tools)
        names = [
            name
            for name in listed
            if name not in self._web
            and name not in self._lookup
            and name not in self._command_tools
        ]
        own = [name for name in names if not bridge_calls.is_bridge_call(name, self._bridge)]
        if own:
            return Step(violation=Violation("init_tools", tool_names(own)))
        bridge = self._bridge
        mounted = bridge.name if bridge is not None else None
        others = [name for name in _names_of(servers) if name != mounted]
        if others:
            return Step(violation=Violation("init_mcp", tool_names(others)))
        if bridge is None:
            return None
        status = next(
            (
                server.get("status")
                for server in servers
                if isinstance(server, dict) and server.get("name") == mounted
            ),
            None,
        )
        if status == CONNECTED and set(names) == set(bridge.allowed_tools):
            return None
        logger.warning(
            f"{self._spec.title} reported the bridge as {status!r} with {len(names)} of "
            f"{len(bridge.allowed_tools)} tools; the reply was stopped"
        )
        self._ended = self._explained = self._refused = True
        return Step(
            [
                Error(message=tools_missing(self._spec.title), kind=ErrorKind.INTERNAL),
                _incomplete(),
            ],
            finished=True,
            kill=True,
        )

    def _call_class(self, block: Mapping[str, Any]) -> bridge_calls.CallClass:
        """What a ``tool_use`` block is; a command asked to run in the background is
        one of the engine's own tools, so it breaks confinement at every level."""
        if block.get("type") != "tool_use":
            return bridge_calls.CallClass.OWN
        kind = bridge_calls.classify_call(
            block.get("name"),
            self._bridge,
            web=self._web,
            lookup=self._lookup,
            commands=self._command_tools,
            listed=self._listed,
            missing=self._missing,
        )
        if kind is bridge_calls.CallClass.COMMAND and claude_turn.runs_in_background(block):
            return bridge_calls.CallClass.OWN
        return kind

    def _is_allowed_block(self, block: Mapping[str, Any]) -> bool:
        return self._call_class(block) is not bridge_calls.CallClass.OWN

    def _stream_event(self, message: dict[str, Any]) -> Step:
        event = message.get("event")
        if not isinstance(event, dict):
            return Step()
        kind = event.get("type")
        if kind == "message_start":
            self._tool_blocks.clear()
            started = event.get("message")
            self._last_call = _counts(started.get("usage") if isinstance(started, dict) else None)
            return Step()
        if kind == "message_delta":
            self._last_call.update(_counts(event.get("usage")))
            return Step()
        if kind == "content_block_start":
            return self._block_start(event)
        delta = event.get("delta") if kind == "content_block_delta" else None
        if not isinstance(delta, dict):
            return Step()
        if delta.get("type") == "input_json_delta":
            if event.get("index") in self._tool_blocks:
                return Step()
            return Step(violation=Violation("tool_use"))
        return self._text_delta(delta)

    def _text_delta(self, delta: Mapping[str, Any]) -> Step:
        delta_kind = delta.get("type")
        if delta_kind == "text_delta":
            text = delta.get("text")
        elif delta_kind == "thinking_delta":
            text = delta.get("thinking")
        else:
            return Step()
        if not isinstance(text, str) or not text:
            return Step()
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        if delta_kind == "thinking_delta":
            return Step([Reasoning(delta=text)])
        self._streamed = True
        if self._first_token_at is None:
            self._first_token_at = time.monotonic()
        return Step([Token(delta=text)])

    def _block_start(self, event: Mapping[str, Any]) -> Step:
        block = event.get("content_block")
        block = block if isinstance(block, dict) else {}
        if not self._is_allowed_block(block):
            violation = block_violation([block])
            return Step(violation=violation) if violation is not None else Step()
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        index = event.get("index")
        if isinstance(index, int):
            self._tool_blocks.add(index)
        return Step()

    def _assistant(self, message: dict[str, Any]) -> Step:
        blocks = _blocks(message)
        violation = block_violation(
            [block for block in blocks if not self._is_allowed_block(block)]
        )
        if violation is not None:
            return Step(violation=violation)
        text = _text_of(blocks)
        if message.get("is_api_error_message") is True or isinstance(message.get("error"), str):
            if self._explained or not text.strip():
                return Step()
            self._explained = True
            if self._limited(message, text):
                return Step([self._limit_error()])
            if auth_failure(message, text):
                return Step([self._sign_in_error()])
            return Step([self._cli_error(text)])
        calls = [block for block in blocks if block.get("type") == "tool_use"]
        if not text and not calls:
            return Step()
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        frames: list[Frame] = []
        if text and self._streamed:
            self._streamed = False
        elif text:
            frames.append(Token(delta=text))
        for block in calls:
            call_id = block.get("id")
            if not isinstance(call_id, str) or not call_id or not self._same_tool(call_id, block):
                return Step(violation=Violation("tool_use", tool_names([block])))
            start = self._tool_start(call_id, block)
            if start is not None:
                frames.append(start)
        return Step(frames)

    def _same_tool(self, call_id: str, block: Mapping[str, Any]) -> bool:
        """Whether ``call_id`` is new, or names the tool it named before."""
        name = block.get("name")
        return self._call_names.setdefault(call_id, name) == name

    def _tool_start(self, call_id: str, block: Mapping[str, Any]) -> ToolStart | None:
        """``tool_start`` once per call id: a bridge call with its prefix stripped, a web
        call under its shown name with its query or address, a lookup call none."""
        bridge = self._bridge
        kind = self._call_class(block)
        if kind is bridge_calls.CallClass.OWN or call_id in self._call_ids:
            return None
        if kind is bridge_calls.CallClass.LOOKUP:
            self._lookup_ids.add(call_id)
            return None
        qualified = str(block.get("name"))
        given = block.get("input")
        if kind is bridge_calls.CallClass.COMMAND and self._commands is not None:
            self._call_ids.add(call_id)
            self._calls[call_id] = (claude_turn.SHOWN_COMMAND, time.monotonic())
            return self._commands.started(call_id, given)
        if kind is bridge_calls.CallClass.WEB:
            self._web_ids.add(call_id)
            name, field = WEB_CALLS.get(qualified, (bridge_calls.WEB_SEARCH, "query"))
            value = given.get(field) if isinstance(given, dict) else None
            args: object = {field: value} if isinstance(value, str) else {}
            if name == bridge_calls.WEB_FETCH and isinstance(value, str):
                self._web_pages[call_id] = value
        elif kind is bridge_calls.CallClass.UNKNOWN:
            args = given
            name = bounded_text(qualified, MAX_NAME_CHARS)
            self._unknown[call_id] = qualified
            self._not_offered.add(call_id)
        elif bridge is not None:
            args = given
            bare = bridge.bare_name(qualified)
            if bare is None:
                bare = bounded_text(qualified[len(f"mcp__{bridge.name}__") :], MAX_NAME_CHARS)
                self._not_offered.add(call_id)
            name = bare
            self._arguments[call_id] = given
        else:
            return None
        self._call_ids.add(call_id)
        self._calls[call_id] = (name, time.monotonic())
        return ToolStart(id=call_id, name=name, args=agent_stream._safe_args(args))

    def _tool_results(self, message: dict[str, Any]) -> Step:
        """``tool_end`` for each bridge call's result, then the charts and media that
        call made. A content entry that is not an object, or has no type, is a breach."""
        frames: list[Frame] = []
        for block in _blocks(message):
            kind = block.get("type")
            if not isinstance(kind, str):
                return Step(violation=Violation("content_block"))
            if kind != "tool_result":
                continue
            call_id = block.get("tool_use_id")
            if isinstance(call_id, str) and call_id in self._lookup_ids:
                self._looked_up.update(self._loaded_by(block.get("content")))
                continue
            call = self._calls.pop(call_id, None) if isinstance(call_id, str) else None
            if call is None or not isinstance(call_id, str):
                return Step(violation=Violation("tool_result"))
            name, started = call
            misnamed = call_id in self._unknown
            if misnamed:
                if not self._refused_as_missing(call_id, block):
                    return Step(violation=Violation("tool_use", tool_names([name])))
                self._unknown_refused.add(call_id)
            ok = block.get("is_error") is not True and call_id not in self._not_offered
            text = _result_text(block.get("content"))
            bridged = call_id in self._arguments
            arguments = self._arguments.pop(call_id, None)
            frames.append(
                ToolEnd(
                    id=call_id,
                    name=name,
                    ok=ok,
                    result=self._nothing_ran(call_id) if misnamed else redact(text),
                    duration=round(time.monotonic() - started, 3),
                    loaded=not ok
                    and call_id not in self._not_offered
                    and name not in self._looked_up
                    and is_details_answer(text),
                    misnamed=misnamed,
                    declined=not ok
                    and bridged
                    and self._bridge is not None
                    and self._bridge.take_declined(name, arguments),
                    raw=None if misnamed else text,
                )
            )
            if self._commands is not None and self._commands.owns(call_id):
                self._commands.finished(call_id, ok=ok)
                continue
            if call_id in self._web_ids:
                self._note_web(call_id, ok, block.get("content"))
            elif ok and self._bridge is not None:
                own = self._bridge.take_frames(name, arguments)
                frames.extend(for_call(own, call_id))
        return Step(frames)

    def _nothing_ran(self, call_id: str) -> str:
        """What a call the CLI refused as a tool it does not have shows as its result."""
        called = self._unknown[call_id]
        bridge, missing, title = self._bridge, self._missing, self._spec.title
        if bridge is None or missing is None or called not in bridge.tool_names:
            return f"Nothing ran: {title} has no tool named {called}."
        return f"Nothing ran: {title} calls this tool {missing.full_name(called, bridge.name)}."

    def _refused_as_missing(self, call_id: str, block: Mapping[str, Any]) -> bool:
        """Whether a result is the CLI's own refusal of a name it has no tool for, whole."""
        text = _sole_text(block.get("content"))
        return (
            block.get("is_error") is True
            and text is not None
            and self._missing is not None
            and self._missing.refused(text, self._unknown[call_id])
        )

    def _loaded_by(self, content: object) -> set[str]:
        """The bridge tools a lookup's result loaded, from its ``tool_reference`` blocks."""
        if self._bridge is None or not isinstance(content, list):
            return set()
        names = (
            self._bridge.bare_name(block["tool_name"])
            for block in content
            if isinstance(block, dict)
            and block.get("type") == "tool_reference"
            and isinstance(block.get("tool_name"), str)
        )
        return {name for name in names if name is not None}

    def _note_web(self, call_id: str, ok: bool, content: object) -> None:
        """Record the page a WebFetch opened, or the pages a WebSearch returned."""
        opened = self._web_pages.pop(call_id, None)
        if not ok or self._bridge is None:
            return
        self._bridge.note_web(
            [opened] if opened is not None else search_links(_result_text(content))
        )

    def _result(self, message: dict[str, Any]) -> Step:
        origin = message.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "task-notification":
            return Step(violation=Violation("task", ("task-notification",)))
        self._window = reported_window(message, self._model) or self._window
        if message.get("is_error") is True:
            self._ended = True
            return Step(self._error_end(message), finished=True)
        if not self._saw_init:
            self._ended = True
            return Step(violation=Violation("no_init"))
        if self._explained:
            self._ended = True
            return Step([Done(reason=DoneReason.INCOMPLETE)], finished=True)
        if self._steers or _count(message.get("queued_turn_count")) > 0:
            # Another turn of the same reply follows for a message sent mid-answer.
            self._held = _added(self._held, message.get("usage"))
            self._holding = True
            self._silent_by = None
            self._start_by = time.monotonic() + STEERED_START_GRACE_S
            return Step()
        self._ended = True
        fork = self._take_named() if self._request.compact and self._compacted else None
        return Step(self._closing(message.get("usage")), session_id=fork, finished=True)

    def _closing(self, usage: object) -> list[Frame]:
        """The reply's usage over every turn it took, then its end."""
        frames: list[Frame] = []
        total = self._usage(_added(self._held, usage))
        if total is not None:
            frames.append(total)
        if self._steers:
            self._steers.clear()
            frames.append(Notice(level=NoticeLevel.WARNING, message=NOT_TAKEN_IN))
        frames.append(Done(reason=DoneReason.STOP))
        return frames

    def _replayed(self, message: Mapping[str, Any]) -> Step:
        """A model call took in a stdin message: for one sent mid-answer, say so."""
        ident = message.get("uuid")
        text = self._steers.pop(ident, None) if isinstance(ident, str) else None
        if text is None:
            return Step()
        return Step([Steered(content=text)])

    def _error_end(self, message: Mapping[str, Any]) -> list[Frame]:
        done = Done(reason=DoneReason.INCOMPLETE)
        if self._explained:
            return [done]
        self._explained = True
        if self._resuming and not self._saw_init:
            return [Error(message=SESSION_GONE, kind=ErrorKind.PROVIDER), done]
        text = result_error(message)
        if self._limited(message, text):
            return [self._limit_error(), done]
        if _SIGNED_OUT.search(text) or _OAUTH_EXPIRED.search(text):
            return [self._sign_in_error(), done]
        return [self._cli_error(text), done]

    def _usage(self, raw: object) -> Usage | None:
        if not isinstance(raw, dict):
            return None
        prompt = _prompt_tokens(raw)
        output = _count(raw.get("output_tokens"))
        ttft = None
        if self._first_token_at is not None:
            ttft = round((self._first_token_at - self._launched_at) * 1000, 1)
        model = self._model or self._request.model
        last = self._last_call
        return Usage(
            input_tokens=prompt,
            output_tokens=output,
            total_tokens=prompt + output,
            cached_tokens=_count(raw.get("cache_read_input_tokens")),
            cost_usd=None,
            billing=BILLING_ENGINE,
            model=model,
            ttft_ms=ttft,
            context_tokens=_prompt_tokens(last) + _count(last.get("output_tokens")) or None,
            context_window=self._window or input_window(model),
        )

    def _sign_in_error(self) -> Error:
        title = self._spec.title
        command = self._request.sign_in_command or " ".join(
            (self._spec.cli_names[0], *self._spec.sign_in.terminal_args)
        )
        return Error(
            message=(
                f"{title} is not signed in on the machine running OpenAlgo. Run {command} in a "
                "terminal there, as Agent settings shows, then send your message again."
            ),
            kind=ErrorKind.SIGNED_OUT,
        )

    def _limited(self, message: Mapping[str, Any], text: str) -> bool:
        return (
            self._limit_resets is not None
            or message.get("api_error") == limits.CLAUDE_LIMIT_ERROR
            or bool(limits.USAGE_LIMIT.search(text))
        )

    def _limit_error(self) -> Error:
        return Error(
            message=limits.claude_sentence(self._spec.title, self._limit_resets),
            kind=ErrorKind.LIMIT,
        )

    def _cli_error(self, text: str) -> Error:
        """The trader's sentence for an error the provider reported; its redacted text goes to the log."""
        detail = str(redact(text))
        sentence = trader_message(ErrorKind.PROVIDER, (), detail) or ""
        logger.warning(
            f"{self._spec.title} answered with an error; shown to the trader as: {sentence} | "
            f"it said: {bounded_text(detail)}"
        )
        return Error(message=sentence, kind=ErrorKind.PROVIDER)
