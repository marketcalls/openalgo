# Partly ported from OpenMausBot (server/drivers/grok-build/bridge.ts, server/drivers/grok-build/agent-host.ts, server/drivers/grok-build/acp-updates.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python on the cursor_sdk package, every built-in tool off and only OpenAlgo's bridge server allowed.
"""Grok Build SDK as an ACP agent on stdio, for OpenAlgo's ACP core.

Run as ``python -I grok_build_agent.py --sdk <folder holding cursor_sdk>``. It
speaks ACP protocol version 1: ``initialize``, ``authenticate`` (the key in
``_meta.apiKey``), ``session/new``, ``session/load``, ``session/prompt`` and the
``session/cancel`` notification. One Grok Build local agent backs each session;
its id is the session id, so a later turn resumes it. ``_openalgo/launch``
starts the bridge for a ``cwd`` and answers once it is up, with no key, no
agent and no account call, so a test can prove the bridge starts from the
real input loop.

It drives the SDK's public async API on one event loop, with the ACP lines
read on a thread of their own: cursor-sdk 1.6.1's sync bridge waits on its
child's stderr with ``select``, which takes only sockets on Windows. The
bridge is launched for the session's ``cwd``, its state kept in the private
home this process is given, and closed, with every process it started, when
the input ends. Should this process die without closing it, the bridge dies
with it (:func:`confine_children`).

Security invariant: the ACP input carries the key in ``authenticate``, so no
child ever holds it. Before anything is read or started, the ACP input and
output move to descriptors no child inherits, and descriptors 0 and 1 become
the null device (:func:`take_wire`). The bridge, which the SDK starts with its
stdin unset, gets the null device; on Windows it also hangs at start-up while
it shares a pipe this process is reading.

Security invariants, held here whatever the core asks: the model is offered
MCP tool listing and MCP tool calls alone (:data:`OFFERED_TOOLS`, MCP
resources and MCP sign-in disallowed), with the one HTTP MCP server the
session names and no settings layer from disk; a tool call the SDK asks about
is approved only when it is that server's and names one of the tools the
bridge offers this turn (``_meta["openalgo/bridgeTools"]`` of the session
request), and any other is refused and ends the run. The key arrives only in
``authenticate`` and is never written, logged or put in the environment; the
variables the SDK would read a key or a site from are removed before it loads.
"""

from __future__ import annotations

import os
import sys

for _name in (
    "CURSOR_API_KEY",
    "CURSOR_AUTH_TOKEN",
    "GROK_BUILD_API_KEY",
    "CURSOR_WEBSITE_URL",
    "CURSOR_BACKEND_URL",
):
    os.environ.pop(_name, None)

import asyncio  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
from collections.abc import Awaitable, Callable, Mapping  # noqa: E402
from typing import Any, BinaryIO  # noqa: E402

PROTOCOL_VERSION = 1
AUTH_METHOD = "openalgo"
MODEL_ENV = "OPENALGO_GROK_BUILD_MODEL"
DEFAULT_MODEL = "default"
BRIDGE_TOOLS_META = "openalgo/bridgeTools"
#: cursor-sdk 1.6.1's names for the model's MCP tool listing and MCP tool calls.
OFFERED_TOOLS = ("mcp_tool_call", "get_mcp_tools_tool_call")
#: MCP resources, which can write a fetched one into the workspace, and MCP sign-in.
DISALLOWED_TOOLS = (
    "list_mcp_resources_tool_call",
    "read_mcp_resource_tool_call",
    "mcp_auth_tool_call",
)
REFUSED_TOOL = "OpenAlgo allows only its own tools here."
SIGNED_OUT = -32000
INTERNAL = -32603
INVALID = -32602
NOT_FOUND = -32601
MAX_LINE_BYTES = 32 * 1024 * 1024
CLOSE_WAIT_S = 5.0
PLAN_CODES = frozenset({"plan_required", "PRO_USER_ONLY", "FREE_TIER_UPGRADE_REQUIRED"})
KINDS = {
    "shell": "execute",
    "read": "read",
    "ls": "read",
    "readLints": "read",
    "write": "edit",
    "edit": "edit",
    "delete": "delete",
    "grep": "search",
    "glob": "search",
    "semSearch": "search",
    "task": "think",
}


