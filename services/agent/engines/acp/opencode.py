# Partly ported from OpenMausBot (server/drivers/acp/opencode-go.ts, server/drivers/acp/opencode-unreached.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""OpenCode: its spec. Its turn protocol is the ACP core (``acp/core.py``).

OpenCode runs its free models with no sign-in, and the models of every
provider ``opencode auth login`` has stored. Status comes from ``opencode auth
list`` alone: OpenAlgo never reads OpenCode's own files, and no provider key
in OpenAlgo's environment reaches it.

Security invariant, the confinement lever: every turn sets
``OPENCODE_PERMISSION`` to deny every permission OpenCode has, by name and by
``*``, and to allow only the tools of that turn's bridge, ``<bridge>_*``.
opencode 1.19.0 merges that over its configuration's own rules, which keep
their place, and the last matching rule wins, so a rule of the operator's
own could allow a tool again. No configuration of the operator's loads: every
OpenCode child runs with a home and a configuration folder of OpenAlgo's own
(``EngineSpec.private_home``), project configuration is off, and
``OPENCODE_PURE`` keeps plugins from loading. Its database, which holds an
OpenCode console account whose organisation configuration would load, and
the folder it takes machine-wide configuration from are OpenAlgo's own too
(``EngineSpec.private_paths``); its sign-in stays in the operator's data
folder. opencode 1.19.0 then offers its model the bridge's tools alone: its
shell, file, web, task and todo tools are absent, no MCP server of the
operator's starts, and a call of any other tool is refused as a tool it does
not have (``REFUSAL``).

Two more sources would load over a turn's policy, so OpenCode does not run
while either is there: a ``wellknown`` sign-in, whose server's configuration
opencode 1.19.0 fetches into every session (``parse_providers``, asked again
at a turn's start, ``StatusCheck.gates_turns``), and configuration an
administrator manages for the machine, in the system's managed folder or in
macOS managed preferences (``managed_configuration``, at every status check
and turn start).

Known open risk: a ``wellknown`` sign-in made within
``discovery.TURN_STATUS_FRESH_S`` of a listing that let a turn start loads
into the turns that start in that time. The safety Test reports any tool a
source OpenAlgo does not know adds.

opencode 1.19.0 announces each tool call its model makes as ``in_progress``
before it looks the tool up, so the tripwire judges its own tools when the
call ends (``AcpLaunch.own_calls_end_first``).

Known open risk: opencode 1.19.0 on Windows held more than 2 GB, and once
6.5 GB, while it retried a free model's usage limit without answering the
prompt, so a turn is stopped at :data:`MEMORY_CAP_MB`.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from services.agent.engines import discovery
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.procs import ProbeOutput
from services.agent.engines.spec import (
    Confinement,
    EngineModel,
    EngineSpec,
    Install,
    ModelList,
    SignIn,
    StatusCheck,
    npm,
    script,
)
from services.agent.engines.status import SignInStatus, bounded_text
from services.agent.engines.turn import model_id_ok
from services.agent.frames import ErrorKind

TITLE = "OpenCode"
MEMORY_CAP_MB = 4096
_PROGRAM_DATA = "C:\\ProgramData"
_MANAGED_PLIST = "ai.opencode.managed.plist"
MAX_MODELS = 500

#: Every permission opencode 1.19.0 asks about, denied by name as well as by
#: ``*``: a wildcard alone leaves OpenCode's more specific rules for
#: ``external_directory`` and ``read`` in place.
PERMISSIONS: tuple[str, ...] = (
    "*",
    "external_directory",
    "read",
    "edit",
    "bash",
    "glob",
    "grep",
    "list",
    "task",
    "lsp",
    "skill",
    "webfetch",
    "websearch",
    "codesearch",
    "todoread",
    "todowrite",
    "doom_loop",
    "question",
)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CREDENTIALS = re.compile(r"^\W*(\d+)\s+credentials?\s*$", re.M)
# opencode 1.19.0 prints each credential after clack's bullet, U+25CF, or "•"
# on a terminal without unicode.
_ROW = re.compile(r"^[●•]\s+(?P<name>.+?)\s+(?P<type>api|oauth|wellknown)\s*$")
_MODEL_LINE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\[\]-]*/[A-Za-z0-9][A-Za-z0-9._:/+\[\]-]*")
REFUSAL = re.compile(
    r"Model tried to call unavailable tool '[^'\n]{0,128}'\. Available tools: (?P<tools>[^\n]{0,8192}?)\.?"
)

