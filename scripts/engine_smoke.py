"""Check the agent engines installed on this machine, the way the Engines panel does.

Opt-in and read-only: it finds each engine's CLI, runs ``<cli> --version`` and
the CLI's own sign-in status command (``claude auth status --json``,
``codex login status``, ``grok models``), and prints what discovery saw. It
never signs anything in or out, installs nothing, and reads no CLI's files.
The automated tests use offline fakes; this is the only place real CLIs run.

    uv run python scripts/engine_smoke.py [--json] [--remote]

``--remote`` renders the commands as a browser on another machine would see
them, with the server-user prefix.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.agent.engines import discovery  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the rows as JSON")
    parser.add_argument("--remote", action="store_true", help="use the server-user prefix")
    args = parser.parse_args()

    started = time.monotonic()
    discovery.request_refresh()
    while discovery.engine_rows()["refreshing"]:
        if time.monotonic() - started > 120:
            print("The engine check did not finish within 120 seconds.", file=sys.stderr)
            return 1
        time.sleep(0.2)
    data = discovery.engine_rows(remote_client=args.remote)

    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"Search path: {os.pathsep.join(discovery.search_path())}")
    print(f"Checked in {time.monotonic() - started:.1f}s, available: {data['available']}")
    for row in data["engines"]:
        print()
        print(f"{row['title']} ({row['kind']})")
        for key in (
            "installed",
            "version",
            "outdated",
            "path",
            "candidates",
            "signed_in",
            "reason",
            "install_command",
            "install_note",
            "update_command",
            "sign_in_command",
            "sign_out_command",
        ):
            if row[key] not in (None, [], False) or key in ("installed", "signed_in"):
                print(f"  {key}: {row[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