def _sdk_folder(argv: list[str]) -> str:
    if len(argv) == 2 and argv[0] == "--sdk" and argv[1]:
        return argv[1]
    raise SystemExit("usage: grok_build_agent.py --sdk <folder>")


SDK_FOLDER = os.path.abspath(_sdk_folder(sys.argv[1:]))
sys.path.insert(0, SDK_FOLDER)
if os.environ.get("OPENALGO_BOX_SITE"):
    sys.path.insert(1, os.environ["OPENALGO_BOX_SITE"])
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import cursor_sdk  # noqa: E402
import grok_build_inside as inside  # noqa: E402
from cursor_sdk import errors as sdk_errors  # noqa: E402
from cursor_sdk.asyncio import AsyncAgent, AsyncClient  # noqa: E402

_write_lock = threading.Lock()


class Wire:
    """Where the ACP lines come from and go to (:func:`take_wire`)."""

    source: BinaryIO = sys.stdin.buffer
    sink: BinaryIO = sys.stdout.buffer


def take_wire() -> None:
    """Move the ACP input and output to descriptors of their own, which no child
    inherits, and leave the null device on descriptors 0 and 1."""
    source = os.fdopen(os.dup(0), "rb")
    sink = os.fdopen(os.dup(1), "wb")
    sys.stdout.flush()
    try:
        null = os.open(os.devnull, os.O_RDWR)
    except PermissionError:
        _without_null_device()
    else:
        try:
            os.dup2(null, 0)
            os.dup2(null, 1)
        finally:
            os.close(null)
    Wire.source, Wire.sink = source, sink


def _without_null_device() -> None:
    """GitHub's windows-latest runner refuses ``nul`` to an AppContainer: an
    input already at its end on 0, and a copy of stderr on 1, instead."""
    ended, writer = os.pipe()
    os.close(writer)
    try:
        os.dup2(ended, 0)
    finally:
        os.close(ended)
    os.dup2(2, 1)


def send(message: Mapping[str, Any]) -> None:
    line = json.dumps(message, separators=(",", ":"), ensure_ascii=False) + "\n"
    with _write_lock:
        Wire.sink.write(line.encode("utf-8"))
        Wire.sink.flush()


def reply(request_id: object, result: Mapping[str, Any]) -> None:
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def fail(
    request_id: object, code: int, message: str, data: Mapping[str, Any] | None = None
) -> None:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = dict(data)
    send({"jsonrpc": "2.0", "id": request_id, "error": error})


def notify(session_id: str, update: Mapping[str, Any]) -> None:
    send(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": session_id, "update": dict(update)},
        }
    )


def _where(frame: traceback.FrameSummary) -> str:
    path = os.path.abspath(frame.filename)
    try:
        inside = os.path.commonpath([path, SDK_FOLDER]) == SDK_FOLDER
    except ValueError:
        inside = False
    name = os.path.relpath(path, SDK_FOLDER) if inside else os.path.basename(path)
    return f"{name.replace(os.sep, '/')}:{frame.lineno}"


def diagnose(exc: BaseException) -> None:
    """One stderr line on an unexpected failure: the class, ``errno`` and
    ``winerror``, and where it was raised. Never the message, which can name
    an account."""
    frames = traceback.extract_tb(exc.__traceback__)
    parts = [f"grok-build-sdk: {type(exc).__name__}"]
    for name in ("errno", "winerror"):
        value = getattr(exc, name, None)
        if isinstance(value, int):
            parts.append(f"{name}={value}")
    parts.append(f"at {_where(frames[-1]) if frames else 'unknown'}")
    cause = exc.__cause__ or exc.__context__
    if cause is not None:
        parts.append(f"from {type(cause).__name__}")
    sys.stderr.write(" ".join(parts) + "\n")
    sys.stderr.flush()


