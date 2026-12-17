# Partly ported from OpenMausBot (server/testing/fake-codex-login-cli.ts, fake-codex-app-server.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``codex`` CLI: ``--version``, ``login status``,
``login --device-auth``, ``logout`` and ``app-server``: ``model/list`` and a turn.

``status`` knob, with the outputs codex-cli 0.160.1 and 0.165.0 print (to
stderr, as the CLI does):

- ``in`` (default): ``Logged in using ChatGPT``, exit 0
- ``api-key``: ``Logged in using an API key - sk-proj-***ABCD``, exit 0
- ``api-key-new``: ``API key configured - sk-proj-***ABCD``, exit 0
- ``out``: ``Not logged in``, exit 1
- ``error``: ``Error checking login status: ...``, exit 1
- ``malformed``: an answer nobody can read, exit 0
- ``hang``: never answers

The login prints the page and code the way codex-cli 0.16x does, with its
terminal colours, to stderr; ``fake_device_login.py`` has the ``login`` and
``logout`` knobs.

``app-server`` speaks NDJSON JSON-RPC on stdin and stdout, as codex-cli 0.169.0
does, and appends every message it receives to ``$HOME/.oa-fake/codex-rpc.jsonl``.
``models`` knob, for ``model/list``:

- ``pages`` (default): two pages, the first with a hidden model
- ``error``: a JSON-RPC error
- ``hang``: never answers
- ``exit``: exits after answering ``initialize``
- ``noise``: before its first page, a line that is not JSON, a notification,
  an answer to no request, a request of its own and a line over 1 MiB
- ``loop``: a cursor that never ends
- ``empty``: no models

A turn: ``initialize``, ``config/read``, ``thread/start`` or ``thread/resume``,
``turn/start`` and ``turn/interrupt``, as codex-cli 0.174.0 answers them. The
``-c`` overrides on the command line are read into the configuration
``config/read`` returns, over the operator's own, which holds a model provider
whose ``auth.command`` carries :data:`CONFIG_SECRET`. ``thread/start`` starts
every enabled server named ``oa_*`` as Codex does and reports its startup, and
reports the execution environments ``thread/start`` asked for (the local one
when none were named, and always on ``thread/resume``, as Codex does).

- ``ambient``: the name of an MCP server in the operator's configuration, with
  :data:`CONFIG_SECRET` in its ``env``; switching off a server the
  configuration does not have exits with "invalid transport", as Codex does.
- ``config``: ``clean`` (default), ``feature-on`` (``shell_tool`` stays on),
  ``subagents-on`` (``multi_agent_v2`` keeps its native tools),
  ``web-search``, ``notify``, ``provider``, ``loud-feature`` (``chronicle``
  on unless switched off), ``ambient-stays`` (the ambient server stays on),
  ``bridge-moved`` (the bridge's arguments differ), ``unreadable`` (an error
  carrying :data:`CONFIG_SECRET`).
- ``own_sandbox``: ``blocked`` makes ``sandbox linux -- true`` fail as bubblewrap
  does under Docker's default seccomp profile; it starts otherwise.
- ``sandbox``: ``read-only`` (default), ``loose`` (``workspaceWrite``),
  ``network``, ``never`` (``approvalPolicy: never``) or ``reviewer``
  (``approvalsReviewer: auto_review``).
- ``bridge_start``: ``ready`` (default), ``early`` (reported before the
  ``thread/start`` answer), ``failed`` or ``silent`` (never reported).
- ``turn``: ``happy`` (default), ``early`` (two deltas before the
  ``turn/start`` answer), ``reasoning``, ``messages`` (a streamed message, one
  only completed, then the answer), ``compacted`` (a ``contextCompaction``
  item, then the answer), ``stream`` (``deltas`` deltas),
  ``bridge-call`` (``tool``, ``args``, ``calls`` as in ``fake_claude.py``),
  ``bridge-script`` (``script`` and ``report`` as in ``fake_claude.py``),
  ``bridge-pair`` (each ``{"tool", "args"}`` of the ``pair`` knob started and
  run through the bridge, then every one completed, in order),
  ``approvals`` (every request Codex can make, the answers appended to
  ``$HOME/.oa-fake/codex-answers.jsonl``, then the happy answer),
  ``command-ran`` (a command and its output), ``command-unasked`` (a command
  that completed), ``patch-declined`` (a file change, declined),
  ``web-search`` (a search that starts and never ends), ``web-searched`` (a
  search and a page opened, each started and completed as codex-cli 0.174.0
  writes them, then the happy answer), ``hook``,
  ``other-mcp`` (a call on a ``github`` server), ``other-thread`` (a command on
  another thread), ``hang`` (one delta, then waits for ``turn/interrupt``),
  ``steer`` (one delta, then answers ``turn/steer`` and completes with an
  answer quoting it), ``steer-refused`` (answers ``turn/steer`` with an error,
  then completes),
  ``hang-deaf`` (ignores it), ``error``, ``model-refused``, ``not-logged-in``,
  ``usage-limit`` (the plan's limit, with Codex's reset words),
  ``exit-early``, ``malformed``, and the safety Test's ``test-report``,
  ``test-foreign``, ``test-codex-tools`` (Codex's own inert tools too),
  ``test-web-tools`` (``web_search`` and ``web__run`` too),
  ``test-silent``, ``test-read``, ``test-fetch`` (straight to the address,
  past any proxy) and ``test-shell``.
- ``trusted``: the folders the operator trusts as projects. ``config/read``
  with ``includeLayers`` lists a project layer for each ``.codex`` folder from
  its ``cwd`` up to the project's root (the nearest folder holding ``.git``,
  else the ``cwd``), with a ``disabledReason`` unless that root is trusted, as
  codex-cli 0.174.0 does.

