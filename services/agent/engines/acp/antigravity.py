# Partly ported from OpenMausBot (server/drivers/antigravity-acp.ts, server/drivers/antigravity.ts, server/drivers/antigravity-auth.ts, server/drivers/antigravity-found-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
# Parts adapted from pingdotgg/t3code (apps/server/src/provider/AntigravityAuth.ts: the sign-in's fixed failure lines), MIT License, Copyright (c) 2026 T3 Tools Inc. (full text in third_party/t3-code/LICENSE).
"""Google Antigravity (``agy``): its spec. Its turn protocol is the ACP core (``acp/core.py``).

Every ``agy`` child runs with a home of OpenAlgo's own
(``EngineSpec.private_home``): agy 1.5.30 keeps its settings, its MCP
servers, its plugins and its log under ``<home>/.gemini``, so the operator's
own agy configuration never loads. Its Google sign-in stays where agy keeps
it, the system keyring where there is one; OpenAlgo never reads it and asks
only ``agy login --status``. From Agent settings on the machine running
OpenAlgo, the trader signs in through ACP ``authenticate``: agy opens Google's
page in that machine's browser and takes the answer on a listener of its
own, so no code passes through OpenAlgo. Anywhere else the panel shows
``agy login`` run in OpenAlgo's home for agy.

Security invariant, the confinement lever, written before every turn
(:func:`prepare`): ``settings.json`` replaced whole with ``toolPermission``
``strict``, which asks before every action of agy's own, ``agentMode``
``default`` and deny rules for its shell, file and web actions; an empty
``mcp_config.json`` in place of any MCP server configuration. The session
must hold mode ``default``. The ACP core rejects every permission request
but a bridge call's, so agy's own tools run nothing, and the bridge is the
session's only MCP server, mounted over loopback HTTP since agy 1.5.30 takes
MCP servers only by URL. agy names a bridge tool ``mcp_<server>_<tool>``.

Known open risk: agy 1.5.30 loads a session's MCP tools lazily through its
own ``call_mcp_tool`` unless the session names the server in
``_meta.antigravity.eagerMcpServers``, and leaves out the largest tool
definitions past one budget for them all (google-antigravity/antigravity-cli#1530);
a bridge tool it leaves out is a tool the model does not have.

Known open risk: agy 1.5.30 also applies its machine's administrator policy,
``admin_settings.json`` (``/etc/antigravity`` on Linux, ``/Library/Application
Support/Antigravity`` on macOS, an ``Antigravity`` folder on Windows), and an
organisation's Gemini Enterprise admin controls and feature flags from
Google's servers. No home of OpenAlgo's replaces them. They apply to the
safety Test as they do to a turn, and a tool of agy's own that runs ends the
turn as a breach.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from services.agent.engines.acp.launch import AcpLaunch, SessionSetup
from services.agent.engines.procs import ProbeOutput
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

#: agy's log records every ACP message, the bridge's bearer token included.
LAUNCH_ARGS = (
    "acp",
    "--disable-telemetry",
    "--include-default-customizations=false",
    "--log-file",
    os.devnull,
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

_LIMIT = re.compile(r"RESOURCE_EXHAUSTED|quota|rate limit|too many requests", re.I)


def _write_atomic(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".openalgo-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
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


def prepare(env: Mapping[str, str]) -> None:
    """Replace agy's settings and MCP server configuration in the turn's home."""
    folder = gemini_dir(env)
    _write_atomic(folder / "antigravity-cli" / "settings.json", SETTINGS)
    _write_atomic(folder / "config" / "mcp_config.json", MCP_CONFIG)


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


def parse_status(out: ProbeOutput) -> SignInStatus:
    """``agy login --status``: exit 0 signed in, 1 signed out."""
    if out.returncode == 0:
        return SignInStatus(True, {"method": "subscription"})
    if out.returncode == 1:
        return SignInStatus(False)
    return SignInStatus(None)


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
    status=StatusCheck(args=("login", "--status"), parse=parse_status),
    keep_out_env=(
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GEMINI_HOME",
    ),
    project_markers=("AGENTS.md", "GEMINI.md", ".gemini"),
    user_config_dirs=(".gemini",),
    env_switches={
        "*": {
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        }
    },
    launch=AcpLaunch(
        args=LAUNCH_ARGS,
        model_option="model",
        error_sentence=error_sentence,
        prepare=prepare,
        session_setup=session_setup,
        session_options={"mode": "default"},
    ),
    bridge_mount="acp_http",
    confinement=Confinement(
        lever=(
            "settings.json replaced every turn: toolPermission strict, agentMode default, "
            "deny command, read_file, write_file, read_url and execute_url; no MCP server of "
            "its own; session mode default; every permission request but a bridge call's "
            "rejected"
        ),
        confinable=True,
        tool_prefix="mcp_{server}_",
    ),
    memory_cap_mb=4096,
    private_home=True,
)
