# Partly ported from OpenMausBot (server/drivers/claude.ts, server/drivers/claude-cli-version.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Claude Code: its spec.

Claude Code is signed in only in a terminal, with ``claude auth login`` run by
the person. OpenAlgo shows the status and that command and nothing else.
"""

from __future__ import annotations

import re

from services.agent.engines.spec import (
    Confinement,
    EngineSpec,
    Install,
    SignIn,
    StatusCheck,
    npm,
)
from services.agent.engines.status import parse_claude_auth_status

SPEC = EngineSpec(
    kind="claude_code",
    title="Claude Code",
    protocol="claude_stream",
    cli_names=("claude",),
    known_folders={
        "posix": ("~/.local/bin",),
        "win32": ("%APPDATA%/npm", "~/.local/bin"),
    },
    # `claude --version` prints "2.1.284 (Claude Code)".
    version_pattern=re.compile(
        r"^\s*(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)\s+\(Claude Code\)\s*$", re.M
    ),
    # `--tools ""`, which turns the built-in tools off, needs 2.1.257.
    min_version="2.1.257",
    install=Install(
        steps={
            "posix": npm("@anthropic-ai/claude-code"),
            "win32": npm("@anthropic-ai/claude-code"),
        },
        docs_url="https://claude.com/claude-code",
        update_args=("update",),
    ),
    sign_in=SignIn(
        kind="terminal",
        terminal_args=("auth", "login"),
        logout_args=("auth", "logout"),
        account_label="Claude",
    ),
    status=StatusCheck(args=("auth", "status", "--json"), parse=parse_claude_auth_status),
    home_env="CLAUDE_CONFIG_DIR",
    keep_out_env=(
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
    ),
    project_markers=("CLAUDE.md", "CLAUDE.local.md", ".claude", ".mcp.json"),
    user_config_dirs=(".claude",),
    env_switches={
        "*": {"DISABLE_AUTOUPDATER": "1"},
        "turn": {
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "CLAUDE_CODE_DISABLE_CRON": "1",
        },
    },
    bridge_mount="claude_mcp_config",
    confinement=Confinement(
        lever='--tools "", --strict-mcp-config and hooks off; the init tool list is checked every turn',
    ),
)
