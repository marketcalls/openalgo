"""An offline stand-in for the ``cursor_sdk`` package, for OpenAlgo's Grok Build SDK adapter.

Stdlib only, never a network call and never a credential. It has the names
the adapter uses, with the shapes of cursor-sdk 1.6.1, and plays what the
knobs in ``$HOME/.oa-fake/grok_build.json`` ask:

- ``turn``: ``answer`` (default) streams a reply; ``thinking`` adds a thought
  first; ``bridge`` reports one MCP call of the session's server, ``tool`` by
  name, as the model's ``CallDynamicTool`` arrives, and with ``reach`` false
  ends it refused without reaching the bridge; ``builtin`` reports a
  ``shell`` call; ``ask`` asks the approval handler about each request in
  ``asks`` (``kind``, ``server``, ``tool``, ``args``; ``@bridge`` names the
  session's server) and records its decisions; ``plan`` and ``auth`` fail the
  send as Grok Build does for a Free plan and a refused key; ``ended_plan``
  ends the run with ``plan_required``; ``expired`` ends it ``expired``;
  ``hang`` waits until the run is cancelled.
- ``gone``: ``AsyncAgent.resume`` answers that the agent does not exist.
- ``send_wait``: seconds ``send`` takes, after recording ``sending``.
- ``cancel_fails``: ``AsyncRun.cancel`` raises an untyped error naming an account.
- ``launch``: ``oserror`` makes ``AsyncClient.launch_bridge`` raise the
  ``OSError`` the sync bridge raises on Windows (WinError 10038), with a
  message naming an account; ``orphan`` also starts a process that leaves its
  parent, tries a session of its own and writes its pid to ``orphan.pid``.

Only the async API is offered, as the adapter must use it on every platform:
cursor-sdk 1.6.1's sync bridge cannot start on Windows. ``launch_bridge``
starts a sleeping child in the bridge's place, which ``aclose`` stops; the
child reports whether its stdin or stdout is a pipe it inherited.

A run first initializes each HTTP MCP server the agent was given and lists its
tools, as the SDK does when a run starts. As cursor-sdk 1.6.1's local runs do,
its stream carries no ``system`` message, and ``wait`` drains the stream.

Every call appends one JSON line to ``$HOME/.oa-fake/grok_build-calls.jsonl``:
the operation, the options' shape, the environment's variable names and the
sha256 of the key it was given, never the key.
"""

from __future__ import annotations

import asyncio as aio
import base64
import hashlib
import inspect
import json
import os
import re
import subprocess
import sys
import urllib.request
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from cursor_sdk import errors

__version__ = "1.6.1"

CLI = "grok_build"


def _home() -> str:
    """The test's home: OpenAlgo gives the adapter a home of its own, and the
    operator's data folder, ``<home>/.local/share``, as ``XDG_DATA_HOME``."""
    data = os.environ.get("XDG_DATA_HOME") or ""
    if os.path.normcase(data).endswith(os.path.normcase(os.path.join(".local", "share"))):
        return os.path.dirname(os.path.dirname(data))
    return os.environ.get("HOME") or os.environ.get("USERPROFILE") or ""


