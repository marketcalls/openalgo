# Partly ported from OpenMausBot (server/drivers/claude.ts, server/drivers/claude-auth-recovery.ts, server/drivers/claude-background.ts, server/drivers/retry.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Claude Code's stream-json turn: the spawn line, the run files, and stdout as frames.

The turn has no tools at all. ``--tools ""`` turns the built-in tools off,
``--strict-mcp-config`` with an empty ``mcp.json`` loads no MCP server, and
``disableAllHooks`` in ``settings.json`` keeps the operator's hooks, which are
shell commands, from running. Three things the CLI does with the trader's text
outside its tool system are off too: ``--disable-slash-commands`` (a message
starting with ``/`` would run a command or skill from ``~/.claude``, a project
or a plugin), ``disableSkillShellExecution`` (such a file's inline shell), and
``CLAUDE_CODE_DISABLE_FILE_MENTIONS`` in the spec's environment (an ``@path``
would be read into the prompt). ``CLAUDE_CODE_DISABLE_AUTO_MEMORY`` keeps the
CLI from reading or writing its memory files around the turn.

Security invariant: the ``init`` line must list no tool and no MCP server, and
after it only text and thinking content blocks may appear. Any other block,
and any hook, background task or agent, slash command, MCP, tool, permission,
file or memory event, is a :class:`~services.agent.engines.turn.Violation`.
``--include-hook-events`` makes every hook that runs show on stdout.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from services.agent.engines import procs
from services.agent.engines.lines import decode_object
from services.agent.engines.spec import EngineSpec
from services.agent.engines.turn import Step, TurnRequest, Violation
from services.agent.error_messages import trader_message
from services.agent.frames import (
    BILLING_ENGINE,
    Done,
    DoneReason,
    Error,
    ErrorKind,
    Frame,
    Reasoning,
    Token,
    Usage,
)
from services.agent.safety.audit import redact
from utils import runtime
from utils.logging import get_logger

logger = get_logger(__name__)

_os = runtime.original("os")

MCP_FILE = "mcp.json"
SETTINGS_FILE = "settings.json"
SYSTEM_FILE = "system.md"

#: The composer's efforts Claude Code takes as ``--effort``. ``off`` sends none.
EFFORTS: Mapping[str, str] = {"low": "low", "medium": "medium", "high": "high"}

#: The only content blocks a turn with no tools may carry.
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


def settings_for(spec: EngineSpec, env: Mapping[str, str]) -> dict[str, Any]:
    """``settings.json``: hooks off, and the operator's personal instructions left out."""
    folders = [procs.user_home(env) / ".claude"]
    config_dir = env.get(spec.home_env) if spec.home_env else None
    if config_dir:
        folders.append(Path(config_dir))
    excludes: list[str] = []
    for folder in folders:
        for pattern in (str(folder / "CLAUDE.md"), str(folder / "rules" / "**")):
            if pattern not in excludes:
                excludes.append(pattern)
    return {
        "disableAllHooks": True,
        "disableSkillShellExecution": True,
        "claudeMdExcludes": excludes,
    }


