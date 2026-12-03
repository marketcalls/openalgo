# Partly ported from OpenMausBot (server/drivers/codex.ts, server/drivers/codex-device-auth.ts, shared/device-sign-in.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Codex: its spec.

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
    SignIn,
    StatusCheck,
    npm,
)
from services.agent.engines.status import parse_codex_login_status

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
    min_version="0.146.0",
    install=Install(
        steps={"posix": npm("@openai/codex"), "win32": npm("@openai/codex")},
        docs_url="https://github.com/openai/codex",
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
    confinement=Confinement(
        lever=(
            "features and web search off, read-only sandbox, notify=[], ambient MCP servers "
            "off; config/read is checked every turn"
        ),
    ),
)