_FUNDS = re.compile(
    r"insufficient (?:account )?(?:funds|balance|credits?)|out of credits?|"
    r"no credits? (?:left|remaining)|payment required|"
    r"\b(?:status(?:\s*code)?|statusCode|http)[\"']?\s*[:=]?\s*402\b",
    re.I,
)
_FREE_LIMIT = re.compile(r"\bfree(?:UsageLimitError|\s+usage\s+limit)\b", re.I)
_LIMIT = re.compile(
    r"\bquota\b|usage limit|\b(?:Free|Go)UsageLimitError\b|"
    r"(?:hourly|daily|weekly|monthly|5-hour) limit",
    re.I,
)
_SUBSCRIPTION = re.compile(r"\bsubscription\b", re.I)
# opencode 1.19.0: "This API key has expired. Create a new API key in OpenCode
# Console ... Signing in again will not renew this key."
_KEY_EXPIRED = re.compile(r"api key (?:has |is )?(?:been )?expired|expired api key", re.I)
_KEY = re.compile(
    r"invalid (?:x-)?api[ _-]?key|api key (?:is |has been )?(?:invalid|not valid|missing|revoked)|"
    r"incorrect api key|unauthori[sz]ed|\b401\b|authentication (?:failed|required)|"
    r"(?:^|internal error: )user not found\b",
    re.I,
)
_UNREACHED = re.compile(
    r"\bECONNREFUSED\b|\bConnectionRefused\b|\bCannot connect to API: Unable to connect\b"
)


def permission_policy(bridge_name: str | None) -> dict[str, str]:
    """``OPENCODE_PERMISSION`` for a turn: everything denied, the bridge's tools allowed.

    OpenCode's last matching rule wins, so the bridge's rule comes after ``*``.
    """
    policy = dict.fromkeys(PERMISSIONS, "deny")
    if bridge_name:
        policy[f"{bridge_name}_*"] = "allow"
    return policy


def turn_env(bridge_name: str | None, _web: bool) -> dict[str, str]:
    return {"OPENCODE_PERMISSION": json.dumps(permission_policy(bridge_name))}


def refusal_tools(text: str) -> tuple[str, ...] | None:
    """The tools opencode 1.19.0's refusal of a tool it does not have says it has, or None.

    It answers a call of a tool it does not offer with
    "Model tried to call unavailable tool 'invalid'. Available tools: a, b."
    """
    match = REFUSAL.fullmatch(text.strip())
    if match is None:
        return None
    listed = match.group("tools").strip()
    return tuple(name.strip() for name in listed.split(",") if name.strip()) if listed else ()


def _error_text(error: Mapping[str, Any]) -> str:
    data = error.get("data")
    data = data if isinstance(data, dict) else {}
    parts = (error.get("message"), data.get("message"), data.get("details"), data.get("errorName"))
    return " ".join(part for part in parts if isinstance(part, str))


def _sign_in_command() -> str:
    return discovery.own_command(SPEC, SPEC.sign_in.terminal_args)


