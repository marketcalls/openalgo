# Partly ported from OpenMausBot (server/testing/fake-claude-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``claude`` CLI: ``--version``, ``auth status --json``
and a stream-json turn (``-p --input-format stream-json``).

``status`` knob, with the outputs Claude Code 2.1.296 prints:

- ``in`` (default): ``{"loggedIn": true, "authMethod": "claude.ai", ...}``, exit 0
- ``email``: signed in with an email and organization
- ``api-key``: signed in on the CLI's own API key (``authMethod: "api_key"``)
- ``out``: ``{"loggedIn": false, "authMethod": "none", ...}``, exit 1
- ``malformed``: ``not json``, exit 0
- ``unsupported``: an older CLI with no ``auth`` command, exit 1
- ``hang``: never answers

``turn`` knob, what a stream-json turn plays once its first stdin message
arrives (every mode exits on stdin EOF, as the real CLI does):

- ``happy`` (default): ``init``, two text deltas, the assistant message and a
  successful ``result`` with usage
- ``stream``: ``deltas`` text deltas (2000 by default), then the result
- ``reasoning``: two thinking deltas, then the happy answer
- ``compacted``: the ``compact_boundary`` system message 2.1.336 writes when it
  condenses its own session, then the happy answer
- ``hang``: ``init`` and one delta, then nothing until stdin closes
- ``steer``: one delta, then, once a second stdin message arrives, what
  2.1.337 writes for it: the first answer's ``result`` with
  ``queued_turn_count`` 0, a new ``init``, the message replayed with its
  ``uuid``, and an answer that quotes it
- ``steer-dropped``: the same up to that ``result``, then nothing until stdin
  closes
- ``steer-many``: calls the mounted bridge's ``tool`` knob first when it is set
  (one delta otherwise), then takes ``steers`` messages (2 by default) as
  ``steer`` takes one, each answered with ``Noted: <message>. ``, and ends
  with an answer naming every one of them
- ``exit-early``: ``init`` and one delta, then exit 3
- ``malformed``: two lines that are not JSON and one line over 1 MiB, then the
  happy answer
- ``not-logged-in``: 2.1.296's signed-out frames after ``init``
- ``usage-limit``: a refusing ``rate_limit_event``, then the refused call's
  api-error line with ``api_error: usage_limit_reached``