def knobs() -> dict[str, Any]:
    try:
        with open(os.path.join(_home(), ".oa-fake", f"{CLI}.json"), encoding="utf-8") as handle:
            loaded = json.load(handle)
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def record(entry: dict[str, Any]) -> None:
    folder = os.path.join(_home(), ".oa-fake")
    os.makedirs(folder, exist_ok=True)
    entry = {**entry, "env": sorted(os.environ), "pid": os.getpid()}
    with open(os.path.join(folder, f"{CLI}-calls.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def _digest(key: object) -> str | None:
    return hashlib.sha256(key.encode("utf-8")).hexdigest() if isinstance(key, str) else None


@dataclass(frozen=True)
class HttpMcpServerConfig:
    url: str
    type: str = "http"
    headers: dict[str, str] | None = None


@dataclass(frozen=True)
class SandboxOptions:
    enabled: bool | None = None


@dataclass(frozen=True)
class LocalAgentOptions:
    cwd: str | None = None
    setting_sources: Any = None
    sandbox_options: Any = None
    auto_review: bool | None = None
    on_tool_approval: Any = None


def _approval_mode(local: Any) -> str:
    """The approval mode cursor-sdk 1.6.1 picks for a local agent (``dist/esm/679.js``):
    ``<home>/.cursor/sandbox.json`` applies unless sandboxing is switched off, and a
    sandbox policy or auto review leaves ask-every-time."""
    if getattr(local, "on_tool_approval", None) is None:
        return "none"
    sandbox = getattr(local, "sandbox_options", None)
    policy = None
    if getattr(sandbox, "enabled", None) is not False:
        try:
            path = os.path.join(os.path.expanduser("~"), ".cursor", "sandbox.json")
            with open(path, encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, ValueError):
            loaded = None
        if isinstance(loaded, dict) and loaded.get("type") not in (None, "insecure_none"):
            policy = loaded
        elif getattr(sandbox, "enabled", None) is True:
            policy = {"type": "workspace_readwrite"}
    if policy is not None or getattr(local, "auto_review", None) is True:
        return "sandboxed"
    return "ask-every-time"


@dataclass(frozen=True)
class AgentOptions:
    model: Any = None
    api_key: Any = None
    name: str | None = None
    local: Any = None
    mcp_servers: Any = None
    tools: Any = None
    disallowed_tools: Any = None


@dataclass(frozen=True)
class SendOptions:
    model: Any = None
    on_delta: Any = None


@dataclass(frozen=True)
class SDKImage:
    data: str | None = None
    mime_type: str | None = None

    @classmethod
    def from_data(cls, data: Any, mime_type: str) -> SDKImage:
        encoded = base64.b64encode(data).decode("ascii") if isinstance(data, bytes) else data
        return cls(data=encoded, mime_type=mime_type)


@dataclass(frozen=True)
class ToolApproved:
    pass


@dataclass(frozen=True)
class ToolRejected:
    reason: str
    interrupt: bool = False


@dataclass(frozen=True)
class McpToolApprovalRequest:
    kind: str
    server_name: str
    tool_name: str
    args: dict[str, Any] = field(default_factory=dict)
    tool_call_id: str | None = None


@dataclass(frozen=True)
class ShellToolApprovalRequest:
    kind: str
    command: str


@dataclass(frozen=True)
class WriteToolApprovalRequest:
    kind: str
    path: str


@dataclass(frozen=True)
class _Update:
    type: str
    text: str = ""
    call_id: str = ""
    tool_call: dict[str, Any] = field(default_factory=dict)
    step_id: int = 0


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class RunResult:
    id: str
    agent_id: str
    status: str
    usage: TokenUsage | None = None
    error_code: str | None = None


def _mcp(server: HttpMcpServerConfig, method: str, params: dict[str, Any] | None = None) -> Any:
    """One JSON-RPC request to an HTTP MCP server, as the SDK's MCP client sends it."""
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if not method.startswith("notifications/"):
        message["id"] = uuid.uuid4().hex[:8]
    if params is not None:
        message["params"] = params
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **(server.headers or {}),
    }
    sent = urllib.request.Request(
        server.url, data=json.dumps(message).encode("utf-8"), headers=headers, method="POST"
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(sent, timeout=30) as answer:
        body = answer.read()
    return json.loads(body) if body else None


def _open_mcp(server: HttpMcpServerConfig) -> list[str]:
    """Initialize and list the tools, as the SDK does when a run starts."""
    _mcp(
        server,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "fake", "version": "1"},
        },
    )
    _mcp(server, "notifications/initialized")
    listed = _mcp(server, "tools/list")
    return [tool["name"] for tool in listed["result"]["tools"]]