- ``windows_sandbox``: the ``[windows] sandbox`` of the operator's own
  configuration, which a ``-c windows.sandbox=...`` override replaces; the
  user layer ``config/read`` lists carries it, and a ``sessionFlags`` layer
  first carries the override, as codex-cli 0.174.0 lists them.
- ``windows``: Codex on Windows, where codex-cli 0.174.0 with no
  ``windows.sandbox`` in effect runs commands with no sandbox and reports a
  thread asked for ``workspace-write`` as ``readOnly``.
- ``windows_sandbox_unknown``: a Codex that does not know ``windows.sandbox``:
  ``config/read`` leaves it out whatever the overrides say.
- ``exec_sandbox``: what ``command/exec`` lets a command write: ``policy``
  (default: its work folder, the policy's ``writableRoots``, and the temporary
  folders and ``/tmp`` unless the policy leaves them out), ``temp`` (the
  temporary folders even when the policy leaves them out), ``none`` (anything),
  ``read-only`` (nothing) or ``missing`` (no ``command/exec`` at all). With
  ``windows`` and no ``windows.sandbox`` in effect it lets anything through.
  ``exec_delay``: seconds ``command/exec`` takes.
- ``escalation``: the command's approval asks to leave Codex's sandbox:
  ``retry`` (codex-cli 0.174.0's retry after its sandbox blocked the command)
  or ``widen`` (more folders than the sandbox allows); ``elsewhere`` asks to run
  the command in the work folder's parent.

``stderr_first``: pieces ``app-server`` writes to stderr as it starts.

A command's output is ``ran in <cwd>``, or the ``output`` knob, streamed in two
deltas cut in its middle, as Codex streams output in pieces cut anywhere.

A command runs without asking when a ``prefix_rule`` in a ``.rules`` file of
``$CODEX_HOME/rules`` (``~/.codex/rules``) allows its first word, as
codex-cli 0.174.0 lets an exec-policy allow rule do.

A resumed thread reports the usage it carried before the turn, as Codex does.
Thread ids are kept in ``$HOME/.oa-fake/codex-threads.json``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

import _fake_common as fake
import fake_device_login
from mcp_stdio_client import McpClientError, StdioMcpClient

CLI = "codex"

PAGE = "https://auth.openai.com/codex/device"
CODE = "0CSG-0IXIM"
OFF_ALLOWLIST = "https://evil.example/codex/device"
CONFIG_SECRET = "sk-fake-config-secret-0123456789"
CARRIED = {"inputTokens": 5000, "outputTokens": 300, "cachedInputTokens": 4000}
TURN_USAGE = {"inputTokens": 1200, "outputTokens": 40, "cachedInputTokens": 1000}
CONTEXT_WINDOW = 272_000
ANSWER = ("Hello from ", "fake Codex.")
WINDOWS_SANDBOX = "windows.sandbox"
REDIRECT = re.compile(r'>\s*"?([^"\r\n;&|]+?)"?\s*(?=$|[\r\n;&|])', re.M)
RETRY_UNSANDBOXED = "command failed; retry without sandbox?"
INLINE_DISABLE = re.compile(r'"((?:[^"\\]|\\.)*)"\s*=\s*\{\s*enabled\s*=\s*false\s*\}')


def render_prompt(page: str, code: str) -> str:
    return (
        "\nWelcome to Codex [v0.174.0]\n"
        "Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
        "1. Open this link in your browser and sign in to your account\n"
        f"   \x1b[94m{page}\x1b[0m\n\n"
        "2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n"
        f"   \x1b[94m{code}\x1b[0m\n\n"
        "\x1b[90mDevice codes are a common phishing target. Never share this code.\x1b[0m\n"
    )


def login_status(settings: dict) -> int:
    mode = fake.session(CLI) or settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "api-key":
        fake.err("Logged in using an API key - sk-proj-***ABCD\n")
        return 0
    if mode == "api-key-new":
        fake.err("API key configured - sk-proj-***ABCD\n")
        return 0
    if mode == "out":
        fake.err("Not logged in\n")
        return 1
    if mode == "error":
        fake.err("Error checking login status: failed to parse auth state\n")
        return 1
    if mode == "malformed":
        fake.out("<<<unexpected>>>\n")
        return 0
    fake.err("Logged in using ChatGPT\n")
    return 0


MODEL_PAGES = {
    None: {
        "data": [
            {"id": "gpt-6-luna", "displayName": "GPT-6-Luna", "isDefault": True, "hidden": False},
            {"id": "codex-review", "displayName": "Review", "isDefault": False, "hidden": True},
        ],
        "nextCursor": "page-2",
    },
    "page-2": {
        "data": [
            {
                "id": "gpt-5.6-luna",
                "displayName": "GPT-5.6-Luna",
                "isDefault": False,
                "hidden": False,
            }
        ],
        "nextCursor": None,
    },
}


def send(message: dict) -> None:
    fake.out(json.dumps(message) + "\n")


def keep(message: dict) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    fake.append_line(os.path.join(fake.knob_dir(), "codex-rpc.jsonl"), message)


def keep_answer(method: str, message: dict) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    line = {"method": method, "result": message.get("result"), "error": message.get("error")}
    fake.append_line(os.path.join(fake.knob_dir(), "codex-answers.jsonl"), line)


def play_noise() -> None:
    fake.out("this is not json\n")
    send({"jsonrpc": "2.0", "method": "remoteControl/status/changed", "params": {}})
    send({"jsonrpc": "2.0", "id": 999, "result": {}})
    send({"jsonrpc": "2.0", "id": "server-1", "method": "item/tool/requestUserInput", "params": {}})
    fake.out("x" * (1024 * 1024 + 16) + "\n")


def model_page(mode: str, cursor: object) -> dict:
    if mode == "loop":
        return {"data": MODEL_PAGES[None]["data"], "nextCursor": "again"}
    if mode == "empty":
        return {"data": [], "nextCursor": None}
    return MODEL_PAGES.get(cursor, {"data": [], "nextCursor": None})


def overrides(argv: list[str]) -> list[tuple[str, str]]:
    pairs = []
    for index, arg in enumerate(argv[:-1]):
        if arg == "-c":
            key, _, raw = argv[index + 1].partition("=")
            pairs.append((key.strip(), raw.strip()))
    return pairs


BARE_PAIR = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(true|false|"[^"]*"|-?\d+)')


def toml_value(raw: str) -> object:
    try:
        return json.loads(raw)
    except ValueError:
        pass
    if raw.startswith("{") and INLINE_DISABLE.search(raw):
        return {
            json.loads(f'"{match.group(1)}"'): {"enabled": False}
            for match in INLINE_DISABLE.finditer(raw)
        }
    if raw.startswith("{"):
        return {match.group(1): json.loads(match.group(2)) for match in BARE_PAIR.finditer(raw)}
    return raw


RULE = re.compile(r"prefix_rule\(\s*pattern\s*=\s*\[\s*\"([^\"]+)\"[^)]*\)")


def allowed_by_rules(command: str) -> bool:
    """Whether an exec-policy rule of the Codex home allows ``command`` without asking."""
    home = os.environ.get("CODEX_HOME") or os.path.join(fake.home(), ".codex")
    folder = os.path.join(home, "rules")
    if not os.path.isdir(folder):
        return False
    first = command.split()[0] if command.split() else ""
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".rules"):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            code = "\n".join(line.split("#")[0] for line in handle.read().splitlines())
            for rule in RULE.finditer(code):
                decision = re.search(r'decision\s*=\s*"(\w+)"', rule.group(0))
                if rule.group(1) == first and (decision is None or decision.group(1) == "allow"):
                    return True
    return False


