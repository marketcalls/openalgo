"""Print the terminal sign-in Agent settings shows for an engine installed here.

``install-docker.sh`` runs it in OpenAlgo's container after the engines are
installed, so its closing steps show the sign-in for the release installed
and for this install's own folder for the engine:

    python scripts/engine_sign_in_command.py opencode

It runs only the engine's ``--version`` and signs nothing in. For an engine
whose folder is this install's own, it reads this install's engine name from
the agent database, and stores one there when there is none yet. It prints
only the command. Exit status 1: the engine is not installed or did not
answer; 2: no such engine.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.agent.engines import discovery  # noqa: E402
from services.agent.engines.spec import UnknownEngine, base_spec  # noqa: E402


def main(argv: list[str]) -> int:
    try:
        spec = base_spec(argv[0]) if len(argv) == 1 else None
    except UnknownEngine:
        spec = None
    if spec is None:
        print("Usage: engine_sign_in_command.py <engine>", file=sys.stderr)
        return 2
    shown = discovery.installed_sign_in(
        spec,
        discovery.command_context(remote_client=True),
        dirs=discovery.build_search_path(login_shell=False),
    )
    if shown is None:
        return 1
    print(shown)
    return 0


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    sys.exit(main(sys.argv[1:]))
