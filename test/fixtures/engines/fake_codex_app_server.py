# Partly ported from OpenMausBot (server/testing/fake-codex-login-cli.ts, fake-codex-app-server.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``codex`` CLI: ``--version``, ``login status``,
``login --device-auth`` and ``logout``.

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
"""

from __future__ import annotations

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
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