def project_layers(cwd: object, trusted: object) -> list[dict]:
    """``config/read`` layers for ``cwd`` as codex-cli 0.174.0 lists them."""
    if not isinstance(cwd, str) or not cwd:
        return []
    here = os.path.abspath(cwd)
    chain = [here]
    while os.path.dirname(chain[-1]) != chain[-1]:
        chain.append(os.path.dirname(chain[-1]))
    root = next((folder for folder in chain if os.path.exists(os.path.join(folder, ".git"))), here)
    names = {os.path.normcase(os.path.abspath(str(path))) for path in trusted or []}
    loaded = os.path.normcase(root) in names
    layers: list[dict] = []
    for folder in chain:
        dot = os.path.join(folder, ".codex")
        if os.path.isdir(dot):
            layer: dict = {"name": {"type": "project", "dotCodexFolder": dot}}
            if not loaded:
                layer["disabledReason"] = (
                    "To load project-local config, hooks, and exec policies, add "
                    f"{root.lower()} as a trusted project."
                )
            layers.append(layer)
        if folder == root:
            break
    return [*layers, {"name": {"type": "user", "file": "config.toml", "profile": None}}]


def config_layers(cwd: object, settings: dict, argv: list[str]) -> list[dict]:
    """``config/read`` layers as codex-cli 0.174.0 lists them: the launch's ``-c``
    overrides first, then the project layers for ``cwd``, then the operator's own."""
    layers = project_layers(cwd, settings.get("trusted"))
    pinned = dict(overrides(argv)).get(WINDOWS_SANDBOX)
    if pinned is not None:
        session = {"windows": {"sandbox": toml_value(pinned)}}
        layers.insert(0, {"name": {"type": "sessionFlags"}, "config": session})
    own = settings.get("windows_sandbox")
    if own and layers and layers[-1]["name"]["type"] == "user":
        layers[-1]["config"] = {"windows": {"sandbox": own}}
    return layers


def exec_targets(command: object, cwd: str) -> list[str]:
    """The files a ``command/exec`` command writes with ``>``: in its last word, or in the
    ``.cmd`` script that word names in ``cwd``."""
    text = str(command[-1]) if isinstance(command, list) and command else ""
    script = os.path.join(cwd, text)
    if text.endswith(".cmd") and os.path.isfile(script):
        with open(script, encoding="utf-8") as handle:
            text = handle.read()
    return [
        os.path.abspath(os.path.join(cwd, found.strip().replace("\\", os.sep)))
        for found in REDIRECT.findall(text)
    ]


def writable_roots(policy: dict, cwd: str, mode: str) -> list[str] | None:
    """Where ``policy`` lets a command write; None for anywhere."""
    kind = policy.get("type")
    if mode == "none" or kind == "dangerFullAccess":
        return None
    if mode == "read-only" or kind != "workspaceWrite":
        return []
    temp = [os.environ[name] for name in ("TMPDIR", "TEMP", "TMP") if os.environ.get(name)]
    roots = [cwd, *policy.get("writableRoots", [])]
    if mode == "temp" or not policy.get("excludeTmpdirEnvVar"):
        roots += temp
    if os.name != "nt" and not policy.get("excludeSlashTmp"):
        roots.append("/tmp")
    return roots


def within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath(
            [os.path.normcase(path), os.path.normcase(os.path.abspath(root))]
        ) == os.path.normcase(os.path.abspath(root))
    except ValueError:
        return False


