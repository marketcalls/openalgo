"""An offline stand-in for OpenAlgo's Grok Build login script (``grok_build_login.cjs``).

Prints what the real script prints, one JSON line each: the sign-in link, then
the key the SDK minted or a failure. The ``login`` knob in
``$HOME/.oa-fake/grok_build_login.json`` picks the play: ``ok`` (default),
``expiring`` (a key that ends in 3 days), ``hang`` (never finishes),
``bad_link`` (a link on another site), ``fail``, ``garbage``, ``boundary``
(the launcher's refusal, before any link) and ``lookup`` (the sign-in
service's name not found inside the boundary, with a line on stderr). ``login_delay``
waits that many seconds after the link. The key is made up here and is no
credential anywhere. Each run appends its argv and variable names to
``grok_build_login-calls.jsonl``.
"""

from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _fake_common import knob_dir, knobs  # noqa: E402

CLI = "grok_build_login"
LINK = (
    "https://cursor.com/loginDeepControl?challenge=fakechallenge&uuid=fake-uuid"
    "&mode=login&redirectTarget=sdk"
)
KEY = "fake-grok-build-key-0123456789"
EMAIL = "trader@example.com"
DAY_MS = 24 * 60 * 60 * 1000


def say(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def main() -> int:
    os.makedirs(knob_dir(), exist_ok=True)
    with open(os.path.join(knob_dir(), f"{CLI}-calls.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(
            json.dumps({"argv": sys.argv[1:], "env": sorted(os.environ), "pid": os.getpid()}) + "\n"
        )
    settings = knobs(CLI)
    play = settings.get("login", "ok")
    if play == "lookup":
        sys.stderr.write("grok-build-sdk: launcher: OSError\n")
        say({"failed": "lookup"})
        return 0
    if play == "boundary":
        say({"failed": "boundary", "check": "kernel"})
        return 0
    if play == "bad_link":
        say(
            {
                "link": "https://evil.example/loginDeepControl?challenge=a&uuid=b&mode=login&redirectTarget=sdk"
            }
        )
        time.sleep(60)
        return 1
    say({"link": LINK})
    time.sleep(float(settings.get("login_delay", 0)))
    if play == "hang":
        time.sleep(600)
        return 1
    if play == "chatty":
        until = time.monotonic() + 120
        while time.monotonic() < until:
            sys.stdout.write("waiting\n" * 64)
            sys.stdout.flush()
        return 1
    if play == "fail":
        say({"failed": "auth"})
        return 1
    if play == "garbage":
        say({"signedIn": {"apiKey": 3}})
        return 0
    days = 3 if play == "expiring" else 90
    expires = int(time.time() * 1000) + days * DAY_MS
    say({"signedIn": {"apiKey": KEY, "email": EMAIL, "apiKeyExpiresAtMs": expires}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
