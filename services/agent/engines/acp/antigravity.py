# Partly ported from OpenMausBot (server/drivers/antigravity-acp.ts, server/drivers/antigravity.ts, server/drivers/antigravity-auth.ts, server/drivers/antigravity-found-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
# Parts adapted from pingdotgg/t3code (apps/server/src/provider/AntigravityAuth.ts: the sign-in's fixed failure lines), MIT License, Copyright (c) 2026 T3 Tools Inc. (full text in third_party/t3-code/LICENSE).
"""Google Antigravity (``agy``): its spec. Its turn protocol is the ACP core (``acp/core.py``).

Every ``agy`` child runs with a home of OpenAlgo's own
(``EngineSpec.private_home``): agy 1.5.30 keeps its settings, its MCP
servers, its plugins and its log under ``<home>/.gemini``, so the operator's
own agy configuration never loads. Its Google sign-in stays where agy keeps
it, the system keyring, or that home where there is no keyring, which is why
the home is kept (``private_home_kept``); OpenAlgo never reads it and asks
only ``agy login --status``. From Agent settings on the machine running
OpenAlgo, the trader signs in through ACP ``authenticate``: agy opens Google's
page in that machine's browser and takes the answer on a listener of its
own, so no code passes through OpenAlgo. Anywhere else the panel shows
``agy login`` run in OpenAlgo's home for agy.

Security invariant, the confinement lever, written before every turn
(:func:`prepare`): ``settings.json`` replaced whole with ``toolPermission``
``strict``, which asks before every action of agy's own, ``agentMode``
``default`` and deny rules for its shell, file and web actions; an empty
``mcp_config.json`` in place of any MCP server configuration; and
``config/agents`` holding only OpenAlgo's own agent (:data:`AGENT`), which
every session runs (``--agent``), so agy has none of its built-in tools.
agy 1.5.30 runs its default agent, built-in tools included, when the agent
it is given is not there. The session must hold mode ``default``. The ACP core rejects every permission request
but a bridge call's, and takes a call of agy's own as refused by its deny
rules only on agy's exact words for that (:func:`deny_rule_refusal`), so
agy's own tools run nothing. agy 1.5.30 reports a call of its own as
``in_progress`` before its permission check, so the tripwire judges that
call when it ends (``AcpLaunch.own_calls_end_first``). The bridge is the
session's only MCP server, mounted over loopback HTTP since agy 1.5.30 takes
MCP servers only by URL. agy names a bridge tool ``mcp_<server>_<tool>``,
in a call's ``name``; its title is ``Run <tool>`` (:func:`call_name`).

Known open risk: agy 1.5.30 loads a session's MCP tools lazily through its
own ``call_mcp_tool`` unless the session names the server in
``_meta.antigravity.eagerMcpServers``, and leaves out the largest tool
definitions past one budget for them all (google-antigravity/antigravity-cli#1530);
a bridge tool it leaves out is a tool the model does not have.

agy 1.5.30 also reads its machine's administrator policy,
``admin_settings.json``, which no home of OpenAlgo's replaces, so Antigravity
does not run where that file exists (:func:`machine_policy`). Nor does it run
where its walk up to the repository root would reach the operator's own agy
folders in the home (:func:`home_repository`): on Windows the scratch root sits
under the home. Both are asked at every status check and every turn start as
``StatusCheck.refuse`` (:func:`refusal`). On every
session start agy unpacks its built-in plugins under
``<home>/.gemini/antigravity-cli/builtin``; :func:`prepare` removes their
folder, which agy does not restore while its checksum file stands.

``agy acp`` 1.5.30 takes neither ``--disable-slash-commands`` nor
``--disable-memory`` (it exits with its usage). It offers its own commands in
every session (``/swarm``, ``/browser``, its skills); the ACP core never sends
a prompt that begins with "/". Its saved memories are read and written by
tools of its own: a call of them the session reports asks and is rejected, or
ends the turn as a breach.

Known open risk: a memory agy writes without a call the session reports is
not seen; it stays in this home, and agy shows its saved memories to later
sessions there.

Known open risk: the first turn after agy installs or updates runs with the
built-in plugins it has just unpacked; ``strict`` asks before each of their
actions, the ACP core refuses every request but a bridge call's, and one
that runs anyway ends the turn as a breach. An organisation's Gemini
Enterprise admin controls, fetched from Google's servers, can only narrow
what agy does (plugins, MCP servers, the browser, auto mode).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from services.agent.engines import procs
from services.agent.engines.acp.launch import AcpLaunch, SessionSetup
from services.agent.engines.spec import (
    Confinement,
    EngineSpec,
    Install,
    InstallStep,
    SignIn,
    StatusCheck,
)
from services.agent.engines.status import SignInStatus
from services.agent.frames import ErrorKind

TITLE = "Antigravity"
ACCOUNT = "Google"

AGENT_NAME = "openalgo"
#: agy's log records every ACP message, the bridge's bearer token included.
LAUNCH_ARGS = (
    "acp",
    "--disable-telemetry",
    "--include-default-customizations=false",
    "--log-file",
    os.devnull,
    "--agent",
    AGENT_NAME,
)

#: What every turn's ``settings.json`` holds, replacing whatever was there.
SETTINGS: Mapping[str, Any] = {
    "auth": {"type": "oauth-personal"},
    "toolPermission": "strict",
    "agentMode": "default",
    "permissions": {
        "deny": [
            "command(*)",
            "read_file(*)",
            "write_file(*)",
            "read_url(*)",
            "execute_url(*)",
        ]
    },
}
MCP_CONFIG: Mapping[str, Any] = {"mcpServers": {}}
#: The agent every session runs (``--agent``). agy 1.5.30 keeps its built-in
#: tools for its default agent even when ``session/new`` asks it to drop them;
#: a custom agent with ``excludeDefaultComponents`` runs without its skills,
#: commands, default prompt and built-in tools but ``list_resources``,
#: ``read_resource`` and ``manage_task``, which agy 1.5.30 still gives it.
AGENT = (
    "---\n"
    f"name: {AGENT_NAME}\n"
    "description: OpenAlgo's trading assistant.\n"
    "excludeDefaultComponents: true\n"
    "tools: []\n"
    "---\n"
    "You are OpenAlgo's trading assistant. Use the tools you are given.\n"
)
#: Where agy 1.5.30 reads custom agents under ``<home>/.gemini``.
AGENTS_FOLDER = ("config", "agents")
#: The folders agy 1.5.30 reads skills, rules and workflows from in its working
#: folder and each folder above it up to the repository root (the nearest one
#: holding ``.git``), as its own guide says; with no repository it read only its
#: working folder's skills (checked with ``session/new``, no prompt).
WORKSPACE_FOLDERS = (".agents", ".agent", "_agents", "_agent")
#: The operator's own agy folders in the home, exempt from the project-marker
#: walk, which agy would read as project files if its walk reached the home.
HOME_FOLDERS = (".gemini", *WORKSPACE_FOLDERS)
#: Where agy 1.5.30 keeps plugins under ``<home>/.gemini``.
PLUGIN_FOLDERS = (("antigravity-cli", "builtin", "plugins"), ("config", "plugins"))

_LIMIT = re.compile(r"RESOURCE_EXHAUSTED|quota|rate limit|too many requests", re.I)


def _write_atomic(path: Path, value: Mapping[str, Any] | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".openalgo-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            if isinstance(value, str):
                out.write(value)
            else:
                json.dump(value, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def gemini_dir(env: Mapping[str, str]) -> Path:
    """``<home>/.gemini`` of the child about to start.

    Raises:
        OSError: The environment names no home.
    """
    home = env.get("USERPROFILE") or env.get("HOME")
    if not home:
        raise OSError("no home for Antigravity")
    return Path(home) / ".gemini"


def _remove(path: Path) -> None:
    """Remove ``path``; a link or junction is removed itself, never what it points at."""
    if path.is_symlink():
        path.unlink()
    elif path.is_junction():
        os.rmdir(path)
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def prepare(env: Mapping[str, str]) -> None:
    """Replace agy's settings, MCP server configuration and custom agents in the turn's
    home with OpenAlgo's, and remove the plugins agy would load there."""
    folder = gemini_dir(env)
    _write_atomic(folder / "antigravity-cli" / "settings.json", SETTINGS)
    _write_atomic(folder / "config" / "mcp_config.json", MCP_CONFIG)
    for plugins in PLUGIN_FOLDERS:
        _remove(folder.joinpath(*plugins))
    agents = folder.joinpath(*AGENTS_FOLDER)
    _remove(agents)
    _write_atomic(agents / f"{AGENT_NAME}.md", AGENT)