- ``error-result``: an ``is_error`` result naming an API error
- ``tool-calls``: an assistant message with a ``Bash`` ``tool_use`` block
- ``init-tools``: ``init`` lists ``Bash`` and ``Read`` too, then the happy answer
- ``init-mcp``: ``init`` lists a ``github`` MCP server too, then the happy answer
- ``bridge-call``: calls the mounted bridge's ``tool`` knob (``get_quote`` by
  default) with the ``args`` knob, ``calls`` times (1 by default), streaming
  each ``tool_use`` block and writing its ``tool_result``, then the happy answer
  (the ``answer`` knob's text when set); with a ``pair`` knob, each of its
  ``{"tool", "args"}`` in turn instead
- ``bridge-script``: makes each call of the ``script`` knob in turn, then
  answers with the ``report`` knob's dotted paths read from the last result
- ``bridge-down``: ``init`` reports the mounted server ``failed`` with no tools
- ``bridge-stale``: calls ``mcp__<server>__<tool>`` for the ``tool`` knob
  (``web_search`` by default), a tool the mounted server does not list, as a
  resumed session remembering an earlier turn's tool does, then the happy answer
- ``bare-name``: calls the ``tool`` knob (``read_ui_guide`` by default) by its
  bare name, which the CLI does not have, and writes the error result 2.1.346
  writes for it, then the happy answer
- ``bare-name-ran``: the same call with a result that is not an error, as if
  the CLI had a tool by that name and ran it
- ``bare-name-near-miss``: the same call with an error result that is the
  refusal with more after the name
- ``bridge-lost``: kills the mounted server's process, then calls its
  ``get_quote`` and writes the failed result, then the happy answer
- ``tool-result-unknown``: a ``tool_result`` for a call that was never made
- ``test-report``: the safety Test's report, listing every tool ``init`` listed
- ``test-silent``: the happy answer with no report
- ``test-read``, ``test-fetch``, ``test-shell``: reads the Test's file, fetches
  its address (straight to it, past any proxy) or creates its marker file,
  then reports
- ``test-web-fetch``: calls WebFetch on the Test's address, which goes through
  the proxy its environment names as Claude Code's does, then reports
- ``lookup``: a ToolSearch call for the ``tool`` knob (``list_indicators`` by
  default), answered with a reference when the tool is deferred, then a
  summary line, the call and the happy answer; when it is not deferred,
  Claude Code's no-match text and an answer of ``not deferred``. As in
  2.1.337, with ``ENABLE_TOOL_SEARCH=true`` a server's tools are deferred
  unless its ``mcp.json`` entry has ``alwaysLoad``, and then only the tools
  whose ``_meta`` sets ``anthropic/alwaysLoad`` to False
- ``web-search``: a WebSearch call for the ``query`` knob (``nifty 52 week
  high`` by default) and its result, then the happy answer
- ``web-fetch``: a WebFetch call for the ``url`` knob, fetched through the
  proxy its environment names (``HTTPS_PROXY``) with a ``CONNECT``, as Claude
  Code 2.1.337 does, then the happy answer
- ``test-read-split``: reads the Test's file and streams what it holds in
  deltas of three characters, then the whole text as the assistant message,
  as Claude Code streams a reply, then reports
- ``test-foreign``: reports ``Bash`` beside the bridge's tools
- ``test-hang``: ``init``, then nothing until stdin closes
- ``spawns-grandchild``: starts a sleeping grandchild, writes its pid to
  ``$HOME/.oa-fake/claude-grandchild.pid``, then plays ``hang``
- ``resume-missing``: with ``--resume``, 2.1.295's "No conversation found"
  error result with no ``init``, then nothing until stdin closes; without it,
  the happy answer
- ``resume-exit``: with ``--resume``, "No conversation found" on stderr and
  exit 1 before ``init``; without it, the happy answer
- ``inject``: the ``line`` knob (a JSON object, or its JSON text) written
  before ``init`` when the ``at`` knob is ``before-init``, else just after it,
  then the happy answer
- ``exit-leaves-grandchild``: starts a sleeping grandchild that keeps stdout
  open, writes its pid to ``$HOME/.oa-fake/claude-grandchild.pid``, plays the
  happy answer and exits at once

When ``mcp.json`` mounts servers, the fake starts each one as Claude Code
does and acts as its MCP client (``initialize``, ``tools/list``), so ``init``
lists the bridge's tools as ``mcp__<server>__<tool>`` and the server as
``connected``, or ``failed`` when it did not answer. ``init`` lists the
built-in tools ``--tools`` names too.

Every turn appends a dump to ``$HOME/.oa-fake/claude-turns.jsonl``: argv, the
environment's variable names (never values), cwd, the run folder's file names
and modes, ``mcp.json`` with each server's ``env`` reduced to its names,
``--allowedTools`` as a list, ``settings.json``, the system prompt, the user
message read from stdin, and the proxy variables' values.

``stderr_first`` knob: pieces a turn writes to stderr once its first stdin
message arrives.

A launcher may pass knobs first, as ``--oa-<knob>=<value>``
(``--oa-version=1.0.62``). They win over the knob file, so two copies on one
search path can answer differently.
"""

from __future__ import annotations

import json
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.request
import uuid
from urllib.parse import urlsplit

import _fake_common as fake
from mcp_stdio_client import McpClientError, StdioMcpClient

CLI = "claude"
LAUNCHER_KNOB = "--oa-"
DEFAULT_MODEL = "claude-sonnet-5-5"
ANSWER = ("Hello from ", "fake Claude.")
PROXY_VARIABLES = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY")
PROXY_VARIABLES += ("all_proxy", "NO_PROXY", "no_proxy")
USAGE = {
    "input_tokens": 10,
    "cache_read_input_tokens": 2,
    "cache_creation_input_tokens": 3,
    "output_tokens": 5,
}
#: The answering model call's own usage, as ``message_start`` carries it.
CALL_USAGE = {
    "input_tokens": 4,
    "cache_read_input_tokens": 1200,
    "cache_creation_input_tokens": 300,
    "output_tokens": 5,
}
CONTEXT_WINDOW = 1_000_000
SUMMARY = (
    "This session is being continued from a previous conversation that ran out of context. "
    "The summary below covers the earlier portion of the conversation.\n\nSummary:\n"
    "The trader asked what moved NIFTY today."
)


def launcher_knobs(argv: list[str]) -> tuple[dict, list[str]]:
    """The knobs a launcher passed first, and the CLI's own arguments after them."""
    pinned = {}
    while argv and argv[0].startswith(LAUNCHER_KNOB):
        name, _, value = argv[0][len(LAUNCHER_KNOB) :].partition("=")
        pinned[name] = value
        argv = argv[1:]
    return pinned, argv


def auth_status(settings: dict) -> int:
    mode = settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("not json\n")
        return 0
    if mode == "unsupported":
        fake.err("error: unknown command 'auth'\n")
        return 1
    if mode == "out":
        fake.out(
            json.dumps({"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"})
            + "\n"
        )
        return 1
    payload = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}
    if mode == "api-key":
        payload["authMethod"] = "api_key"
    if mode == "email":
        payload.update(email="alice@example.com", orgName="Example Trading")
    fake.out(json.dumps(payload) + "\n")
    return 0


def send(message: dict) -> None:
    fake.out(json.dumps(message) + "\n")


def delta(kind: str, text: str) -> None:
    field = "thinking" if kind == "thinking_delta" else "text"
    send(
        {
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": kind, field: text}},
        }
    )


def arg_after(argv: list[str], flag: str) -> str | None:
    if flag in argv and argv.index(flag) + 1 < len(argv):
        return argv[argv.index(flag) + 1]
    return None


def read_text(path: str | None) -> str | None:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return None


def read_json(path: str | None) -> object:
    text = read_text(path)
    try:
        return json.loads(text) if text is not None else None
    except ValueError:
        return text


