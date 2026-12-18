# Partly ported from OpenMausBot (server/drivers/acp/grok.ts, server/drivers/acp/grok-sign-in.ts, shared/device-sign-in.ts, server/model-manifest/model-manifest.json), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Grok Build: its spec.

Status comes from ``grok models`` alone; OpenAlgo never looks at Grok's own
files. Grok refreshes an expired token inside the first call and says "not
authenticated" while it does, so only a second such answer counts as signed
out. ``XAI_API_KEY`` never reaches it, or it would report the key as a sign-in
and bill the API instead of the subscription.

xAI's Windows installer (``install.ps1``) is not offered: OpenAlgo has not been
checked against Grok Build on Windows, so it looks for Grok only on macOS and Linux.
"""

from __future__ import annotations

import re

from services.agent.engines.spec import (
    Confinement,
    EngineModel,
    EngineSpec,
    Install,
    LinkRule,
    ModelList,
    SignIn,
    StatusCheck,
    script,
)
from services.agent.engines.status import parse_grok_models

_OLD_LOGIN = re.compile(
    r"(unexpected argument|unrecognized (argument|option)|unknown option).*device-(auth|code)",
    re.I,
)
_NO_DEVICE_LOGIN = re.compile(r"device-code login is not available", re.I)
_EXPIRED = re.compile(r"expired", re.I)
_DECLINED = re.compile(r"denied|rejected", re.I)


def login_failure(output: str) -> str:
    """The trader's sentence for a ``grok login --device-auth`` that failed.

    Only classifies the output and never repeats it: it can carry a token.
    """
    if _OLD_LOGIN.search(output):
        return (
            "This copy of Grok Build is too old to sign in with a code. Update Grok Build on the "
            "machine running OpenAlgo, then try again."
        )
    if _NO_DEVICE_LOGIN.search(output):
        return (
            "This Grok account cannot sign in with a code. Run grok login in a terminal on the "
            "machine running OpenAlgo instead."
        )
    if _EXPIRED.search(output):
        return "The Grok sign-in code expired. Start sign-in again for a new code."
    if _DECLINED.search(output):
        return "Grok sign-in was declined in the browser. Start sign-in again to try once more."
    return (
        "Grok sign-in did not finish. Check that the machine running OpenAlgo can reach Grok, "
        "then try again."
    )


SPEC = EngineSpec(
    kind="grok",
    title="Grok Build",
    protocol="acp",
    cli_names=("grok",),
    # The installer puts the program in ~/.grok/bin; discovery looks only at that
    # folder and the program in it, never at anything else under ~/.grok.
    known_folders={"posix": ("~/.grok/bin",)},
    # `grok --version` prints "grok 1.0.41 (4220f3b224a6)".
    version_pattern=re.compile(
        r"^\s*grok\s+(?P<version>\d+\.\d+\.\d+[0-9A-Za-z.+-]*)(?:\s+\([^()\s]{1,64}\))?\s*$",
        re.M,
    ),
    # The first release whose `grok login --device-auth` has been verified.
    min_version="1.0.25",
    install=Install(
        steps={"posix": script("https://x.ai/cli/install.sh")},
        docs_url="https://x.ai/cli",
        unavailable="OpenAlgo does not support Grok Build on Windows yet.",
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
    # `grok models` names only the default model, so OpenAlgo keeps this list.
    models=ModelList(
        listed=(
            EngineModel("grok-4.7", "Grok 4.7"),
            EngineModel("grok-4.6", "Grok 4.6"),
            EngineModel("grok-4.5", "Grok 4.5"),
        )
    ),
    hooks={"login_failure": login_failure},
)