_kept: list[object] = []
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

#: Run by the POSIX watchdog: once the adapter's end of the pipe closes, however
#: the adapter ended, every process left in its group is killed.
WATCHDOG = "import os, sys\nsys.stdin.buffer.read()\nos.killpg(int(sys.argv[1]), 9)\n"


def confine_children() -> None:
    """Tie every process this adapter starts to its life, before the first
    bridge starts: on Windows a job of its own that kills its processes when
    its one handle, held here, closes; on POSIX, when this process leads its
    group, a watchdog that kills the group once this process is gone. Where
    neither can be made, one class-only line says so and the adapter goes on."""
    if _kept:
        return
    try:
        _kept.append(_job() if sys.platform == "win32" else _watchdog())
    except OSError as exc:
        _kept.append(None)
        sys.stderr.write(f"grok-build-sdk: children not confined: {type(exc).__name__}\n")
        sys.stderr.flush()


def _job() -> object:
    if sys.platform != "win32":
        raise OSError("no job objects")
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = Extended()
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
    ) or not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel32.CloseHandle(job)
        raise error
    return job


def _watchdog() -> object:
    if sys.platform == "win32":
        raise OSError("no process groups")
    group = os.getpgid(0)
    if group != os.getpid():
        raise OSError("not the leader of its process group")
    read, write = os.pipe()
    try:
        watchdog = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", WATCHDOG, str(group)],
            stdin=read,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        os.close(write)
        raise
    finally:
        os.close(read)
    return (write, watchdog)


def state_root() -> str:
    """Where the bridge keeps its agents: under the private home this process
    is given, the same for every turn so a session resumes."""
    return os.path.join(os.path.expanduser("~"), ".cursor", "sdk-agent-store", "openalgo")


def error_of(exc: BaseException) -> tuple[int, str, dict[str, Any]]:
    """The JSON-RPC error for an SDK failure, in OpenAlgo's own words: the SDK's
    message can carry an account, so only its class and code go on."""
    code = getattr(exc, "code", None)
    code = code if isinstance(code, str) and len(code) <= 80 else None
    if code in PLAN_CODES:
        return (
            INTERNAL,
            "The account's plan does not run apps.",
            {"grokBuild": "plan", "code": code},
        )
    if isinstance(exc, sdk_errors.AuthenticationError):
        return SIGNED_OUT, "Grok Build refused the sign-in.", {"grokBuild": "auth", "code": code}
    if isinstance(exc, sdk_errors.RateLimitError):
        return (
            INTERNAL,
            "Grok Build's usage limit was reached.",
            {"grokBuild": "limit", "code": code},
        )
    if isinstance(exc, sdk_errors.NotFoundError):
        return INTERNAL, "Session not found.", {"grokBuild": "gone", "code": code}
    if isinstance(exc, sdk_errors.NetworkError):
        return INTERNAL, "Grok Build could not be reached.", {"grokBuild": "network", "code": code}
    return INTERNAL, "Grok Build stopped.", {"grokBuild": "other", "code": code}