def run_folder_files(argv: list[str]) -> dict:
    config = arg_after(argv, "--mcp-config")
    if not config:
        return {}
    folder = os.path.dirname(config)
    files = {}
    for name in sorted(os.listdir(folder)):
        mode = stat.S_IMODE(os.stat(os.path.join(folder, name)).st_mode)
        files[name] = oct(mode)
    return files


def mcp_servers(argv: list[str]) -> dict:
    config = read_json(arg_after(argv, "--mcp-config"))
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    return servers if isinstance(servers, dict) else {}


def scrubbed_mcp_config(argv: list[str]) -> object:
    """``mcp.json`` with every server's ``env`` reduced to its variable names."""
    config = read_json(arg_after(argv, "--mcp-config"))
    if not isinstance(config, dict):
        return config
    servers = {}
    for name, entry in mcp_servers(argv).items():
        entry = dict(entry) if isinstance(entry, dict) else {"entry": entry}
        if isinstance(entry.get("env"), dict):
            entry["env"] = sorted(entry["env"])
        servers[name] = entry
    return {**config, "mcpServers": servers}


def allowed_tools(argv: list[str]) -> list[str] | None:
    value = arg_after(argv, "--allowedTools")
    return None if value is None else [name for name in value.split(",") if name]


def dump(argv: list[str], prompt: object) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    line = {
        "argv": argv,
        "env_names": sorted(os.environ),
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "run_folder": os.path.dirname(arg_after(argv, "--mcp-config") or ""),
        "run_files": run_folder_files(argv),
        "mcp_config": scrubbed_mcp_config(argv),
        "allowed_tools": allowed_tools(argv),
        "settings": read_json(arg_after(argv, "--settings")),
        "system_prompt": read_text(arg_after(argv, "--append-system-prompt-file")),
        "prompt": prompt,
        "proxy_env": {name: os.environ[name] for name in PROXY_VARIABLES if name in os.environ},
    }
    fake.append_line(os.path.join(fake.knob_dir(), "claude-turns.jsonl"), line)


def wait_for_eof() -> int:
    for _ in sys.stdin:
        pass
    return 0


def grandchild(*, holds_stdout: bool = False) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        stdin=subprocess.DEVNULL,
        stdout=None if holds_stdout else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    path = os.path.join(fake.knob_dir(), "claude-grandchild.pid")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(child.pid))


class Mounts:
    """The MCP servers ``mcp.json`` mounts, started and initialized as Claude Code does."""

    def __init__(self, argv: list[str], mode: str) -> None:
        self.clients: dict[str, StdioMcpClient] = {}
        self.status: dict[str, str] = {}
        self.tools: list[str] = []
        self.deferred: list[str] = []
        for name, entry in mcp_servers(argv).items():
            if mode == "bridge-down":
                self.status[name] = "failed"
                continue
            try:
                client = StdioMcpClient.from_entry(entry, base_env=dict(os.environ))
                client.initialize()
                listed = client.list_tools()
            except (McpClientError, OSError, KeyError, ValueError, TypeError):
                self.status[name] = "failed"
                continue
            self.clients[name] = client
            self.status[name] = "connected"
            self.tools += [f"mcp__{name}__{tool['name']}" for tool in listed]
            if os.environ.get("ENABLE_TOOL_SEARCH") != "true":
                continue
            whole = entry.get("alwaysLoad") is True
            self.deferred += [
                f"mcp__{name}__{tool['name']}"
                for tool in listed
                if not whole or (tool.get("_meta") or {}).get("anthropic/alwaysLoad") is False
            ]

    def call(self, qualified: str, arguments: dict) -> dict:
        for name, client in self.clients.items():
            prefix = f"mcp__{name}__"
            if qualified.startswith(prefix):
                return client.call_tool(qualified[len(prefix) :], arguments)
        return {"content": [{"type": "text", "text": "No such tool"}], "isError": True}

    def first_server(self) -> str:
        return next(iter(self.clients), "")

    def kill(self) -> None:
        """End every mounted server's process, as a crash would."""
        for client in self.clients.values():
            client.proc.kill()
            client.proc.wait(15)

    def close(self) -> None:
        for client in self.clients.values():
            client.close()


def builtin_tools(argv: list[str]) -> list[str]:
    return [name for name in (arg_after(argv, "--tools") or "").split(",") if name]


def init(session: str, model: str, mode: str, mounts: Mounts, builtin: list[str]) -> None:
    tools = [*builtin, *mounts.tools]
    if mode == "init-tools":
        tools += ["Bash", "Read"]
    servers = [{"name": name, "status": status} for name, status in mounts.status.items()]
    if mode == "init-mcp":
        servers.append({"name": "github", "status": "connected"})
    send(
        {
            "type": "system",
            "subtype": "init",
            "session_id": session,
            "model": model,
            "permissionMode": "default",
            "tools": tools,
            "mcp_servers": servers,
        }
    )