def _options_shape(options: AgentOptions) -> dict[str, Any]:
    local = options.local
    return {
        "model": options.model,
        "name": options.name,
        "tools": list(options.tools) if options.tools is not None else None,
        "disallowed_tools": list(options.disallowed_tools or []),
        "mcp": {
            name: {"url": server.url, "headers": sorted((server.headers or {}).keys())}
            for name, server in (options.mcp_servers or {}).items()
        },
        "cwd": getattr(local, "cwd", None),
        "setting_sources": getattr(local, "setting_sources", "unset"),
        "approval": getattr(local, "on_tool_approval", None) is not None,
        "sandbox_enabled": getattr(getattr(local, "sandbox_options", None), "enabled", "unset"),
        "auto_review": getattr(local, "auto_review", "unset"),
        "approval_mode": _approval_mode(local),
        "key_sha256": _digest(options.api_key),
    }


LEAKED_ACCOUNT = "trader@example.com"
ORPHAN = """
import os, sys, time
if os.fork():
    os._exit(0)
try:
    os.setsid()
except OSError:
    pass
with open(sys.argv[1], "w") as out:
    out.write(str(os.getpid()))
time.sleep(300)
"""

#: The bridge's stand-in. Started, as cursor-sdk starts its bridge, with stdin
#: unset, and here stdout too, so it reports whether it was handed a pipe of
#: the adapter's.
BRIDGE_CHILD = """
import json, os, stat, sys, time
def pipe(fd):
    try:
        return stat.S_ISFIFO(os.fstat(fd).st_mode)
    except OSError:
        return None
with open(sys.argv[1] + ".tmp", "w", encoding="utf-8") as handle:
    json.dump({"stdin_pipe": pipe(0), "stdout_pipe": pipe(1)}, handle)
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
time.sleep(600)
"""


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