def fail_sdk(request_id: object, exc: BaseException) -> None:
    code, message, data = error_of(exc)
    if data.get("grokBuild") in ("network", "other") and inside.lookup_failed():
        code, message, data = (
            INTERNAL,
            "No name lookup inside the boundary.",
            {"grokBuild": "lookup"},
        )
    elif data.get("grokBuild") == "other":
        diagnose(exc)
    fail(request_id, code, message, data)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _record(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def tool_update(call_id: str, call: Mapping[str, Any], done: bool) -> dict[str, Any]:
    """One SDK tool call as the ACP ``tool_call`` or ``tool_call_update`` the core reads.

    A call of the bridge's server is titled ``mcp__<bridge>__<tool>``; every
    other call keeps the SDK's own name and its ACP kind, so the core counts
    it as the engine's own.
    """
    kind = str(call.get("type") or "other")
    args = _record(call.get("args"))
    if kind == "mcp":
        server = _text(args.get("providerIdentifier"))
        tool = _text(args.get("toolName")) or "unknown"
        title = f"mcp__{server}__{tool}" if server else f"mcp__unknown__{tool}"
        acp_kind = "other"
        raw_input: object = args.get("args", {})
    else:
        title = kind
        acp_kind = KINDS.get(kind, "other")
        raw_input = dict(args)
    update: dict[str, Any] = {
        "sessionUpdate": "tool_call_update" if done else "tool_call",
        "toolCallId": call_id,
        "title": title,
        "kind": acp_kind,
        "rawInput": raw_input,
    }
    if not done:
        update["status"] = "in_progress"
        return update
    result = _record(call.get("result"))
    value = _record(result.get("value"))
    failed = result.get("status") == "error" or value.get("isError") is True
    update["status"] = "failed" if failed else "completed"
    blocks = []
    for item in value.get("content") or ():
        text = _record(_record(item).get("text")).get("text")
        if isinstance(text, str):
            blocks.append({"type": "content", "content": {"type": "text", "text": text}})
    if blocks:
        update["content"] = blocks
    return update


def usage_of(usage: object) -> dict[str, int] | None:
    if usage is None:
        return None
    out = {
        "inputTokens": getattr(usage, "input_tokens", 0),
        "outputTokens": getattr(usage, "output_tokens", 0),
        "cachedReadTokens": getattr(usage, "cache_read_tokens", 0),
        "totalTokens": getattr(usage, "total_tokens", 0),
    }
    return {key: value for key, value in out.items() if isinstance(value, int)}


class Session:
    """One ACP session: its SDK agent and its run in flight."""

    def __init__(self, agent: Any) -> None:
        self.agent = agent
        self.run: Any = None
        self.cancelled = False


def prompt_message(blocks: object) -> Any:
    """An ACP prompt as the SDK takes it: its text, and its images when it has any."""
    texts: list[str] = []
    images: list[Any] = []
    for raw in blocks if isinstance(blocks, list) else ():
        block = _record(raw)
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
        elif block.get("type") == "image" and _text(block.get("data")):
            mime = _text(block.get("mimeType")) or "image/png"
            images.append(cursor_sdk.SDKImage.from_data(block["data"], mime))
    text = "\n\n".join(texts)
    return {"text": text, "images": images} if images else text


def paragraph_before(said: str, text: str) -> str:
    """The line breaks that make ``text``, the start of an assistant message after
    ``said``, a paragraph of its own: the SDK streams every message of a turn as one
    text, and the tool listing call between two of them is never shown."""
    if not said:
        return ""
    breaks = len(said) - len(said.rstrip("\n")) + len(text) - len(text.lstrip("\n"))
    return "\n" * max(0, 2 - breaks)


def delta_writer(session_id: str) -> Callable[[Any], None]:
    said = ""
    new_message = False

    def delta(update: Any) -> None:
        nonlocal said, new_message
        kind = getattr(update, "type", None)
        text = _text(getattr(update, "text", None))
        if kind == "step-started":
            new_message = bool(said)
        elif kind == "text-delta" and text:
            if new_message:
                text = paragraph_before(said, text) + text
                new_message = False
            said = (said + text)[-2:]
            notify(
                session_id,
                {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}},
            )
        elif kind == "thinking-delta" and text:
            notify(
                session_id,
                {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": text}},
            )
        elif kind in ("tool-call-started", "tool-call-completed"):
            call_id = _text(getattr(update, "call_id", None))
            if call_id:
                call = _record(getattr(update, "tool_call", None))
                notify(session_id, tool_update(call_id, call, kind == "tool-call-completed"))

    return delta


def answer_run(request_id: object, result: Any, *, cancelled: bool) -> None:
    status = str(getattr(result, "status", ""))
    answer: dict[str, Any] = {"stopReason": "end_turn"}
    usage = usage_of(getattr(result, "usage", None))
    if usage:
        answer["usage"] = usage
    if status == "cancelled" or cancelled:
        answer["stopReason"] = "cancelled"
    elif status in ("error", "expired"):
        code = getattr(result, "error_code", None)
        code = code if isinstance(code, str) and len(code) <= 80 else None
        if code in PLAN_CODES:
            fail(
                request_id,
                INTERNAL,
                "The account's plan does not run apps.",
                {"grokBuild": "plan", "code": code},
            )
        else:
            fail(request_id, INTERNAL, "Grok Build stopped.", {"grokBuild": "other", "code": code})
        return
    reply(request_id, answer)


Job = tuple[object, Callable[[], Awaitable[None]]]


class Server:
    """Every method runs on the event loop."""

    def __init__(self) -> None:
        self.key: str | None = None
        self.model = os.environ.get(MODEL_ENV) or DEFAULT_MODEL
        self.sessions: dict[str, Session] = {}
        self.clients: dict[str, Any] = {}
        self.jobs: asyncio.Queue[Job | None] = asyncio.Queue()
        self.ended = asyncio.Event()
        self.pending: set[asyncio.Task[None]] = set()
        self.mcp_relay: Any = None

    def options(self, cwd: str, servers: object, bridge_tools: object) -> Any:
        mcp: dict[str, Any] = {}
        for entry in servers if isinstance(servers, list) else []:
            entry = _record(entry)
            name, url = _text(entry.get("name")), _text(entry.get("url"))
            if entry.get("type") != "http" or not name or not url or mcp:
                raise ValueError("only one HTTP MCP server is taken")
            headers = {
                str(item.get("name")): str(item.get("value"))
                for item in entry.get("headers") or ()
                if isinstance(item, Mapping)
            }
            if inside.in_container():
                url = self.relay().url
            mcp[name] = cursor_sdk.HttpMcpServerConfig(url=url, headers=headers)
        bridge = next(iter(mcp), None)
        offered = (
            frozenset(name for name in bridge_tools if isinstance(name, str) and name)
            if isinstance(bridge_tools, list) and bridge is not None
            else frozenset()
        )

        def approve(request: Any) -> Any:
            if (
                getattr(request, "kind", None) == "mcp"
                and getattr(request, "server_name", None) == bridge
                and getattr(request, "tool_name", None) in offered
            ):
                return cursor_sdk.ToolApproved()
            return cursor_sdk.ToolRejected(reason=REFUSED_TOOL, interrupt=True)

        return cursor_sdk.AgentOptions(
            model=self.model,
            api_key=self.key,
            name="OpenAlgo",
            local=cursor_sdk.LocalAgentOptions(
                cwd=cwd,
                setting_sources=[],
                sandbox_options=cursor_sdk.SandboxOptions(enabled=False),
                auto_review=False,
                on_tool_approval=approve,
            ),
            mcp_servers=mcp or None,
            tools=list(OFFERED_TOOLS),
            disallowed_tools=list(DISALLOWED_TOOLS),
        )

    def relay(self) -> Any:
        if self.mcp_relay is None:
            self.mcp_relay = inside.McpRelay(os.environ[inside.PIPE_ENV])
        return self.mcp_relay

    async def client(self, cwd: str) -> Any:
        client = self.clients.get(cwd)
        if client is None:
            confine_children()
            client = await AsyncClient.launch_bridge(
                inside.bridge_command(SDK_FOLDER),
                port=inside.bridge_port(),
                workspace=cwd,
                state_root=state_root(),
                allow_api_key_env_fallback=False,
            )
            self.clients[cwd] = client
        return client

    async def launch(self, request_id: object, params: Mapping[str, Any]) -> None:
        cwd = _text(params.get("cwd"))
        if cwd is None or not os.path.isabs(cwd):
            fail(request_id, INVALID, "cwd must be an absolute path.")
            return
        started = time.monotonic()
        try:
            await self.client(cwd)
        except sdk_errors.CursorAgentError as exc:
            fail_sdk(request_id, exc)
            return
        reply(request_id, {"seconds": round(time.monotonic() - started, 2)})

    async def open(
        self, request_id: object, params: Mapping[str, Any], resumed: str | None
    ) -> None:
        if self.key is None:
            fail(request_id, SIGNED_OUT, "Not signed in.", {"grokBuild": "auth"})
            return
        cwd = _text(params.get("cwd"))
        if cwd is None or not os.path.isabs(cwd):
            fail(request_id, INVALID, "cwd must be an absolute path.")
            return
        try:
            options = self.options(
                cwd, params.get("mcpServers"), _record(params.get("_meta")).get(BRIDGE_TOOLS_META)
            )
            client = await self.client(cwd)
            if resumed is None:
                agent = await AsyncAgent.create(options, client=client)
            else:
                agent = await AsyncAgent.resume(resumed, options, client=client)
        except ValueError:
            fail(request_id, INVALID, "Only one HTTP MCP server is taken.")
            return
        except sdk_errors.CursorAgentError as exc:
            fail_sdk(request_id, exc)
            return
        session_id = resumed or str(agent.agent_id)
        self.sessions[session_id] = Session(agent)
        reply(request_id, {"sessionId": session_id} if resumed is None else {})

    async def prompt(self, request_id: object, params: Mapping[str, Any]) -> None:
        session_id = _text(params.get("sessionId"))
        session = self.sessions.get(session_id or "")
        if session is None or session_id is None:
            fail(request_id, INVALID, "Session not found.")
            return
        message = prompt_message(params.get("prompt"))
        try:
            await self.answer(request_id, session_id, session, message)
        finally:
            session.run = None
            session.cancelled = False

    async def answer(
        self, request_id: object, session_id: str, session: Session, message: Any
    ) -> None:
        try:
            run = await session.agent.send(
                message, cursor_sdk.SendOptions(model=self.model, on_delta=delta_writer(session_id))
            )
            session.run = run
            if session.cancelled:
                await _cancel_run(run)
            result = await run.wait()
        except sdk_errors.CursorAgentError as exc:
            if session.cancelled:
                reply(request_id, {"stopReason": "cancelled"})
                return
            fail_sdk(request_id, exc)
            return
        answer_run(request_id, result, cancelled=session.cancelled)

    def cancel(self, params: Mapping[str, Any]) -> None:
        session = self.sessions.get(_text(params.get("sessionId")) or "")
        if session is None:
            return
        session.cancelled = True
        run = session.run
        if run is not None:
            task = asyncio.get_running_loop().create_task(_cancel_run(run))
            self.pending.add(task)
            task.add_done_callback(self.pending.discard)

    def handle(self, message: Mapping[str, Any]) -> None:
        method = message.get("method")
        request_id = message.get("id")
        params = _record(message.get("params"))
        if method == "session/cancel":
            self.cancel(params)
            return
        if request_id is None:
            return
        if method == "initialize":
            reply(
                request_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "agentCapabilities": {
                        "loadSession": True,
                        "promptCapabilities": {
                            "image": True,
                            "audio": False,
                            "embeddedContext": False,
                        },
                        "mcpCapabilities": {"http": True, "sse": False},
                    },
                    "authMethods": [{"id": AUTH_METHOD, "name": "OpenAlgo", "description": None}],
                    "agentInfo": {
                        "name": "grok-build-sdk",
                        "version": getattr(cursor_sdk, "__version__", ""),
                    },
                },
            )
        elif method == "authenticate":
            key = _text(_record(params.get("_meta")).get("apiKey"))
            if key is None or params.get("methodId") != AUTH_METHOD:
                fail(request_id, SIGNED_OUT, "Not signed in.", {"grokBuild": "auth"})
                return
            self.key = key
            reply(request_id, {})
        elif method == "session/new":
            self.jobs.put_nowait((request_id, lambda: self.open(request_id, params, None)))
        elif method == "session/load":
            resumed = _text(params.get("sessionId"))
            if resumed is None:
                fail(request_id, INVALID, "Session not found.")
                return
            self.jobs.put_nowait((request_id, lambda: self.open(request_id, params, resumed)))
        elif method == "_openalgo/launch":
            self.jobs.put_nowait((request_id, lambda: self.launch(request_id, params)))
        elif method == "session/prompt":
            self.jobs.put_nowait((request_id, lambda: self.prompt(request_id, params)))
        else:
            fail(request_id, NOT_FOUND, "Method not found")

    async def work(self) -> None:
        while True:
            job = await self.jobs.get()
            if job is None:
                return
            request_id, run = job
            try:
                await run()
            except Exception as exc:  # noqa: BLE001 - the SDK's failures are not all typed; each answers its request
                diagnose(exc)
                fail(
                    request_id,
                    INTERNAL,
                    "Grok Build stopped.",
                    {"grokBuild": "other", "code": None},
                )

    def end(self) -> None:
        for session_id in list(self.sessions):
            self.cancel({"sessionId": session_id})
        self.jobs.put_nowait(None)
        self.ended.set()

    async def release(self) -> None:
        for session in self.sessions.values():
            try:
                await asyncio.wait_for(session.agent.close(), CLOSE_WAIT_S)
            except (sdk_errors.CursorAgentError, OSError, TimeoutError):
                continue
        for client in self.clients.values():
            try:
                await asyncio.wait_for(client.aclose(), CLOSE_WAIT_S)
            except (sdk_errors.CursorAgentError, OSError, TimeoutError) as exc:
                diagnose(exc)