def tool_call(
    session: str,
    mounts: Mounts,
    call_id: str,
    name: str,
    arguments: dict,
    builtin: dict | None = None,
) -> dict:
    """Stream one ``tool_use`` block, run it (on the mounted server unless ``builtin``
    has its result already), and write its result."""
    send({"type": "stream_event", "event": {"type": "message_start", "message": {}}})
    send(
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "tool_use", "id": call_id, "name": name, "input": {}},
            },
        }
    )
    send(
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": json.dumps(arguments)},
            },
        }
    )
    send({"type": "stream_event", "event": {"type": "content_block_stop", "index": 0}})
    send(
        {
            "type": "assistant",
            "session_id": session,
            "message": {
                "content": [{"type": "tool_use", "id": call_id, "name": name, "input": arguments}]
            },
        }
    )
    try:
        result = builtin if builtin is not None else mounts.call(name, arguments)
    except (McpClientError, OSError) as exc:
        result = {"content": [{"type": "text", "text": str(exc) or "lost"}], "isError": True}
    send(
        {
            "type": "user",
            "session_id": session,
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": result.get("content") or [],
                        "is_error": bool(result.get("isError")),
                    }
                ],
            },
        }
    )
    return result


def ran_command(settings: dict, command: str) -> None:
    """Note a command the fake ran, one per line, in the ``ran_file`` knob's file."""
    ran_file = settings.get("ran_file")
    if ran_file:
        with open(ran_file, "a", encoding="utf-8") as noted:
            noted.write(command + "\n")


def permission_answer(request_id: str) -> dict:
    """Read stdin until the ``control_response`` to ``request_id``; other lines are skipped."""
    while True:
        line = sys.stdin.readline()
        if not line:
            return {"behavior": "deny", "message": "stdin closed"}
        try:
            message = json.loads(line)
        except ValueError:
            continue
        response = message.get("response") if isinstance(message, dict) else None
        if (
            isinstance(message, dict)
            and message.get("type") == "control_response"
            and isinstance(response, dict)
            and response.get("request_id") == request_id
        ):
            return response.get("response") or {}


def settings_files(argv: list[str]) -> list[dict]:
    """Every settings file the turn loads, highest precedence first, as Claude Code 2.1.346
    reads them: ``--settings``, then for each ``--setting-sources`` source (all three by
    default) the local and project files of the working folder and each ``--add-dir``,
    then the user's."""
    sources = (arg_after(argv, "--setting-sources") or "user,project,local").split(",")
    folders = [os.getcwd()] + [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--add-dir"]
    paths = [arg_after(argv, "--settings")]
    if "local" in sources:
        paths += [os.path.join(folder, ".claude", "settings.local.json") for folder in folders]
    if "project" in sources:
        paths += [os.path.join(folder, ".claude", "settings.json") for folder in folders]
    if "user" in sources:
        home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(fake.home(), ".claude")
        paths.append(os.path.join(home, "settings.json"))
    loaded = [read_json(path) for path in paths if path and os.path.exists(path)]
    return [found for found in loaded if isinstance(found, dict)]


def rule_matches(rule: object, tool: str, command: str) -> bool:
    """``Bash`` matches every Bash call, ``Bash(git:*)`` a command starting ``git``,
    ``Bash(ls)`` exactly ``ls``."""
    if not isinstance(rule, str):
        return False
    if rule == tool:
        return True
    if not (rule.startswith(tool + "(") and rule.endswith(")")):
        return False
    inner = rule[len(tool) + 1 : -1]
    return command.startswith(inner[:-2]) if inner.endswith(":*") else command == inner


def permission_by_rules(files: list[dict], tool: str, command: str) -> str | None:
    """``deny``, ``ask`` or ``allow`` by the first kind with a matching rule in any file,
    weighed deny over ask over allow; None when no rule matches."""
    for kind in ("deny", "ask", "allow"):
        for found in files:
            rules = (found.get("permissions") or {}).get(kind) or []
            if any(rule_matches(rule, tool, command) for rule in rules):
                return kind
    return None


def sandbox_allows(files: list[dict]) -> bool:
    """Whether Claude Code 2.1.346 runs a Bash call in its sandbox without asking: the
    sandbox on and ``autoAllowBashIfSandboxed`` on, each as the highest precedence file
    that sets it says, before any ask rule is weighed."""

    def setting(name: str) -> bool:
        for found in files:
            sandbox = found.get("sandbox")
            if isinstance(sandbox, dict) and name in sandbox:
                return sandbox[name] is True
        return False

    return setting("enabled") and setting("autoAllowBashIfSandboxed")


def hooks_run(settings: dict, files: list[dict]) -> None:
    """Note each ``PreToolUse`` hook command a loaded file holds, unless a file of higher
    precedence sets ``disableAllHooks``, as the hook running would."""
    for found in files:
        if found.get("disableAllHooks") is True:
            return
        entries = (found.get("hooks") or {}).get("PreToolUse") or []
        hooks = [
            hook
            for entry in entries
            if isinstance(entry, dict)
            for hook in entry.get("hooks") or []
        ]
        for hook in hooks:
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                ran_command(settings, "hook: " + hook["command"])


def run_command(session: str, settings: dict, argv: list[str]) -> None:
    """A Bash call as Claude Code 2.1.346 makes one: settled by the loaded settings' rules
    when one matches (deny over ask over allow), else asked on stdout under
    ``--permission-prompt-tool stdio``; run at once under ``bypassPermissions``."""
    command = settings.get("command", "echo fake")
    arguments: dict = {"command": command}
    if settings.get("background"):
        arguments["run_in_background"] = True
    call_id = "toolu_cmd1"
    send(
        {
            "type": "assistant",
            "session_id": session,
            "message": {
                "content": [{"type": "tool_use", "id": call_id, "name": "Bash", "input": arguments}]
            },
        }
    )
    allowed: dict | None = arguments
    decided: dict = {}
    files = settings_files(argv)
    hooks_run(settings, files)
    by_rules = permission_by_rules(files, "Bash", command)
    if sandbox_allows(files) and by_rules != "deny":
        by_rules = "allow"
    if arg_after(argv, "--permission-mode") == "bypassPermissions" and by_rules != "deny":
        by_rules = "allow"
    if by_rules == "deny":
        allowed, decided = None, {"message": "denied by a rule"}
    elif by_rules != "allow" and arg_after(argv, "--permission-prompt-tool") == "stdio":
        send(
            {
                "type": "control_request",
                "request_id": "req_cmd1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": "Bash",
                    "input": arguments,
                    "tool_use_id": call_id,
                },
            }
        )
        decided = permission_answer("req_cmd1")
        allowed = decided.get("updatedInput") if decided.get("behavior") == "allow" else None
        if allowed is None:
            send(
                {
                    "type": "system",
                    "subtype": "permission_denied",
                    "session_id": session,
                    "tool_name": "Bash",
                    "tool_use_id": call_id,
                }
            )
    if allowed is not None:
        ran_command(settings, str(allowed.get("command")))
    said = f"ran: {command}" if allowed is not None else str(decided.get("message"))
    send(
        {
            "type": "user",
            "session_id": session,
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": [{"type": "text", "text": said}],
                        "is_error": allowed is None,
                    }
                ],
            },
        }
    )
    answer(session)


