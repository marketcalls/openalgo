# Partly ported from OpenMausBot (server/drivers/acp/grok.ts, server/drivers/acp/grok-sign-in.ts, shared/device-sign-in.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Grok Build: its spec.

Status comes from ``grok models`` alone; OpenAlgo never looks at Grok's own
files. Grok refreshes an expired token inside the first call and says "not
authenticated" while it does, so only a second such answer counts as signed
out. ``XAI_API_KEY`` never reaches it, or it would report the key as a sign-in
and bill the API instead of the subscription.

xAI publishes no Windows installer: the install script is POSIX shell only.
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
    script,
)
from services.agent.engines.status import parse_grok_models

SPEC = EngineSpec(
    kind="grok",
    title="Grok Build",
    protocol="acp",
    cli_names=("grok",),
    # The installer puts the program in ~/.grok/bin; discovery looks only at that
    # folder and the program in it, never at anything else under ~/.grok.
    known_folders={
        "posix": ("~/.grok/bin",),
        "win32": ("~/.grok/bin",),
    },
    # `grok --version` prints "grok 1.0.41 (4220f3b224a6)".
    version_pattern=re.compile(
        r"^\s*grok\s+(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)(?:\s+\([^()\s]{1,64}\))?\s*$",
        re.M,
    ),
    # The first release whose `grok login --device-auth` OpenMausBot verified.
    min_version="1.0.25",
    install=Install(
        steps={"posix": script("https://x.ai/cli/install.sh")},
        docs_url="https://x.ai/cli",
        unavailable="Grok Build is not available on Windows.",
    ),
    sign_in=SignIn(
        kind="device",
        terminal_args=("login", "--device-auth"),
        account_label="Grok",
        login_args=("login", "--device-auth"),
        logout_args=("logout",),
        link=LinkRule(host_suffixes=("x.ai", "grok.com"), query_keys=("user_code",)),
        code_pattern=re.compile(r"[A-Z0-9]{4,12}(?:-[A-Z0-9]{2,12}){0,3}"),
    ),
    status=StatusCheck(args=("models",), parse=parse_grok_models, confirm_signed_out=2),
    home_env="GROK_HOME",
    keep_out_env=("XAI_API_KEY",),
    project_markers=("AGENTS.md", ".grok"),
    user_config_dirs=(".grok",),
    bridge_mount="acp_stdio",
    confinement=Confinement(
        lever=(
            "--permission-mode default; session/new _meta.agentProfile with "
            "injectDefaultTools:false, discoverSkills:false, and only search_tool and use_tool"
        ),
    ),
)
