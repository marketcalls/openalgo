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
is refused with opencode 1.19.0's own words.
"""

from __future__ import annotations

import io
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
    count = f"{len(rows)} credential" + ("" if len(rows) == 1 else "s")
    fake.out("\x1b[0m\r\n")
    fake.out(_section("Credentials", "~/.local/share/opencode/auth.json", rows, count))
    return 0


def models(settings: dict) -> int:
    for model in settings.get("models") or FREE_MODELS:
        fake.out(f"{model}\n")
    return 0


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
        return acp_agent_server.serve(SHAPE, settings)
    return None