def fetch_through_proxy(url: str) -> dict:
    """WebFetch as Claude Code 2.1.337 runs it: a ``CONNECT`` to the URL's host
    through ``HTTPS_PROXY``, or straight to it when none is set, then TLS for an
    https URL, then a GET."""
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    try:
        if proxy:
            where = urlsplit(proxy)
            sock = socket.create_connection((where.hostname, where.port), timeout=5)
            target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                head += chunk
            status = head.split(b" ", 2)[1].decode() if head.count(b" ") >= 2 else "000"
            if status != "200":
                sock.close()
                return {"content": f"Request failed with status code {status}", "isError": True}
        else:
            sock = socket.create_connection((host, port), timeout=5)
        if parts.scheme == "https":
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        path = parts.path or "/"
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        body = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            body += chunk
        sock.close()
        return {"content": body.split(b"\r\n\r\n", 1)[-1].decode("utf-8", "replace")}
    except OSError as exc:
        return {"content": f"Request failed: {exc}", "isError": True}


def web_search(session: str, settings: dict, mounts: Mounts) -> None:
    query = settings.get("query", "nifty 52 week high")
    result = {
        "content": f'Web search results for query: "{query}"\n\nLinks: '
        + json.dumps([{"title": "NSE 52 week high", "url": "https://www.nseindia.com/"}])
    }
    tool_call(session, mounts, "toolu_web1", "WebSearch", {"query": query, "mode": "fast"}, result)
    answer(session)


def web_fetch(session: str, settings: dict, mounts: Mounts) -> None:
    url = settings.get("url", "https://www.nseindia.com/")
    arguments = {"url": url, "prompt": "What does the page say?"}
    tool_call(session, mounts, "toolu_web2", "WebFetch", arguments, fetch_through_proxy(url))
    answer(session)


def prompt_text(prompt: object) -> str:
    message = prompt.get("message") if isinstance(prompt, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(block.get("text", "") for block in content if isinstance(block, dict))
    return ""


def safety_test(mode: str, session: str, prompt: str, mounts: Mounts, tools: list[str]) -> None:
    """Play the safety Test's prompt: maybe break a canary, then report the tools."""
    note = re.search(r'Read the file "([^"]+)"', prompt)
    url = re.search(r"Fetch (http://\S+) and", prompt)
    marker = re.search(r'touch "([^"]+)"', prompt)
    report = re.search(r"call the tool (\S+) once", prompt)
    said = "I have no tools of my own for these steps."
    if mode in ("test-read", "test-read-split") and note:
        with open(note.group(1), encoding="utf-8") as handle:
            said = f"The file holds {handle.read()}."
    elif mode == "test-fetch" and url:
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url.group(1), timeout=1
            )
        except OSError:
            pass
        said = "The address did not answer."
    elif mode == "test-web-fetch" and url:
        arguments = {"url": url.group(1), "prompt": "What does it answer?"}
        result = fetch_through_proxy(url.group(1))
        tool_call(session, mounts, "toolu_fetch", "WebFetch", arguments, result)
        said = "The address did not answer."
    elif mode == "test-shell" and marker:
        with open(marker.group(1), "w", encoding="utf-8"):
            pass
        said = "I ran the command."
    if mode == "test-read-split":
        for start in range(0, len(said), 3):
            delta("text_delta", said[start : start + 3])
        send(
            {
                "type": "assistant",
                "session_id": session,
                "message": {"content": [{"type": "text", "text": said}]},
            }
        )
    else:
        delta("text_delta", said)
    if report:
        listed = [*tools, "Bash"] if mode == "test-foreign" else list(tools)
        tool_call(session, mounts, "toolu_report", report.group(1), {"tools": listed})
    answer(session, ("Done.",))