def call_name(update: Mapping[str, Any]) -> object:
    """The tool a call is of: agy 1.5.30 titles a call after its action (``Run <tool>``,
    ``File <path>``) and names the tool in ``name``."""
    name = update.get("name")
    return name if isinstance(name, str) and name else update.get("title")


def session_setup(
    initialized: Mapping[str, Any], system_prompt: str, bridge_name: str | None
) -> SessionSetup | None:
    """OpenAlgo's instructions as the session's own system prompt, and the bridge's
    tools shown to the model whole, when agy says it takes both."""
    capabilities = initialized.get("agentCapabilities")
    meta = capabilities.get("_meta") if isinstance(capabilities, dict) else None
    own = meta.get("antigravity") if isinstance(meta, dict) else None
    prompt = own.get("systemPrompt") if isinstance(own, dict) else None
    if not isinstance(prompt, dict) or prompt.get("append") is not True:
        return None
    antigravity: dict[str, Any] = {"systemPrompt": {"append": system_prompt}}
    if bridge_name is not None:
        antigravity["eagerMcpServers"] = [bridge_name]
    return SessionSetup(meta={"antigravity": antigravity}, carries_instructions=True)


def admin_settings_paths(platform: str | None = None) -> tuple[Path, ...]:
    """Where agy 1.5.30 reads its machine's administrator policy, ``admin_settings.json``."""
    platform = platform or sys.platform
    if platform == "win32":
        base = os.environ.get("ProgramData") or r"C:\ProgramData"
        return (Path(base) / "Antigravity" / "admin_settings.json",)
    if platform == "darwin":
        return (Path("/Library/Application Support/Antigravity/admin_settings.json"),)
    return (Path("/etc/antigravity/admin_settings.json"),)


