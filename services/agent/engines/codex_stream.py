# Partly ported from OpenMausBot (server/drivers/codex.ts, server/drivers/codex-guest.ts, server/drivers/codex-tool-surface.ts, server/drivers/codex-background-text.ts, server/drivers/codex-mcp-names.ts, server/drivers/codex-mcp-mount.ts, server/drivers/codex-approval-config.ts, server/drivers/codex-mcp-startup.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Codex's app-server turn: the spawn line, the JSON-RPC exchange, and its events as frames.

The only tools the turn has are the OpenAlgo bridge's, and Codex's own that
reach nothing outside it. ``codex app-server`` starts with ``-c`` overrides
that switch off every feature giving the model a tool of its own or running a
command outside the tool surface (:data:`FEATURES_OFF`), Codex's subagent tools
(:data:`SUBAGENTS_OFF`) and questions for the trader (:data:`USER_INPUT_OFF`),
and ``notify``, set web search to ``live`` on a turn that has the web and to
``disabled`` on any other, name OpenAI's own provider (so a provider from the
operator's ``config.toml``, and any ``auth.command`` it would run, never
starts), and mount the bridge by name: its command and arguments, and the names
of the two variables Codex hands it from its own environment, never their
values.

Security invariant: every turn has no execution environment
(``environments: []`` on ``turn/start``, and on ``thread/start``). Codex's
current models carry ``apply_patch`` inside their code-mode ``exec`` tool
whatever the configuration says, and with an environment it reads the file it
would patch before it asks, telling the model whether the lines it names are
there: a read of any file on the machine. Without one it answers that no
environment is available, and reads nothing. The field holds for one turn
only: a turn that leaves it out gets the local environment back, even on a
thread started without one, and ``thread/resume`` reports the local
environment whatever the turns get (codex-cli 0.174.0).
``thread/compact/start`` takes only ``threadId``, experimental fields included
(codex-cli 0.174.0's protocol schema), so a compaction cannot be told to run
without one; a tool item in a compaction's turn is checked as in any other
turn, and without commands it trips the breach.

The exchange, one JSON message per line:

1. ``initialize``, then ``initialized``.
2. ``config/read``. Security invariant: only server names, ``enabled`` flags,
   feature flags, ``notify``'s length, ``web_search``, the provider and
   ``windows.sandbox`` are read from the answer (:class:`ConfigFacts`), and of
   its layers only their type, ``.codex`` folder, ``disabledReason``,
   ``windows.sandbox`` and one feature flag (:mod:`~services.agent.commands.codex_turn`);
   nothing else of it is kept or logged: it can hold a server's environment or
   headers. The turn is refused
   unless every feature in :data:`FEATURES_OFF` reads off, the subagent tools
   read off, web search reads as the turn set it, ``notify`` is empty, the provider is
   ``openai`` and the bridge is mounted as OpenAlgo mounted it. An MCP server, or a feature outside
   :data:`QUIET_FEATURES`, that the operator's own configuration switches on
   makes the run start Codex once more with it switched off, and one still on
   after that refuses the turn. Every turn reads the configuration afresh:
   Codex refuses to start when told to switch off a server it does not have
   (codex-cli 0.169.0 exits with "invalid transport"), so a name is never
   carried from one turn to the next.
3. ``thread/start`` (or ``thread/resume`` with the stored thread id) asking for
   the read-only sandbox, ``on-request`` approvals and the trader as reviewer
   (and, on ``thread/start``, no execution environment). The turn is refused
   unless the answer resolves to exactly that.
4. On a resumed thread whose instructions changed since OpenAlgo last gave
   them, ``thread/inject_items`` with the new ones as a developer message.
5. Once the bridge reports ``ready`` (Codex does not wait for MCP servers
   before it samples), ``turn/start``, again with no execution environment.

Requests Codex makes are answered by policy: command, file and permission
approvals and questions for the trader are declined, an elicitation from the
bridge is accepted (the bridge asks the trader itself), and anything else gets
``-32601``.

Security invariant, the tripwire: after the launch checks, only the trader's
message, text, reasoning, plans, compaction and bridge tool calls may appear,
and on a turn with the web its web searches. codex-cli 0.174.0 runs a
``webSearch`` (a search, or an ``openPage`` or ``findInPage`` of a page) on
OpenAI's servers; :data:`FEATURES_OFF` keeps ``standalone_web_search``, the
search Codex runs itself, off.
A command or a file change (with no environment none can even be asked for), a
command's output, a hook, an MCP call on another server, or any other item is
a :class:`~services.agent.engines.turn.Violation`.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.agent import stream as agent_stream
from services.agent.catalog import input_window
from services.agent.commands import codex_canary, codex_turn
from services.agent.commands.levels import CODEX_POLICIES
from services.agent.engines import bridge_calls, limits, procs
from services.agent.engines.bridge_tools import is_details_answer
from services.agent.engines.lines import decode_object
from services.agent.engines.spec import EngineSpec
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
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

#: Features switched off on every turn (codex-cli 0.169.0 ``codex features list``):
#: each gives the model a tool, starts an agent or runs a command. An older
#: Codex ignores a name it does not know.
FEATURES_OFF: tuple[str, ...] = (
    "shell_tool",
    "unified_exec",
    "shell_snapshot",
    "shell_snapshot_v2",
    "view_image",
    "image_generation",
    "browser_use",
    "browser_use_external",
    "browser_use_full_cdp_access",
    "computer_use",
    "in_app_browser",
    "in_app_local_automation",
    "apps",
    "enable_mcp_apps",
    "plugins",
    "remote_plugin",
    "recommended_plugins",
    "multi_agent",
    "agent_message_board",
    "agent_message_board_mcp",
    "send_message_to_user_async",
    "hooks",
    "memories",
    "goals",
    "skill_mcp_dependency_install",
    "skill_search",
    "tool_suggest",
    "sleep_tool",
    "daemon_auto_start",
    "workspace_dependencies",
    "code_mode",
    "code_mode_only",
    "request_permissions_tool",
    "standalone_web_search",
    "artifact",
    "network_proxy",
    "default_mode_request_user_input",
)
#: Features that may stay on: they add no tool and run nothing (codex-cli
#: 0.169.0). Any other feature the operator's configuration turns on is
#: switched off by a relaunch.
QUIET_FEATURES = frozenset(
    {
        "api_key_cyber_access_programs",
        "api_key_model_discovery",
        "auth_elicitation",
        "mentions_v2",
        "enable_request_compression",
        "fast_mode",
        "ultrafast_mode",
        "reasoning_effort_override",
        "unbounded_connection_retries",
        "system_proxy_fallback",
        "respect_system_proxy",
        "content_item_kinds",
        "compaction_image_budget",
        "unified_image_budget",
        "retain_client_tool_outputs",
        "secret_auth_storage",
        "credential_masking",
        "incremental_tools",
        "incremental_tools_legacy",
        "incremental_tools_legacy_gcp",
        "deferred_tool_world_state",
        "prediction_preserve_parent_tools",
        "untrusted_as_tool_output",
        "instant_interrupt",
        "interrupt_on_cancel",
        "mcp_oauth_refresh_coordination",
        "tool_call_mcp_elicitation",
        "cli_daybreak",
        "in_app_chat",
        "in_app_dictation",
        "in_app_updates",
        "in_app_voice",
        "bedrock_setup_wizard",
        "gateway_setup_wizard",
        "gcp_setup_wizard",
        "browser_annotation_api",
        "plugin_sharing",
        "code_mode_host",
        "code_mode_host_grpc",
        "code_mode_host_output_truncation",
        "code_mode_interrupt",
        "unified_exec_tty",
        "write_stdin_approval",
        "guardian_approval",
        "guardian_include_additional_context",
        "guardian_reuse_parent_compaction",
        "collaboration_modes",
        "item_ids",
        "sqlite",
        "steer",
        "realtime_conversation",
        "resize_all_images",
        "terminal_resize_reflow",
        "tool_search_always_defer_mcp_tools",
        "tui_app_server",
        "worktrees",
    }
)
#: Codex's subagent tools (``spawn_agent`` and the rest): the current models
#: offer them whatever ``multi_agent_v2`` says as a flag; the table's
#: ``disable_native_tools`` takes them away (codex-cli 0.174.0).
SUBAGENTS_OFF = "features.multi_agent_v2={ enabled = false, disable_native_tools = true }"
#: ``request_user_input`` and ``request_user_input_async`` (codex-cli 0.174.0).
#: ``config/read`` does not echo it; a Codex that ignores it reports them in
#: the safety Test, which then fails.
USER_INPUT_OFF = "tools.experimental_request_user_input.enabled=false"
PROVIDER = "openai"
#: The composer's efforts Codex takes as ``effort``. ``off`` sends none.
EFFORTS: Mapping[str, str] = {"low": "low", "medium": "medium", "high": "high"}
#: Seconds one request may wait for its answer (codex-process.ts:72-74).
RPC_TIMEOUT_S = 60.0
#: Seconds the start-up requests may take: Codex reads its configuration and
#: the stored thread.
START_TIMEOUT_S = 180.0
#: Seconds the bridge may take to report ``ready`` after the thread starts
#: (codex-rs ``DEFAULT_STARTUP_TIMEOUT``).
BRIDGE_START_S = 30.0
#: Events held for a turn whose ``turn/start`` answer has not arrived.
MAX_EARLY_EVENTS = 1024
MAX_ERROR_CHARS = 400
MAX_NAMES = 16
MAX_NAME_CHARS = 64
MAX_MODEL_CHARS = 128

READ_ONLY = "readOnly"
APPROVAL_POLICY = "on-request"
REVIEWER = "user"
#: ``approvalPolicy`` values a started thread may resolve to: it asks before
#: anything outside the sandbox.
ASKING_POLICIES = frozenset({"on-request", "untrusted"})
#: Item types a turn may carry besides bridge calls.
QUIET_ITEMS = frozenset({"userMessage", "agentMessage", "reasoning", "plan", "contextCompaction"})
#: The item a web search is, and the web tool it is a call of (``Confinement.web_tools``).
WEB_ITEM = "webSearch"
WEB_TOOL = "web_search"
#: ``webSearch`` actions that read one page rather than search, as codex-cli
#: 0.174.0 writes them; the snake case spellings are the Responses API's.
PAGE_ACTIONS = frozenset({"openPage", "findInPage", "open_page", "find_in_page"})
#: Results of one web search shown with its end, and the characters of each.
MAX_WEB_RESULTS = 10
MAX_SNIPPET_CHARS = 300
#: Notifications only something that ran sends.
RAN_EVENTS: Mapping[str, str] = {
    "item/commandExecution/outputDelta": "tool",
    "item/commandExecution/terminalInteraction": "tool",
    "item/fileChange/outputDelta": "files",
    "command/exec/outputDelta": "tool",
    "process/outputDelta": "tool",
    "process/exited": "tool",
    "hook/started": "hook",
    "hook/completed": "hook",
}
#: Requests answered with a decline, and the answer.
DECLINED: Mapping[str, Mapping[str, Any]] = {
    "item/commandExecution/requestApproval": {"decision": "decline"},
    "item/fileChange/requestApproval": {"decision": "decline"},
    "item/permissions/requestApproval": {"permissions": {}, "scope": "turn"},
    "item/tool/requestUserInput": {"answers": {}},
    "execCommandApproval": {"decision": "denied"},
    "applyPatchApproval": {"decision": "denied"},
}
ELICITATION = "mcpServer/elicitation/request"
METHOD_NOT_FOUND = -32601

SESSION_GONE = "Codex no longer has this conversation. Start a new conversation."
_SIMPLE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
_THREAD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_SIGNED_OUT = re.compile(
    r"\b401\b|unauthori[sz]ed|not (?:logged|signed) in|please (?:log|sign) in|"
    r"login required|authentication required|missing bearer",
    re.I,
)
#: The developer instructions each thread was last given, as a digest by thread
#: id. codex-cli 0.174.0 answers a resumed thread with the instructions of its
#: first turn and ignores the ones ``thread/resume`` carries, so a change reaches
#: it through ``thread/inject_items``. Kept in memory for the most recent
#: :data:`MAX_GIVEN` threads: a thread restarted or forgotten is given its
#: instructions once more.
_given: OrderedDict[str, str] = OrderedDict()
_given_lock = real_threading.Lock()
MAX_GIVEN = 1024
INSTRUCTIONS_REPLACED = (
    "The instructions below replace the developer instructions OpenAlgo gave you earlier "
    "in this conversation. Where the two differ, follow these."
)


def _given_digest(thread_id: str) -> str | None:
    with _given_lock:
        return _given.get(thread_id)


def _remember_given(thread_id: str, digest: str) -> None:
    with _given_lock:
        _given[thread_id] = digest
        _given.move_to_end(thread_id)
        while len(_given) > MAX_GIVEN:
            _given.popitem(last=False)


_THREAD_GONE = re.compile(
    r"not found|no (?:such )?(?:thread|rollout|conversation)|does not exist", re.I
)
#: Codex 0.169.0: "The 'gpt-x' model is not supported when using Codex with a
#: ChatGPT account."
_MODEL_REFUSED = re.compile(
    r"\bmodel\b.{0,120}\b(?:is not supported|not supported|does not exist|not found)|"
    r"unsupported model|unknown model",
    re.I,
)


def tools_missing(title: str) -> str:
    return (
        f"{title} could not reach OpenAlgo's tools, so OpenAlgo stopped the reply before "
        "it answered without them. Try again."
    )


def steer_refused(title: str) -> str:
    return (
        f"{title} did not take the message you sent mid-answer. It is sent once this answer ends."
    )


def not_confined(title: str) -> str:
    return (
        f"{title} did not switch its own tools off, so OpenAlgo did not send your message. "
        f"Check {title}'s configuration on the machine running OpenAlgo, then try again."
    )


def bounded_text(text: str, limit: int = MAX_ERROR_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def server_off_args(names: Iterable[str]) -> list[str]:
    """``-c`` overrides switching off MCP servers from the operator's configuration.

    Codex splits a ``-c`` key at every dot, so a name outside
    ``[A-Za-z0-9_-]`` goes in one inline table for the whole ``mcp_servers``
    table, which merges into the configured one and must precede the bridge's
    own overrides.
    """
    ordered = sorted(names)
    if any(not _SIMPLE_NAME.fullmatch(name) for name in ordered):
        tables = ", ".join(f"{json.dumps(name)} = {{ enabled = false }}" for name in ordered)
        return ["-c", f"mcp_servers={{ {tables} }}"] if ordered else []
    return [arg for name in ordered for arg in ("-c", f"mcp_servers.{name}.enabled=false")]


def launch_args(
    bridge_name: str | None,
    server: Mapping[str, Any] | None,
    *,
    call_timeout_s: float | None = None,
    servers_off: Iterable[str] = (),
    features_off: Iterable[str] = (),
    web: bool = False,
    shell: bool = False,
    windows_sandbox: str | None = None,
) -> list[str]:
    """The arguments after the program: ``app-server`` and its overrides.

    ``call_timeout_s`` is how long Codex waits on one bridge call, the spec's
    ``mcp_call_timeout``; None keeps Codex's own. ``web`` turns OpenAI's
    hosted web search on. ``shell`` keeps the shell tool on, for a turn whose bot
    runs commands, and reads no project instructions from the folders it runs in.
    ``windows_sandbox`` sets ``windows.sandbox`` (:func:`codex_turn.windows_sandbox`).
    """
    args = ["app-server"]
    for feature in (*FEATURES_OFF, *sorted(set(features_off) - set(FEATURES_OFF))):
        on = shell and feature == codex_turn.SHELL_FEATURE
        args += ["-c", f"features.{feature}={'true' if on else 'false'}"]
    if shell:
        args += codex_turn.SHELL_ARGS
    if windows_sandbox is not None:
        args += ["-c", f"{codex_turn.WINDOWS_SANDBOX}={json.dumps(windows_sandbox)}"]
    args += ["-c", SUBAGENTS_OFF, "-c", USER_INPUT_OFF]
    args += ["-c", f"web_search={json.dumps(web_search_mode(web))}", "-c", "notify=[]"]
    args += ["-c", f"model_provider={json.dumps(PROVIDER)}"]
    args += server_off_args(servers_off)
    if bridge_name is not None and server is not None:
        prefix = f"mcp_servers.{bridge_name}"
        args += [
            "-c",
            f"{prefix}.command={json.dumps(server['command'])}",
            "-c",
            f"{prefix}.args={json.dumps(list(server['args']))}",
            "-c",
            f"{prefix}.env_vars={json.dumps(sorted(server['env']))}",
            "-c",
            f'{prefix}.default_tools_approval_mode="approve"',
        ]
        if call_timeout_s is not None:
            args += ["-c", f"{prefix}.tool_timeout_sec={int(call_timeout_s)}"]
    return args


def web_search_mode(web: bool) -> str:
    """The ``web_search`` a turn sets: live with the web, disabled without it."""
    return "live" if web else "disabled"


@dataclass(frozen=True)
class ConfigFacts:
    """What OpenAlgo keeps from a ``config/read`` answer: names and flags only.

    Attributes:
        servers: Each MCP server's name, with whether it is enabled.
        bridge: The bridge's entry as Codex reads it: its command, arguments
            and variable names, or None when it is absent.
        features: Each feature set in the configuration, with its flag.
        subagents_off: ``multi_agent_v2`` reads as :data:`SUBAGENTS_OFF` set it.
        notify_empty: ``notify`` is absent or an empty list.
        web_search: ``web_search`` when it is a string.
        provider: ``model_provider`` when it is a string.
        windows_sandbox: ``windows.sandbox`` when it is a string.
    """

    servers: Mapping[str, bool]
    bridge: tuple[object, object, object] | None
    features: Mapping[str, bool]
    subagents_off: bool
    notify_empty: bool
    web_search: str | None
    provider: str | None
    windows_sandbox: str | None = None

    @classmethod
    def read(cls, config: object, bridge_name: str | None) -> ConfigFacts:
        config = config if isinstance(config, dict) else {}
        servers: dict[str, bool] = {}
        bridge = None
        raw_servers = config.get("mcp_servers")
        if isinstance(raw_servers, dict):
            for name, entry in raw_servers.items():
                if not isinstance(name, str):
                    continue
                table = entry if isinstance(entry, dict) else {}
                servers[name] = table.get("enabled", True) is not False
                if name == bridge_name:
                    bridge = (table.get("command"), table.get("args"), table.get("env_vars"))
        raw_features = config.get("features")
        features = (
            {name: value for name, value in raw_features.items() if isinstance(value, bool)}
            if isinstance(raw_features, dict)
            else {}
        )
        subagents = raw_features.get("multi_agent_v2") if isinstance(raw_features, dict) else None
        notify = config.get("notify")
        web_search = config.get("web_search")
        provider = config.get("model_provider")
        windows = config.get("windows")
        sandbox = windows.get("sandbox") if isinstance(windows, dict) else None
        return cls(
            servers=servers,
            bridge=bridge,
            features=features,
            subagents_off=isinstance(subagents, dict)
            and subagents.get("enabled") is False
            and subagents.get("disable_native_tools") is True,
            notify_empty=notify is None or (isinstance(notify, list) and not notify),
            web_search=web_search if isinstance(web_search, str) else None,
            provider=provider if isinstance(provider, str) else None,
            windows_sandbox=sandbox if isinstance(sandbox, str) else None,
        )

    def foreign_servers(self, bridge_name: str | None) -> list[str]:
        return sorted(name for name, on in self.servers.items() if on and name != bridge_name)

    def loud_features(self) -> list[str]:
        """Features switched on that are neither forced off nor quiet."""
        return sorted(
            name
            for name, on in self.features.items()
            if on and name not in QUIET_FEATURES and name not in FEATURES_OFF
        )

    def refusal(
        self,
        bridge_name: str | None,
        server: Mapping[str, Any] | None,
        *,
        web: bool = False,
        shell: bool = False,
    ) -> str | None:
        """Why the configuration cannot run a confined turn, as a log reason, or None."""
        kept = {codex_turn.SHELL_FEATURE} if shell else set()
        still_on = [
            name for name in FEATURES_OFF if self.features.get(name) is True and name not in kept
        ]
        if still_on:
            return f"features still on: {_names(still_on)}"
        if not self.subagents_off:
            return "subagent tools not switched off"
        if self.web_search != web_search_mode(web):
            return f"web search not {web_search_mode(web)}"
        if not self.notify_empty:
            return "notify is set"
        if self.provider != PROVIDER:
            return "another model provider"
        if bridge_name is None or server is None:
            return None
        if self.bridge is None or not self.servers.get(bridge_name, False):
            return "the bridge is not mounted"
        command, args, env_vars = self.bridge
        expected = (server["command"], list(server["args"]), sorted(server["env"]))
        found = (command, args, sorted(env_vars) if isinstance(env_vars, list) else env_vars)
        if found != expected:
            return "the bridge is mounted differently"
        return None


def _names(names: Iterable[object]) -> tuple[str, ...]:
    return tuple(bounded_text(str(name), MAX_NAME_CHARS) for name in list(names)[:MAX_NAMES])


def _context_of(params: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """What the newest model call held, and the model's window, from ``thread/tokenUsage/updated``.

    ``last`` is that call alone; its ``inputTokens`` count the cached input too.
    """
    usage = params.get("tokenUsage")
    if not isinstance(usage, dict):
        return None, None
    last = usage.get("last")
    held = None
    if isinstance(last, dict):
        held = _count(last.get("inputTokens")) + _count(last.get("outputTokens")) or None
    return held, _count(usage.get("modelContextWindow")) or None


def _count(value: object) -> int:
    return value if type(value) is int and value > 0 else 0


def _incomplete() -> Done:
    return Done(reason=DoneReason.INCOMPLETE)


def _read_only(sandbox: object) -> bool:
    return (
        isinstance(sandbox, dict)
        and sandbox.get("type") == READ_ONLY
        and sandbox.get("networkAccess") is not True
    )


def _tool_text(item: Mapping[str, Any]) -> str:
    error = item.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return str(error["message"])
    return _content_text(item)


def _content_text(item: Mapping[str, Any]) -> str:
    result = item.get("result")
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(part.get("text"))
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    )


def web_call(item: Mapping[str, Any]) -> tuple[str, dict[str, str]]:
    """A finished ``webSearch`` item as the call it is shown as: a search with its
    query, or a page read with its address."""
    action = item.get("action")
    action = action if isinstance(action, dict) else {}
    if action.get("type") in PAGE_ACTIONS:
        url = action.get("url")
        return bridge_calls.WEB_FETCH, ({"url": url} if isinstance(url, str) and url else {})
    queries = action.get("queries")
    candidates = [
        item.get("query"),
        action.get("query"),
        *(queries if isinstance(queries, list) else []),
    ]
    query = next((text for text in candidates if isinstance(text, str) and text.strip()), None)
    return bridge_calls.WEB_SEARCH, ({"query": query} if query else {})


def web_pages(item: Mapping[str, Any]) -> list[str]:
    """The pages a finished ``webSearch`` item returned or opened: each result's
    URL, and a page read's address."""
    action = item.get("action")
    opened = action.get("url") if isinstance(action, dict) else None
    results = item.get("results")
    found = [
        result.get("url")
        for result in (results if isinstance(results, list) else ())
        if isinstance(result, dict)
    ]
    return [url for url in (opened, *found) if isinstance(url, str) and url]


def _web_text(item: Mapping[str, Any]) -> str:
    """What a web search found: each result's page or domain, with its snippet."""
    error = item.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return str(error["message"])
    results = item.get("results")
    lines: list[str] = []
    for result in results[:MAX_WEB_RESULTS] if isinstance(results, list) else ():
        if not isinstance(result, dict):
            continue
        where = next(
            (
                str(result[key])
                for key in ("url", "domain")
                if isinstance(result.get(key), str) and result[key]
            ),
            "",
        )
        snippet = result.get("snippet")
        text = bounded_text(snippet, MAX_SNIPPET_CHARS) if isinstance(snippet, str) else ""
        if where or text:
            lines.append(f"{where}: {text}" if where and text else where or text)
    return "\n".join(lines)


def merge(steps: Iterable[Step]) -> Step:
    """Several steps as one, in order, up to the first that breaks confinement or finishes."""
    merged = Step()
    for step in steps:
        if step.violation is not None:
            return step
        merged.frames.extend(step.frames)
        merged.send.extend(step.send)
        merged.session_id = step.session_id or merged.session_id
        if step.finished:
            merged.finished, merged.kill = True, step.kill
            return merged
    return merged


class CodexStream:
    """One Codex turn over app-server JSON-RPC. Used only on the turn's ``-out`` thread."""

    def __init__(self, spec: EngineSpec, request: TurnRequest) -> None:
        self._spec = spec
        self._request = request
        self._bridge = request.bridge
        self._web = spec.confinement.web_tools if request.web else ()
        self._resuming = request.session_id is not None
        self._reported = request.session_id
        self._relaunched = False
        self._servers_off: list[str] = []
        self._features_off: list[str] = []
        #: ``windows.sandbox`` of the trader's own configuration, once read.
        self._trader_sandbox: str | None = None
        #: ``windows.sandbox`` the running Codex was started with.
        self._launched_sandbox: str | None = None
        #: The check of Codex's sandbox this turn runs or waits for, and what it proves.
        self._flight: codex_canary.Flight | None = None
        self._subject: codex_canary.Subject | None = None
        self._canary: codex_canary.Canary | None = None
        self._check_until: float | None = None
        self._cwd = ""
        self._codex_home = Path()
        #: A turn with commands: the folders whose project layers are still to be read.
        self._unread_folders: list[str] = []
        self._facts: ConfigFacts | None = None
        self._next_id = 1
        self._waiting: dict[int, tuple[str, float]] = {}
        self._started = False
        self._thread_id: str | None = None
        self._instructions = hashlib.sha256(request.system_prompt.encode("utf-8")).hexdigest()
        self._instructing = False
        self._turn_sent = False
        self._turn_id: str | None = None
        # Messages sent mid-answer, by the id of the ``turn/steer`` that carries
        # each. Kept out of the request deadlines: a slow answer leaves the
        # message's fate open rather than stopping the reply.
        self._steers: dict[int, str] = {}
        self._bridge_state: str | None = None
        self._bridge_until: float | None = None
        self._early: list[tuple[str, dict[str, Any]]] = []
        self._ended = False
        self._explained = False
        self._stopping = False
        self._warned_malformed = False
        self._model: str | None = None
        self._baseline = (0, 0, 0)
        self._usage: tuple[int, int, int] | None = None
        self._context: int | None = None
        self._window: int | None = None
        self._launched_at = time.monotonic()
        self._first_token_at: float | None = None
        self._streamed_items: set[str] = set()
        #: The message items of the answer streaming now, which starts again
        #: when a message sent mid-answer is taken in.
        self._answer_items: set[str] = set()
        #: Bridge calls started and not answered yet: item id to bare name and start.
        self._calls: dict[str, tuple[str, float]] = {}
        #: Bridge calls not answered yet: item id to the arguments sent.
        self._arguments: dict[str, object] = {}
        self._not_offered: set[str] = set()
        #: Web searches started and not finished: item id to start. A search
        #: is shown once it ends, when its query is known.
        self._searches: dict[str, float] = {}
        commands = request.commands if request.bridge is not None else None
        self._commands = codex_turn.CodexCommands(commands) if commands is not None else None
        self._policy = CODEX_POLICIES[commands.grant.level] if commands is not None else None

    def launch(
        self,
        _run_folder: Path,
        env: MutableMapping[str, str],
        _cancelled: Callable[[], bool] = never,
    ) -> list[str]:
        self._cwd = codex_turn.long_path(str(procs.conversation_dir(self._request.conversation_id)))
        self._codex_home = codex_turn.codex_home(env)
        self._next_id = 1
        self._waiting.clear()
        self._launched_at = time.monotonic()
        bridge = self._bridge
        server = bridge.mcp_server if bridge is not None else None
        if server is not None:
            env.update(server["env"])
        self._launched_sandbox = self._windows_sandbox()
        return launch_args(
            bridge.name if bridge is not None else None,
            server,
            call_timeout_s=self._spec.mcp_call_timeout,
            servers_off=self._servers_off,
            features_off=self._features_off,
            web=bool(self._web),
            shell=self._commands is not None,
            windows_sandbox=self._launched_sandbox,
        )

    def _windows_sandbox(self) -> str | None:
        return codex_turn.windows_sandbox(self._policy, self._trader_sandbox)

    def opening(self) -> list[bytes]:
        return [
            self._ask(
                "initialize",
                {
                    "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
                    "capabilities": {"experimentalApi": True},
                },
                START_TIMEOUT_S,
            )
        ]

    def on_line(self, line: bytes) -> Step:
        if self._ended:
            return Step()
        message = decode_object(line)
        if message is None:
            if not self._warned_malformed:
                self._warned_malformed = True
                logger.warning(f"{self._spec.title} wrote a line that is not a JSON object")
            return Step()
        method = message.get("method")
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        if isinstance(method, str):
            if "id" in message:
                return self._answer(message["id"], method, params)
            return self._event(method, params)
        return self._reply(message)

    def on_stderr(self, _line: bytes) -> Step:
        return Step()

    def secrets(self) -> tuple[bytes, ...]:
        return ()

    def on_tick(self, now: float) -> Step:
        if self._ended:
            return Step()
        answers = self._command_answers()
        if answers:
            return Step(send=answers)
        if self._check_until is not None and self._canary is None and self._flight is not None:
            result = codex_canary.outcome(self._flight)
            if result is not None:
                return self._sandbox_result(result)
            if now >= self._check_until:
                return self._sandbox_result(codex_canary.NOT_RUN)
            return Step()
        late = next(
            (
                (request_id, method)
                for request_id, (method, deadline) in self._waiting.items()
                if now >= deadline
            ),
            None,
        )
        if late is not None and late[1] == "command/exec":
            del self._waiting[late[0]]
            logger.warning(f"{self._spec.title} did not answer OpenAlgo's check of its sandbox")
            return self._check_unanswered()
        if late is not None:
            logger.warning(
                f"{self._spec.title} did not answer {late[1]} in time; the reply was stopped"
            )
            return self._refuse(
                f"{self._spec.title} did not answer in time, so OpenAlgo stopped the reply. "
                "Try again.",
                ErrorKind.INTERNAL,
            )
        if self._bridge_until is not None and now >= self._bridge_until:
            logger.warning(f"{self._spec.title} did not start the bridge in time")
            return self._refuse(tools_missing(self._spec.title), ErrorKind.INTERNAL)
        return Step()

    def interrupt(self) -> list[bytes]:
        if self._ended or self._thread_id is None or self._turn_id is None:
            return []
        self._stopping = True
        return [
            self._line(
                {
                    "jsonrpc": "2.0",
                    "id": self._take_id(),
                    "method": "turn/interrupt",
                    "params": {"threadId": self._thread_id, "turnId": self._turn_id},
                }
            )
        ]

    steers_images = False
    interrupt_grace_s = INTERRUPT_GRACE_S

    def steer(self, text: str, now: float, images: Sequence[TurnImage] = ()) -> list[bytes] | None:
        if (
            images
            or self._ended
            or self._stopping
            or self._thread_id is None
            or self._turn_id is None
        ):
            return None
        request_id = self._take_id()
        self._steers[request_id] = text
        params = {
            "threadId": self._thread_id,
            "input": [{"type": "text", "text": text}],
            "expectedTurnId": self._turn_id,
        }
        return [
            self._line(
                {"jsonrpc": "2.0", "id": request_id, "method": "turn/steer", "params": params}
            )
        ]

    def unfinished(self) -> Violation | None:
        return None

    def settle(self, _launched: Launched, _breached: bool) -> str | None:
        return None

    def close(self) -> None:
        if self._canary is not None:
            self._settle(codex_canary.judge_unanswered(self._canary))
            self._canary = None

    def on_exit(self, returncode: int | None) -> list[Frame]:
        if self._ended:
            return []
        self._ended = True
        frames: list[Frame] = []
        if not self._explained:
            code = f" (exit code {returncode})" if returncode is not None else ""
            title = self._spec.title
            sentence = (
                f"{title} stopped before it finished the reply{code}. Try again."
                if self._started
                else f"{title} did not start{code}. Check that {self._spec.cli_names[0]} "
                "starts in a terminal on the machine running OpenAlgo, then try again."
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

    def _thread_as_asked(self, result: Mapping[str, Any]) -> bool:
        if self._policy is not None:
            return codex_turn.thread_as_asked(self._policy, result)
        return (
            _read_only(result.get("sandbox"))
            and result.get("approvalPolicy") in ASKING_POLICIES
            and result.get("approvalsReviewer", REVIEWER) == REVIEWER
        )

    def _decided(self, request_id: object, decision: str) -> bytes:
        return self._line({"jsonrpc": "2.0", "id": request_id, "result": {"decision": decision}})

    def _command_asked(self, request_id: object, params: Mapping[str, Any]) -> Step:
        if self._commands is None:
            return Step(send=[self._decided(request_id, "decline")])
        decision = self._commands.asked(request_id, params)
        return Step() if decision is None else Step(send=[self._decided(request_id, decision)])

    def _command_answers(self) -> list[bytes]:
        if self._commands is None:
            return []
        return [self._decided(*answered) for answered in self._commands.answers()]

    def _answer(self, request_id: object, method: str, params: Mapping[str, Any]) -> Step:
        """A request Codex made, answered by policy."""
        if method == codex_turn.COMMAND_APPROVAL and self._commands is not None:
            return self._command_asked(request_id, params)
        if method in DECLINED:
            logger.info(f"{self._spec.title} asked for {method}; declined")
            result: Mapping[str, Any] = DECLINED[method]
        elif method == ELICITATION:
            bridge = self._bridge
            ours = bridge is not None and params.get("serverName") == bridge.name
            result = {"action": "accept", "content": {}} if ours else {"action": "decline"}
        else:
            logger.info(
                f"{self._spec.title} asked for {bounded_text(method, MAX_NAME_CHARS)}; refused"
            )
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
        return Step(send=[self._line({"jsonrpc": "2.0", "id": request_id, "result": result})])

    def _reply(self, message: Mapping[str, Any]) -> Step:
        request_id = message.get("id")
        if type(request_id) is int and request_id in self._steers:
            return self._steer_answered(self._steers.pop(request_id), message)
        entry = self._waiting.pop(request_id, None) if type(request_id) is int else None
        if entry is None:
            return Step()
        method = entry[0]
        if "error" in message:
            return self._failed(method, message.get("error"))
        result = message.get("result")
        result = result if isinstance(result, dict) else {}
        if method == "initialize":
            self._started = True
            self._facts = None
            self._unread_folders = self._layer_folders()
            return Step(
                send=[
                    self._line({"jsonrpc": "2.0", "method": "initialized"}),
                    self._ask("config/read", self._config_query(), START_TIMEOUT_S),
                ]
            )
        if method == "config/read":
            facts = ConfigFacts.read(result.get("config"), self._bridge_name)
            if self._commands is None:
                return self._configured(facts)
            return self._commands_config(facts, result.get("layers"))
        if method == "command/exec":
            return self._checked()
        if method in ("thread/start", "thread/resume"):
            return self._thread_ready(result)
        if method == "thread/inject_items":
            return self._instructed()
        if method == "turn/start":
            return self._turn_started(result)
        return Step()

    def _steer_answered(self, text: str, message: Mapping[str, Any]) -> Step:
        if "error" in message:
            logger.info(f"{self._spec.title} did not take a message sent mid-answer")
            return Step(
                [Notice(level=NoticeLevel.WARNING, message=steer_refused(self._spec.title))]
            )
        self._answer_items = set()
        return Step([Steered(content=text)])

    def _layer_folders(self) -> list[str]:
        """The folders a turn with commands runs Codex in: the work folder, then the chat's."""
        if self._commands is None:
            return []
        folder = codex_turn.long_path(self._commands.commands.grant.folder)
        return list(dict.fromkeys([folder, self._cwd]))

    def _config_query(self) -> dict[str, Any]:
        """``config/read`` for the folder the turn works in; a turn with commands asks for the
        layers of each folder it runs Codex in, to see whether Codex loads a project's
        settings there."""
        if not self._unread_folders:
            return {"cwd": self._cwd, "includeLayers": False}
        return {"cwd": self._unread_folders.pop(0), "includeLayers": True}

    def _commands_config(self, facts: ConfigFacts, layers: object) -> Step:
        """A turn with commands starts only while no exec-policy rule of Codex's home allows a
        command and no folder it runs in loads a project's settings."""
        title = self._spec.title
        allowing = codex_turn.allowing_rules(self._codex_home)
        if allowing is not None:
            logger.warning(f"{title} has exec-policy allow rules in {allowing}")
            return self._refuse(codex_turn.rules_allow(title, allowing))
        found = codex_turn.trusted_project(layers)
        if found is not None:
            logger.warning(f"{title} loads the project settings in {found}")
            return self._refuse(codex_turn.project_trusted(title, found))
        if self._facts is None:
            self._facts = facts
            self._trader_sandbox = codex_turn.trader_windows_sandbox(layers)
        if self._unread_folders:
            return Step(send=[self._ask("config/read", self._config_query(), START_TIMEOUT_S)])
        return self._configured(self._facts)

    @property
    def _bridge_name(self) -> str | None:
        return self._bridge.name if self._bridge is not None else None

    def _configured(self, facts: ConfigFacts) -> Step:
        title = self._spec.title
        server = self._bridge.mcp_server if self._bridge is not None else None
        reason = facts.refusal(
            self._bridge_name, server, web=bool(self._web), shell=self._commands is not None
        )
        if reason is not None:
            logger.warning(f"{title}'s configuration refused the reply: {reason}")
            return self._refuse(not_confined(title))
        servers, features = facts.foreign_servers(self._bridge_name), facts.loud_features()
        if any(not _SIMPLE_NAME.fullmatch(name) for name in features):
            logger.warning(f"{title} switches on features OpenAlgo cannot name: {_names(features)}")
            return self._refuse(not_confined(title))
        sandbox = self._windows_sandbox()
        if servers or features or sandbox != self._launched_sandbox:
            if self._relaunched:
                logger.warning(
                    f"{title} kept servers {_names(servers)} and features {_names(features)} on "
                    f"after they were switched off, Windows sandbox {sandbox}; the reply was "
                    "stopped"
                )
                if not servers and not features:
                    return self._refuse(codex_turn.sandbox_off(title))
                return self._refuse(not_confined(title))
            logger.info(
                f"{title} starts again with servers {_names(servers)} and features "
                f"{_names(features)} of its own configuration off, Windows sandbox {sandbox}"
            )
            self._servers_off, self._features_off = servers, features
            self._relaunched = True
            return Step(relaunch=True)
        if sandbox is not None and facts.windows_sandbox != sandbox:
            read = bounded_text(str(facts.windows_sandbox), MAX_NAME_CHARS)
            logger.warning(
                f"{title} reads its Windows sandbox as {read} after it was set to {sandbox}; "
                "the reply was stopped"
            )
            return self._refuse(codex_turn.sandbox_off(title))
        subject = self._sandbox_subject(sandbox)
        if subject is None:
            return self._open_thread()
        if self._flight is not None:
            return self._sandbox_result(codex_canary.outcome(self._flight) or codex_canary.NOT_RUN)
        found = codex_canary.proof_for(self._spec.kind, subject)
        if found is not None:
            return self._sandbox_result(found)
        return self._check_sandbox(subject)

    def _sandbox_subject(self, sandbox: str | None) -> codex_canary.Subject | None:
        """What this turn's check of Codex's sandbox proves; None for a turn that runs none."""
        commands, policy = self._commands, self._policy
        fingerprint = commands.commands.sandbox_fingerprint if commands is not None else None
        if policy is None or fingerprint is None:
            return None
        return codex_canary.Subject(fingerprint, sandbox, codex_canary.policy_key(policy))

    def _check_sandbox(self, subject: codex_canary.Subject) -> Step:
        """Run OpenAlgo's check of Codex's sandbox (:mod:`codex_canary`), or wait for the
        one another turn runs on the same subject."""
        policy = self._policy
        if policy is None:
            return self._open_thread()
        self._subject = subject
        self._flight, runs = codex_canary.begin(self._spec.kind, subject)
        if not runs:
            self._check_until = time.monotonic() + codex_canary.WAIT_S
            return Step()
        try:
            self._canary = codex_canary.prepare()
        except OSError:
            logger.exception(f"Could not prepare the check of {self._spec.title}'s sandbox")
            return self._checked()
        params = codex_canary.request(self._canary, policy)
        return Step(send=[self._ask("command/exec", params, codex_canary.EXEC_WAIT_S)])

    def _checked(self) -> Step:
        """The end of this turn's own check: its result saved and given to waiting turns."""
        result = codex_canary.NOT_RUN
        if self._canary is not None:
            result = codex_canary.judge(self._canary)
            self._canary = None
        self._settle(result)
        return self._sandbox_result(result)

    def _check_unanswered(self) -> Step:
        result = codex_canary.NOT_RUN
        if self._canary is not None:
            result = codex_canary.judge_unanswered(self._canary)
            self._canary = None
        self._settle(result)
        return self._sandbox_result(result)

    def _settle(self, result: str) -> None:
        flight, subject = self._flight, self._subject
        if flight is not None and subject is not None:
            codex_canary.settle(self._spec.kind, subject, flight, result)

    def _sandbox_result(self, result: str) -> Step:
        title = self._spec.title
        self._check_until = None
        if result == codex_canary.HELD:
            return self._open_thread()
        if result == codex_canary.ESCAPED:
            logger.warning(
                f"{title}'s sandbox let OpenAlgo's check command write outside its folder"
            )
            return self._refuse(codex_turn.sandbox_escaped(title))
        if codex_turn.ON_WINDOWS:
            logger.warning(f"OpenAlgo could not check {title}'s sandbox; the reply was stopped")
            return self._refuse(codex_turn.sandbox_unproved(title))
        logger.warning(
            f"OpenAlgo could not check {title}'s sandbox; the reply goes on under its other checks"
        )
        return self._open_thread()

    def _open_thread(self) -> Step:
        policy = self._policy
        params: dict[str, Any] = {
            "cwd": self._cwd,
            "developerInstructions": self._request.system_prompt,
            "approvalPolicy": policy.approval_policy if policy else APPROVAL_POLICY,
            "approvalsReviewer": policy.reviewer if policy else REVIEWER,
            "sandbox": policy.sandbox if policy else "read-only",
        }
        if self._request.model:
            params["model"] = self._request.model
        if self._request.session_id is not None:
            params["threadId"] = self._request.session_id
            return Step(send=[self._ask("thread/resume", params, START_TIMEOUT_S)])
        params["ephemeral"] = False
        if policy is None:
            params["environments"] = []
        return Step(send=[self._ask("thread/start", params, START_TIMEOUT_S)])

    def _thread_ready(self, result: Mapping[str, Any]) -> Step:
        title = self._spec.title
        if not self._thread_as_asked(result):
            logger.warning(f"{title} did not start the thread with the sandbox and approvals asked")
            if self._policy is not None and self._policy.sandboxed:
                return self._refuse(codex_turn.sandbox_off(title))
            return self._refuse(not_confined(title))
        thread = result.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str) or not _THREAD_ID.fullmatch(thread_id):
            logger.warning(f"{title} started a thread without a usable id")
            return self._refuse(
                f"{title}'s reply failed in OpenAlgo. Try again.", ErrorKind.INTERNAL
            )
        self._thread_id = thread_id
        model = result.get("model")
        if isinstance(model, str) and model.strip():
            self._model = bounded_text(model, MAX_MODEL_CHARS)
        step = Step()
        if thread_id != self._reported:
            self._reported = thread_id
            step.session_id = thread_id
        if self._request.compact:
            return merge([step, self._start_when_ready()])
        if self._resuming and _given_digest(thread_id) != self._instructions:
            self._instructing = True
            return merge([step, self._instruct(thread_id)])
        _remember_given(thread_id, self._instructions)
        return merge([step, self._start_when_ready()])

    def _instruct(self, thread_id: str) -> Step:
        """Give a resumed thread this turn's instructions, before its turn starts."""
        text = f"{INSTRUCTIONS_REPLACED}\n\n{self._request.system_prompt}"
        params = {
            "threadId": thread_id,
            "items": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_text", "text": text}],
                }
            ],
        }
        return Step(send=[self._ask("thread/inject_items", params, RPC_TIMEOUT_S)])

    def _instructed(self) -> Step:
        self._instructing = False
        if self._thread_id is not None:
            _remember_given(self._thread_id, self._instructions)
        return self._start_when_ready()

    def _start_when_ready(self) -> Step:
        if self._thread_id is None or self._turn_sent or self._instructing:
            return Step()
        if self._bridge is not None and self._bridge_state != "ready":
            if self._bridge_state in ("failed", "cancelled"):
                return self._bridge_down()
            if self._bridge_until is None:
                self._bridge_until = time.monotonic() + BRIDGE_START_S
            return Step()
        self._bridge_until = None
        self._turn_sent = True
        if self._request.compact:
            return Step(
                send=[
                    self._ask("thread/compact/start", {"threadId": self._thread_id}, RPC_TIMEOUT_S)
                ]
            )
        params: dict[str, Any] = {
            "threadId": self._thread_id,
            "input": [
                {"type": "text", "text": self._request.message, "text_elements": []},
                *(
                    {"type": "image", "url": f"data:{image.mime};base64,{image.data}"}
                    for image in self._request.images
                ),
            ],
            "approvalPolicy": APPROVAL_POLICY,
            "approvalsReviewer": REVIEWER,
            "sandboxPolicy": {"type": READ_ONLY},
            "environments": [],
        }
        if self._policy is not None and self._commands is not None:
            del params["environments"]
            params |= codex_turn.turn_settings(self._policy, self._commands.commands.grant.folder)
        effort = EFFORTS.get(self._request.effort or "")
        if effort:
            params["effort"] = effort
        return Step(send=[self._ask("turn/start", params, RPC_TIMEOUT_S)])

    def _bridge_down(self) -> Step:
        logger.warning(f"{self._spec.title} reported the bridge as {self._bridge_state!r}")
        return self._refuse(tools_missing(self._spec.title), ErrorKind.INTERNAL)

    def _turn_started(self, result: Mapping[str, Any]) -> Step:
        turn = result.get("turn")
        turn_id = turn.get("id") if isinstance(turn, dict) else None
        if not isinstance(turn_id, str) or not turn_id:
            logger.warning(f"{self._spec.title} started a turn without an id")
            return self._refuse(
                f"{self._spec.title}'s reply failed in OpenAlgo. Try again.", ErrorKind.INTERNAL
            )
        self._turn_id = turn_id
        early, self._early = self._early, []
        return merge(self._event(method, params) for method, params in early)

    def _failed(self, method: str, error: object) -> Step:
        """A request Codex answered with an error."""
        title = self._spec.title
        message = error.get("message") if isinstance(error, dict) else None
        text = message if isinstance(message, str) else ""
        if method == "config/read":
            logger.warning(f"{title} could not read its configuration")
            return self._refuse(
                f"{title} could not read its configuration. Check config.toml in {title}'s "
                "folder on the machine running OpenAlgo, then try again."
            )
        if method == "thread/resume" and _THREAD_GONE.search(text):
            return self._refuse(SESSION_GONE, ErrorKind.PROVIDER)
        if method == "command/exec":
            logger.warning(f"{title} did not run OpenAlgo's check of its sandbox: {text[:200]}")
            return self._checked()
        if method == "thread/inject_items":
            logger.warning(f"{title} refused the updated instructions: {text[:200]}")
            return self._refuse(
                f"{title} could not take OpenAlgo's updated instructions for this conversation. "
                f"Update {title}, or start a new conversation."
            )
        self._ended = self._explained = True
        return Step([self._error_frame(text, None), _incomplete()], finished=True, kill=True)

    def _event(self, method: str, params: dict[str, Any]) -> Step:
        """One notification: the bridge's start, the tripwire, or this turn's events."""
        if method == "mcpServer/startupStatus/updated":
            return self._server_status(params)
        if self._commands is not None and method in (
            codex_turn.COMMAND_OUTPUT,
            codex_turn.FILE_OUTPUT,
        ):
            shown = method == codex_turn.COMMAND_OUTPUT
            return Step(self._commands.output(params) if shown else [])
        ran = RAN_EVENTS.get(method)
        if ran is not None:
            return Step(violation=Violation(ran, (method,)))
        if method == "error" and "threadId" not in params and "turnId" not in params:
            return self._error_event(params)
        if self._thread_id is None or params.get("threadId") != self._thread_id:
            return self._other_thread(method, params)
        if method == "thread/tokenUsage/updated" and self._turn_id is None:
            self._baseline = self._totals(params) or self._baseline
            return Step()
        if self._turn_id is None:
            if not self._turn_sent:
                return Step()
            if self._request.compact and method == "turn/started":
                # thread/compact/start answers {} (codex-cli 0.174.0): the turn it
                # runs is named only here.
                started = self._turn_started(params)
                if self._turn_id is None:
                    return started
                return merge([started, self._turn_event(method, params)])
            if len(self._early) >= MAX_EARLY_EVENTS:
                logger.warning(f"{self._spec.title} sent too many events before its turn started")
                return self._refuse(
                    f"{self._spec.title}'s reply failed in OpenAlgo. Try again.", ErrorKind.INTERNAL
                )
            self._early.append((method, params))
            return Step()
        turn = params.get("turn")
        turn_id = (
            (turn.get("id") if isinstance(turn, dict) else None)
            if method in ("turn/started", "turn/completed")
            else params.get("turnId")
        )
        if turn_id != self._turn_id:
            return Step()
        return self._turn_event(method, params)

    def _other_thread(self, method: str, params: Mapping[str, Any]) -> Step:
        """An event for a thread that is not this turn's: only an item that does nothing passes."""
        if method not in ("item/started", "item/completed"):
            return Step()
        item = params.get("item")
        kind = item.get("type") if isinstance(item, dict) else None
        if kind in QUIET_ITEMS:
            return Step()
        return Step(violation=Violation("subagent", _names([kind])))

    def _server_status(self, params: Mapping[str, Any]) -> Step:
        if self._bridge is None or params.get("name") != self._bridge.name:
            return Step()
        status = params.get("status")
        self._bridge_state = status if isinstance(status, str) else None
        if self._turn_sent:
            return Step()
        if self._bridge_state in ("failed", "cancelled"):
            return self._bridge_down()
        return self._start_when_ready()

    def _turn_event(self, method: str, params: dict[str, Any]) -> Step:
        if method == "item/agentMessage/delta":
            return self._token(params.get("delta"), params.get("itemId"))
        if method in ("item/reasoning/textDelta", "item/reasoning/summaryTextDelta"):
            delta = params.get("delta")
            return Step([Reasoning(delta=delta)]) if isinstance(delta, str) and delta else Step()
        if method == "item/started":
            return self._item_started(params.get("item"))
        if method == "item/completed":
            return self._item_completed(params.get("item"))
        if method == "thread/tokenUsage/updated":
            self._usage = self._totals(params) or self._usage
            context, window = _context_of(params)
            self._context = context or self._context
            self._window = window or self._window
            return Step()
        if method == "error":
            return self._error_event(params)
        if method == "turn/completed":
            turn = params.get("turn")
            return self._completed(turn if isinstance(turn, dict) else {})
        return Step()

    def _token(self, delta: object, item_id: object) -> Step:
        """Codex's messages are separate items; each after an answer's first starts a paragraph."""
        if not isinstance(delta, str) or not delta:
            return Step()
        if isinstance(item_id, str) and item_id not in self._streamed_items:
            if self._answer_items:
                delta = "\n\n" + delta
            self._streamed_items.add(item_id)
            self._answer_items.add(item_id)
        if self._first_token_at is None:
            self._first_token_at = time.monotonic()
        return Step([Token(delta=delta)])

    def _item_started(self, item: object) -> Step:
        if not isinstance(item, dict):
            return Step(violation=Violation("tool"))
        kind = item.get("type")
        if kind in QUIET_ITEMS:
            return Step()
        if kind == WEB_ITEM:
            return self._search_started(item)
        if self._commands is not None and kind in codex_turn.COMMAND_ITEMS:
            started = self._commands.started(item)
            return (
                Step(violation=Violation("tool", _names([kind])))
                if started is None
                else Step(started)
            )
        if kind != "mcpToolCall":
            return Step(violation=Violation("tool", _names([kind])))
        return self._call_started(item)

    def _is_web(self) -> bool:
        kind = bridge_calls.classify_call(WEB_TOOL, self._bridge, web=self._web)
        return kind is bridge_calls.CallClass.WEB

    def _search_started(self, item: Mapping[str, Any]) -> Step:
        call_id = item.get("id")
        if not self._is_web() or not isinstance(call_id, str) or not call_id:
            return Step(violation=Violation("tool", _names([WEB_ITEM])))
        self._searches.setdefault(call_id, time.monotonic())
        return Step()

    def _search_completed(self, item: Mapping[str, Any]) -> Step:
        started = self._search_started(item)
        if started.violation is not None:
            return started
        call_id = str(item.get("id"))
        began = self._searches.pop(call_id)
        name, args = web_call(item)
        ok = not isinstance(item.get("error"), dict)
        if ok and self._bridge is not None:
            self._bridge.note_web(web_pages(item))
        return Step(
            [
                ToolStart(id=call_id, name=name, args=agent_stream._safe_args(args)),
                ToolEnd(
                    id=call_id,
                    name=name,
                    ok=ok,
                    result=redact(_web_text(item)),
                    duration=round(time.monotonic() - began, 3),
                ),
            ]
        )

    def _call_started(self, item: Mapping[str, Any]) -> Step:
        bridge = self._bridge
        call_id, server, tool = item.get("id"), item.get("server"), item.get("tool")
        qualified = f"mcp__{server}__{tool}"
        kind = bridge_calls.classify_call(qualified, bridge)
        if kind is bridge_calls.CallClass.OWN or bridge is None or server != bridge.name:
            return Step(violation=Violation("mcp", _names([server, tool])))
        if not isinstance(call_id, str) or not call_id:
            return Step(violation=Violation("tool", _names([tool])))
        if call_id in self._calls:
            return Step()
        name = bridge.bare_name(qualified)
        if name is None:
            name = bounded_text(str(tool), MAX_NAME_CHARS)
            self._not_offered.add(call_id)
        self._calls[call_id] = (name, time.monotonic())
        self._arguments[call_id] = item.get("arguments")
        return Step(
            [ToolStart(id=call_id, name=name, args=agent_stream._safe_args(item.get("arguments")))]
        )

    def _item_completed(self, item: object) -> Step:
        if not isinstance(item, dict):
            return Step(violation=Violation("tool"))
        kind = item.get("type")
        if kind == "agentMessage":
            text, item_id = item.get("text"), item.get("id")
            if item_id in self._streamed_items or not isinstance(text, str) or not text:
                return Step()
            return self._token(text, item_id)
        if kind == "contextCompaction":
            return Step([Compaction(by=COMPACTED_BY_ENGINE)])
        if kind in QUIET_ITEMS:
            return Step()
        if kind == WEB_ITEM:
            return self._search_completed(item)
        if self._commands is not None and kind in codex_turn.COMMAND_ITEMS:
            ended = self._commands.completed(item)
            return (
                Step(violation=Violation("tool", _names([kind]))) if ended is None else Step(ended)
            )
        if kind != "mcpToolCall":
            return Step(violation=Violation("tool", _names([kind])))
        call_id = item.get("id")
        call = self._calls.pop(call_id, None) if isinstance(call_id, str) else None
        if call is None or not isinstance(call_id, str):
            started = self._call_started(item)
            if started.violation is not None:
                return started
            call = self._calls.pop(str(call_id))
            frames: list[Frame] = list(started.frames)
        else:
            frames = []
        name, began = call
        ok = (
            item.get("status") == "completed"
            and not isinstance(item.get("error"), dict)
            and call_id not in self._not_offered
        )
        content = _content_text(item)
        loaded = not ok and call_id not in self._not_offered and is_details_answer(content)
        bridged = str(call_id) in self._arguments
        arguments = self._arguments.pop(str(call_id), None)
        said = content if loaded else _tool_text(item)
        frames.append(
            ToolEnd(
                id=str(call_id),
                name=name,
                ok=ok,
                result=redact(said),
                duration=round(time.monotonic() - began, 3),
                loaded=loaded,
                declined=not ok
                and bridged
                and self._bridge is not None
                and self._bridge.take_declined(name, arguments),
                raw=said,
            )
        )
        if ok and self._bridge is not None:
            own = self._bridge.take_frames(name, arguments)
            frames.extend(for_call(own, str(call_id)))
        return Step(frames)

    @staticmethod
    def _totals(params: Mapping[str, Any]) -> tuple[int, int, int] | None:
        usage = params.get("tokenUsage")
        total = usage.get("total") if isinstance(usage, dict) else None
        if not isinstance(total, dict):
            return None
        return (
            _count(total.get("inputTokens")),
            _count(total.get("outputTokens")),
            _count(total.get("cachedInputTokens")),
        )

    def _error_event(self, params: Mapping[str, Any]) -> Step:
        if params.get("willRetry") is True:
            return Step()
        error = params.get("error")
        error = error if isinstance(error, dict) else {"message": params.get("message")}
        message = error.get("message")
        if self._explained or not isinstance(message, str) or not message.strip():
            return Step()
        self._explained = True
        return Step([self._error_frame(message, error.get("codexErrorInfo"))])

    def _completed(self, turn: Mapping[str, Any]) -> Step:
        self._ended = True
        status = turn.get("status")
        if status == "interrupted" or self._stopping:
            return Step([Done(reason=DoneReason.CANCELLED)], finished=True)
        frames: list[Frame] = []
        if status == "completed" and not self._explained:
            usage = self._usage_frame()
            if usage is not None:
                frames.append(usage)
            frames.append(Done(reason=DoneReason.STOP))
            return Step(frames, finished=True)
        error = turn.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        if not self._explained:
            self._explained = True
            info = error.get("codexErrorInfo") if isinstance(error, dict) else None
            frames.append(self._error_frame(message if isinstance(message, str) else "", info))
        frames.append(_incomplete())
        return Step(frames, finished=True)

    def _usage_frame(self) -> Usage | None:
        if self._usage is None:
            return None
        prompt, output, cached = (
            max(0, now - before) for now, before in zip(self._usage, self._baseline, strict=True)
        )
        ttft = None
        if self._first_token_at is not None:
            ttft = round((self._first_token_at - self._launched_at) * 1000, 1)
        model = self._model or self._request.model
        return Usage(
            input_tokens=prompt,
            output_tokens=output,
            total_tokens=prompt + output,
            cached_tokens=cached,
            cost_usd=None,
            billing=BILLING_ENGINE,
            model=model,
            ttft_ms=ttft,
            context_tokens=self._context,
            context_window=self._window or input_window(model),
        )

    def _error_frame(self, text: str, info: object) -> Error:
        title = self._spec.title
        if info == limits.CODEX_LIMIT_INFO or limits.USAGE_LIMIT.search(text):
            return Error(message=limits.codex_sentence(title, text), kind=ErrorKind.LIMIT)
        if info == "unauthorized" or _SIGNED_OUT.search(text):
            return Error(
                message=(
                    f"{title} is not signed in on the machine running OpenAlgo. Sign in to "
                    f"{title} in Agent settings, then send your message again."
                ),
                kind=ErrorKind.SIGNED_OUT,
            )
        if not text.strip():
            return Error(
                message=f"{title} stopped before it finished the reply. Try again.",
                kind=ErrorKind.PROVIDER,
            )
        detail = str(redact(text))
        sentence = (
            self._model_refused(detail) or trader_message(ErrorKind.PROVIDER, (), detail) or ""
        )
        logger.warning(
            f"{title} answered with an error; shown to the trader as: {sentence} | "
            f"it said: {bounded_text(detail)}"
        )
        return Error(message=sentence, kind=ErrorKind.PROVIDER)

    def _model_refused(self, text: str) -> str | None:
        if not _MODEL_REFUSED.search(text):
            return None
        title, model = self._spec.title, self._request.model
        if model:
            return (
                f"{title} does not offer {bounded_text(model, MAX_MODEL_CHARS)} for its signed-in "
                f"account. Add another {title} model in Agent settings, and choose it."
            )
        return (
            f"The model {title}'s own configuration chooses is not offered for its signed-in "
            f"account. Add one of {title}'s models in Agent settings, and choose it, or "
            f"change the model in {title}'s configuration."
        )
