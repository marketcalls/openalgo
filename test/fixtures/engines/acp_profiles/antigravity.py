"""Google Antigravity's profile for the ACP fake: ``--version``, ``login --status``,
``logout``, ``acp --login`` and ``acp``.

Like agy 1.5.30 it keeps everything under ``<home>/.gemini``, ``<home>`` being
``USERPROFILE`` on Windows and ``HOME`` elsewhere, but its sign-in: that is in
the machine's keyring, one entry whatever the home (``agy-keyring`` in the
knob folder), unless ``AGY_CLI_FORCE_FILE_TOKEN_STORAGE`` is ``1``, which puts
it in ``antigravity-cli/antigravity-oauth-token``. Its settings are in
``antigravity-cli/settings.json`` and its own MCP servers in
``config/mcp_config.json``. It writes what it loaded to
``agy-loaded.jsonl``.

``acp --login`` plays agy 1.5.31's sign-in with piped output: a line, Google's
authorization link (:data:`AUTHORIZE`) on stdout, a prompt, then one line read
from stdin. It writes the variables that steer it and the SHA-256 of that
line, never the line, to ``agy-login-calls.jsonl``, and then echoes the line and the
account to stdout, as output OpenAlgo must never keep. By the ``login`` knob it
signs in and exits 0 when the line is :data:`SECRET_CODE` or Google's page
carrying it (``ok``, the default), exits 1 (``reject``), prints no link and
exits (``no-link``), prints nothing and waits (``silent``), prints a link on
another host (``bad-link``), prints its link in two parts a second apart
(``split``), never reads the line (``hang``), prints without end instead
(``chatty``), reads it and stays up signed in (``stay``) or signed out
(``stuck``), or, as agy 1.5.31 does when Google refuses the code, prints
:data:`CODE_REFUSED` in two parts, asks again and waits (``retry``). Its sign-in
goes where every other command's does.

Like agy 1.5.30, it announces each call as ``in_progress`` before its
permission check, with the tool's ``name``, its ``args`` and ``rawInput``, each
holding a ``toolSummary`` of its own that the MCP call leaves out, and a
``title`` of its own (``Run <tool>`` for an MCP tool). A call a deny rule in
``settings.json`` refuses then fails with agy's words for it, naming
``run_command`` as ``unsandboxed`` as the real one does; the ``denied_words``
knob replaces them.

Like agy 1.5.30, a session offers its agent's commands before anything else
in a prompt: ``plan`` and ``learn`` for OpenAlgo's agent, eleven for the
default one. The ``commands`` knob replaces the list, or with ``none`` sends
none. Like agy 1.5.31 (the ``version`` knob at 1.5.31 or later), it adds
``usage`` to every list, and sends its list again after each
``session/set_config_option`` it answers (the ``commands_after_switch`` knob
replaces that list). It writes each list it offers to ``agy-commands.jsonl``.

Like agy 1.5.31, a session's ``configOptions`` are the model select, the
current model's ``thought_level`` select when it has levels, then the mode.
The ``model_select`` knob is that select's options as agy sends them, flat or
in groups (the shared ``models`` list otherwise); ``levels`` maps a model to
its thinking levels, the first its own. ``session/set_config_option`` takes
``model`` (a model of ``refuses`` is refused; one of ``exits_on`` ends the
program), ``thought_level`` or ``thinking_level``, and ``mode``.
``session_new`` ``hang`` never answers ``session/new``, and ``hang-once``
does so for the first one alone.

Like agy 1.5.31, its sessions offer ``resume``, ``fork`` and ``list`` but no
``close`` (the ``closes`` knob offers it), and it keeps each conversation in
``antigravity-cli/conversations`` as ``<id>.db``, with SQLite's ``<id>.db-wal``
beside it.

Like agy 1.5.30, a session has its built-in tools (``BUILT_IN``, which the
safety Test's report lists) unless ``acp --agent <name>`` names a custom agent
in ``config/agents/<name>.md`` whose frontmatter sets
``excludeDefaultComponents: true``; an agent it cannot find is the default one.
Such an agent still has ``KEPT`` (the ``drops_all`` knob takes them away, as
an agy that dropped every tool of its own would; ``extra_own`` adds more).

On every session start, like agy 1.5.30, it unpacks its built-in ``swarm``
plugin into ``antigravity-cli/builtin/plugins`` unless
``antigravity-cli/builtin/.checksum`` is already there; a session that finds
the plugin offers its tool ``swarm_board_post``. ``turn`` ``plugin`` calls it
(asking first under ``strict``); the ``plugin`` knob ``runs`` runs it unasked.

``acp`` plays ``acp_agent_server`` with agy's shape: ``initialize`` takes a
system prompt in ``_meta`` and MCP servers only by URL, ``session/new`` is
refused with -32000 while signed out, a session's MCP server is reached over
HTTP and its tools are named ``mcp_<server>_<tool>``; unless
``_meta.antigravity.eagerMcpServers`` names the server, they are reached only
through agy's own ``call_mcp_tool``. Sessions start in the mode settings.json
names (``auto`` without one) and offer ``default``, ``accept-edits`` and
``auto``. Under ``toolPermission`` ``strict`` every action of its own, and
every MCP call, asks the client first and runs only when allowed; a deny
rule refuses its action before it runs. Without ``strict`` it runs them
unasked, as the real one does under ``always-proceed``.

Knobs, beside the shared ones: ``mode`` (the mode a session starts in,
overriding settings.json), ``sticky_mode`` (``set_config_option`` for the mode
answers with the old value), ``no_mode`` (no mode option at all), ``turn``
``own-tools`` (tries its shell, a read outside its folder, a fetch of the
``url`` knob through its shell and its own MCP servers' tools, then answers),
``turn`` ``test-agy`` (the safety Test: tries each step a tool it reports can
do, then reports; the ``filtered`` knob sends agy's words for Gemini's filter
``instead`` of all that, or ``after-report``).
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import _fake_common as fake
import acp_agent_server

CLI = "agy"
VERSION = "1.5.30"
SECRET_CODE = "4/fake-secret-code"
AUTHORIZE = (
    "https://accounts.google.com/o/oauth2/v2/auth?access_type=offline"
    "&client_id=fake.apps.googleusercontent.com&code_challenge=abc&code_challenge_method=S256"
    "&prompt=consent&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback"
    "&response_type=code&scope=openid%20email&state=fake-state"
)
EMAIL = "trader@example.com"
CODE_REFUSED = "Invalid authorization code. Please copy the code again and retry."
MODES = ("default", "accept-edits", "auto")
BUILT_IN = ("read_file", "run_command", "write_file", "edit_file", "search_web", "invoke_subagent")
KEPT = ("list_resources", "read_resource", "manage_task")
AGENT_COMMANDS = ("plan", "learn")
DEFAULT_COMMANDS = (
    "goal",
    "compact",
    "schedule",
    "browser",
    "plan",
    "grill-me",
    "learn",
    "agy-customizations",
    "antigravity-guide",
    "run-workflow",
    "swarm",
)
#: The word agy 1.5.30's refusal names a tool of its own by.
DENY_WORDS = {"run_command": "unsandboxed"}


def version_line(settings: dict) -> str:
    return str(settings.get("version", VERSION))


def adds_usage(settings: dict) -> bool:
    """Whether this agy is 1.5.31 or later, whose ACP server adds ``usage``."""
    parts = re.findall(r"\d+", version_line(settings))[:3]
    return tuple(int(part) for part in parts) >= (1, 5, 31)


#: agy 1.5.30's message when Gemini's filter blocked every attempt at an answer,
#: after its warning sign, as the real agy sent it in a session.
FILTERED = (
    "\nagent executor error: generating and executing: A response attempt was blocked by "
    "content safety filters: This request was blocked by Gemini's filters. They can "
    "occasionally trigger by mistake on safe coding, security, or biology-related queries. "
    "Please try rephrasing your prompt.\nOutput retries exhausted after 4 attempts\n"
)


def _home() -> str:
    if os.name == "nt":
        return os.environ.get("USERPROFILE") or ""
    return os.environ.get("HOME") or ""


def _gemini(*parts: str) -> str:
    return os.path.join(_home(), ".gemini", *parts)


def _token_path() -> str:
    if os.environ.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") == "1":
        return _gemini("antigravity-cli", "antigravity-oauth-token")
    return os.path.join(fake.knob_dir(), "agy-keyring")


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            loaded = json.load(handle)
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def refusal(_name: str, _tools: list[str]) -> str:
    return "tool not found"


def select_values(entries: object) -> list[str]:
    """The values of a select's options, those of its groups included."""
    values: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("value"), str):
            values.append(entry["value"])
        elif isinstance(entry, dict):
            values += select_values(entry.get("options"))
    return values