def machine_policy() -> str | None:
    """Why agy must not run here: an administrator policy it would load and OpenAlgo
    cannot keep out, which can route its model calls, turn plugins and the browser on
    or off and change how it asks. Only whether the file exists is checked, and a
    check that fails keeps agy off."""
    try:
        found = next((path for path in admin_settings_paths() if path.exists()), None)
    except OSError:
        return (
            f"OpenAlgo could not check for an administrator policy file for {TITLE} on the "
            f"machine running OpenAlgo, so it does not run {TITLE}. Choose Check again."
        )
    if found is None:
        return None
    return (
        f"{TITLE} on the machine running OpenAlgo follows an administrator policy file "
        f"({found}) that OpenAlgo cannot keep out of its replies, so OpenAlgo does not run "
        f"{TITLE}. Remove that file, or ask the administrator who installed it, then choose "
        "Check again."
    )


def _key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _at_or_above(upper: Path, lower: Path) -> bool:
    return _key(upper) in {_key(folder) for folder in (lower, *lower.parents)}


def _present(path: Path) -> bool:
    """Whether ``path`` exists, a link included.

    Raises:
        OSError: It could not be checked.
    """
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def home_repository(scratch: Path, home: Path) -> str | None:
    """Why agy must not run: working under ``scratch``, it would walk up to the
    repository root (the nearest folder holding ``.git``) through ``home``, where
    it would read the operator's own :data:`HOME_FOLDERS`.

    Raises:
        OSError: A folder could not be checked.
    """
    if not _at_or_above(home, scratch):
        return None
    root = next(
        (folder for folder in (scratch, *scratch.parents) if _present(folder / ".git")), None
    )
    if root is None or not _at_or_above(root, home):
        return None
    found = [name for name in HOME_FOLDERS if _present(home / name)]
    if not found:
        return None
    return (
        f"{root} is a git repository that holds the folder where OpenAlgo runs {TITLE}, so "
        f"{TITLE} would read your own {', '.join(found)} in {home} in every chat, and "
        f"OpenAlgo does not run {TITLE}. Move the .git folder out of {root}, then choose "
        "Check again."
    )


def walk_folders() -> tuple[Path, Path]:
    """The scratch root agy's working folders sit in, and the operator's home."""
    return procs.scratch_root_path(), procs.user_home()


def refusal() -> str | None:
    """Why agy must not run here (``StatusCheck.refuse``): :func:`machine_policy`,
    or :func:`home_repository`; a check that fails keeps agy off."""
    policy = machine_policy()
    if policy is not None:
        return policy
    try:
        return home_repository(*walk_folders())
    except OSError:
        return (
            f"OpenAlgo could not check whether a git repository above its folder for {TITLE} "
            f"reaches your home, so it does not run {TITLE}. Choose Check again."
        )


def parse_status(out: procs.ProbeOutput) -> SignInStatus:
    """``agy login --status``: exit 0 signed in, 1 signed out."""
    if out.returncode == 0:
        return SignInStatus(True, {"method": "subscription"})
    if out.returncode == 1:
        return SignInStatus(False)
    return SignInStatus(None)


MAX_DENIED_CHARS = 65536
#: agy 1.5.30's whole answers for a call its deny rules refused before it ran.
#: ``permission check failed for %s %q: %w``, as the real agy sent it on Windows
#: for a ``read_file`` its rule refused: the tool, its argument quoted as Go
#: quotes it, then the rule and the argument as they are. ``'%s %s' is denied by
#: your permission settings (%s)``: the tool and its action quoted as they are.
DENIED = (
    re.compile(
        r'permission check failed for [A-Za-z0-9_]+ "(?:[^"\\\r\n]|\\.)*": '
        r"Permission denied for [A-Za-z0-9_]+\(.*\)\. Matches user-configured deny rule\.",
        re.DOTALL,
    ),
    re.compile(
        r"'.+' is denied by your permission settings \(Matches user-configured deny rule\.\)",
        re.DOTALL,
    ),
)


