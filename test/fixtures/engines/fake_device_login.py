# Partly ported from OpenMausBot (server/testing/fake-codex-login-cli.ts, server/testing/fake-grok-login-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The device login and sign-out the codex and grok fakes play. Offline: no
network, no real code, and nothing written that resembles a credential.

``login`` knob:

- ``happy`` (default): prints the page and code, signs in after ``login_delay``
  seconds (0.3 by default) and exits 0.
- ``approve``: prints the page and code and signs in once
  ``$HOME/.oa-fake/<cli>-approve`` exists.
- ``slow``: prints nothing for ``sleep`` seconds (5 by default), then as ``approve``.
- ``complete``: the page carries the code in its query (Grok's own link), then as ``approve``.
- ``off-allowlist``: prints a page on another host with a code, then waits.
- ``exit-early``: prints a fake token line and exits 1 before any code.
- ``old``: refuses ``--device-auth`` as an old CLI does, exit 2.
- ``never-finishes``: prints the page and code, then waits forever.
- ``no-prompt``: prints a banner with no page or code, then waits forever.
- ``overflow``: prints far more than a login ever does, then waits.
- ``declined``: prints the page and code, then a denial and exits 1.
- ``unconfirmed``: prints the page and code and exits 0 without signing in.

``login_grandchild``: when true, the login first starts a sleeping grandchild
and writes its pid to ``$HOME/.oa-fake/<cli>-grandchild.pid``.

``logout`` knob: ``happy`` (default) signs out and exits 0; ``fails`` exits 1;
``hang`` never answers; ``lies`` exits 0 and stays signed in.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable

import _fake_common as fake

#: A line every fake login prints, standing in for a token a real CLI might echo.
LEAK_LINE = "access_token=secret-token-fixture"


def _flag(path: str) -> bool:
    return os.path.exists(os.path.join(fake.knob_dir(), path))


def _grandchild(cli: str) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with open(
        os.path.join(fake.knob_dir(), f"{cli}-grandchild.pid"), "w", encoding="utf-8"
    ) as handle:
        handle.write(str(child.pid))


def _wait_for_approval(cli: str) -> None:
    while not _flag(f"{cli}-approve"):
        time.sleep(0.05)


def _signed_in(cli: str) -> int:
    fake.set_session(cli, "in")
    fake.err("Successfully logged in\n")
    return 0


def login(
    cli: str,
    settings: dict,
    *,
    render: Callable[[str, str], str],
    page: str,
    code: str,
    off_allowlist: str,
    complete: str | None = None,
) -> int:
    """Play ``<cli> login --device-auth``. ``render(page, code)`` is the CLI's own prompt."""
    os.makedirs(fake.knob_dir(), exist_ok=True)
    mode = settings.get("login", "happy")
    if settings.get("login_grandchild"):
        _grandchild(cli)
    early = _before_prompt(mode, settings)
    if early is not None:
        return early
    shown = page
    if mode == "off-allowlist":
        shown = off_allowlist
    elif mode == "complete" and complete is not None:
        shown = complete
    fake.err(render(shown, code))
    return _after_prompt(cli, mode, settings)


def _before_prompt(mode: str, settings: dict) -> int | None:
    """What ``mode`` does before the page and code: an exit code, or None to go on."""
    if mode == "old":
        fake.err(f"error: unexpected argument '--device-auth' found\n{LEAK_LINE}\n")
        return 2
    if mode == "exit-early":
        fake.err(f"Starting sign-in\n{LEAK_LINE}\n")
        return 1
    if mode == "no-prompt":
        fake.err("Starting sign-in\n")
        fake.hang()
    if mode == "overflow":
        for _ in range(2000):
            fake.err(f"{LEAK_LINE} {'x' * 40}\n")
        fake.hang()
    if mode == "slow":
        time.sleep(float(settings.get("sleep", 5)))
    return None


def _after_prompt(cli: str, mode: str, settings: dict) -> int:
    """What ``mode`` does once the page and code are shown."""
    if mode in ("off-allowlist", "never-finishes"):
        fake.hang()
    if mode == "declined":
        time.sleep(0.2)
        fake.err(f"Authorization denied. The user rejected the request. {LEAK_LINE}\n")
        return 1
    if mode == "unconfirmed":
        time.sleep(0.2)
        return 0
    if mode in ("approve", "slow", "complete"):
        _wait_for_approval(cli)
    else:
        time.sleep(float(settings.get("login_delay", 0.3)))
    return _signed_in(cli)


def logout(cli: str, settings: dict) -> int:
    """Play ``<cli> logout``."""
    mode = settings.get("logout", "happy")
    if mode == "hang":
        fake.hang()
    if mode == "fails":
        fake.err(f"error: could not remove credentials {LEAK_LINE}\n")
        return 1
    if mode != "lies":
        fake.set_session(cli, "out")
    fake.err("Successfully logged out\n")
    return 0
