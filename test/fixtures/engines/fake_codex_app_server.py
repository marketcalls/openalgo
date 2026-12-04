# Partly ported from OpenMausBot (server/testing/fake-codex-login-cli.ts, fake-codex-app-server.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``codex`` CLI: ``--version``, ``login status``,
``login --device-auth``, ``logout`` and the ``model/list`` part of ``app-server``.

``status`` knob, with the outputs codex-cli 0.160.1 and 0.165.0 print (to
stderr, as the CLI does):

- ``in`` (default): ``Logged in using ChatGPT``, exit 0
- ``api-key``: ``Logged in using an API key - sk-proj-***ABCD``, exit 0
- ``api-key-new``: ``API key configured - sk-proj-***ABCD``, exit 0
- ``out``: ``Not logged in``, exit 1
- ``error``: ``Error checking login status: ...``, exit 1
- ``malformed``: an answer nobody can read, exit 0
- ``hang``: never answers

The login prints the page and code the way codex-cli 0.16x does, with its
terminal colours, to stderr; ``fake_device_login.py`` has the ``login`` and
``logout`` knobs.

``app-server`` speaks NDJSON JSON-RPC on stdin and stdout, as codex-cli 0.169.0
does, and appends every message it receives to ``$HOME/.oa-fake/codex-rpc.jsonl``.
``models`` knob, for ``model/list``:

- ``pages`` (default): two pages, the first with a hidden model
- ``error``: a JSON-RPC error
- ``hang``: never answers
- ``exit``: exits after answering ``initialize``
- ``noise``: before its first page, a line that is not JSON, a notification,
  an answer to no request, a request of its own and a line over 1 MiB
- ``loop``: a cursor that never ends
- ``empty``: no models
"""

from __future__ import annotations

import json
import os
import sys

import _fake_common as fake
import fake_device_login

CLI = "codex"

PAGE = "https://auth.openai.com/codex/device"
CODE = "0CSG-0IXIM"
OFF_ALLOWLIST = "https://evil.example/codex/device"


def render_prompt(page: str, code: str) -> str:
    return (
        "\nWelcome to Codex [v0.167.0]\n"
        "Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
        "1. Open this link in your browser and sign in to your account\n"
        f"   \x1b[94m{page}\x1b[0m\n\n"
        "2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n"
        f"   \x1b[94m{code}\x1b[0m\n\n"
        "\x1b[90mDevice codes are a common phishing target. Never share this code.\x1b[0m\n"
    )


def login_status(settings: dict) -> int:
    mode = fake.session(CLI) or settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "api-key":
        fake.err("Logged in using an API key - sk-proj-***ABCD\n")
        return 0
    if mode == "api-key-new":
        fake.err("API key configured - sk-proj-***ABCD\n")
        return 0
    if mode == "out":
        fake.err("Not logged in\n")
        return 1
    if mode == "error":
        fake.err("Error checking login status: failed to parse auth state\n")
        return 1
    if mode == "malformed":
        fake.out("<<<unexpected>>>\n")
        return 0
    fake.err("Logged in using ChatGPT\n")
    return 0


MODEL_PAGES = {
    None: {
        "data": [
            {"id": "gpt-6-luna", "displayName": "GPT-6-Luna", "isDefault": True, "hidden": False},
            {"id": "codex-review", "displayName": "Review", "isDefault": False, "hidden": True},
        ],
        "nextCursor": "page-2",
    },
    "page-2": {
        "data": [
            {
                "id": "gpt-5.6-luna",
                "displayName": "GPT-5.6-Luna",
                "isDefault": False,
                "hidden": False,
            }
        ],
        "nextCursor": None,
    },
}


def send(message: dict) -> None:
    fake.out(json.dumps(message) + "\n")


def keep(message: dict) -> None:
    os.makedirs(fake.knob_dir(), exist_ok=True)
    with open(os.path.join(fake.knob_dir(), "codex-rpc.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(message) + "\n")


def play_noise() -> None:
    fake.out("this is not json\n")
    send({"jsonrpc": "2.0", "method": "remoteControl/status/changed", "params": {}})
    send({"jsonrpc": "2.0", "id": 999, "result": {}})
    send({"jsonrpc": "2.0", "id": "server-1", "method": "item/tool/requestUserInput", "params": {}})
    fake.out("x" * (1024 * 1024 + 16) + "\n")


def model_page(mode: str, cursor: object) -> dict:
    if mode == "loop":
        return {"data": MODEL_PAGES[None]["data"], "nextCursor": "again"}
    if mode == "empty":
        return {"data": [], "nextCursor": None}
    return MODEL_PAGES.get(cursor, {"data": [], "nextCursor": None})


def app_server(settings: dict) -> int:
    mode = settings.get("models", "pages")
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        keep(message)
        method = message.get("method")
        if method == "initialize":
            send(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {"userAgent": "codex_cli_rs/0.169.0"},
                }
            )
            if mode == "exit":
                return 0
        elif method == "model/list":
            if mode == "hang":
                fake.hang()
            if mode == "error":
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": message["id"],
                        "error": {"code": -32603, "message": "failed"},
                    }
                )
                continue
            cursor = (message.get("params") or {}).get("cursor")
            if mode == "noise" and cursor is None:
                play_noise()
            page = model_page(mode, cursor)
            send({"jsonrpc": "2.0", "id": message["id"], "result": page})
    return 0


def main(argv: list[str]) -> int:
    fake.record(CLI, argv)
    settings = fake.knobs(CLI)
    if argv == ["--version"]:
        return fake.answer_version(settings, f"codex-cli {settings.get('version', '0.167.0')}")
    if argv[:2] == ["login", "status"]:
        return login_status(settings)
    if argv == ["login", "--device-auth"]:
        return fake_device_login.login(
            CLI,
            settings,
            render=render_prompt,
            page=PAGE,
            code=CODE,
            off_allowlist=OFF_ALLOWLIST,
        )
    if argv == ["logout"]:
        return fake_device_login.logout(CLI, settings)
    if argv[:1] == ["app-server"]:
        return app_server(settings)
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
