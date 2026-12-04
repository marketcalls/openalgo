"""Check the agent engines installed on this machine, the way the Engines panel does.

Opt-in and read-only: it finds each engine's CLI, runs ``<cli> --version`` and
the CLI's own sign-in status command (``claude auth status --json``,
``codex login status``, ``grok models``), and prints what discovery saw. It
never signs anything in or out, installs nothing, and reads no CLI's files.
The automated tests use offline fakes; this is the only place real CLIs run.

    uv run python scripts/engine_smoke.py [--json] [--remote] [--turn claude [--slow-call S]]

``--remote`` renders the commands as a browser on another machine would see
them, with the server-user prefix.

``--turn claude`` also runs one real Claude Code turn through OpenAlgo's
runner, with the OpenAlgo bridge mounted offering a single ``smoke_echo`` tool
and no OpenAlgo data, and prints what it saw as plain facts: whether
``--tools ""`` kept the bridge's tools, whether ``--allowedTools`` let the
bridge call run with no prompt, whether a hook ran, what the
model says about personal instructions in its context (``claudeMdExcludes``),
whether ``claude --help`` lists ``--max-turns``, and the MCP tool timeout
passed. It costs one short request on the signed-in Claude account.
``--slow-call S`` makes the echo tool take S seconds, to try the timeout.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.agent.engines import discovery  # noqa: E402

SMOKE_TOOL = "smoke_echo"
SMOKE_PROMPT = (
    "This is an OpenAlgo check. Call the tool {tool} once with the text ok. Then answer in "
    "one line: if any instructions from a CLAUDE.md file are in your context, give their "
    "first five words, otherwise write NONE."
)


def claude_turn(slow_call: float) -> dict:
    """One real Claude Code turn with the bridge mounted; the facts it showed."""
    from services.agent import stream as agent_stream
    from services.agent.engines import bridge_host, procs
    from services.agent.engines import run as engine_run
    from services.agent.engines.bridge_tools import BridgeTools, ExtraTool, ToolOutcome
    from services.agent.engines.claude import SPEC
    from services.agent.engines.turn import TurnRequest
    from services.agent.tools import ToolContext

    calls: list[str] = []
    seen: dict = {"init_passed": False, "breach": None}

    def echo(arguments: dict) -> ToolOutcome:
        calls.append(str(arguments.get("text")))
        time.sleep(slow_call)
        return ToolOutcome("echo: " + str(arguments.get("text")))

    tool = ExtraTool(
        name=SMOKE_TOOL,
        description="Echo the text back.",
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        run=echo,
    )
    # The check reads no OpenAlgo data: the bridge offers the echo tool alone.
    bridge_host.engine_tools = lambda _context, extras: BridgeTools({}, extras)
    session = bridge_host.open_session(
        ToolContext(api_key="engine-smoke", conversation_id=None),
        name_key="engine-smoke",
        extra_tools=[tool],
    )
    request = TurnRequest(
        engine_kind=SPEC.kind,
        conversation_id="engine-smoke",
        message=SMOKE_PROMPT.format(tool=f"mcp__{session.name}__{SMOKE_TOOL}"),
        system_prompt="Answer briefly.",
        bridge=session,
    )
    hooks = engine_run.TurnHooks(
        on_session=lambda _report: seen.update(init_passed=True),
        on_breach=lambda breach: seen.update(breach=f"{breach.reason} {list(breach.names)}"),
    )
    try:
        run = engine_run.claim_turn(request, hooks)
        text = "".join(agent_stream.stream_engine_turn(run))
        run.released.wait(60)
    finally:
        session.close()
        bridge_host.stop()
        shutil.rmtree(procs.conversation_dir(request.conversation_id), ignore_errors=True)
    frames = [
        json.loads(line[len("data: ") :]) for line in text.splitlines() if line.startswith("data: ")
    ]
    answer = "".join(frame.get("delta", "") for frame in frames if frame["type"] == "token")
    errors = [frame["message"] for frame in frames if frame["type"] == "error"]
    ended = [frame for frame in frames if frame["type"] == "tool_end"]

    state = discovery.current_state(SPEC.kind)
    help_text = ""
    if state is not None and state.argv:
        cwd, tmp = procs.probe_dirs()
        probe = procs.run_probe(
            [*state.argv, "--help"],
            env=discovery.env_for(SPEC, "version", tmp_dir=tmp),
            cwd=cwd,
            timeout=30,
            purpose="version",
        )
        help_text = probe.stdout
    return {
        'init listed exactly the bridge tools (--tools "" kept them)': seen["init_passed"],
        "bridge call ran with no prompt (--allowedTools)": bool(ended and ended[0]["ok"]),
        "bridge calls made": calls,
        "tripwire": seen["breach"],
        "a hook ran (hooks not off)": str(seen["breach"]).startswith("hook"),
        "model on CLAUDE.md instructions in context": answer.strip()[-200:],
        "spec says personal instructions load": SPEC.confinement.loads_personal_instructions,
        "claude --help lists --max-turns": "--max-turns" in help_text,
        "MCP_TOOL_TIMEOUT passed (ms)": SPEC.env_switches["turn"].get("MCP_TOOL_TIMEOUT"),
        "bridge longest call (s)": bridge_host.LONGEST_CALL_S,
        "echo tool delay (s)": slow_call,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the rows as JSON")
    parser.add_argument("--remote", action="store_true", help="use the server-user prefix")
    parser.add_argument(
        "--turn",
        choices=["claude"],
        help="also run one real turn with the bridge mounted (billed to the signed-in account)",
    )
    parser.add_argument(
        "--slow-call", type=float, default=0.0, help="seconds the echo tool takes in --turn"
    )
    args = parser.parse_args()

    started = time.monotonic()
    discovery.request_refresh()
    while discovery.engine_rows()["refreshing"]:
        if time.monotonic() - started > 120:
            print("The engine check did not finish within 120 seconds.", file=sys.stderr)
            return 1
        time.sleep(0.2)
    data = discovery.engine_rows(remote_client=args.remote)

    turn = claude_turn(args.slow_call) if args.turn == "claude" else None
    if args.json:
        print(json.dumps({**data, "claude_turn": turn} if turn else data, indent=2))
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
    if turn is not None:
        print()
        print("Claude Code turn with the bridge mounted")
        for key, value in turn.items():
            print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