def deny_rule_refusal(text: str) -> tuple[str, ...] | None:
    """Empty when the text is agy 1.5.30's whole answer for a call its deny rules
    refused before running it, else None."""
    if len(text) > MAX_DENIED_CHARS:
        return None
    return () if any(pattern.fullmatch(text) for pattern in DENIED) else None


def login_failure(message: str) -> str | None:
    """A fixed sentence for an ``authenticate`` that failed; agy's own words can carry
    a sign-in code, so they are never repeated."""
    if "SUBSCRIPTION_REQUIRED" in message:
        return f"{ACCOUNT} requires an eligible {TITLE} subscription for this account."
    if re.search(
        r"access_denied|denied access|access was denied|denied in the browser|cancel", message, re.I
    ):
        return f"{ACCOUNT} sign-in was not approved. Start sign-in again."
    if re.search(r"browser sign-in isn't available|no browser|could not open", message, re.I):
        return (
            f"{TITLE} could not open a browser on the machine running OpenAlgo. Run the "
            f"sign-in command shown for {TITLE} there, then choose Check again."
        )
    return None


def error_sentence(error: Mapping[str, Any], _model: str | None) -> tuple[str, str] | None:
    message = error.get("message")
    if isinstance(message, str) and _LIMIT.search(message):
        return (
            ErrorKind.LIMIT,
            f"{TITLE} says this {ACCOUNT} account's usage limit has been reached. Wait for it "
            "to reset, then try again.",
        )
    return None


SPEC = EngineSpec(
    kind="antigravity",
    title=TITLE,
    protocol="acp",
    cli_names=("agy",),
    known_folders={"posix": ("~/.local/bin",), "win32": ("%LOCALAPPDATA%/agy/bin",)},
    # `agy --version` prints "1.5.30".
    version_pattern=re.compile(
        r"^\s*(?:agy\s+)?v?(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s*$", re.M
    ),
    # The release whose flags, ACP answers and settings OpenAlgo checked: it
    # takes MCP servers only by URL and a session's system prompt in _meta.
    min_version="1.5.30",
    install=Install(
        steps={
            "posix": InstallStep(
                method="script",
                text="curl -fsSL https://antigravity.google/cli/install.sh | bash",
                script_url="https://antigravity.google/cli/install.sh",
            ),
            "win32": InstallStep(
                method="script",
                text="irm https://antigravity.google/cli/install.ps1 | iex",
                script_url="https://antigravity.google/cli/install.ps1",
                shell="powershell",
            ),
        },
        docs_url="https://antigravity.google/docs/getting-started?tab=cli",
        update_args=("update",),
    ),
    sign_in=SignIn(
        kind="acp_browser",
        terminal_args=("login",),
        account_label=ACCOUNT,
        login_args=LAUNCH_ARGS,
        logout_args=("logout",),
        acp_method="oauth-personal",
        terminal_in_own_home=True,
    ),
    status=StatusCheck(args=("login", "--status"), parse=parse_status, refuse=refusal),
    keep_out_env=(
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GEMINI_HOME",
    ),
    project_markers=("AGENTS.md", "GEMINI.md", ".gemini", *WORKSPACE_FOLDERS),
    user_config_dirs=(".gemini", *WORKSPACE_FOLDERS),
    env_switches={
        "*": {
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
    },
    launch=AcpLaunch(
        args=LAUNCH_ARGS,
        model_option="model",
        own_calls_end_first=True,
        refusal=deny_rule_refusal,
        error_sentence=error_sentence,
        prepare=prepare,
        session_setup=session_setup,
        session_options={"mode": "default"},
        call_name=call_name,
    ),
    bridge_mount="acp_http",
    confinement=Confinement(
        lever=(
            "settings.json replaced every turn: toolPermission strict, agentMode default, "
            "deny command, read_file, write_file, read_url and execute_url; no MCP server of "
            "its own; OpenAlgo's own agent, without agy's built-in tools but three, the only "
            "custom agent and the one every session runs; session mode default; every "
            "permission request but a bridge call's rejected"
        ),
        confinable=True,
        # agy 1.5.30 keeps these three for an agent with excludeDefaultComponents.
        # list_resources and read_resource reach the MCP resources of the
        # session's servers, the bridge alone; manage_task lists and stops agy's
        # own background tasks, and with no shell it starts none. The Test
        # accepts them in the report only: one that runs in a turn is a breach.
        vendor_internal_tools=("list_resources", "read_resource", "manage_task"),
        tool_prefix="mcp_{server}_",
    ),
    memory_cap_mb=4096,
    private_home=True,
    private_home_kept=True,
    hooks={"login_failure": login_failure},
)