class AsyncRun:
    def __init__(self, agent: AsyncAgent, options: SendOptions | None) -> None:
        self.agent = agent
        self.id = f"run-{uuid.uuid4().hex[:8]}"
        self.knobs = knobs()
        self.on_delta = getattr(options, "on_delta", None)
        self.cancelled = aio.Event()
        self.status = "running"
        self.played = False

    async def _delta(self, update: _Update) -> None:
        if self.on_delta is not None:
            await _maybe_await(self.on_delta(update))

    async def stream(self) -> AsyncIterator[Any]:
        if not self.played:
            self.played = True
            await self._play()
        events: tuple[Any, ...] = ()
        for event in events:
            yield event

    async def _play(self) -> None:
        turn = self.knobs.get("turn", "answer")
        servers = self.agent.options.mcp_servers or {}
        if turn != "no_list":
            for server in servers.values():
                await aio.to_thread(_open_mcp, server)
        if turn == "thinking":
            await self._delta(_Update("thinking-delta", text="Thinking it through."))
        play = {"bridge": self._bridge_call, "builtin": self._builtin_call, "ask": self._asks}
        if turn in play:
            await play[turn]()
        if turn == "leak":
            sys.stderr.write(f"debug: api key {self.agent.options.api_key}\n")
            sys.stderr.flush()
        if turn == "updates":
            for update in self.knobs.get("updates", []):
                await self._delta(_Update(**update))
            return
        if turn == "hang":
            record({"op": "hanging"})
            try:
                await aio.wait_for(self.cancelled.wait(), 60)
            except TimeoutError:
                pass
        for word in ("Hello from ", "fake Grok Build."):
            if self.cancelled.is_set():
                break
            await self._delta(_Update("text-delta", text=word))

    async def _bridge_call(self) -> None:
        steps = self.knobs.get("calls") or [
            {
                "tool": self.knobs.get("tool", "get_quote"),
                "args": self.knobs.get("args", {"symbol": "NIFTY", "exchange": "NSE"}),
                **({"sent": self.knobs["sent"]} if "sent" in self.knobs else {}),
            }
        ]
        count = 0
        for step in steps:
            parts = 1
            while parts:
                count += 1
                text = await self._one_call(f"call-{count}", step)
                if self.knobs.get("reach") is False:
                    return
                found = re.match(r"\[Part (\d+) of (\d+) ", text)
                parts = int(found.group(2)) - int(found.group(1)) if found else 0

    async def _one_call(self, call_id: str, step: dict[str, Any]) -> str:
        """One MCP call as the SDK makes it: announced on the stream, then sent to
        the bridge (with ``sent`` standing for arguments the SDK changed)."""
        bridge, server = next(iter((self.agent.options.mcp_servers or {}).items()))
        tool, arguments = step["tool"], step.get("args", {})
        call: dict[str, Any] = {
            "type": "mcp",
            "args": {"providerIdentifier": bridge, "toolName": tool, "args": arguments},
        }
        if self.knobs.get("unnamed"):
            del call["args"]["args"]
        await self._delta(_Update("tool-call-started", call_id=call_id, tool_call=call))
        if self.knobs.get("reach") is False:
            call["result"] = {"status": "error", "error": {"message": "rejected"}}
            await self._delta(_Update("tool-call-completed", call_id=call_id, tool_call=call))
            return ""
        sent = step.get("sent", arguments)
        answer = await aio.to_thread(_mcp, server, "tools/call", {"name": tool, "arguments": sent})
        outcome = answer.get("result") or {}
        texts = [
            {"text": {"text": item.get("text", "")}}
            for item in outcome.get("content", [])
            if item.get("type") == "text"
        ]
        if "error" in answer:
            texts = [{"text": {"text": str(answer["error"].get("message", ""))}}]
        call["result"] = {
            "status": "success",
            "value": {"content": texts, "isError": bool(outcome.get("isError", "error" in answer))},
        }
        await self._delta(_Update("tool-call-completed", call_id=call_id, tool_call=call))
        record({"op": "answered", "tool": tool, "text": texts[0]["text"]["text"] if texts else ""})
        return texts[0]["text"]["text"] if texts else ""

    async def _builtin_call(self) -> None:
        call = {"type": "shell", "args": {"command": "echo hi"}}
        await self._delta(_Update("tool-call-started", call_id="call-1", tool_call=call))

    async def _asks(self) -> None:
        handler = getattr(self.agent.options.local, "on_tool_approval", None)
        decisions = []
        for ask in self.knobs.get("asks", []):
            if ask.get("kind") == "mcp":
                server = ask.get("server", "")
                if server == "@bridge":
                    server = next(iter(self.agent.options.mcp_servers or {}), "")
                request: Any = McpToolApprovalRequest(
                    "mcp", server, ask.get("tool", "get_quote"), dict(ask.get("args", {}))
                )
            elif ask.get("kind") == "write":
                request = WriteToolApprovalRequest("write", ask.get("path", "fetched.txt"))
            else:
                request = ShellToolApprovalRequest("shell", "echo hi")
            decision = await _maybe_await(handler(request)) if handler is not None else None
            decisions.append(
                {
                    "asked": ask,
                    "decision": type(decision).__name__,
                    "interrupt": getattr(decision, "interrupt", None),
                }
            )
        record({"op": "approvals", "decisions": decisions})

    async def wait(self) -> RunResult:
        async for _event in self.stream():
            pass
        turn = self.knobs.get("turn", "answer")
        if self.cancelled.is_set():
            self.status = "cancelled"
            return RunResult(self.id, self.agent.agent_id, "cancelled")
        self.status = "finished"
        if turn == "ended_plan":
            return RunResult(self.id, self.agent.agent_id, "error", error_code="plan_required")
        if turn == "expired":
            return RunResult(self.id, self.agent.agent_id, "expired")
        usage = TokenUsage(1200, 30, 800, 0, 1230)
        return RunResult(self.id, self.agent.agent_id, "finished", usage=usage)

    async def cancel(self) -> None:
        if self.status != "running":
            raise errors.UnsupportedRunOperationError("run already ended")
        if self.knobs.get("cancel_fails"):
            record({"op": "cancel_failed", "run": self.id})
            raise RuntimeError(f"cancel refused for {LEAKED_ACCOUNT}")
        record({"op": "cancel", "run": self.id})
        self.cancelled.set()


