# Partly ported from OpenMausBot (server/drivers/acp/grok-sign-in.ts, server/testing/fake-grok-login-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Grok Build's profile for the ACP fake: ``--version``, ``grok models``,
``grok login --device-auth`` and ``grok logout``.

``status`` knob, with the lines grok 1.0.25 prints (it exits 0 either way):

- ``in`` (default): ``You are logged in with alice@example.com.``
- ``api-key``: ``You are using XAI_API_KEY.``
- ``out``: ``You are not authenticated.`` on every call
- ``refresh``: not authenticated on the first call, logged in after it, as
  Grok does while it refreshes an expired token inside the first call
- ``expired``: ``Token expired. Run `grok login`.``
- ``malformed``: an answer nobody can read
- ``hang``: never answers

The login prints the page and code the way grok 1.0.25 does, with its terminal
styling, to stderr; ``fake_device_login.py`` has the ``login`` and ``logout``
knobs.
"""

from __future__ import annotations

import _fake_common as fake
import fake_device_login

CLI = "grok"

SIGNED_IN = "You are logged in with alice@example.com.\nAvailable models:\n  grok-4.5\n"
SIGNED_OUT = "You are not authenticated.\n"

PAGE = "https://accounts.x.ai/device"
CODE = "WDJB-MJHT"
OFF_ALLOWLIST = "https://x.ai.evil.test/device"
COMPLETE = f"{PAGE}?user_code={CODE}"


def version_line(settings: dict) -> str:
    return f"grok {settings.get('version', '1.0.41')} (fixture)"


def render_prompt(page: str, code: str) -> str:
    return (
        "\nTo sign in, open this URL in your browser:\n"
        f"    \x1b[1m{page}\x1b[0m\n"
        "    (Could not open browser automatically. Open the URL above manually.)\n"
        "\nThen enter this code:\n"
        f"    \x1b[1m{code}\x1b[0m\n"
        "\x1b[90mOnly continue with a code you requested. Don't share it with anyone.\x1b[0m\n"
        "Waiting for authorization...\n"
    )


def models(settings: dict) -> int:
    mode = fake.session(CLI) or settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "api-key":
        fake.out("You are using XAI_API_KEY.\n")
    elif mode == "out":
        fake.out(SIGNED_OUT)
    elif mode == "refresh":
        fake.out(SIGNED_OUT if fake.count(CLI, "models") == 1 else SIGNED_IN)
    elif mode == "expired":
        fake.err("Token expired. Run `grok login`.\n")
    elif mode == "malformed":
        fake.out("<<<unexpected>>>\n")
    else:
        fake.out(SIGNED_IN)
    return 0


def handle(argv: list[str], settings: dict) -> int | None:
    if argv == ["models"]:
        return models(settings)
    if argv == ["login", "--device-auth"]:
        return fake_device_login.login(
            CLI,
            settings,
            render=render_prompt,
            page=PAGE,
            code=CODE,
            off_allowlist=OFF_ALLOWLIST,
            complete=COMPLETE,
        )
    if argv == ["logout"]:
        return fake_device_login.logout(CLI, settings)
    return None