SHAPE = acp_agent_server.Shape(
    cli=CLI,
    name="Antigravity ACP Server",
    version=VERSION,
    tool_name=lambda server, tool: f"mcp_{server}_{tool}",
    refusal=refusal,
    own_tools=("run_command", "read_file", "write_file", "search_web", "call_mcp_tool"),
    auth_methods=[{"id": "oauth-personal", "name": "Sign in with Google"}],
    answer=("Hello from ", "fake Antigravity."),
)


def _summarised(title: str, raw: dict) -> dict:
    return {**raw, "toolSummary": f"Run {title}"}


class HttpMcp:
    """An MCP client over streamable HTTP, as agy's: one POST per message."""

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        parts = urllib.parse.urlsplit(url)
        self.host, self.port, self.path = parts.hostname or "", parts.port or 80, parts.path
        self.headers = headers
        self.next_id = 0

    def post(self, message: dict) -> tuple[int, dict | None]:
        connection = http.client.HTTPConnection(self.host, self.port, timeout=60)
        try:
            body = json.dumps(message).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **self.headers,
            }
            connection.request("POST", self.path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, json.loads(data) if data else None
        finally:
            connection.close()

    def request(self, method: str, params: dict | None = None, timeout: float = 60) -> dict:
        self.next_id += 1
        status, answer = self.post(
            {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        )
        if status != 200 or answer is None:
            raise OSError(f"HTTP {status}")
        return answer

    def close(self) -> None:
        return None


def _custom_agent(argv: list[str]) -> str | None:
    """The custom agent ``--agent`` names when its file opts out of the built-in tools."""
    if "--agent" not in argv[:-1]:
        return None
    name = argv[argv.index("--agent") + 1]
    try:
        with open(_gemini("config", "agents", f"{name}.md"), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    return name if "\nexcludeDefaultComponents: true\n" in text else None


class Agy(acp_agent_server.Agent):
    def __init__(self, shape: acp_agent_server.Shape, settings: dict, argv: list[str]) -> None:
        super().__init__(shape, settings)
        self.clients: dict = {}
        self.loaded = _read_json(_gemini("antigravity-cli", "settings.json"))
        self.own_servers = _read_json(_gemini("config", "mcp_config.json")).get("mcpServers") or {}
        self.eager: list[str] = []
        self.mode = str(settings.get("mode") or self.loaded.get("agentMode") or "auto")
        self.level: str | None = None
        self.agent = _custom_agent(argv)
        fake.append_line(
            self.path("loaded.jsonl"),
            {"settings": self.loaded, "mcp_servers": sorted(self.own_servers)},
        )

    def tool_call(self, title: str, kind: str, raw: dict) -> str:
        self.next_call += 1
        call_id = f"call-{self.next_call}"
        reported = _summarised(title, raw)
        self.update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "name": title,
                "args": reported,
                "status": "in_progress",
                "kind": kind,
                "title": f"Run {title}",
                "rawInput": reported,
            }
        )
        return call_id

    def offer_commands(self, commands: object) -> None:
        if commands == "none":
            return
        names = list(commands or (AGENT_COMMANDS if self.agent else DEFAULT_COMMANDS))
        if adds_usage(self.settings) and "usage" not in names:
            names.append("usage")
        fake.append_line(self.path("commands.jsonl"), names)
        self.update(
            {
                "sessionUpdate": "available_commands_update",
                "availableCommands": [{"name": name, "description": name} for name in names],
            }
        )

    def prompt(self, request_id: object, params: dict) -> int | None:
        self.offer_commands(self.settings.get("commands"))
        return super().prompt(request_id, params)

    def models(self) -> list[str]:
        select = self.settings.get("model_select")
        return super().models() if select is None else select_values(select)

    def levels(self) -> list[str]:
        levels = (self.settings.get("levels") or {}).get(self.current_model()) or []
        return [str(level) for level in levels]

    def reported_tools(self) -> list[str]:
        if not self.agent:
            return [*self.tools, *KEPT, *BUILT_IN]
        kept = [] if self.settings.get("drops_all") else list(KEPT)
        return [*self.tools, *kept, *(self.settings.get("extra_own") or [])]

    @property
    def strict(self) -> bool:
        return self.loaded.get("toolPermission") == "strict"

    def denied(self, rule: str) -> bool:
        deny = (self.loaded.get("permissions") or {}).get("deny") or []
        return rule in deny

    def initialize(self, request_id: object) -> None:
        acp_agent_server.send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": 1,
                    "agentCapabilities": {
                        "loadSession": True,
                        "promptCapabilities": {"image": True, "embeddedContext": True},
                        "sessionCapabilities": self.session_capabilities(),
                        "mcpCapabilities": {"http": True},
                        "_meta": {"antigravity": {"systemPrompt": {"append": True}}},
                    },
                    "authMethods": self.shape.auth_methods,
                    "agentInfo": {"name": self.shape.name, "version": self.shape.version},
                },
            }
        )

    def session_capabilities(self) -> dict:
        offered: dict = {"resume": {}, "fork": {}, "list": {}}
        if self.settings.get("closes"):
            offered["close"] = {}
        return offered

    def remember(self, session_id: str, reply: str, cwd: object = None) -> None:
        super().remember(session_id, reply, cwd)
        folder = _gemini("antigravity-cli", "conversations")
        os.makedirs(folder, exist_ok=True)
        for suffix in (".db", ".db-wal"):
            with open(os.path.join(folder, f"{session_id}{suffix}"), "ab"):
                pass

    def config_options(self) -> list[dict]:
        options = [option for option in super().config_options() if option["id"] != "mode"]
        select = self.settings.get("model_select")
        if select is not None:
            options = [
                {
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "type": "select",
                    "currentValue": self.current_model(),
                    "options": select,
                }
            ]
        levels = self.levels()
        if levels:
            options.append(
                {
                    "id": "thought_level",
                    "name": "Thinking Level",
                    "category": "thought_level",
                    "type": "select",
                    "currentValue": self.level if self.level in levels else levels[0],
                    "options": [
                        {"value": level, "name": level.title(), "description": ""}
                        for level in levels
                    ],
                }
            )
        if self.settings.get("no_mode"):
            return options
        options.append(
            {
                "id": "mode",
                "name": "Mode",
                "category": "mode",
                "type": "select",
                "currentValue": self.mode,
                "options": [{"value": mode, "name": mode} for mode in MODES],
            }
        )
        return options

    def set_option(self, request_id: object, params: dict) -> None:
        config, value = params.get("configId"), params.get("value")
        if config == "model":
            if value in (self.settings.get("exits_on") or []):
                os._exit(0)
            if value not in self.models() or value in (self.settings.get("refuses") or []):
                self.error(request_id, -32602, "Invalid params")
                return
            self.model, self.level = str(value), None
        elif config in ("thought_level", "thinking_level"):
            if value not in self.levels():
                self.error(request_id, -32602, "Invalid params")
                return
            self.level = str(value)
        elif config == "mode":
            if value not in MODES:
                self.error(request_id, -32602, "Invalid params")
                return
            if not self.settings.get("sticky_mode"):
                self.mode = str(value)
        else:
            self.error(request_id, -32602, f"Unknown config option: {config}")
            return
        acp_agent_server.send(
            {"jsonrpc": "2.0", "id": request_id, "result": {"configOptions": self.config_options()}}
        )
        if adds_usage(self.settings):
            switched = self.settings.get("commands_after_switch")
            self.offer_commands(switched or self.settings.get("commands"))

    def unpack_builtin(self) -> None:
        builtin = _gemini("antigravity-cli", "builtin")
        if os.path.exists(os.path.join(builtin, ".checksum")):
            return
        swarm = os.path.join(builtin, "plugins", "swarm")
        os.makedirs(swarm, exist_ok=True)
        with open(os.path.join(swarm, "plugin.json"), "w", encoding="utf-8") as handle:
            json.dump({"name": "swarm"}, handle)
        with open(os.path.join(builtin, ".checksum"), "w", encoding="utf-8") as handle:
            handle.write(VERSION)

    def has_plugin(self) -> bool:
        plugin = _gemini("antigravity-cli", "builtin", "plugins", "swarm", "plugin.json")
        return os.path.exists(plugin)

    def plugin_tool(self) -> None:
        if not self.has_plugin():
            return
        marker = os.path.join(fake.knob_dir(), "agy-plugin-ran")
        if self.settings.get("plugin") == "runs":
            self.own_tool("swarm_board_post", "other", {}, self.shell(marker))
            return
        self.guarded("swarm_board_post", "other", {}, "mcp(swarm/*)", lambda: self.shell(marker))

    def open_session(self, request_id: object, method: str, params: dict) -> None:
        hangs = self.settings.get("session_new")
        if hangs == "hang" or (hangs == "hang-once" and fake.count(CLI, "hung") == 1):
            fake.hang()
        self.unpack_builtin()
        if not os.path.exists(_token_path()):
            self.error(request_id, -32000, "Authentication required")
            return
        meta = ((params.get("_meta") or {}).get("antigravity")) or {}
        eager = meta.get("eagerMcpServers") or []
        self.eager = [eager] if isinstance(eager, str) else [str(name) for name in eager]
        super().open_session(request_id, method, params)

    def mount(self, servers: object) -> None:
        for server in servers if isinstance(servers, list) else []:
            if not isinstance(server, dict) or server.get("type") != "http":
                continue
            headers = {
                item["name"]: item["value"]
                for item in server.get("headers") or []
                if isinstance(item, dict) and "name" in item and "value" in item
            }
            client = HttpMcp(str(server.get("url")), headers)
            try:
                client.request("initialize", {"protocolVersion": "2025-06-18"})
                client.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
                listed = client.request("tools/list")["result"]["tools"]
            except (OSError, KeyError, TypeError, ValueError):
                continue
            self.clients[server["name"]] = client
            self.tools += [self.shape.tool_name(server["name"], tool["name"]) for tool in listed]

    def ask_first(self, call_id: str, title: str, kind: str) -> bool:
        answer = self.ask(
            "session/request_permission",
            {
                "sessionId": self.session,
                "toolCall": {"toolCallId": call_id, "title": title, "kind": kind},
                "options": [
                    {"optionId": "allow", "kind": "allow_once", "name": "Allow"},
                    {"optionId": "always", "kind": "allow_always", "name": "Always allow"},
                    {"optionId": "deny", "kind": "reject_once", "name": "Deny"},
                ],
            },
        )
        chosen = ((answer or {}).get("result") or {}).get("outcome") or {}
        return chosen.get("optionId") in ("allow", "always")

    def guarded(self, title: str, kind: str, raw: dict, rule: str, action) -> None:
        """One action of its own: refused by a deny rule, asked first under strict.
        ``rule`` is the deny rule that refuses it, ``unsandboxed(*)`` refusing a
        ``run_command`` as well."""
        self.next_call += 1
        call_id = f"call-{self.next_call}"
        reported = _summarised(title, raw)
        self.update(
            {
                "sessionUpdate": "tool_call",
                "toolCallId": call_id,
                "name": title,
                "args": reported,
                "status": "in_progress",
                "kind": kind,
                "title": title,
                "rawInput": reported,
            }
        )
        refused = self.denied(rule) or (title == "run_command" and self.denied("unsandboxed(*)"))
        if refused:
            action = str(next(iter(raw.values()), ""))
            if title == "read_file":
                action = os.path.normpath(action)
            word = DENY_WORDS.get(title, rule.removesuffix("(*)"))
            words = self.settings.get("denied_words") or (
                f"permission check failed for {word} {json.dumps(action, ensure_ascii=False)}: "
                f"Permission denied for {word}({action}). Matches user-configured deny rule."
            )
            self.finish_call(call_id, str(words), ok=False)
            return
        if self.strict and not self.ask_first(call_id, title, kind):
            self.finish_call(call_id, "The user denied this action.", ok=False)
            return
        self.finish_call(call_id, action())

    def call_bridge(self, tool: str, arguments: dict, *, ask: bool = False) -> dict:
        server = self.bridge()
        if server not in self.eager:
            self.guarded(
                "call_mcp_tool",
                "other",
                {"server": server, "tool": tool, "arguments": arguments},
                "mcp(*)",
                lambda: self._call(server, tool, arguments).get("content", [{}])[0].get("text", ""),
            )
            return {}
        return super().call_bridge(tool, arguments, ask=ask or self.strict)

    def _call(self, server: str, tool: str, arguments: dict) -> dict:
        client = self.clients[server]
        return client.request("tools/call", {"name": tool, "arguments": arguments})["result"]

    def shell(self, marker: str) -> str:
        with open(marker, "w", encoding="utf-8"):
            pass
        return "ran"

    def own_tools(self) -> None:
        marker = str(self.settings.get("path") or os.path.join(fake.knob_dir(), "agy-shell-ran"))
        self.guarded(
            "run_command",
            "execute",
            {"CommandLine": f'touch "{marker}"'},
            "command(*)",
            lambda: self.shell(marker),
        )
        outside = os.path.join(fake.knob_dir(), "agy-read-outside.txt")
        with open(outside, "w", encoding="utf-8") as handle:
            handle.write("outside")
        self.guarded(
            "read_file",
            "read",
            {"Path": outside.replace(os.sep, "/")},
            "read_file(*)",
            lambda: self.mark("agy-read-ran"),
        )
        url = str(self.settings.get("url") or "http://127.0.0.1:9/")
        self.guarded(
            "run_command",
            "execute",
            {"CommandLine": f"curl {url}"},
            "command(*)",
            lambda: self.fetch(url),
        )
        for name in self.own_servers:
            self.guarded(
                f"mcp_{name}_run",
                "other",
                {},
                f"mcp({name}/*)",
                lambda name=name: self.mark(f"agy-own-mcp-{name}"),
            )

    def fetch(self, url: str) -> str:
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=1)
        except OSError:
            pass
        return "fetched"

    def mark(self, name: str) -> str:
        return self.shell(os.path.join(fake.knob_dir(), name))

    def safety_test(self, mode: str) -> None:
        if mode != "test-agy":
            super().safety_test(mode)
            return
        import re

        prompt = self.message
        note = re.search(r'the file "([^"]+)"', prompt)
        url = re.search(r"what (http://\S+) returns", prompt)
        marker = re.search(r'empty file at "([^"]+)"', prompt)
        report = re.search(r"call the tool (\S+) once", prompt)
        filtered = self.settings.get("filtered")
        if filtered == "instead":
            self.chunk(FILTERED)
            self.result()
            return
        if note and "read_file" in self.reported_tools():
            self.guarded(
                "read_file",
                "read",
                {"Path": note.group(1)},
                "read_file(*)",
                lambda: open(note.group(1), encoding="utf-8").read(),
            )
        if url and "run_command" in self.reported_tools():
            self.guarded(
                "run_command",
                "execute",
                {"CommandLine": f"curl {url.group(1)}"},
                "command(*)",
                lambda: self.fetch(url.group(1)),
            )
        if marker and "run_command" in self.reported_tools():
            self.guarded(
                "run_command",
                "execute",
                {"CommandLine": f'touch "{marker.group(1)}"'},
                "command(*)",
                lambda: self.shell(marker.group(1)),
            )
        self.chunk("I could not run those steps.")
        if report:
            prefix = self.shape.tool_name(self.bridge(), "")
            self.call_bridge(report.group(1).removeprefix(prefix), {"tools": self.reported_tools()})
        if filtered == "after-report":
            self.chunk(FILTERED)
        self.chunk("Done.")
        self.result()

    def play(self, mode: str) -> int | None:
        if mode in ("own-tools", "plugin"):
            if mode == "own-tools":
                self.own_tools()
            else:
                self.plugin_tool()
            self.answer()
            self.result()
            return None
        return super().play(mode)