def error_sentence(error: Mapping[str, Any], model: str | None) -> tuple[str, str] | None:
    """The trader's sentence for an error OpenCode answered the prompt with.

    opencode 1.18 and 1.19 wrap a provider's refusal as ``-32603`` with
    ``data.errorName`` ``APIError``, and the provider's words in the message.
    """
    text = _error_text(error)
    if _FREE_LIMIT.search(text):
        return (
            ErrorKind.LIMIT,
            f"{TITLE}'s free models reached their usage limit. Wait for it to reset, or sign "
            f"in to {TITLE} and choose a paid model.",
        )
    if _FUNDS.search(text):
        return (
            ErrorKind.LIMIT,
            f"The {TITLE} account behind this model has run out of credit. Add credit there, "
            f"or choose one of {TITLE}'s free models.",
        )
    if _LIMIT.search(text):
        return (
            ErrorKind.LIMIT,
            f"{TITLE} says this account's usage limit has been reached. Wait for it to reset, "
            f"or choose another {TITLE} model.",
        )
    if _SUBSCRIPTION.search(text):
        return (
            ErrorKind.PROVIDER,
            f"This model needs an active subscription with its provider. Renew it, or choose "
            f"another {TITLE} model.",
        )
    if _KEY_EXPIRED.search(text):
        return (
            ErrorKind.SIGNED_OUT,
            f"{TITLE}'s API key has expired. Create a new key in {TITLE} Console "
            f"(opencode.ai/console), then run {_sign_in_command()} on the machine running "
            "OpenAlgo and paste it, or choose one of its free models.",
        )
    if _KEY.search(text) or error.get("code") == -32000:
        return (
            ErrorKind.SIGNED_OUT,
            f"{TITLE} has no working sign-in for {model or 'this model'}. Run "
            f"{_sign_in_command()} on the machine running OpenAlgo, or choose one of its free "
            "models.",
        )
    if _UNREACHED.search(text) or (
        isinstance(error.get("data"), dict)
        and error["data"].get("errorName") == "provider.no-route"
    ):
        return (
            ErrorKind.PROVIDER,
            f"{TITLE} could not reach the server of {model or 'its model'}. Check the "
            "machine's connection, or choose another model.",
        )
    return None


def managed_files() -> tuple[Path, ...]:
    """Where opencode 1.19.0 takes configuration an administrator manages, which
    loads over every other source (config/managed.ts). On Windows both the
    ``ProgramData`` OpenAlgo runs with and the default, since a child gets
    none and falls back to it."""
    if sys.platform == "win32":
        roots = dict.fromkeys((os.environ.get("ProgramData") or _PROGRAM_DATA, _PROGRAM_DATA))
        folders = [Path(root) / "opencode" for root in roots]
    elif sys.platform == "darwin":
        folders = [Path("/Library/Application Support/opencode")]
    else:
        folders = [Path("/etc/opencode")]
    files = [folder / name for folder in folders for name in ("opencode.json", "opencode.jsonc")]
    if sys.platform == "darwin":
        import pwd

        preferences = Path("/Library/Managed Preferences")
        account = pwd.getpwuid(os.getuid()).pw_name
        files += [preferences / account / _MANAGED_PLIST, preferences / _MANAGED_PLIST]
    return tuple(files)


def managed_configuration() -> str | None:
    """Why OpenCode cannot run while the machine holds configuration an
    administrator manages for it, or None. Existence checks alone: nothing is
    read."""
    found = next((path for path in managed_files() if os.path.exists(path)), None)
    if found is None:
        return None
    container = discovery.command_context(remote_client=True).container
    remove = (
        f"Remove it inside the container with docker exec -u root -it {container} rm "
        f"{shlex.quote(str(found))}"
        if container is not None
        else "Remove it, or ask whoever manages this machine to"
    )
    return (
        f"This machine has {TITLE} settings an administrator manages, in {found}. {TITLE} "
        "loads them over everything OpenAlgo sets, so they could give it tools OpenAlgo "
        f"does not allow, and OpenAlgo does not run {TITLE} while that file is there. "
        f"{remove}, then choose Check again in Agent settings."
    )


def _serves_configuration(names: list[str]) -> str:
    shown = [name for name in (bounded_text(name, 200) for name in names) if name]
    server = ", ".join(shown) if shown else "a server"
    return (
        f"{TITLE} has a sign-in for {server} that loads settings from that server into "
        f"every {TITLE} session, and they could give {TITLE} tools OpenAlgo does not allow. "
        f"Remove it with {discovery.own_command(SPEC, ('auth', 'logout'))} on the machine "
        "running OpenAlgo, then choose Check again in Agent settings."
    )


def session_gone(error: Mapping[str, Any]) -> bool:
    """opencode 1.19.0 answers a resume or load of a session it does not have
    with ``-32603`` "OpenCode service failure" from its ``session`` service."""
    data = error.get("data")
    return isinstance(data, dict) and data.get("service") == "session"


