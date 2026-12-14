# Partly ported from OpenMausBot (server/drivers/codex.ts, server/drivers/codex-device-auth.ts, shared/device-sign-in.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Codex: its spec. Its turn protocol is ``codex_stream.py``.

Codex has its own device login, ``codex login --device-auth``, which OpenAlgo
may start: the CLI talks to OpenAI, and OpenAlgo only shows the page and code
it prints, after checking both against the rules below.
"""

from __future__ import annotations

import re

from services.agent.engines.spec import (
    Confinement,
    EngineSpec,
    Install,
    LinkRule,
    ModelList,
    SignIn,
    StatusCheck,
    npm,
    script,
)
from services.agent.engines.status import parse_codex_login_status

_OLD_LOGIN = re.compile(
    r"(unexpected argument|unrecognized (argument|option)|unknown option).*device-auth", re.I
)
_DEVICE_REFUSED = re.compile(
    r"device.{0,40}(disabled|not enabled|not allowed)|enable.{0,40}device", re.I
)
_EXPIRED = re.compile(r"expired|expiration|timed out", re.I)

#: Seconds Codex waits on one bridge call (``tool_timeout_sec``): an order
#: waiting for the trader, then the longest call.
MCP_CALL_TIMEOUT_S = 540.0


def login_failure(output: str) -> str:
    """The trader's sentence for a ``codex login --device-auth`` that failed.

    Only classifies the output and never repeats it: it can carry a token.
    """
    if _OLD_LOGIN.search(output):
        return (
            "This copy of Codex is too old to sign in with a code. Update Codex on the machine "
            "running OpenAlgo, then try again."
        )
    if _DEVICE_REFUSED.search(output):
        return (
            "OpenAI did not allow sign-in with a code for this account. Turn on device code "
            "sign-in in ChatGPT Settings, under Security (your ChatGPT admin may need to), then "
            "try again."
        )
    if _EXPIRED.search(output):
        return "The ChatGPT sign-in code expired. Start sign-in again for a new code."
    return (
        "ChatGPT sign-in did not finish. If OpenAI said sign-in with a code is not allowed, turn "
        "it on in ChatGPT Settings, under Security, then try again."
    )


SPEC = EngineSpec(
    kind="codex",
    title="Codex",
    protocol="codex_app_server",
    cli_names=("codex",),
    known_folders={
        "posix": ("~/.local/bin",),
        "win32": ("%APPDATA%/npm",),
    },
    # `codex --version` prints "codex-cli 0.165.0".
    version_pattern=re.compile(
        r"^\s*codex-cli\s+(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s*$", re.M
    ),
    min_version="0.169.0",
    # codex-cli 0.174.0: `codex sandbox linux -- <command>` runs the command
    # under Codex's own bubblewrap sandbox, signed out. Docker's default
    # seccomp profile refuses the user namespace it needs.
    linux_sandbox_probe=("sandbox", "linux", "--", "true"),
    install=Install(
        steps={"posix": npm("@openai/codex"), "win32": npm("@openai/codex")},
        docs_url="https://github.com/openai/codex",
        native=script("https://chatgpt.com/codex/install.sh", "sh"),
    ),
    sign_in=SignIn(
        kind="device",
        terminal_args=("login", "--device-auth"),
        account_label="ChatGPT",
        login_args=("login", "--device-auth"),
        logout_args=("logout",),
        link=LinkRule(hosts=("auth.openai.com",), paths=("/codex/device", "/codex/device/")),
        code_pattern=re.compile(r"[A-Z0-9]{4,8}-[A-Z0-9]{4,8}"),
    ),
    status=StatusCheck(args=("login", "status"), parse=parse_codex_login_status),
    home_env="CODEX_HOME",
    keep_out_env=(
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "AZURE_OPENAI_API_KEY",
    ),
    project_markers=("AGENTS.md", "AGENTS.override.md", ".codex"),
    user_config_dirs=(".codex",),
    bridge_mount="codex_overrides",
    mcp_call_timeout=MCP_CALL_TIMEOUT_S,
    confinement=Confinement(
        lever=(
            "features and subagents off, OpenAI's hosted web search live (disabled when the "
            "chat has no web), no execution environment, read-only sandbox, notify=[], "
            "ambient MCP servers off, every connection through the egress guard; "
            "config/read and the thread are checked every turn"
        ),
        # codex-cli 0.174.0: the current models run in code mode, so `exec` and
        # `wait` carry every tool, among them `apply_patch`, which answers "No
        # usable execution environment" with none; the MCP resource tools reach
        # only the bridge, the clock tells the time, and
        # `send_message_to_user_async`, which models listing it in their catalog
        # get whatever the feature says, only adds a message to the reply.
        vendor_internal_tools=(
            "exec",
            "functions.exec",
            "wait",
            "functions.wait",
            "apply_patch",
            "functions.apply_patch",
            "list_mcp_resources",
            "list_mcp_resource_templates",
            "read_mcp_resource",
            "clock__curr_time",
            "clock.curr_time",
            "curr_time",
            "send_message_to_user_async",
            "functions.send_message_to_user_async",
        ),
        # codex-cli 0.174.0 with web search live: the model reports its web
        # tool as `web.run` (or `web__run`), and every search or page it opens
        # arrives as a `webSearch` item, run by OpenAI.
        web_tools=("web_search", "web.run", "web__run"),
        # codex-cli 0.174.0 keeps MCP tool schemas out of its model's requests:
        # a bridge listing cut by more than half left a turn's input tokens
        # unchanged.
        defers_mcp_tools=True,
    ),
    # Security invariant: the listing names OpenAI's own provider, so a provider
    # in the user's config.toml, and any `auth.command` it would run to get a
    # token, never starts when OpenAlgo asks for the ChatGPT models.
    models=ModelList(live_args=("app-server", "-c", 'model_provider="openai"')),
    hooks={"login_failure": login_failure},
)