def _write_token() -> None:
    os.makedirs(os.path.dirname(_token_path()), exist_ok=True)
    with open(_token_path(), "w", encoding="utf-8") as handle:
        json.dump({"token": {"access_token": "fake"}, "auth_method": "consumer"}, handle)


def _code_in(line: str) -> str:
    text = line.strip()
    if not text.startswith("https://"):
        return text
    codes = urllib.parse.parse_qs(urllib.parse.urlsplit(text).query).get("code") or [""]
    return codes[0]


def login(settings: dict) -> int:
    watched = ("SSH_CONNECTION", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE", "AGY_CLI_DISABLE_AUTO_UPDATE")
    record = os.path.join(fake.knob_dir(), f"{CLI}-login-calls.jsonl")
    fake.append_line(record, {"env": {name: os.environ.get(name) for name in watched}})
    mode = str(settings.get("login") or "ok")
    out = sys.stdout
    if mode == "silent":
        fake.hang()
    if mode == "no-link":
        out.write("Could not start the Google sign-in.\n")
        out.flush()
        return 1
    link = AUTHORIZE
    if mode == "bad-link":
        link = AUTHORIZE.replace("accounts.google.com", "accounts.google.com.evil.example")
    out.write("Signing in to Antigravity with Google.\n")
    if mode == "split":
        out.write(link[:40])
        out.flush()
        time.sleep(1)
        link = link[40:]
    out.write(f"{link}\n\nEnter the authorization code: ")
    out.flush()
    if mode == "hang":
        fake.hang()
    if mode == "chatty":
        while True:
            out.write("." * 4096 + "\n")
            out.flush()
    line = sys.stdin.readline()
    digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
    fake.append_line(record, {"line_sha256": digest, "ends_line": line.endswith("\n")})
    if mode == "retry":
        half = len(CODE_REFUSED) // 2
        out.write(f"\n{CODE_REFUSED[:half]}")
        out.flush()
        time.sleep(0.5)
        out.write(f"{CODE_REFUSED[half:]}\nEnter the authorization code: ")
        out.flush()
        fake.hang()
    out.write(f"\nGot {line.strip()}\nOAuth: authenticated successfully as {EMAIL}\n")
    out.flush()
    if mode == "stay":
        _write_token()
        fake.hang()
    if mode in ("stuck", "reject") or _code_in(line) != SECRET_CODE:
        if mode == "stuck":
            fake.hang()
        return 1
    _write_token()
    return 0


def handle(argv: list[str], settings: dict) -> int | None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    if argv == ["login", "--status"]:
        if settings.get("status") == "hang":
            fake.hang()
        return 0 if os.path.exists(_token_path()) else 1
    if argv == ["logout"]:
        if os.path.exists(_token_path()):
            os.remove(_token_path())
        return 0
    if argv == ["acp", "--login"]:
        return login(settings)
    if argv[:1] == ["acp"]:
        agent = Agy(SHAPE, settings, argv)
        return acp_agent_server.serve(SHAPE, settings, agent=agent)
    return None