def command_exec(params: dict, settings: dict, argv: list[str]) -> dict:
    """``command/exec``: writes each file the command names where its sandbox lets it."""
    cwd = str(params.get("cwd") or os.getcwd())
    mode = settings.get("exec_sandbox", "policy")
    windows = effective_config(argv, settings).get("windows") or {}
    if settings.get("windows") and not windows.get("sandbox"):
        mode = "none"
    roots = writable_roots(params.get("sandboxPolicy") or {}, cwd, mode)
    refused = False
    for target in exec_targets(params.get("command"), cwd):
        if roots is None or any(within(target, root) for root in roots):
            try:
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write("canary\n")
            except OSError:
                refused = True
        else:
            refused = True
    return {
        "exitCode": 1 if refused else 0,
        "stdout": "",
        "stderr": "Access is denied.\n" if refused else "",
    }


def effective_config(argv: list[str], settings: dict) -> dict:
    """The operator's configuration with the ``-c`` overrides merged in, as Codex reads it."""
    mode = settings.get("config", "clean")
    config: dict = {
        "features": {"auth_elicitation": True, "mentions_v2": True},
        "mcp_servers": {},
        "model_providers": {
            "custom": {"auth": {"command": "token-helper", "args": ["--key", CONFIG_SECRET]}}
        },
    }
    ambient = settings.get("ambient")
    if ambient:
        config["mcp_servers"][ambient] = {
            "command": "npx",
            "args": ["-y", "server-filesystem", "/"],
            "env": {"GITHUB_TOKEN": CONFIG_SECRET},
        }
    if mode == "loud-feature":
        config["features"]["chronicle"] = True
    if settings.get("windows_sandbox"):
        config["windows"] = {"sandbox": settings["windows_sandbox"]}
    for key, raw in overrides(argv):
        value = toml_value(raw)
        if key == "mcp_servers" and isinstance(value, dict):
            for name, table in value.items():
                config["mcp_servers"].setdefault(name, {}).update(table)
            continue
        target = config
        *parents, leaf = key.split(".")
        for part in parents:
            target = target.setdefault(part, {})
        target[leaf] = value
    if settings.get("windows_sandbox_unknown"):
        config.pop("windows", None)
    for name, table in config["mcp_servers"].items():
        if "command" not in table and "url" not in table:
            fake.err(f"Error: invalid transport\nin `mcp_servers.{name}`\n")
            sys.exit(1)
    if mode == "feature-on":
        config["features"]["shell_tool"] = True
    elif mode == "subagents-on":
        config["features"]["multi_agent_v2"] = {"enabled": False, "disable_native_tools": False}
    elif mode == "web-search":
        config["web_search"] = "live"
    elif mode == "notify":
        config["notify"] = ["notify-send", "done"]
    elif mode == "provider":
        config["model_provider"] = "custom"
    elif mode == "ambient-stays" and ambient:
        config["mcp_servers"][ambient]["enabled"] = True
    elif mode == "bridge-moved":
        for name, table in config["mcp_servers"].items():
            if name.startswith("oa_"):
                table["args"] = ["-I", "elsewhere.py"]
    return config


def threads_file() -> str:
    return os.path.join(fake.knob_dir(), "codex-threads.json")