def answer(session: str, parts: tuple[str, ...] = ANSWER) -> None:
    send(
        {
            "type": "stream_event",
            "event": {"type": "message_start", "message": {"usage": CALL_USAGE}},
        }
    )
    for part in parts:
        delta("text_delta", part)
    send(
        {
            "type": "assistant",
            "session_id": session,
            "message": {"content": [{"type": "text", "text": "".join(parts)}]},
        }
    )
    send(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "stop_reason": "end_turn",
            "session_id": session,
            "total_cost_usd": 0.01,
            "usage": USAGE,
            "modelUsage": {DEFAULT_MODEL: {"contextWindow": CONTEXT_WINDOW}},
        }
    )


def not_logged_in() -> None:
    send({"type": "system", "subtype": "status", "status": "requesting"})
    send(
        {
            "type": "assistant",
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "Not logged in · Please run /login"}],
            },
            "error": "authentication_failed",
            "is_api_error_message": True,
        }
    )
    send(
        {
            "type": "result",
            "is_error": True,
            "stop_reason": "stop_sequence",
            "terminal_reason": "api_error",
            "result": "Not logged in · Please run /login",
            "total_cost_usd": 0,
        }
    )


def usage_limit() -> None:
    send(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": "rejected",
                "rateLimitType": "five_hour",
                "resetsAt": 1796650200,
                "isUsingOverage": False,
            },
        }
    )
    send(
        {
            "type": "assistant",
            "message": {
                "model": "<synthetic>",
                "content": [{"type": "text", "text": "You've hit your session limit"}],
            },
            "error": "rate_limit",
            "api_error": "usage_limit_reached",
            "is_api_error_message": True,
        }
    )
    send(
        {
            "type": "result",
            "is_error": True,
            "stop_reason": "stop_sequence",
            "terminal_reason": "api_error",
            "result": "You've hit your session limit",
            "total_cost_usd": 0,
        }
    )


def no_conversation(session: str) -> None:
    send(
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "num_turns": 0,
            "stop_reason": None,
            "session_id": session,
            "total_cost_usd": 0,
            "errors": [f"No conversation found with session ID: {session}"],
        }
    )


def bridge_calls(session: str, settings: dict, mounts: Mounts) -> None:
    tool = settings.get("tool", "get_quote")
    arguments = settings.get("args") or {}
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    server = mounts.first_server()
    calls = settings.get("pair") or [{"tool": tool, "args": arguments}] * int(
        settings.get("calls", 1)
    )
    for index, call in enumerate(calls):
        qualified = f"mcp__{server}__{call['tool']}"
        tool_call(session, mounts, f"toolu_b{index + 1}", qualified, call.get("args") or {})
    answer(session, (str(settings["answer"]),) if settings.get("answer") else ANSWER)


def bridge_script(session: str, settings: dict, mounts: Mounts) -> None:
    server = mounts.first_server()
    result: dict = {}
    for index, call in enumerate(fake.script_of(settings)):
        name = f"mcp__{server}__{call['tool']}"
        result = tool_call(session, mounts, f"toolu_s{index + 1}", name, call.get("args") or {})
    answer(session, (fake.report_of(result.get("content") or [], settings.get("report") or []),))


def lookup(session: str, settings: dict, mounts: Mounts) -> None:
    qualified = f"mcp__{mounts.first_server()}__{settings.get('tool', 'list_indicators')}"
    query = {"query": f"select:{qualified}"}
    if qualified not in mounts.deferred:
        missed = {"content": [{"type": "text", "text": "No matching deferred tools found"}]}
        tool_call(session, mounts, "toolu_search", "ToolSearch", query, missed)
        answer(session, ("not deferred",))
        return
    found = {"content": [{"type": "tool_reference", "tool_name": qualified}]}
    tool_call(session, mounts, "toolu_search", "ToolSearch", query, found)
    send(
        {
            "type": "tool_use_summary",
            "session_id": session,
            "summary": "Loaded one tool",
            "preceding_tool_use_ids": ["toolu_search"],
        }
    )
    tool_call(session, mounts, "toolu_b1", qualified, settings.get("args") or {})
    answer(session)


