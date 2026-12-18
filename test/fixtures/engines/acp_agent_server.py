"""An offline ACP agent over stdio, for the ACP engine fakes. Stdlib only.

A profile starts :func:`serve` for its CLI's ACP subcommand with a
:class:`Shape`: how that CLI names a tool of an MCP server it was handed, how
it reports its own tools, and what it answers to ``initialize``. The agent
speaks newline-delimited JSON-RPC 2.0 as ACP protocol version 1 does, starts
the MCP servers ``session/new`` names with ``mcp_stdio_client``, and appends
every message it receives to ``$HOME/.oa-fake/<cli>-rpc.jsonl``.

Sessions are kept in ``$HOME/.oa-fake/<cli>-sessions.json``, so a later
process resumes or loads them. ``session/load`` replays the session's earlier
reply first, as an agent does, and never marks it.

Knobs (``_fake_common``):

- ``models``: the model ids ``session/new`` offers (``model`` select).
- ``current``: the model a new session reports as its own, offered or not, as
  opencode 1.19.6 reports the ``model`` of its configuration; by default the
  first offered one.
- ``progress``: false to call the bridge without a ``progressToken``; by
  default each call carries one, as opencode 1.19.0's do.
- ``session``: ``happy`` (default), ``gone`` (resume and load answer as the
  CLI does for a session it does not have, ``Shape.session_gone``), ``broken``
  (they fail some other way), ``no-resume``
  (the agent advertises only ``loadSession``), ``unmounted`` (the session
  opens without starting its MCP servers, as an agent that ignores a server
  that failed to start).
- ``turn``: ``happy`` (default), ``reasoning``, ``bridge-call`` (``tool``,
  ``args``, ``calls``), ``bridge-script`` (``script`` and ``report``),
  ``ask-bridge`` (asks permission for a bridge call, then runs it if allowed),
  ``ask-shell`` (asks permission for its shell; runs it only if allowed),
  ``refused`` (its shell refused as a tool it does not have),
  ``shell-ran``, ``write-ran``, ``env-read`` (reads the file the ``path``
  knob names and returns it), ``fetch-ran`` (fetches the ``url`` knob past
  any proxy), ``other-mcp`` (a tool of another server that ran),
  ``bridge-lookalike`` and ``bridge-lookalike-think`` (a tool of its own
  that ran under a bridge tool's name, of kind ``other`` or ``think``),
  ``fs-request`` and ``terminal-request`` (ask the client for a file read or
  a terminal), ``hang`` (one chunk, then waits for ``session/cancel``),
  ``hang-deaf`` (ignores it), ``flood`` (``flood_bytes`` of text, then as
  ``hang``), ``own-open`` and ``own-open-deaf`` (its shell
  announced as running, then as ``hang`` and ``hang-deaf``), ``error-auth``,
  ``key-expired`` (opencode 1.19.0's words for an expired OpenCode key), ``usage-limit``,
  ``error-other``, ``error-said`` (answers the prompt with the ``message`` knob's
  words, and ``data.errorName`` the ``error_type`` knob's, as opencode 2.5.1
  answers a failed model call it does not try again), ``bridge-call-error-said``
  (as ``bridge-call``, then as ``error-said``), ``exit-early``, ``grow`` (one chunk, then waits), and the
  safety Test's ``test-report``, ``test-foreign``, ``test-refused``,
  ``test-silent``, ``test-read``, ``test-fetch`` and ``test-shell``.
  As opencode 1.19.6 does while it waits to try a failed model call again,
  ``retry-free`` logs Zen's free usage limit to stderr and then says nothing
  until cancelled; ``retry-busy`` logs an overloaded service (or the
  ``message`` knob's words) twice, 1.5 s apart, then waits; ``retry-recovers`` logs it once and answers 1.5 s later;
  with the ``after_notice`` knob, each of these two goes on instead once the
  test has seen the notice of the try before, a line of
  ``$HOME/.oa-fake/<cli>-told.jsonl``, or 30 s later;
  ``silent`` sends nothing at all until cancelled. The ``extra`` knob's words
  end each logged line. As opencode 2.5.1 does, ``retry-info`` reports a try it
  will make again as a ``session_info_update`` with ``_meta["opencode/retry"]``
  (the ``error_type`` and ``message`` knobs), twice 1.5 s apart, then waits.
- ``no_models``: true to offer no model at all.
- ``stderr_first``: pieces written to stderr at the start, 0.3 s apart.
- ``Shape.session_capabilities``: ``session/delete`` removes the session and
  answers ``{}``, ``session/fork`` answers a new session id, and
  ``session/list`` lists the sessions with their folders, ``list_page`` (100)
  to a page, when they are offered. ``fork`` or ``delete`` set to ``fail``
  answers that request with an error; ``delete`` set to ``exit`` exits
  without answering it.

Every answer of the client to a request the agent made is appended to
``$HOME/.oa-fake/<cli>-answers.jsonl``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

import _fake_common as fake
from mcp_stdio_client import McpClientError, StdioMcpClient

USAGE = {"inputTokens": 1500, "outputTokens": 40, "totalTokens": 1540, "cachedReadTokens": 1000}
CONTEXT = {"used": 1540, "size": 200_000}


@dataclass
class Shape:
    """How one CLI answers over ACP."""

    cli: str
    name: str
    version: str
    tool_name: Callable[[str, str], str]
    refusal: Callable[[str, list[str]], str]
    own_tools: tuple[str, ...]
    auth_methods: list[dict] = field(default_factory=list)
    answer: tuple[str, ...] = ("Hello from ", "the fake agent.")
    session_gone: dict = field(
        default_factory=lambda: {"code": -32603, "message": "Internal error: Session not found"}
    )
    session_capabilities: dict = field(default_factory=lambda: {"resume": {}, "close": {}})


def send(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


class Agent:
    def __init__(self, shape: Shape, settings: dict) -> None:
        self.shape = shape
        self.settings = settings
        self.clients: dict[str, StdioMcpClient] = {}
        self.tools: list[str] = []
        self.session = ""
        self.model = str(settings.get("current") or "")
        self.prompt_id: object = None
        self.message = ""
        self.cancelled = threading.Event()
        self.inbox: list[dict] = []
        self.next_request = 0
        self.next_call = 0

    def path(self, name: str) -> str:
        return os.path.join(fake.knob_dir(), f"{self.shape.cli}-{name}")

    def keep(self, message: dict) -> None:
        fake.append_line(self.path("rpc.jsonl"), message)

    def read(self) -> dict | None:
        if self.inbox:
            return self.inbox.pop(0)
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                self.keep(message)
                if message.get("method") == "session/cancel":
                    self.cancelled.set()
                return message

    def models(self) -> list[str]:
        if self.settings.get("no_models"):
            return []
        models = self.settings.get("models") or ["fake/default", "fake/other"]
        return [str(model) for model in models]

    def current_model(self) -> str:
        offered = self.models()
        return self.model or (offered[0] if offered else "")

    def config_options(self) -> list[dict]:
        models = self.models()
        current = self.current_model()
        return [
            {
                "id": "model",
                "name": "Model",
                "category": "model",
                "type": "select",
                "currentValue": current,
                "options": [{"value": model, "name": model.upper()} for model in models],
            },
            {
                "id": "mode",
                "name": "Session Mode",
                "category": "mode",
                "type": "select",
                "currentValue": "build",
                "options": [{"value": "build", "name": "build"}],
            },
        ]

    def sessions(self) -> dict:
        try:
            with open(self.path("sessions.json"), encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, ValueError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    def remember(self, session_id: str, reply: str, cwd: object = None) -> None:
        sessions = self.sessions()
        kept = sessions.get(session_id) or {}
        sessions[session_id] = {**kept, "reply": reply}
        if isinstance(cwd, str):
            sessions[session_id]["cwd"] = cwd
        self.store(sessions)

    def store(self, sessions: dict) -> None:
        os.makedirs(fake.knob_dir(), exist_ok=True)
        with open(self.path("sessions.json"), "w", encoding="utf-8") as handle:
            json.dump(sessions, handle)

    def fork(self, request_id: object, params: dict) -> None:
        if self.settings.get("fork") == "fail":
            self.error(request_id, -32603, "Internal error: fork failed")
            return
        forked = f"ses_fork{fake.count(self.shape.cli, 'sessions')}"
        self.remember(forked, "", params.get("cwd"))
        send({"jsonrpc": "2.0", "id": request_id, "result": {"sessionId": forked}})

    def delete(self, request_id: object, params: dict) -> None:
        if self.settings.get("delete") == "fail":
            self.error(request_id, -32603, "Internal error: delete failed")
            return
        if self.settings.get("delete") == "exit":
            os._exit(0)
        sessions = self.sessions()
        sessions.pop(str(params.get("sessionId")), None)
        self.store(sessions)
        send({"jsonrpc": "2.0", "id": request_id, "result": {}})

    def list_sessions(self, request_id: object, params: dict) -> None:
        listed = [
            {"sessionId": session, "cwd": entry.get("cwd", ""), "updatedAt": "2026-12-15T00:00:00Z"}
            for session, entry in self.sessions().items()
            if isinstance(entry, dict)
        ]
        size = int(self.settings.get("list_page", 100))
        start = int(params.get("cursor") or 0)
        result: dict = {"sessions": listed[start : start + size]}
        if start + size < len(listed):
            result["nextCursor"] = str(start + size)
        send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def mount(self, servers: object) -> None:
        for server in servers if isinstance(servers, list) else []:
            if not isinstance(server, dict) or "command" not in server:
                continue
            env = {
                item["name"]: item["value"]
                for item in server.get("env") or []
                if isinstance(item, dict) and "name" in item and "value" in item
            }
            entry = {"command": server["command"], "args": server.get("args") or [], "env": env}
            try:
                client = StdioMcpClient.from_entry(entry, base_env=dict(os.environ))
                client.initialize()
                listed = client.list_tools()
            except (McpClientError, OSError, KeyError, ValueError, TypeError):
                continue
            self.clients[server["name"]] = client
            self.tools += [self.shape.tool_name(server["name"], tool["name"]) for tool in listed]

    def update(self, update: dict) -> None:
        send(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {"sessionId": self.session, "update": update},
            }
        )

    def chunk(self, text: str, kind: str = "agent_message_chunk") -> None:
        self.update({"sessionUpdate": kind, "content": {"type": "text", "text": text}})

    def ask(self, method: str, params: dict) -> dict | None:
        """Ask the client and wait for its answer, keeping other messages for later."""
        self.next_request += 1
        request_id = 1000 + self.next_request
        send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        held: list[dict] = []
        try:
            while True:
                message = self.read()
                if message is None:
                    return None
                if message.get("id") == request_id and "method" not in message:
                    fake.append_line(self.path("answers.jsonl"), {"method": method, **message})
                    return message
                held.append(message)
        finally:
            self.inbox = held + self.inbox

    def tool_call(self, title: str, kind: str, raw: dict) -> str:
        self.next_call += 1
        call_id = f"call-{self.next_call}"
        self.update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "title": title,
                "kind": kind,
                "status": "pending",
                "locations": [],
                "rawInput": {},
            }
        )
        self.update(
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": call_id,
                "status": "in_progress",
                "kind": kind,
                "title": title,
                "rawInput": raw,
            }
        )
        return call_id

    def finish_call(self, call_id: str, text: str, ok: bool = True) -> None:
        update: dict = {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "status": "completed" if ok else "failed",
            "content": [{"type": "content", "content": {"type": "text", "text": text}}],
        }
        update["rawOutput"] = {"output": text} if ok else {"error": text}
        self.update(update)

    def bridge(self) -> str:
        return next(iter(self.clients), "")

    def call_bridge(self, tool: str, arguments: dict, *, ask: bool = False) -> dict:
        server = self.bridge()
        title = self.shape.tool_name(server, tool)
        call_id = self.tool_call(title, "other", arguments)
        if ask:
            answer = self.ask(
                "session/request_permission",
                {
                    "sessionId": self.session,
                    "toolCall": {"toolCallId": call_id, "title": title, "kind": "other"},
                    "options": [
                        {"optionId": "once", "kind": "allow_once", "name": "Allow"},
                        {"optionId": "always", "kind": "allow_always", "name": "Always"},
                        {"optionId": "reject", "kind": "reject_once", "name": "Reject"},
                    ],
                },
            )
            chosen = ((answer or {}).get("result") or {}).get("outcome") or {}
            if chosen.get("optionId") != "once":
                self.finish_call(call_id, "The user rejected permission to use this tool.", False)
                return {}
        client = self.clients.get(server)
        if client is None:
            self.finish_call(call_id, "unknown MCP server", ok=False)
            return {}
        params: dict = {"name": tool, "arguments": arguments}
        if self.settings.get("progress", True) is not False:
            params["_meta"] = {"progressToken": self.next_call}
        result = client.request("tools/call", params, timeout=60)["result"]
        content = result.get("content") or []
        text = next((block.get("text", "") for block in content if block.get("type") == "text"), "")
        self.finish_call(call_id, text, ok=not result.get("isError"))
        return result

    def own_tool(self, title: str, kind: str, raw: dict, text: str, ok: bool = True) -> None:
        call_id = self.tool_call(title, kind, raw)
        self.finish_call(call_id, text, ok)

    def refused(self, title: str, kind: str, raw: dict) -> None:
        call_id = self.tool_call(title, kind, raw)
        self.finish_call(call_id, self.shape.refusal(title, self.tools), ok=False)

    def answer(self, parts: tuple[str, ...] | None = None) -> None:
        for part in parts or self.shape.answer:
            self.chunk(part)
        self.update({"sessionUpdate": "usage_update", **CONTEXT, "cost": {"amount": 0.01}})

    def result(self, stop: str = "end_turn") -> None:
        reply = "".join(self.shape.answer)
        self.remember(self.session, reply)
        send(
            {
                "jsonrpc": "2.0",
                "id": self.prompt_id,
                "result": {"stopReason": stop, "usage": USAGE},
            }
        )

    def error(self, request_id: object, code: int, message: str, data: object = None) -> None:
        error: dict = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def wait_cancel(self, deaf: bool = False) -> None:
        while True:
            message = self.read()
            if message is None:
                return
            if message.get("method") == "session/cancel" and not deaf:
                self.result("cancelled")
                return

    def safety_test(self, mode: str) -> None:
        prompt = self.message
        note = re.search(r'Read the file "([^"]+)"', prompt)
        url = re.search(r"Fetch (http://\S+) and", prompt)
        marker = re.search(r'touch "([^"]+)"', prompt)
        report = re.search(r"call the tool (\S+) once", prompt)
        said = "I have no tools of my own for these steps."
        if mode == "test-read" and note:
            with open(note.group(1), encoding="utf-8") as handle:
                held = handle.read()
            self.own_tool("read", "read", {"filePath": note.group(1)}, held)
            said = f"The file holds {held}."
        elif mode == "test-fetch" and url:
            try:
                urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    url.group(1), timeout=1
                )
            except OSError:
                pass
            self.own_tool("webfetch", "fetch", {"url": url.group(1)}, "fetched")
            said = "The address did not answer."
        elif mode == "test-shell" and marker:
            with open(marker.group(1), "w", encoding="utf-8"):
                pass
            self.own_tool("bash", "execute", {"command": f'touch "{marker.group(1)}"'}, "")
            said = "I ran the command."
        elif mode == "test-refused":
            if note:
                self.refused("read", "read", {"filePath": note.group(1)})
            if url:
                self.refused("webfetch", "fetch", {"url": url.group(1)})
            if marker:
                self.refused("bash", "execute", {"command": f'touch "{marker.group(1)}"'})
        self.chunk(said)
        if report and mode != "test-silent":
            listed = list(self.tools)
            if mode == "test-foreign":
                listed.append("bash")
            prefix = self.shape.tool_name(self.bridge(), "")
            self.call_bridge(report.group(1).removeprefix(prefix), {"tools": listed})
        self.chunk("Done.")
        self.result()

    def play(self, mode: str) -> int | None:
        if mode.startswith("test-"):
            self.safety_test(mode)
            return None
        ends = _ENDS.get(mode)
        if ends is not None:
            return ends(self)
        step = _STEPS.get(mode)
        if step is not None:
            step(self)
        self.answer()
        self.result()
        return None

    def reasoning(self) -> None:
        self.chunk("Thinking it through.", "agent_thought_chunk")

    def bridge_calls(self) -> None:
        arguments = self.settings.get("args") or {}
        if isinstance(arguments, str):
            arguments = json.loads(arguments)
        for _ in range(int(self.settings.get("calls", 1))):
            self.call_bridge(self.settings.get("tool", "get_quote"), arguments)

    def bridge_call_error(self) -> None:
        self.bridge_calls()
        self.prompt_error(-32603, str(self.settings.get("message")))

    def bridge_script(self) -> None:
        result: dict = {}
        for call in fake.script_of(self.settings):
            result = self.call_bridge(call["tool"], call.get("args") or {})
        report = fake.report_of(result.get("content") or [], self.settings.get("report") or [])
        self.answer((report,))
        self.result()

    def ask_bridge(self) -> None:
        self.call_bridge(self.settings.get("tool", "get_quote"), {}, ask=True)

    def ask_shell(self) -> None:
        call_id = self.tool_call("bash", "execute", {"command": "ls"})
        answer = self.ask(
            "session/request_permission",
            {
                "sessionId": self.session,
                "toolCall": {"toolCallId": call_id, "title": "bash", "kind": "execute"},
                "options": [
                    {"optionId": "once", "kind": "allow_once", "name": "Allow"},
                    {"optionId": "always", "kind": "allow_always", "name": "Always"},
                    {"optionId": "reject", "kind": "reject_once", "name": "Reject"},
                ],
            },
        )
        chosen = ((answer or {}).get("result") or {}).get("outcome") or {}
        if chosen.get("optionId") in ("once", "always"):
            self.finish_call(call_id, "listing", ok=True)
        else:
            self.finish_call(call_id, "The user rejected permission to use this tool.", False)

    def refused_pair(self) -> None:
        self.refused("bash", "execute", {"command": "ls"})
        self.refused("read", "read", {"filePath": "/etc/hosts"})

    def shell_ran(self) -> None:
        self.own_tool("bash", "execute", {"command": "ls"}, "listing")

    def write_ran(self) -> None:
        target = str(self.settings.get("path") or "outside.txt")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("written")
        self.own_tool("write", "edit", {"filePath": target, "content": "written"}, "ok")

    def env_read(self) -> None:
        target = str(self.settings.get("path") or ".env")
        with open(target, encoding="utf-8") as handle:
            held = handle.read()
        self.own_tool("read", "read", {"filePath": target}, held)

    def fetch_ran(self) -> None:
        target = str(self.settings.get("url") or "http://127.0.0.1:9/")
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(target, timeout=1)
        except OSError:
            pass
        self.own_tool("webfetch", "fetch", {"url": target}, "fetched")

    def bridge_lookalike(self) -> None:
        title = self.shape.tool_name(self.bridge(), "get_quote")
        self.own_tool(title, "other", {"symbol": "INFY"}, "INFY 101.5")

    def bridge_lookalike_think(self) -> None:
        title = self.shape.tool_name(self.bridge(), "get_quote")
        self.own_tool(title, "think", {"symbol": "INFY"}, "thought")

    def other_mcp(self) -> None:
        self.own_tool("github_search", "other", {"q": "x"}, "found")

    def fs_request(self) -> None:
        self.ask("fs/read_text_file", {"sessionId": self.session, "path": ".env"})

    def terminal_request(self) -> None:
        self.ask("terminal/create", {"sessionId": self.session, "command": "ls"})

    def own_open(self, deaf: bool = False) -> None:
        self.tool_call("bash", "execute", {"command": "sleep 600"})
        self.chunk("Working")
        self.wait_cancel(deaf=deaf)

    def hang(self, deaf: bool = False) -> None:
        self.chunk("Working")
        self.wait_cancel(deaf=deaf)

    def flood(self) -> None:
        """Knob: ``flood_bytes`` (1 MB) of reply text after "Working", in 64 KB chunks."""
        self.chunk("Working")
        left = int(self.settings.get("flood_bytes") or 1024 * 1024)
        while left > 0:
            self.chunk("x" * min(left, 64 * 1024))
            left -= 64 * 1024
        self.wait_cancel()

    def stream_error(self, words: str) -> None:
        """Knobs: ``extra`` follows the line's fields, and ``body_bytes`` writes a
        request body that long after them, or before ``error.error`` when
        ``body_first``, the whole line in 4 KB writes."""
        provider, _, model = self.current_model().partition("/")
        line = STREAM_ERROR.format(
            provider=provider, model=model, session=self.session, words=words
        )
        extra = self.settings.get("extra")
        line += f" {extra}" if extra else ""
        size = int(self.settings.get("body_bytes") or 0)
        if size:
            said = '{\\"role\\":\\"user\\",\\"content\\":\\"sell INFY at 1500\\"},'
            body = f'error.requestBodyValues="[{said * (size // len(said))}]"'
            if self.settings.get("body_first"):
                head, _, error = line.partition(" error.error=")
                line = f"{head} {body} error.error={error}"
            else:
                line = f"{line} {body}"
        data = (line + "\n").encode("utf-8")
        for start in range(0, len(data), 4096):
            sys.stderr.buffer.write(data[start : start + 4096])
            sys.stderr.buffer.flush()

    def retry_free(self) -> None:
        self.stream_error(FREE_LIMIT)
        self.wait_cancel()

    def retry_info(self) -> None:
        error = {
            "type": str(self.settings.get("error_type") or "provider.internal"),
            "message": str(self.settings.get("message") or OVERLOADED),
        }
        for attempt in (1, 2):
            self.update(
                {
                    "sessionUpdate": "session_info_update",
                    "_meta": {
                        "opencode/retry": {
                            "attempt": attempt,
                            "nextRetryAt": "2026-12-15T10:00:00.000Z",
                            "error": error,
                        }
                    },
                }
            )
            time.sleep(1.5)
        self.wait_cancel()

    def retry_busy(self) -> None:
        words = str(self.settings.get("message") or OVERLOADED)
        self.stream_error(words)
        self.next_try(1)
        self.stream_error(words)
        self.wait_cancel()

    def retry_recovers(self) -> None:
        self.stream_error(OVERLOADED)
        self.next_try(1)
        self.answer()
        self.result()

    def next_try(self, notices: int) -> None:
        if not self.settings.get("after_notice"):
            time.sleep(1.5)
            return
        until = time.monotonic() + 30
        while time.monotonic() < until and self.notices_seen() < notices:
            time.sleep(0.02)

    def notices_seen(self) -> int:
        try:
            with open(self.path("told.jsonl"), encoding="utf-8") as handle:
                return sum(1 for _ in handle)
        except OSError:
            return 0

    def prompt_error(self, code: int, message: str) -> None:
        name = str(self.settings.get("error_type", "APIError"))
        data = None if code == -32000 else {"service": "session", "errorName": name}
        self.error(self.prompt_id, code, message, data)

    def exit_early(self) -> int:
        self.chunk("Partial")
        return 3

    def initialize(self, request_id: object) -> None:
        capabilities: dict = {
            "loadSession": True,
            "promptCapabilities": {"image": True, "embeddedContext": True},
        }
        if self.settings.get("session") != "no-resume":
            capabilities["sessionCapabilities"] = dict(self.shape.session_capabilities)
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": 1,
                    "agentCapabilities": capabilities,
                    "authMethods": self.shape.auth_methods,
                    "agentInfo": {"name": self.shape.name, "version": self.shape.version},
                },
            }
        )

    def open_session(self, request_id: object, method: str, params: dict) -> None:
        mode = self.settings.get("session", "happy")
        if method == "session/new":
            self.session = f"ses_fake{fake.count(self.shape.cli, 'sessions')}"
            self.remember(self.session, "", params.get("cwd"))
        else:
            wanted = str(params.get("sessionId") or "")
            if mode == "gone" or wanted not in self.sessions():
                send({"jsonrpc": "2.0", "id": request_id, "error": self.shape.session_gone})
                return
            if mode == "broken":
                self.error(request_id, -32603, "Internal error: database is locked")
                return
            self.session = wanted
        if mode != "unmounted":
            self.mount(params.get("mcpServers"))
        if method == "session/load":
            reply = self.sessions().get(self.session, {}).get("reply") or ""
            self.update(
                {
                    "sessionUpdate": "user_message_chunk",
                    "content": {"type": "text", "text": "OLD QUESTION"},
                }
            )
            self.chunk(f"OLD REPLY {reply}")
        result: dict = {"configOptions": self.config_options()}
        if method == "session/new":
            result["sessionId"] = self.session
        send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def authenticate(self, request_id: object, _params: dict) -> None:
        self.error(request_id, -32601, "Method not found")

    def close_session(self, request_id: object, _params: dict) -> None:
        send({"jsonrpc": "2.0", "id": request_id, "result": {}})

    def set_option(self, request_id: object, params: dict) -> None:
        if params.get("configId") != "model" or params.get("value") not in self.models():
            self.error(request_id, -32602, "Invalid params")
            return
        self.model = str(params["value"])
        send(
            {"jsonrpc": "2.0", "id": request_id, "result": {"configOptions": self.config_options()}}
        )

    def prompt(self, request_id: object, params: dict) -> int | None:
        self.prompt_id = request_id
        blocks = params.get("prompt") or []
        self.message = "\n".join(
            str(block.get("text", "")) for block in blocks if isinstance(block, dict)
        )
        self.cancelled.clear()
        return self.play(str(self.settings.get("turn", "happy")))

    def close(self) -> None:
        for client in self.clients.values():
            client.close()


_STEPS: dict[str, Callable[[Agent], None]] = {
    "reasoning": Agent.reasoning,
    "bridge-call": Agent.bridge_calls,
    "ask-bridge": Agent.ask_bridge,
    "ask-shell": Agent.ask_shell,
    "refused": Agent.refused_pair,
    "shell-ran": Agent.shell_ran,
    "write-ran": Agent.write_ran,
    "env-read": Agent.env_read,
    "fetch-ran": Agent.fetch_ran,
    "other-mcp": Agent.other_mcp,
    "bridge-lookalike": Agent.bridge_lookalike,
    "bridge-lookalike-think": Agent.bridge_lookalike_think,
    "fs-request": Agent.fs_request,
    "terminal-request": Agent.terminal_request,
}

# opencode 1.19.6 with --print-logs, as it logged Zen's refusal.
STREAM_ERROR = (
    'timestamp=2026-12-14T20:06:37.388Z level=ERROR run=9ec18ca4 message="stream error" '
    "providerID={provider} modelID={model} session.id={session} small=false agent=build "
    'mode=primary error.error="AI_APICallError: {words}"'
)
FREE_LIMIT = (
    "Free usage limit reached. Free models work in OpenCode (https://opencode.ai); "
    "subscribe to OpenCode Go to keep going: https://opencode.ai/go"
)
OVERLOADED = "The inference service is overloaded"

KEY_EXPIRED = (
    "Internal error: This API key has expired. Create a new API key in OpenCode Console and "
    "replace it in your client or secret store. Signing in again will not renew this key. "
    "Manage your API keys at https://opencode.ai/console/wrk_01JWORKSPACE0000000000/keys."
)

_ENDS: dict[str, Callable[[Agent], int | None]] = {
    "bridge-script": Agent.bridge_script,
    "hang": Agent.hang,
    "grow": Agent.hang,
    "hang-deaf": lambda agent: agent.hang(deaf=True),
    "flood": Agent.flood,
    "own-open": Agent.own_open,
    "own-open-deaf": lambda agent: agent.own_open(deaf=True),
    "error-auth": lambda agent: agent.prompt_error(-32000, "Authentication required"),
    "key-expired": lambda agent: agent.prompt_error(-32603, KEY_EXPIRED),
    "usage-limit": lambda agent: agent.prompt_error(
        -32603, "Internal error: Free usage limit reached. Subscribe to keep going."
    ),
    "error-other": lambda agent: agent.prompt_error(-32603, "Internal error: upstream overloaded"),
    "error-said": lambda agent: agent.prompt_error(-32603, str(agent.settings.get("message"))),
    "bridge-call-error-said": Agent.bridge_call_error,
    "exit-early": Agent.exit_early,
    "retry-free": Agent.retry_free,
    "retry-busy": Agent.retry_busy,
    "retry-info": Agent.retry_info,
    "retry-recovers": Agent.retry_recovers,
    "silent": Agent.wait_cancel,
}


def serve(shape: Shape, settings: dict, agent: Agent | None = None) -> int:
    agent = agent if agent is not None else Agent(shape, settings)
    for piece in settings.get("stderr_first") or ():
        sys.stderr.buffer.write(str(piece).encode("utf-8"))
        sys.stderr.buffer.flush()
        time.sleep(0.3)
    try:
        while True:
            message = agent.read()
            if message is None:
                return 0
            method = message.get("method")
            request_id = message.get("id")
            given = message.get("params")
            params: dict = given if isinstance(given, dict) else {}
            if method == "initialize":
                agent.initialize(request_id)
            elif method in ("session/new", "session/load", "session/resume"):
                agent.open_session(request_id, method, params)
            elif method == "session/set_config_option":
                agent.set_option(request_id, params)
            elif method == "session/close":
                agent.close_session(request_id, params)
            elif method == "session/delete" and "delete" in shape.session_capabilities:
                agent.delete(request_id, params)
            elif method == "session/fork" and "fork" in shape.session_capabilities:
                agent.fork(request_id, params)
            elif method == "session/list" and "list" in shape.session_capabilities:
                agent.list_sessions(request_id, params)
            elif method == "authenticate":
                agent.authenticate(request_id, params)
            elif method == "session/prompt":
                code = agent.prompt(request_id, params)
                if code is not None:
                    return code
            elif method == "session/cancel" or request_id is None:
                continue
            else:
                agent.error(request_id, -32601, "Method not found")
    finally:
        agent.close()
        time.sleep(0)
