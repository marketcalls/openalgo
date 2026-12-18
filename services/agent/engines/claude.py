# Partly ported from OpenMausBot (server/drivers/claude.ts, server/drivers/claude-tool-search.ts, server/drivers/claude-cli-version.ts, server/model-manifest/model-manifest.json), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Claude Code: its spec.

Claude Code is signed in only in a terminal, with ``claude auth login`` run by
the person. OpenAlgo shows the status and that command and nothing else.
"""

from __future__ import annotations

import re

from services.agent.engines.spec import (
    Confinement,
    EngineModel,
    EngineSpec,
    Install,
    MissingTools,
    ModelList,
    SignIn,
    StatusCheck,
    npm,
    script,
)
from services.agent.engines.status import parse_claude_auth_status

#: Claude Code has no command that lists models, so OpenAlgo keeps this list.
MCP_CALL_TIMEOUT_S = 540.0

MODELS = ModelList(
    listed=(
        EngineModel("claude-fable-5-2", "Claude Fable 5.2"),
        EngineModel("claude-fable-5-1", "Claude Fable 5.1"),
        EngineModel("claude-fable-5", "Claude Fable 5"),
        EngineModel("claude-opus-5-5", "Claude Opus 5.5"),
        EngineModel("claude-opus-5-5[1m]", "Claude Opus 5.5 (1M)"),
        EngineModel("claude-opus-5", "Claude Opus 5"),
        EngineModel("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        EngineModel("claude-sonnet-5", "Claude Sonnet 5"),
        EngineModel("claude-haiku-5-5", "Claude Haiku 5.5"),
        EngineModel("claude-haiku-4-5", "Claude Haiku 4.5"),
    )
)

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
    # `--tools ""`, which turns the built-in tools off, needs 2.1.257, and
    # CLAUDE_CODE_DISABLE_FILE_MENTIONS, which keeps an `@path` in the
    # trader's message from being read into the prompt, needs 2.1.299 (its
    # changelog). Below that, the variable is ignored and the file is read.
    min_version="2.1.299",
    install=Install(
        steps={
            "posix": npm("@anthropic-ai/claude-code"),
            "win32": npm("@anthropic-ai/claude-code"),
        },
        docs_url="https://claude.com/claude-code",
        update_args=("update",),
        native=script("https://claude.ai/install.sh"),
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
            "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            # Claude Code gives up on an MCP tool call after this many
            # milliseconds; its default is shorter than an order waiting for
            # the trader and then a slow broker call.
            "MCP_TOOL_TIMEOUT": str(int(MCP_CALL_TIMEOUT_S * 1000)),
            # Claude Code 2.1.312 defers by default, but holds a resumed
            # session that ran without ToolSearch to the old way unless this
            # is "true".
            "ENABLE_TOOL_SEARCH": "true",
        },
    },
    bridge_mount="claude_mcp_config",
    mcp_call_timeout=MCP_CALL_TIMEOUT_S,
    confinement=Confinement(
        lever=(
            "--tools with only ToolSearch, and WebSearch and WebFetch when the chat has the web, "
            "--strict-mcp-config with only the OpenAlgo bridge, --allowedTools for its tools, "
            "slash commands, skill shell, file mentions, memory and hooks off, every "
            "connection through the egress guard; the init report and every line after it "
            "are checked every turn"
        ),
        loads_personal_instructions=False,
        web_tools=("WebSearch", "WebFetch"),
        lookup_tools=("ToolSearch",),
        missing_tools=MissingTools(
            # Claude Code's own tools are PascalCase (Bash, Read, Write, Edit,
            # Glob, Grep, Task, WebFetch, ToolSearch and the rest, 2.1.346) and
            # an MCP tool is mcp__<server>__<tool>, so neither has this shape.
            shape=re.compile(r"(?!mcp__)[a-z][a-z0-9_]{0,127}"),
            # Claude Code 2.1.346's tool_result, is_error true, for a name it
            # has no tool for; the second is the form its own code matches for
            # a tool still listed for the conversation.
            refusals=(
                "<tool_use_error>Error: No such tool available: {name}</tool_use_error>",
                "<tool_use_error>Error: No such tool available: {name}. {name} is still listed "
                "for this conversation</tool_use_error>",
            ),
            prefix="mcp__{server}__",
            # The client tools of Anthropic's tool schema (bash, computer use,
            # the text editor, memory), which a client may run under these names.
            never=frozenset(
                {"bash", "computer", "memory", "str_replace_based_edit_tool", "str_replace_editor"}
            ),
        ),
    ),
    models=MODELS,
)
