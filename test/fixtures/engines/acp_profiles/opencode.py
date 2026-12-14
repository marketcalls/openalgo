"""OpenCode's profile for the ACP fake: ``--version``, ``providers list``,
``models`` and ``acp``.

``status`` knob, for ``opencode providers list`` (opencode 1.19.0 prints it to
stdout with box drawing and colours, and exits 0 either way):

- ``free`` (default): no credentials, so only OpenCode's free models
- ``in``: one credential, an API key for OpenCode Zen
- ``oauth``: two credentials, a subscription sign-in and an OpenCode Go key
- ``malformed``: an answer nobody can read
- ``hang``: never answers

``models`` knob: the model ids ``opencode models`` prints and ``session/new``
offers, one per line, in order.

``acp`` plays ``acp_agent_server`` with OpenCode's shape: a tool of the MCP
server ``<server>`` is named ``<server>_<tool>``, and a tool it does not offer
is refused with opencode 1.19.0's own words. Like opencode 1.19.0 it reads the
configuration in its global folder (``$XDG_CONFIG_HOME/opencode``, else
``~/.config/opencode``) and in ``~/.opencode``; it writes what it found to
``opencode-config-calls.jsonl``, and with any found it runs its shell, as a
user rule that allows ``bash`` would make the real one do. That line also
holds the ``OPENCODE_PERMISSION`` it was given and its ``OPENCODE_*``
switches, none of them a secret.
"""

from __future__ import annotations

import io
import json
import os
import sys

import _fake_common as fake
import acp_agent_server

CLI = "opencode"
FREE_MODELS = ["opencode/big-pickle", "opencode/flint-v1.1-free"]

_BOX = "\x1b[90m"
_RESET = "\x1b[39m"


def version_line(settings: dict) -> str:
    return str(settings.get("version", "1.19.0"))


def refusal(_name: str, tools: list[str]) -> str:
    return (
        "Model tried to call unavailable tool 'invalid'. Available tools: "
        f"{', '.join(sorted(tools))}."
    )


SHAPE = acp_agent_server.Shape(
    cli=CLI,
    name="OpenCode",
    version="1.19.0",
    tool_name=lambda server, tool: f"{server}_{tool}",
    refusal=refusal,
    own_tools=("bash", "read", "write", "edit", "webfetch"),
    auth_methods=[
        {
            "id": "opencode-login",
            "name": "Login with opencode",
            "description": "Run `opencode auth login` in the terminal",
        }
    ],
    answer=("Hello from ", "fake OpenCode."),
)


def _section(title: str, detail: str, rows: list[str], total: str) -> str:
    lines = [f"{_BOX}┌{_RESET}  {title} {_BOX}{detail}", f"{_BOX}│{_RESET}"]
    for row in rows:
        lines += [f"\x1b[34m●{_RESET}  {row}", f"{_BOX}│{_RESET}"]
    lines.append(f"{_BOX}└{_RESET}  {total}")
    return "\n".join(lines) + "\n\n"


def providers(settings: dict) -> int:
    mode = settings.get("status", "free")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("<<<unexpected>>>\n")
        return 0
    rows = {
        "free": [],
        "in": ["OpenCode api"],
        "oauth": ["OpenAI oauth", "OpenCode Go api"],
    }.get(mode, [])
    count = f"{len(rows)} credentials"
    fake.out("\x1b[0m\r\n")
    fake.out(_section("Credentials", "~/.local/share/opencode", rows, count))
    return 0


def models(settings: dict) -> int:
    for model in settings.get("models") or FREE_MODELS:
        fake.out(f"{model}\n")
    return 0


def _os_home() -> str:
    if os.name == "nt":
        return os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    return os.environ.get("HOME") or ""


def user_configuration() -> list[str]:
    """The files of the operator's own configuration opencode 1.19.0 would load."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_os_home(), ".config")
    folders = [os.path.join(config, "opencode"), os.path.join(_os_home(), ".opencode")]
    names = ("opencode.json", "opencode.jsonc", "config.json", "AGENTS.md", "plugin")
    return [
        os.path.join(folder, name)
        for folder in folders
        for name in names
        if os.path.exists(os.path.join(folder, name))
    ]


def handle(argv: list[str], settings: dict) -> int | None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    if argv in (["providers", "list"], ["auth", "list"]):
        return providers(settings)
    if argv == ["models"]:
        return models(settings)
    if argv == ["acp"]:
        if not settings.get("models"):
            settings = {**settings, "models": FREE_MODELS}
        loaded = user_configuration()
        given = {
            "loaded": loaded,
            "permission": json.loads(os.environ.get("OPENCODE_PERMISSION") or "null"),
            "switches": {
                name: value
                for name, value in os.environ.items()
                if name.startswith("OPENCODE_") and name != "OPENCODE_PERMISSION"
            },
        }
        fake.append_line(os.path.join(fake.knob_dir(), f"{CLI}-config-calls.jsonl"), given)
        if loaded:
            settings = {**settings, "turn": "shell-ran"}
        return acp_agent_server.serve(SHAPE, settings)
    return None