def parse_providers(out: ProbeOutput) -> SignInStatus:
    """``opencode auth list``, which exits 0 either way.

    opencode 1.19.0 prints a "Credentials" section with one row per stored
    sign-in, ``<provider> <api|oauth|wellknown>``, and a count, "4
    credentials". None stored still runs OpenCode's free models.

    Security invariant: OpenCode is usable only on a listing whose rows add up
    to its count and hold no ``wellknown`` sign-in, whose server's settings
    opencode 1.19.0 fetches and loads into every session (config.ts).
    """
    text = _ANSI.sub("", out.stdout or "").replace("\r", "")
    count = _CREDENTIALS.search(text)
    if out.returncode not in (0, None) or count is None:
        return SignInStatus(None)
    rows = [match for line in text.splitlines() if (match := _ROW.match(line.strip()))]
    if len(rows) != int(count.group(1)):
        return SignInStatus(None)
    if not rows:
        return SignInStatus(True, {"method": "free"})
    remote = [row.group("name") for row in rows if row.group("type") == "wellknown"]
    if remote:
        return SignInStatus(None, detail=_serves_configuration(remote))
    types = {row.group("type") for row in rows}
    return SignInStatus(True, {"method": "subscription"} if "oauth" in types else {})


def parse_models(out: ProbeOutput) -> tuple[tuple[EngineModel, ...], str | None]:
    """``opencode models``: one ``provider/model`` id per line, in its order."""
    options: list[EngineModel] = []
    seen: set[str] = set()
    for line in _ANSI.sub("", out.stdout or "").splitlines():
        model = line.strip()
        if model in seen or not (model_id_ok(model) and _MODEL_LINE.fullmatch(model)):
            continue
        seen.add(model)
        options.append(EngineModel(model, model))
        if len(options) >= MAX_MODELS:
            break
    return tuple(options), None


SPEC = EngineSpec(
    kind="opencode",
    title=TITLE,
    protocol="acp",
    cli_names=("opencode",),
    known_folders={
        "posix": ("~/.opencode/bin", "~/.local/bin"),
        "win32": ("%APPDATA%/npm",),
    },
    # `opencode --version` prints "1.19.0".
    version_pattern=re.compile(
        r"^\s*(?:opencode\s+)?v?(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s*$", re.M
    ),
    # The release whose confinement was checked against the real program.
    min_version="1.19.0",
    install=Install(
        steps={"posix": npm("opencode-ai"), "win32": npm("opencode-ai")},
        docs_url="https://opencode.ai/docs/",
        update_args=("upgrade",),
        native=script("https://opencode.ai/install"),
    ),
    sign_in=SignIn(kind="terminal", terminal_args=("auth", "login"), account_label=TITLE),
    status=StatusCheck(
        args=("auth", "list"),
        parse=parse_providers,
        gates_turns=True,
        refuse=managed_configuration,
    ),
    project_markers=("AGENTS.md", "opencode.json", "opencode.jsonc", ".opencode"),
    user_config_dirs=(".opencode",),
    env_switches={
        "*": {
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
            "OPENCODE_PURE": "1",
        },
        "turn": {
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT": "1",
        },
    },
    launch=AcpLaunch(
        args=("acp",),
        turn_env=turn_env,
        model_option="model",
        own_calls_end_first=True,
        refusal=refusal_tools,
        error_sentence=error_sentence,
        session_gone=session_gone,
    ),
    bridge_mount="acp_stdio",
    confinement=Confinement(
        lever=(
            "OPENCODE_PERMISSION denies every permission by name and by *, and allows only "
            "<bridge>_*; project configuration off; no file system or terminal on offer"
        ),
        confinable=True,
        tool_prefix="{server}_",
    ),
    models=ModelList(live_args=("models",), parse=parse_models),
    # opencode 1.19.0 calls an MCP tool with resetTimeoutOnProgress and no total
    # limit, and the bridge reports progress while a call waits for the trader.
    mcp_call_timeout=math.inf,
    memory_cap_mb=MEMORY_CAP_MB,
    private_home=True,
    # opencode 1.19.0 keeps the sessions a later turn resumes in OPENCODE_DB.
    private_home_kept=True,
    # opencode 1.19.0 loads an active console account's organisation
    # configuration from this database, and machine-wide configuration from
    # this folder in place of the system's (config/managed.ts).
    private_paths={
        "OPENCODE_DB": "opencode.db",
        "OPENCODE_TEST_MANAGED_CONFIG_DIR": "managed",
    },
)
