# Partly ported from OpenMausBot (server/drivers/acp/grok-sign-in.ts, server/testing/fake-grok-login-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Grok Build's profile for the ACP fake: ``--version`` and ``grok models``.

``status`` knob, with the lines grok 1.0.25 prints (it exits 0 either way):

- ``in`` (default): ``You are logged in with alice@example.com.``
- ``api-key``: ``You are using XAI_API_KEY.``
- ``out``: ``You are not authenticated.`` on every call
- ``refresh``: not authenticated on the first call, logged in after it, as
  Grok does while it refreshes an expired token inside the first call
- ``expired``: ``Token expired. Run `grok login`.``
- ``malformed``: an answer nobody can read
- ``hang``: never answers
"""

from __future__ import annotations

import _fake_common as fake

CLI = "grok"

SIGNED_IN = "You are logged in with alice@example.com.\nAvailable models:\n  grok-4.5\n"
SIGNED_OUT = "You are not authenticated.\n"


def version_line(settings: dict) -> str:
    return f"grok {settings.get('version', '1.0.41')} (fixture)"


def models(settings: dict) -> int:
    mode = settings.get("status", "in")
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
    return None
