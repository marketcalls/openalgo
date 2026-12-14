# Partly ported from OpenMausBot (server/drivers/codex.ts, server/drivers/codex-device-auth.ts, shared/device-sign-in.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Codex: its spec. Its turn protocol is ``codex_stream.py``.

Codex has its own device login, ``codex login --device-auth``, which OpenAlgo
may start: the CLI talks to OpenAI, and OpenAlgo only shows the page and code
it prints, after checking both against the rules below.
"""

from __future__ import annotations

import os
import platform
import re
import sys
from collections.abc import Sequence
from pathlib import Path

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


# codex-cli 0.174.0: npm's `@openai/codex/bin/codex.js` starts
# `vendor/<triple>/bin/codex` of the `@openai/codex-<os>-<arch>` package Node
# resolves from it, else of its own `vendor` folder.
_NPM_LAUNCHER = ("@openai", "codex", "bin", "codex.js")
_NPM_TARGETS = {
    ("linux", "x64"): ("x86_64-unknown-linux-musl", "codex-linux-x64"),
    ("linux", "arm64"): ("aarch64-unknown-linux-musl", "codex-linux-arm64"),
    ("darwin", "x64"): ("x86_64-apple-darwin", "codex-darwin-x64"),
    ("darwin", "arm64"): ("aarch64-apple-darwin", "codex-darwin-arm64"),
    ("win32", "x64"): ("x86_64-pc-windows-msvc", "codex-win32-x64"),
    ("win32", "arm64"): ("aarch64-pc-windows-msvc", "codex-win32-arm64"),
}
_NODE_ARCHES = {
    "x86_64": "x64",
    "amd64": "x64",
    "x64": "x64",
    "aarch64": "arm64",
    "arm64": "arm64",
}
#: The Node arch of each machine type a Windows program's PE header names.
_PE_ARCHES = {0x8664: "x64", 0xAA64: "arm64"}


def npm_target(system: str, machine: str) -> tuple[str, str] | None:
    """The target triple and platform package npm's Codex launcher picks on
    ``system`` (``sys.platform``) under a Node of ``machine``'s arch."""
    name = "linux" if system.startswith("linux") else system
    arch = _NODE_ARCHES.get(machine.lower())
    return _NPM_TARGETS.get((name, arch)) if arch else None


def node_arch(node_exe: str) -> str | None:
    """The arch of the Windows Node at ``node_exe``, from its PE header; None when unread.

    npm's Codex launcher picks its program by Node's own arch, which is x64 for
    an x64 Node on an ARM64 Windows.
    """
    try:
        with open(node_exe, "rb") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    if head[:2] != b"MZ" or len(head) < 0x40:
        return None
    at = int.from_bytes(head[0x3C:0x40], "little")
    if head[at : at + 4] != b"PE\0\0":
        return None
    return _PE_ARCHES.get(int.from_bytes(head[at + 4 : at + 6], "little"))


def npm_native_codex(launcher: Path, machine: str) -> Path | None:
    """The program npm's ``bin/codex.js`` at ``launcher`` starts under a Node of
    ``machine``'s arch, when it is there."""
    target = npm_target(sys.platform, machine)
    if target is None:
        return None
    triple, package = target
    vendor = launcher.parent.parent / "vendor"
    for folder in (launcher.parent, *launcher.parent.parents):
        if folder.name == "node_modules":
            continue
        found = folder / "node_modules" / "@openai" / package
        if (found / "package.json").is_file():
            vendor = found / "vendor"
            break
    program = vendor / triple / "bin" / ("codex.exe" if sys.platform == "win32" else "codex")
    return program if program.is_file() else None


def launched_files(files: Sequence[str]) -> list[str]:
    """The program each npm launcher among ``files`` starts, by the arch of the
    ``node.exe`` among them when there is one, else of this machine."""
    node = next((file for file in files if Path(file).name.lower() == "node.exe"), None)
    machine = (node_arch(node) if node else None) or platform.machine()
    started = []
    for file in files:
        real = Path(os.path.realpath(file))
        if tuple(os.path.normcase(part) for part in real.parts[-4:]) != _NPM_LAUNCHER:
            continue
        program = npm_native_codex(real, machine)
        if program is not None:
            started.append(str(program))
    return started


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
    # seccomp profile refuses the user namespace it needs. An older Codex may
    # lack the command, and its refusal would read as a sandbox that cannot
    # start, so only this version and later are asked.
    linux_sandbox_probe=("sandbox", "linux", "--", "true"),
    linux_sandbox_probe_since="0.174.0",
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
    hooks={"login_failure": login_failure, "launched_files": launched_files},
)