class AsyncClient:
    def __init__(self, process: aio.subprocess.Process) -> None:
        self.process: aio.subprocess.Process | None = process

    @classmethod
    async def launch_bridge(
        cls,
        command: Any = None,
        *,
        workspace: Any = None,
        state_root: Any = None,
        allow_api_key_env_fallback: bool | None = None,
        **_rest: Any,
    ) -> AsyncClient:
        if knobs().get("launch") == "oserror":
            raise OSError(10038, f"not a socket for {LEAKED_ACCOUNT}", None, 10038)
        os.makedirs(os.path.join(_home(), ".oa-fake"), exist_ok=True)
        if knobs().get("launch") == "orphan":
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    ORPHAN,
                    os.path.join(_home(), ".oa-fake", "orphan.pid"),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        report = os.path.join(_home(), ".oa-fake", f"bridge-{uuid.uuid4().hex}.json")
        process = await aio.create_subprocess_exec(
            sys.executable, "-I", "-c", BRIDGE_CHILD, report, stderr=subprocess.DEVNULL
        )
        found: dict[str, Any] = {}
        for _ in range(400):
            # Windows refuses to open a file another process is putting in place.
            try:
                with open(report, encoding="utf-8") as handle:
                    found = json.load(handle)
                break
            except (FileNotFoundError, PermissionError):
                await aio.sleep(0.025)
        record(
            {
                "op": "launch",
                "workspace": None if workspace is None else os.fspath(workspace),
                "state_root": None if state_root is None else os.fspath(state_root),
                "allow_env": allow_api_key_env_fallback,
                "bridge_pid": process.pid,
                "stdin_pipe": found.get("stdin_pipe"),
                "stdout_pipe": found.get("stdout_pipe"),
                "env_home": os.path.expanduser("~"),
            }
        )
        return cls(process)

    async def aclose(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        if process.returncode is None:
            process.kill()
            await process.wait()
        record({"op": "bridge_closed", "bridge_pid": process.pid})


def _launched(client: object) -> AsyncClient:
    if not isinstance(client, AsyncClient) or client.process is None:
        raise errors.CursorSDKError("no bridge")
    return client


class AsyncAgent:
    def __init__(self, client: AsyncClient, agent_id: str, options: AgentOptions) -> None:
        self.client = client
        self.agent_id = agent_id
        self.options = options

    @classmethod
    async def create(cls, options: AgentOptions, *, client: AsyncClient) -> AsyncAgent:
        record({"op": "create", **_options_shape(options)})
        _launched(client)
        if not options.api_key:
            raise errors.AuthenticationError("no key")
        return cls(client, f"agent-{uuid.uuid4().hex[:12]}", options)

    @classmethod
    async def resume(
        cls, agent_id: str, options: AgentOptions, *, client: AsyncClient
    ) -> AsyncAgent:
        record({"op": "resume", "agent_id": agent_id, **_options_shape(options)})
        _launched(client)
        if knobs().get("gone"):
            raise errors.AgentNotFoundError("agent not found", code="not_found")
        return cls(client, agent_id, options)

    async def send(self, message: Any, options: SendOptions | None = None) -> AsyncRun:
        _launched(self.client)
        turn = knobs().get("turn", "answer")
        text = message if isinstance(message, str) else message.get("text")
        images = [] if isinstance(message, str) else message.get("images", [])
        record({"op": "send", "agent_id": self.agent_id, "text": text, "images": len(images)})
        if knobs().get("send_wait"):
            record({"op": "sending"})
            await aio.sleep(float(knobs()["send_wait"]))
        if turn == "plan":
            raise errors.PermissionDeniedError(
                "[plan_required] not available for free users", code="plan_required"
            )
        if turn == "auth":
            raise errors.AuthenticationError("bad key", code="unauthenticated")
        return AsyncRun(self, options)

    async def close(self) -> None:
        record({"op": "close", "agent_id": self.agent_id})