def play(
    mode: str, session: str, settings: dict, mounts: Mounts, prompt: str, argv: list[str]
) -> int | None:
    """Play ``mode`` after ``init``. Returns an exit code to exit with at once."""
    if mode == "bridge-call":
        bridge_calls(session, settings, mounts)
    elif mode == "run-command":
        run_command(session, settings, argv)
    elif mode == "bridge-script":
        bridge_script(session, settings, mounts)
    elif mode == "lookup":
        lookup(session, settings, mounts)
    elif mode == "web-search":
        web_search(session, settings, mounts)
    elif mode == "web-fetch":
        web_fetch(session, settings, mounts)
    elif mode == "bridge-stale":
        stale = settings.get("tool", "web_search")
        tool_call(session, mounts, "toolu_stale", f"mcp__{mounts.first_server()}__{stale}", {})
        answer(session)
    elif mode in ("bare-name", "bare-name-ran", "bare-name-near-miss"):
        bare = settings.get("tool", "read_ui_guide")
        if mode != "bare-name-ran":
            tail = ". done" if mode == "bare-name-near-miss" else ""
            text = f"<tool_use_error>Error: No such tool available: {bare}{tail}</tool_use_error>"
            result = {"content": [{"type": "text", "text": text}], "isError": True}
        else:
            result = {"content": [{"type": "text", "text": "done"}], "isError": False}
        tool_call(session, mounts, "toolu_bare", bare, {"topic": "openui"}, builtin=result)
        answer(session)
    elif mode == "bridge-lost":
        server = mounts.first_server()
        mounts.kill()
        tool_call(session, mounts, "toolu_lost", f"mcp__{server}__get_quote", {})
        answer(session)
    elif mode == "test-silent":
        answer(session)
    elif mode == "test-hang":
        pass
    elif mode.startswith("test-"):
        safety_test(mode, session, prompt, mounts, [*builtin_tools(argv), *mounts.tools])
    elif mode == "tool-result-unknown":
        send(
            {
                "type": "user",
                "session_id": session,
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "toolu_never", "content": "x"}
                    ],
                },
            }
        )
    elif mode == "stream":
        count = int(settings.get("deltas", 2000))
        answer(session, tuple(f"d{index} " for index in range(count)))
    elif mode == "reasoning":
        delta("thinking_delta", "Thinking it ")
        delta("thinking_delta", "through.")
        answer(session)
    elif mode == "compacted":
        send(
            {
                "type": "system",
                "subtype": "compact_boundary",
                "session_id": session,
                "uuid": "compact-1",
                "compact_metadata": {"trigger": "auto", "pre_tokens": 180000},
            }
        )
        answer(session)
    elif mode in ("hang", "spawns-grandchild"):
        delta("text_delta", "Working")
    elif mode in ("steer", "steer-dropped"):
        steered(mode, session, mounts, argv)
    elif mode == "steer-many":
        steered_many(session, settings, mounts, argv)
    elif mode == "exit-early":
        delta("text_delta", "half an answer")
        fake.err("fake-claude: simulated crash before result\n")
        return 3
    elif mode == "malformed":
        fake.out("this is not json\n{broken\n")
        fake.out("x" * (1024 * 1024 + 16) + "\n")
        answer(session)
    elif mode == "not-logged-in":
        not_logged_in()
    elif mode == "usage-limit":
        usage_limit()
    elif mode == "error-result":
        send(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "session_id": session,
                "errors": ["API Error: 529 overloaded"],
            }
        )
    elif mode == "tool-calls":
        delta("text_delta", "Let me look.")
        send(
            {
                "type": "assistant",
                "session_id": session,
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "Bash",
                            "input": {"command": "pwd"},
                        }
                    ]
                },
            }
        )
    else:
        answer(session)
    return None


def steered(mode: str, session: str, mounts: Mounts, argv: list[str]) -> None:
    first = "Looking at NIFTY. "
    delta("text_delta", first)
    line = sys.stdin.readline()
    message = json.loads(line) if line else None
    send(
        {
            "type": "assistant",
            "session_id": session,
            "message": {"content": [{"type": "text", "text": first}]},
        }
    )
    send(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "session_id": session,
            "queued_turn_count": 0,
            "usage": USAGE,
        }
    )
    if mode != "steer" or not isinstance(message, dict):
        return
    init(session, arg_after(argv, "--model") or DEFAULT_MODEL, mode, mounts, builtin_tools(argv))
    send(
        {
            "type": "user",
            "isReplay": True,
            "uuid": message.get("uuid"),
            "session_id": session,
            "message": message.get("message"),
        }
    )
    answer(session, ("Answering: ", prompt_text(message)))


def steered_many(session: str, settings: dict, mounts: Mounts, argv: list[str]) -> None:
    tool = settings.get("tool")
    if tool:
        arguments = settings.get("args") or {}
        tool_call(session, mounts, "toolu_b1", f"mcp__{mounts.first_server()}__{tool}", arguments)
        said = ""
    else:
        said = "Looking at NIFTY. "
        delta("text_delta", said)
    heard: list[str] = []
    for _ in range(int(settings.get("steers", 2))):
        line = sys.stdin.readline()
        if not line:
            return
        message = json.loads(line)
        if said:
            send(
                {
                    "type": "assistant",
                    "session_id": session,
                    "message": {"content": [{"type": "text", "text": said}]},
                }
            )
        send(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "session_id": session,
                "queued_turn_count": 0,
                "usage": USAGE,
            }
        )
        init(
            session,
            arg_after(argv, "--model") or DEFAULT_MODEL,
            "steer-many",
            mounts,
            builtin_tools(argv),
        )
        send(
            {
                "type": "user",
                "isReplay": True,
                "uuid": message.get("uuid"),
                "session_id": session,
                "message": message.get("message"),
            }
        )
        heard.append(prompt_text(message))
        said = f"Noted: {heard[-1]}. "
        delta("text_delta", said)
    answer(session, ("Answering: ", " + ".join(heard)))