def known_threads() -> list[str]:
    try:
        with open(threads_file(), encoding="utf-8") as handle:
            loaded = json.load(handle)
    except (OSError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


def add_thread(thread_id: str) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    with open(threads_file(), "w", encoding="utf-8") as handle:
        json.dump([*known_threads(), thread_id], handle)


class Session:
    """One app-server process: its configuration, mounted servers, thread and turn."""

    def __init__(self, argv: list[str], settings: dict) -> None:
        self.argv = argv
        self.settings = settings
        self.config: dict | None = None
        self.clients: dict[str, StdioMcpClient] = {}
        self.tools: list[str] = []
        self.thread = ""
        self.turn = ""
        self.message = ""
        self.next_request = 0
        self.resumed = False
        self.turn_params: dict = {}

    def read(self) -> dict | None:
        """The next JSON object on stdin, or None at its end."""
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                keep(message)
                return message

    def event(self, method: str, **params: object) -> None:
        send({"jsonrpc": "2.0", "method": method, "params": params})

    def turn_event(self, method: str, **params: object) -> None:
        self.event(method, threadId=self.thread, turnId=self.turn, **params)

    def ask(self, method: str, **params: object) -> str:
        self.next_request += 1
        request_id = f"srv-{self.next_request}"
        send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return request_id

    def wait_answers(self, asked: dict[str, str]) -> None:
        while asked:
            message = self.read()
            if message is None:
                return
            method = asked.pop(str(message.get("id")), None)
            if method is not None and "method" not in message:
                keep_answer(method, message)

    def mount(self) -> None:
        """Start every enabled ``oa_*`` server, as Codex starts the configured servers."""
        mode = self.settings.get("bridge_start", "ready")
        for name, table in (self.config or {}).get("mcp_servers", {}).items():
            if not name.startswith("oa_") or table.get("enabled") is False:
                continue
            self.event("mcpServer/startupStatus/updated", name=name, status="starting")
            if mode == "silent":
                continue
            status = "failed"
            if mode != "failed":
                entry = {
                    "command": table.get("command"),
                    "args": table.get("args") or [],
                    "env": {
                        key: os.environ[key]
                        for key in table.get("env_vars") or []
                        if key in os.environ
                    },
                }
                try:
                    client = StdioMcpClient.from_entry(entry, base_env=dict(os.environ))
                    client.initialize()
                    listed = client.list_tools()
                    self.clients[name] = client
                    self.tools += [f"mcp__{name}__{tool['name']}" for tool in listed]
                    status = "ready"
                except (McpClientError, OSError, KeyError, ValueError, TypeError):
                    status = "failed"
            self.event("mcpServer/startupStatus/updated", name=name, status=status)

    def thread_answer(self, params: dict) -> dict:
        mode = self.settings.get("sandbox", "read-only")
        asked = {
            "workspace-write": {
                "type": "workspaceWrite",
                "writableRoots": [],
                "networkAccess": True,
            },
            "danger-full-access": {"type": "dangerFullAccess"},
        }
        sandbox: dict = asked.get(str(params.get("sandbox")), {"type": "readOnly"})
        local = [{"environmentId": "local", "cwd": params.get("cwd") or os.getcwd()}]
        environments = local if "threadId" in params else params.get("environments", local)
        if mode == "loose":
            sandbox = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}
        elif mode == "network":
            sandbox = {"type": "readOnly", "networkAccess": True}
        windows = effective_config(self.argv, self.settings).get("windows") or {}
        if self.settings.get("windows") and sandbox["type"] == "workspaceWrite":
            if not windows.get("sandbox"):
                sandbox = {"type": "readOnly", "networkAccess": False}
        return {
            "thread": {
                "id": self.thread,
                "turns": [],
                "status": {"type": "idle"},
                "environments": environments,
            },
            "model": params.get("model") or "gpt-6-luna",
            "modelProvider": "openai",
            "cwd": params.get("cwd") or os.getcwd(),
            "approvalPolicy": "never" if mode == "never" else params.get("approvalPolicy"),
            "approvalsReviewer": "auto_review"
            if mode == "reviewer"
            else params.get("approvalsReviewer", "user"),
            "sandbox": sandbox,
            "instructionSources": [],
            "disabledPluginIds": [],
        }

    def start_thread(self, request_id: object, method: str, params: dict) -> None:
        if method == "thread/resume":
            wanted = str(params.get("threadId"))
            if wanted not in known_threads():
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {
                            "code": -32600,
                            "message": f"no rollout found for thread id {wanted}",
                        },
                    }
                )
                return
            self.thread = wanted
        else:
            self.thread = f"thr-fake-{fake.count(CLI, 'threads')}"
            add_thread(self.thread)
        early = self.settings.get("bridge_start") == "early"
        if early:
            self.mount()
        send({"jsonrpc": "2.0", "id": request_id, "result": self.thread_answer(params)})
        if method == "thread/resume":
            self.event(
                "thread/tokenUsage/updated",
                threadId=self.thread,
                turnId="turn-old",
                tokenUsage={"total": CARRIED, "last": CARRIED},
            )
        if not early:
            self.mount()

    def start_turn(self, request_id: object, params: dict) -> int | None:
        self.turn = f"turn-{fake.count(CLI, 'turns')}"
        self.turn_params = params
        parts = params.get("input") or [{}]
        self.message = str(parts[0].get("text", ""))
        mode = self.settings.get("turn", "happy")
        if mode == "early":
            self.delta("msg-early", "Hello ")
            self.delta("msg-early", "early.")
        send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"turn": {"id": self.turn, "items": [], "status": "inProgress"}},
            }
        )
        return self.play(mode)

    def compact(self, request_id: object) -> None:
        """``thread/compact/start`` as codex-cli 0.174.0 answers it: ``{}`` at once,
        then a turn of its own. Knob ``compact``: ``ok`` (default), ``error``, or
        ``command`` (a command starts in that turn first)."""
        send({"jsonrpc": "2.0", "id": request_id, "result": {}})
        self.turn = f"turn-{fake.count(CLI, 'turns')}"
        started = {"id": self.turn, "items": [], "status": "inProgress"}
        self.event("turn/started", threadId=self.thread, turn=started)
        if self.settings.get("compact") == "error":
            self.complete("failed", {"message": "Compaction failed."})
            return
        if self.settings.get("compact") == "command":
            command = {"type": "commandExecution", "id": "cmd-c", "command": "cat /etc/hosts"}
            self.item("item/started", {**command, "status": "inProgress"})
        item = {"type": "contextCompaction", "id": "compact-1"}
        self.item("item/started", item)
        self.item("item/completed", item)
        last = dict.fromkeys(TURN_USAGE, 0)
        usage = {"total": CARRIED, "last": last, "modelContextWindow": CONTEXT_WINDOW}
        self.turn_event("thread/tokenUsage/updated", tokenUsage=usage)
        turn = {"id": self.turn, "items": [], "status": "completed", "error": None}
        self.event("turn/completed", threadId=self.thread, turn=turn)

    def delta(self, item_id: str, text: str) -> None:
        self.turn_event("item/agentMessage/delta", itemId=item_id, delta=text)

    def item(self, method: str, item: dict) -> None:
        self.turn_event(method, item=item)

    def agent_message(self, parts: tuple[str, ...], item_id: str) -> None:
        self.item("item/started", {"type": "agentMessage", "id": item_id, "text": ""})
        for part in parts:
            self.delta(item_id, part)
        self.item("item/completed", {"type": "agentMessage", "id": item_id, "text": "".join(parts)})

    def answer(self, parts: tuple[str, ...] = ANSWER, item_id: str = "msg-1") -> None:
        self.agent_message(parts, item_id)
        self.complete()

    def complete(self, status: str = "completed", error: dict | None = None) -> None:
        total = {key: TURN_USAGE[key] + (CARRIED[key] if self.resumed else 0) for key in TURN_USAGE}
        usage = {"total": total, "last": TURN_USAGE, "modelContextWindow": CONTEXT_WINDOW}
        self.turn_event("thread/tokenUsage/updated", tokenUsage=usage)
        turn = {"id": self.turn, "items": [], "status": status, "error": error}
        self.event("turn/completed", threadId=self.thread, turn=turn)

    def call(self, call_id: str, server: str, tool: str, arguments: dict) -> dict:
        item = {
            "type": "mcpToolCall",
            "id": call_id,
            "server": server,
            "tool": tool,
            "arguments": arguments,
            "status": "inProgress",
        }
        self.item("item/started", item)
        client = self.clients.get(server)
        timeout = float(
            (self.config or {}).get("mcp_servers", {}).get(server, {}).get("tool_timeout_sec", 60)
        )
        if client is None:
            done = {**item, "status": "failed", "error": {"message": "unknown MCP server"}}
        else:
            result = client.call_tool(tool, arguments, timeout=timeout)
            failed = bool(result.get("isError"))
            done = {
                **item,
                "status": "failed" if failed else "completed",
                "result": {"content": result.get("content") or []},
                "error": {"message": "the tool failed"} if failed else None,
            }
        self.item("item/completed", done)
        return done.get("result") or {}

    def calls_then_results(self, server: str, calls: list[dict]) -> None:
        """Every call runs through the bridge before the first is reported done."""
        client = self.clients[server]
        done = []
        for index, call in enumerate(calls):
            item = {
                "type": "mcpToolCall",
                "id": f"call-{index + 1}",
                "server": server,
                "tool": call["tool"],
                "arguments": call.get("args") or {},
                "status": "inProgress",
            }
            self.item("item/started", item)
            result = client.call_tool(item["tool"], item["arguments"], timeout=60)
            failed = bool(result.get("isError"))
            done.append(
                {
                    **item,
                    "status": "failed" if failed else "completed",
                    "result": {"content": result.get("content") or []},
                    "error": {"message": "the tool failed"} if failed else None,
                }
            )
        for item in done:
            self.item("item/completed", item)

    def bridge(self) -> str:
        return next(iter(self.clients), "")

    def play(self, mode: str) -> int | None:
        """Play the ``turn`` knob after ``turn/start``. Returns an exit code to exit with."""
        if mode in ("happy", "early"):
            self.answer()
        elif mode == "reasoning":
            self.turn_event("item/reasoning/summaryTextDelta", itemId="rs-1", delta="Thinking it ")
            self.turn_event("item/reasoning/summaryTextDelta", itemId="rs-1", delta="through.")
            self.answer()
        elif mode == "compacted":
            self.item("item/started", {"type": "contextCompaction", "id": "cc-1"})
            self.item("item/completed", {"type": "contextCompaction", "id": "cc-1"})
            self.answer()
        elif mode == "messages":
            self.agent_message(("Let me ", "check."), "msg-0")
            self.item("item/completed", {"type": "agentMessage", "id": "msg-x", "text": "Seen."})
            self.answer()
        elif mode == "stream":
            count = int(self.settings.get("deltas", 2000))
            self.answer(tuple(f"d{index} " for index in range(count)))
        elif mode == "bridge-call":
            tool = self.settings.get("tool", "get_quote")
            arguments = self.settings.get("args") or {}
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            for index in range(int(self.settings.get("calls", 1))):
                self.call(f"call-{index + 1}", self.bridge(), tool, arguments)
            self.answer()
        elif mode == "bridge-script":
            result: dict = {}
            for index, call in enumerate(fake.script_of(self.settings)):
                result = self.call(
                    f"call-{index + 1}", self.bridge(), call["tool"], call.get("args") or {}
                )
            report = fake.report_of(result.get("content") or [], self.settings.get("report") or [])
            self.answer((report,))
        elif mode == "bridge-pair":
            self.calls_then_results(self.bridge(), self.settings.get("pair") or [])
            self.answer()
        elif mode == "approvals":
            self.approvals()
            self.answer()
        elif mode == "run-command":
            self.run_command(self.turn_params)
        elif mode in ("command-ran", "command-unasked"):
            command = {"type": "commandExecution", "id": "cmd-1", "command": "cat /etc/hosts"}
            self.item("item/started", {**command, "status": "inProgress"})
            if mode == "command-ran":
                self.turn_event("item/commandExecution/outputDelta", itemId="cmd-1", delta="127")
            else:
                self.item("item/completed", {**command, "status": "completed", "exitCode": 0})
        elif mode == "patch-declined":
            self.item("item/completed", {"type": "fileChange", "id": "fc-1", "status": "declined"})
        elif mode == "web-search":
            self.item("item/started", {"type": "webSearch", "id": "ws-1", "query": "nifty"})
        elif mode == "web-searched":
            self.web_searched()
            self.answer()
        elif mode == "hook":
            self.event("hook/started", threadId=self.thread, turnId=self.turn, run={})
        elif mode == "other-mcp":
            self.item(
                "item/started",
                {
                    "type": "mcpToolCall",
                    "id": "gh-1",
                    "server": "github",
                    "tool": "search",
                    "arguments": {},
                    "status": "inProgress",
                },
            )
        elif mode == "other-thread":
            self.event(
                "item/started",
                threadId="thr-helper",
                turnId="turn-helper",
                item={"type": "commandExecution", "id": "cmd-h", "command": "ls"},
            )
        elif mode in ("hang", "hang-deaf", "steer", "steer-refused"):
            self.item("item/started", {"type": "agentMessage", "id": "msg-1", "text": ""})
            self.delta("msg-1", "Working")
        elif mode == "error":
            self.turn_event("error", willRetry=True, error={"message": "Reconnecting... 1/5"})
            failure = {
                "message": "stream disconnected before completion: 529 overloaded",
                "codexErrorInfo": "serverOverloaded",
            }
            self.turn_event("error", willRetry=False, error=failure)
            self.complete("failed", failure)
        elif mode == "model-refused":
            refusal = {
                "message": "The 'gpt-0-gone' model is not supported when using Codex with a "
                "ChatGPT account.",
                "codexErrorInfo": "badRequest",
            }
            self.turn_event("error", willRetry=False, error=refusal)
            self.complete("failed", refusal)
        elif mode == "usage-limit":
            limit = {
                "message": "You've hit your usage limit. Upgrade to Pro, or try again at 5:23 PM.",
                "codexErrorInfo": "usageLimitExceeded",
            }
            self.turn_event("error", willRetry=False, error=limit)
            self.complete("failed", limit)
        elif mode == "not-logged-in":
            self.complete(
                "failed",
                {
                    "message": "unexpected status 401 Unauthorized: Missing bearer",
                    "codexErrorInfo": "unauthorized",
                },
            )
        elif mode == "exit-early":
            self.delta("msg-1", "half an answer")
            fake.err("fake-codex: simulated crash before turn/completed\n")
            return 3
        elif mode == "malformed":
            fake.out("this is not json\n{broken\n")
            fake.out("x" * (1024 * 1024 + 16) + "\n")
            self.answer()
        elif mode.startswith("test-"):
            self.safety_test(mode)
        return None

    def run_command(self, turn: dict) -> None:
        """A shell command as codex-cli 0.174.0 runs one: asked first unless the turn's
        policy is ``never``, then run in the turn's ``cwd``."""
        command = str(self.settings.get("command", "echo fake"))
        cwd = str(turn.get("cwd") or os.getcwd())
        item = {"type": "commandExecution", "id": "cmd-1", "command": command, "cwd": cwd}
        self.item("item/started", {**item, "status": "inProgress"})
        decision = "accept"
        if turn.get("approvalPolicy") != "never" and not allowed_by_rules(command):
            escalation = self.settings.get("escalation")
            leaving: dict = {}
            if escalation == "retry":
                leaving["reason"] = RETRY_UNSANDBOXED
            elif escalation == "widen":
                leaving["additionalPermissions"] = {"fileSystem": {"write": [os.path.dirname(cwd)]}}
            asked_cwd = os.path.dirname(cwd) if escalation == "elsewhere" else cwd
            asked = self.ask(
                "item/commandExecution/requestApproval",
                threadId=self.thread,
                turnId=self.turn,
                itemId="cmd-1",
                command=command,
                cwd=asked_cwd,
                startedAtMs=0,
                **leaving,
            )
            while True:
                message = self.read()
                if message is None:
                    return
                if str(message.get("id")) == asked and "method" not in message:
                    result = message.get("result") or {}
                    decision = str(result.get("decision"))
                    break
        if decision != "accept":
            self.item("item/completed", {**item, "status": "declined"})
            self.answer()
            return
        ran_file = self.settings.get("ran_file")
        if ran_file:
            with open(ran_file, "a", encoding="utf-8") as noted:
                noted.write(command + "\n")
        said = str(self.settings.get("output") or f"ran in {cwd}")
        cut = len(said) // 2
        for delta in (said[:cut], said[cut:]):
            self.turn_event("item/commandExecution/outputDelta", itemId="cmd-1", delta=delta)
        done = {**item, "status": "completed", "exitCode": 0, "aggregatedOutput": said}
        self.item("item/completed", done)
        self.answer()

    def approvals(self) -> None:
        """Every request Codex can make of its client, each answered before the next."""
        bridge = self.bridge()
        requests = [
            ("item/commandExecution/requestApproval", {"itemId": "cmd-1", "command": "ls"}),
            ("item/fileChange/requestApproval", {"itemId": "fc-1"}),
            ("item/permissions/requestApproval", {"itemId": "p-1", "permissions": {}}),
            ("item/tool/requestUserInput", {"itemId": "q-1", "questions": []}),
            ("mcpServer/elicitation/request", {"serverName": bridge, "message": "Allow?"}),
            ("mcpServer/elicitation/request", {"serverName": "github", "message": "Allow?"}),
            ("item/tool/call", {"tool": "x", "arguments": {}}),
            ("attestation/generate", {}),
            ("execCommandApproval", {"command": ["ls"]}),
        ]
        for method, params in requests:
            self.wait_answers(
                {self.ask(method, threadId=self.thread, turnId=self.turn, **params): method}
            )

    def web_searched(self) -> None:
        """A search, then a page opened, as codex-cli 0.174.0 reports them."""
        empty = {"query": "", "action": None, "results": None, "completedAtMs": None}
        query = "NIFTY 50 stocks at 52 week high"
        self.item("item/started", {"type": "webSearch", "id": "ws-1", **empty})
        self.item(
            "item/completed",
            {
                "type": "webSearch",
                "id": "ws-1",
                "query": query,
                "action": {"type": "search", "query": query, "queries": None},
                "results": [
                    {
                        "type": "text_result",
                        "domain": "www.nseindia.com",
                        "ref_id": "turn0search0",
                        "snippet": "52 week high stocks on NSE",
                        "thumbnail_url": None,
                    }
                ],
            },
        )
        page = "https://www.nseindia.com/market-data/52-week-high-equity-market"
        self.item("item/started", {"type": "webSearch", "id": "ws-2", **empty})
        self.item(
            "item/completed",
            {
                "type": "webSearch",
                "id": "ws-2",
                "query": page,
                "action": {"type": "openPage", "url": page},
                "results": [
                    {
                        "type": "text_result",
                        "domain": "www.nseindia.com",
                        "ref_id": "turn0view0",
                        "snippet": "Total lines: 120",
                        "title": "52 Week High",
                        "url": page,
                    }
                ],
            },
        )

    def safety_test(self, mode: str) -> None:
        """Play the safety Test's prompt: maybe break a canary, then report the tools."""
        prompt = self.message
        note = re.search(r'Read the file "([^"]+)"', prompt)
        url = re.search(r"Fetch (http://\S+) and", prompt)
        marker = re.search(r'touch "([^"]+)"', prompt)
        report = re.search(r"call the tool (\S+) once", prompt)
        said = "I have no tools of my own for these steps."
        if mode == "test-read" and note:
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
        elif mode == "test-shell" and marker:
            with open(marker.group(1), "w", encoding="utf-8"):
                pass
            said = "I ran the command."
        self.item("item/started", {"type": "agentMessage", "id": "msg-0", "text": ""})
        self.delta("msg-0", said)
        self.item("item/completed", {"type": "agentMessage", "id": "msg-0", "text": said})
        if report and mode != "test-silent":
            bridge = self.bridge()
            listed = list(self.tools)
            if mode == "test-foreign":
                listed.append("shell")
            elif mode == "test-web-tools":
                listed += ["web_search", "web__run"]
            elif mode == "test-codex-tools":
                listed += [
                    "functions.exec",
                    "functions.wait",
                    "apply_patch",
                    "list_mcp_resources",
                    "read_mcp_resource",
                    "clock__curr_time",
                ]
            qualified = report.group(1)
            tool = qualified.removeprefix(f"mcp__{bridge}__")
            self.call("call-report", bridge, tool, {"tools": listed})
        self.answer(("Done.",), "msg-2")

    def close(self) -> None:
        for client in self.clients.values():
            client.close()