async def _cancel_run(run: Any) -> None:
    try:
        await run.cancel()
    except sdk_errors.CursorAgentError:
        pass
    except Exception as exc:  # noqa: BLE001 - asyncio would print an untyped failure's message, which can name an account
        diagnose(exc)


def read_input(loop: asyncio.AbstractEventLoop, server: Server) -> None:
    stdin = Wire.source
    try:
        while True:
            line = stdin.readline(MAX_LINE_BYTES + 1)
            if not line or len(line) > MAX_LINE_BYTES:
                return
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                loop.call_soon_threadsafe(server.handle, message)
    finally:
        loop.call_soon_threadsafe(server.end)


async def serve() -> None:
    server = Server()
    loop = asyncio.get_running_loop()
    reader = threading.Thread(
        target=read_input, args=(loop, server), name="grok-build-sdk-input", daemon=True
    )
    reader.start()
    worker = loop.create_task(server.work())
    try:
        await server.ended.wait()
        await asyncio.wait_for(asyncio.shield(worker), CLOSE_WAIT_S)
    except TimeoutError:
        worker.cancel()
    finally:
        await server.release()


def refuse_boundary(label: str) -> None:
    """Answer ``initialize`` with the boundary's refusal: this process could read
    what it must not, or could not tell."""
    line = Wire.source.readline(MAX_LINE_BYTES + 1)
    try:
        message = json.loads(line)
    except ValueError:
        message = {}
    request_id = message.get("id") if isinstance(message, dict) else None
    fail(
        request_id,
        INTERNAL,
        "The boundary check failed.",
        {"grokBuild": "boundary", "check": label},
    )


def main() -> int:
    take_wire()
    if inside.boxed():
        breached = inside.breached_check(inside.checks_from_env())
        if breached is not None:
            refuse_boundary(breached)
            return 0
        if inside.in_container():
            inside.local_pipes()
            inside.stop_without_taskkill()
        inside.fixed_ports()
    asyncio.run(serve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