def turn_args(request: TurnRequest, run_folder: Path, *, session_id: str) -> list[str]:
    """Every argument after the program, for one turn with no tools."""
    args = [
        "-p",
        "--output-format",
        "stream-json",
        "--input-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--permission-mode",
        "default",
        "--tools",
        "",
        "--disable-slash-commands",
        "--include-hook-events",
        "--strict-mcp-config",
        "--mcp-config",
        str(run_folder / MCP_FILE),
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
        args += ["--resume", request.session_id]
    else:
        args += ["--session-id", session_id]
    return args


def user_message(text: str) -> bytes:
    """One NDJSON user message for ``--input-format stream-json``."""
    message = {"type": "user", "message": {"role": "user", "content": text}}
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("ascii")


def write_private(path: Path, text: str) -> None:
    """Create ``path`` 0600 with ``text``; an existing file or link is refused."""
    flags = (
        _os.O_WRONLY
        | _os.O_CREAT
        | _os.O_EXCL
        | getattr(_os, "O_NOFOLLOW", 0)
        | getattr(_os, "O_BINARY", 0)
    )
    fd = _os.open(path, flags, 0o600)
    with open(fd, "wb") as handle:
        handle.write(text.encode("utf-8"))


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


class ClaudeStream:
    """One Claude Code turn over stream-json. Used only on the turn's ``-out`` thread."""

    def __init__(self, spec: EngineSpec, request: TurnRequest) -> None:
        self._spec = spec
        self._request = request
        self._resuming = request.session_id is not None
        self._session_id = request.session_id or str(uuid.uuid4())
        self._reported = request.session_id
        self._saw_init = False
        self._explained = False
        self._ended = False
        self._streamed = False
        self._warned_malformed = False
        self._model: str | None = None
        self._launched_at = time.monotonic()
        self._first_token_at: float | None = None

    def launch(self, run_folder: Path, env: Mapping[str, str]) -> list[str]:
        write_private(run_folder / MCP_FILE, json.dumps({"mcpServers": {}}))
        write_private(run_folder / SETTINGS_FILE, json.dumps(settings_for(self._spec, env)))
        write_private(run_folder / SYSTEM_FILE, self._request.system_prompt)
        self._launched_at = time.monotonic()
        return turn_args(self._request, run_folder, session_id=self._session_id)

    def opening(self) -> list[bytes]:
        return [user_message(self._request.message)]

    def on_line(self, line: bytes) -> Step:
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
        if was_explained:
            step.frames = [frame for frame in step.frames if isinstance(frame, Done)]
        return step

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
            return Step(violation=Violation("subagent"))
        kind = message.get("type")
        if kind in TOOL_LINES:
            return Step(violation=Violation(str(kind)))
        if kind == "system":
            return self._system(message)
        if kind == "stream_event":
            return self._stream_event(message)
        if kind == "assistant":
            return self._assistant(message)
        if kind == "user":
            results = [block for block in _blocks(message) if block.get("type") == "tool_result"]
            return Step(violation=Violation("tool_result")) if results else Step()
        if kind == "result":
            return self._result(message)
        return Step()

    def _system(self, message: dict[str, Any]) -> Step:
        subtype = message.get("subtype")
        reason = unconfined_reason(message)
        if reason is not None:
            return Step(
                violation=Violation(reason, tool_names([subtype, message.get("hook_name")]))
            )
        if subtype != "init":
            return Step()
        tools, servers = message.get("tools"), message.get("mcp_servers")
        if not isinstance(tools, list) or tools:
            return Step(violation=Violation("init_tools", tool_names(tools)))
        if not isinstance(servers, list) or servers:
            return Step(violation=Violation("init_mcp", tool_names(servers)))
        self._saw_init = True
        model = message.get("model")
        if isinstance(model, str) and model.strip():
            self._model = bounded_text(model, MAX_MODEL_CHARS)
        session = message.get("session_id")
        if (
            isinstance(session, str)
            and _SESSION_ID.fullmatch(session)
            and session != self._reported
        ):
            self._reported = session
            return Step(session_id=session)
        return Step()

    def _stream_event(self, message: dict[str, Any]) -> Step:
        event = message.get("event")
        if not isinstance(event, dict):
            return Step()
        if event.get("type") == "content_block_start":
            block = event.get("content_block")
            violation = block_violation([block if isinstance(block, dict) else {}])
            return Step(violation=violation) if violation is not None else Step()
        delta = event.get("delta") if event.get("type") == "content_block_delta" else None
        if not isinstance(delta, dict):
            return Step()
        kind = delta.get("type")
        if kind == "input_json_delta":
            return Step(violation=Violation("tool_use"))
        if kind == "text_delta":
            text = delta.get("text")
        elif kind == "thinking_delta":
            text = delta.get("thinking")
        else:
            return Step()
        if not isinstance(text, str) or not text:
            return Step()
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        if kind == "thinking_delta":
            return Step([Reasoning(delta=text)])
        self._streamed = True
        if self._first_token_at is None:
            self._first_token_at = time.monotonic()
        return Step([Token(delta=text)])

    def _assistant(self, message: dict[str, Any]) -> Step:
        blocks = _blocks(message)
        violation = block_violation(blocks)
        if violation is not None:
            return Step(violation=violation)
        text = _text_of(blocks)
        if message.get("is_api_error_message") is True or isinstance(message.get("error"), str):
            if self._explained or not text.strip():
                return Step()
            self._explained = True
            if auth_failure(message, text):
                return Step([self._sign_in_error()])
            return Step([self._cli_error(text)])
        if not text:
            return Step()
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        if self._streamed:
            self._streamed = False
            return Step()
        return Step([Token(delta=text)])

    def _result(self, message: dict[str, Any]) -> Step:
        origin = message.get("origin")
        if isinstance(origin, dict) and origin.get("kind") == "task-notification":
            return Step(violation=Violation("task", ("task-notification",)))
        self._ended = True
        if message.get("is_error") is True:
            return Step(self._error_end(message), finished=True)
        if not self._saw_init:
            return Step(violation=Violation("no_init"))
        if self._explained:
            return Step([Done(reason=DoneReason.INCOMPLETE)], finished=True)
        frames: list[Frame] = []
        usage = self._usage(message.get("usage"))
        if usage is not None:
            frames.append(usage)
        frames.append(Done(reason=DoneReason.STOP))
        return Step(frames, finished=True)

    def _error_end(self, message: Mapping[str, Any]) -> list[Frame]:
        done = Done(reason=DoneReason.INCOMPLETE)
        if self._explained:
            return [done]
        self._explained = True
        if self._resuming and not self._saw_init:
            return [Error(message=SESSION_GONE, kind=ErrorKind.PROVIDER), done]
        text = result_error(message)
        if _SIGNED_OUT.search(text) or _OAUTH_EXPIRED.search(text):
            return [self._sign_in_error(), done]
        return [self._cli_error(text), done]

    def _usage(self, raw: object) -> Usage | None:
        if not isinstance(raw, dict):
            return None
        prompt = (
            _count(raw.get("input_tokens"))
            + _count(raw.get("cache_read_input_tokens"))
            + _count(raw.get("cache_creation_input_tokens"))
        )
        output = _count(raw.get("output_tokens"))
        ttft = None
        if self._first_token_at is not None:
            ttft = round((self._first_token_at - self._launched_at) * 1000, 1)
        return Usage(
            input_tokens=prompt,
            output_tokens=output,
            total_tokens=prompt + output,
            cached_tokens=_count(raw.get("cache_read_input_tokens")),
            cost_usd=None,
            billing=BILLING_ENGINE,
            model=self._model or self._request.model,
            ttft_ms=ttft,
        )

    def _sign_in_error(self) -> Error:
        title = self._spec.title
        command = self._request.sign_in_command or " ".join(
            (self._spec.cli_names[0], *self._spec.sign_in.terminal_args)
        )
        return Error(
            message=(
                f"{title} is not signed in on the machine running OpenAlgo. Run {command} in a "
                "terminal there, as the Engines panel shows, then send your message again."
            ),
            kind=ErrorKind.CONFIG,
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