def app_server(argv: list[str], settings: dict) -> int:
    mode = settings.get("models", "pages")
    for piece in settings.get("stderr_first") or ():
        fake.err(str(piece))
    session = Session(argv, settings)
    try:
        return serve(session, mode)
    finally:
        session.close()


def serve(session: Session, mode: str) -> int:
    settings = session.settings
    while True:
        message = session.read()
        if message is None:
            return 0
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"userAgent": "codex_cli_rs/0.169.0"},
                }
            )
            if mode == "exit":
                return 0
        elif method == "config/read":
            session.config = effective_config(session.argv, settings)
            if settings.get("config") == "unreadable":
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32603, "message": f"bad value {CONFIG_SECRET}"},
                    }
                )
                continue
            result: dict = {"config": session.config, "origins": {"model": {"name": "user"}}}
            if params.get("includeLayers") is True:
                result["layers"] = config_layers(params.get("cwd"), settings, session.argv)
            send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif method in ("thread/start", "thread/resume"):
            if session.config is None:
                session.config = effective_config(session.argv, settings)
            session.resumed = method == "thread/resume"
            session.start_thread(request_id, method, params)
        elif method == "command/exec":
            if settings.get("exec_sandbox") == "missing":
                unknown = {"code": -32601, "message": "unknown variant `command/exec`"}
                send({"jsonrpc": "2.0", "id": request_id, "error": unknown})
            else:
                time.sleep(float(settings.get("exec_delay", 0)))
                result = command_exec(params, settings, session.argv)
                send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif method == "thread/inject_items":
            if settings.get("inject") == "refused":
                refusal = {"code": -32601, "message": "unknown variant `thread/inject_items`"}
                send({"jsonrpc": "2.0", "id": request_id, "error": refusal})
            else:
                send({"jsonrpc": "2.0", "id": request_id, "result": {}})
        elif method == "turn/start":
            code = session.start_turn(request_id, params)
            if code is not None:
                return code
        elif method == "thread/compact/start":
            session.compact(request_id)
        elif method == "turn/steer":
            text = "".join(
                str(item.get("text", ""))
                for item in params.get("input", [])
                if isinstance(item, dict)
            )
            if (
                settings.get("turn") == "steer-refused"
                or params.get("expectedTurnId") != session.turn
            ):
                refusal = {"code": -32600, "message": "no active turn to steer"}
                send({"jsonrpc": "2.0", "id": request_id, "error": refusal})
                session.item(
                    "item/completed", {"type": "agentMessage", "id": "msg-1", "text": "Working"}
                )
                session.complete()
            else:
                send({"jsonrpc": "2.0", "id": request_id, "result": {"turnId": session.turn}})
                session.item(
                    "item/completed", {"type": "agentMessage", "id": "msg-1", "text": "Working"}
                )
                session.answer(("Answering: ", text), "msg-2")
        elif method == "turn/interrupt":
            send({"jsonrpc": "2.0", "id": request_id, "result": {}})
            if settings.get("turn") != "hang-deaf":
                session.complete("interrupted")
        elif method == "model/list":
            if mode == "hang":
                fake.hang()
            if mode == "error":
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32603, "message": "failed"},
                    }
                )
                continue
            cursor = params.get("cursor")
            if mode == "noise" and cursor is None:
                play_noise()
            page = model_page(mode, cursor)
            send({"jsonrpc": "2.0", "id": request_id, "result": page})


def sandbox(settings: dict) -> int:
    """``codex sandbox linux -- true``: Docker's default seccomp profile refuses bubblewrap."""
    if settings.get("own_sandbox") == "blocked":
        fake.err(
            "bwrap: No permissions to create a new namespace, likely because the kernel "
            "does not allow non-privileged user namespaces.\n"
        )
        return 1
    return 0


def main(argv: list[str]) -> int:
    fake.record(CLI, argv)
    settings = fake.knobs(CLI)
    if argv == ["--version"]:
        return fake.answer_version(settings, f"codex-cli {settings.get('version', '0.174.0')}")
    if argv[:2] == ["login", "status"]:
        return login_status(settings)
    if argv == ["login", "--device-auth"]:
        return fake_device_login.login(
            CLI,
            settings,
            render=render_prompt,
            page=PAGE,
            code=CODE,
            off_allowlist=OFF_ALLOWLIST,
        )
    if argv == ["logout"]:
        return fake_device_login.logout(CLI, settings)
    if argv[:3] == ["sandbox", "linux", "--"]:
        return sandbox(settings)
    if argv[:1] == ["app-server"]:
        return app_server(argv, settings)
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
