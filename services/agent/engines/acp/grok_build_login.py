"""The Grok Build SDK sign-in inside its boundary: python grok_build_login.py --sdk <folder>

The launcher (:mod:`grok_build_box`) runs this where it runs a turn's adapter.
It makes the same checks as a turn, then runs the SDK's Node.js on
``grok_build_login.cjs``, whose JSON lines go straight to OpenAlgo. A check it
can still carry out, or no boundary at all, ends it with
``{"failed": "boundary", "check": <label>}`` before any SDK code runs, and a
sign-in service whose name does not resolve inside the boundary with
``{"failed": "lookup"}``.
Standard library only, like the adapter.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import grok_build_inside as inside  # noqa: E402

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grok_build_login.cjs")


def _refused(label: str) -> int:
    sys.stdout.write(json.dumps({"failed": "boundary", "check": label}) + "\n")
    sys.stdout.flush()
    return 0


def login_command(sdk: str) -> list[str]:
    """The SDK's Node.js, with the flags a turn's bridge gets, on the login script."""
    node = inside.bridge_command(sdk)[:-1]
    return [*node, SCRIPT, os.path.join(sdk, "cursor_sdk", "_vendor", "bridge")]


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "--sdk" or not argv[1]:
        raise SystemExit("usage: grok_build_login.py --sdk <folder>")
    if not inside.boxed():
        return _refused("platform")
    breached = inside.breached_check(inside.checks_from_env())
    if breached is not None:
        return _refused(breached)
    try:
        null = inside.null_device()
    except OSError:
        return _refused("devnull")
    if inside.lookup_failed():
        os.close(null)
        sys.stdout.write(json.dumps({"failed": "lookup"}) + "\n")
        sys.stdout.flush()
        return 0
    try:
        done = subprocess.run(
            login_command(os.path.abspath(argv[1])), stdin=null, stderr=null, check=False
        )
    except OSError:
        sys.stdout.write(json.dumps({"failed": "other"}) + "\n")
        sys.stdout.flush()
        return 1
    finally:
        os.close(null)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