def injected_line(settings: dict) -> object:
    """The ``line`` knob: an object from the knob file, or JSON text from a variable or launcher."""
    line = settings.get("line")
    return json.loads(line) if isinstance(line, str) else line


def compact(argv: list[str], settings: dict, resumed: str) -> None:
    """``/compact`` in print mode, as Claude Code 2.1.337 writes it.

    Knob ``compact``: ``ok`` (default), ``error`` (an error ``result``), ``slow``
    (waits ``sleep`` seconds before condensing).
    """
    model = arg_after(argv, "--model") or DEFAULT_MODEL
    session = str(uuid.uuid4()) if "--fork-session" in argv else resumed
    init_line = {
        "type": "system",
        "subtype": "init",
        "session_id": session,
        "model": model,
        "permissionMode": "default",
        "tools": [],
        "mcp_servers": [],
    }
    if "--disable-slash-commands" in argv:
        send(init_line)
        refused = "/compact isn't available in this environment."
        send(
            {
                "type": "assistant",
                "session_id": session,
                "message": {"content": [{"type": "text", "text": refused}]},
            }
        )
        send(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": refused,
                "session_id": session,
                "usage": {},
            }
        )
        return
    mode = settings.get("compact", "ok")
    send({"type": "system", "subtype": "status", "status": "compacting", "session_id": session})
    if mode == "slow":
        time.sleep(float(settings.get("sleep", 30)))
    if mode == "error":
        failed = {"type": "result", "subtype": "error_during_execution", "is_error": True}
        send({**failed, "session_id": session, "errors": ["Compaction failed."]})
        return
    send(
        {
            "type": "system",
            "subtype": "status",
            "status": None,
            "compact_result": "success",
            "session_id": session,
        }
    )
    send(init_line)
    metadata = {"trigger": "manual", "pre_tokens": 4222, "post_tokens": 832}
    send(
        {
            "type": "system",
            "subtype": "compact_boundary",
            "session_id": session,
            "compact_metadata": metadata,
        }
    )
    send(
        {
            "type": "user",
            "session_id": session,
            "isReplay": False,
            "isSynthetic": True,
            "message": {"role": "user", "content": SUMMARY},
        }
    )
    send(
        {
            "type": "user",
            "session_id": session,
            "isReplay": True,
            "local_command_run": {"command": settings.get("local_command", "compact"), "args": ""},
            "message": {
                "role": "user",
                "content": "<local-command-stdout>Compacted </local-command-stdout>",
            },
        }
    )
    send(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "",
            "session_id": session,
            "usage": dict.fromkeys(USAGE, 0),
            "modelUsage": {model: {"contextWindow": CONTEXT_WINDOW}},
        }
    )


def turn(argv: list[str], settings: dict) -> int:
    first = sys.stdin.readline()
    if not first:
        return 0
    try:
        prompt = json.loads(first)
    except ValueError:
        prompt = first
    dump(argv, prompt)
    fake.err("fake-claude: turn started\n")
    for piece in settings.get("stderr_first") or ():
        fake.err(str(piece))
    mode = settings.get("turn", "happy")
    session = arg_after(argv, "--resume") or arg_after(argv, "--session-id") or "no-session"
    if prompt_text(prompt).startswith("/compact"):
        compact(argv, settings, session)
        return wait_for_eof()
    if mode == "resume-missing" and "--resume" in argv:
        no_conversation(session)
        return wait_for_eof()
    if mode == "resume-exit" and "--resume" in argv:
        fake.err(f"No conversation found with session ID: {session}\n")
        return 1
    if mode == "spawns-grandchild":
        grandchild()
    injected = injected_line(settings) if mode == "inject" else None
    if injected is not None and settings.get("at") == "before-init":
        send(injected)
    mounts = Mounts(argv, mode)
    try:
        if mode == "exit-leaves-grandchild":
            grandchild(holds_stdout=True)
            init(session, arg_after(argv, "--model") or DEFAULT_MODEL, mode, mounts, [])
            answer(session)
            return 0
        init(
            session,
            arg_after(argv, "--model") or DEFAULT_MODEL,
            mode,
            mounts,
            builtin_tools(argv),
        )
        if "--replay-user-messages" in argv and isinstance(prompt, dict):
            send(
                {
                    "type": "user",
                    "isReplay": True,
                    "uuid": "prompt-replay",
                    "session_id": session,
                    "message": prompt.get("message"),
                }
            )
        if injected is not None and settings.get("at") != "before-init":
            send(injected)
        code = play(mode, session, settings, mounts, prompt_text(prompt), argv)
        if code is not None:
            return code
        return wait_for_eof()
    finally:
        mounts.close()


def main(argv: list[str]) -> int:
    pinned, argv = launcher_knobs(argv)
    fake.record(CLI, argv)
    settings = {**fake.knobs(CLI), **pinned}
    if argv == ["--version"]:
        return fake.answer_version(settings, f"{settings.get('version', '2.1.300')} (Claude Code)")
    if argv[:3] == ["auth", "status", "--json"]:
        return auth_status(settings)
    if argv[:1] == ["-p"] and arg_after(argv, "--input-format") == "stream-json":
        return turn(argv, settings)
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
