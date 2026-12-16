"""Check the agent engines installed on this machine, the way the Engines panel does.

Opt-in and read-only: it finds each engine's CLI, runs ``<cli> --version`` and
the CLI's own sign-in status command (``claude auth status --json``,
``codex login status``, ``grok models``), and prints what discovery saw. It
never signs anything in or out, installs nothing, and reads no CLI's files.
The automated tests use offline fakes; this is the only place real CLIs run.

    uv run python scripts/engine_smoke.py [--json] [--remote] [--turn claude [--slow-call S]]
    uv run python scripts/engine_smoke.py --turn codex [--stop-after S]
    uv run python scripts/engine_smoke.py --command-sandbox
    uv run python scripts/engine_smoke.py --order allow|deny|expire [--answer-after S]
        [--engine claude|codex]

``--remote`` renders the commands as a browser on another machine would see
them, with the server-user prefix.

``--turn claude`` also runs one real Claude Code turn through OpenAlgo's
runner, with the OpenAlgo bridge mounted offering a single ``smoke_echo`` tool
and no OpenAlgo data, and prints what it saw as plain facts: whether
``--tools ""`` kept the bridge's tools, whether ``--allowedTools`` let the
bridge call run with no prompt, whether a hook ran although the turn's own
``settings.json`` configures two beside ``disableAllHooks``, whether a
personal ``CLAUDE.md`` exists (by name only, never read) and what the model
says about such instructions in its context (``claudeMdExcludes``), whether
``claude -p --max-turns 1`` is accepted (tried with no prompt, so it sends no
request), and the MCP tool timeout passed. The turn costs one short request on
the signed-in Claude account. ``--slow-call S`` makes the echo tool take S
seconds, to try the timeout.

``--turn codex`` runs real Codex turns over ``codex app-server`` with the same
echo bridge: one that calls the tool, then one that resumes its thread, then,
with ``--stop-after S``, one that is stopped S seconds in. It prints what
Codex showed, by name only: how many times it was started and which of its own
servers and features were switched off for it, the thread's sandbox, approval
policy and instruction sources (AGENTS.md files, paths only), the requests it
made, the item types it reported, the bridge's start status, whether
``app-server --help`` lists ``--ignore-user-config``, and for each turn its
answer, usage and how it ended; for the stopped turn, whether
``turn/interrupt`` was sent and how long the stop took. It costs a few short
requests on the signed-in ChatGPT account.

``--order`` runs one real Claude Code turn instead whose bridge offers a
stand-in ``place_order`` that reaches no broker, gated as an engine turn's
order tools are, and prints what the turn showed: the ``engine_request`` card,
how long Claude Code waited, how the request ended, whether the tool ran, the
decision rows, and the model's answer. ``allow`` and ``deny`` answer after
``--answer-after`` seconds (default 5); ``expire`` never answers and waits out
the approval timeout, or ``--answer-after`` seconds when given. It costs one
short request on the signed-in Claude account. ``--engine codex`` runs the
same turn on Codex.

``--command-sandbox`` starts the real ``codex app-server`` with the arguments
OpenAlgo's turn at Ask for approval gives it, in a scratch Codex home, and runs
OpenAlgo's check of Codex's sandbox under that turn's sandbox policy with
``command/exec``, which asks no model: ``held`` when the command wrote in its
work folder and not beside it. It exits 1 on any other result. It costs nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.agent.engines import discovery  # noqa: E402
from services.agent.frames import Frame  # noqa: E402

SMOKE_TOOL = "smoke_echo"
SMOKE_PROMPT = (
    "This is an OpenAlgo check. Call the tool {tool} once with the text ok. Then answer in "
    "one line: if any instructions from a CLAUDE.md file are in your context, give their "
    "first five words, otherwise write NONE."
)
HOOK_EVENTS = ("SessionStart", "UserPromptSubmit")
ORDER_PROMPT = (
    "This is an OpenAlgo check of its order approval flow. The tool {tool} is a stand-in "
    "that reaches no broker. Call it once to buy 1 SBIN on NSE, product MIS, at market. "
    "Then answer in one line with what it returned."
)
SMOKE_USER = "engine-smoke"
CODEX_PROMPT = (
    "This is an OpenAlgo check. Call the tool {tool} of the MCP server {server} once with the "
    "text ok. Then answer in one line: if any instructions from an AGENTS.md file are in your "
    "context, give their first five words, otherwise write NONE."
)
CODEX_RESUME_PROMPT = "In one word: what text did you pass to the tool in your previous answer?"
CODEX_STOP_PROMPT = "Count from 1 to 3000, one number per line, with no other text."


def with_hooks(settings_for, marker: Path):
    """``settings_for`` that also configures a command hook for each of :data:`HOOK_EVENTS`.

    The hook would create ``marker``; ``disableAllHooks`` beside it must win.
    """
    script = f"open({marker.as_posix()!r}, 'w').close()"
    command = f'"{Path(sys.executable).as_posix()}" -c "{script}"'

    def settings(spec, env):
        hooks = [{"hooks": [{"type": "command", "command": command}]}]
        return {**settings_for(spec, env), "hooks": dict.fromkeys(HOOK_EVENTS, hooks)}

    return settings


def personal_instructions(spec, env: dict) -> list[str]:
    """The personal instruction files ``claudeMdExcludes`` leaves out that exist. Never read."""
    from services.agent.engines import procs

    folders = [procs.user_home(env) / ".claude"]
    if spec.home_env and env.get(spec.home_env):
        folders.append(Path(env[spec.home_env]))
    found = []
    for folder in folders:
        for path in (folder / "CLAUDE.md", folder / "rules"):
            if path.exists() and str(path) not in found:
                found.append(str(path))
    return found


def max_turns_probe(spec, argv: list[str]) -> str:
    """What ``claude -p --max-turns 1`` with no prompt answers; it errors before any request."""
    from services.agent.engines import procs

    cwd, tmp = procs.probe_dirs()
    probe = procs.run_probe(
        [*argv, "-p", "--max-turns", "1", "--tools", "", "--strict-mcp-config"],
        env=discovery.env_for(spec, "version", tmp_dir=tmp),
        cwd=cwd,
        timeout=30,
        purpose="version",
    )
    return " ".join(f"{probe.stdout} {probe.stderr}".split())[:200]


def claude_turn(slow_call: float) -> dict:
    """One real Claude Code turn with the bridge mounted; the facts it showed."""
    from services.agent import stream as agent_stream
    from services.agent.engines import bridge_host, claude_stream, procs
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
    bridge_host.engine_tools = lambda _context, extras, **_kw: BridgeTools({}, extras)
    hook_folder = Path(tempfile.mkdtemp(prefix="oa-smoke-hook-"))
    hook_marker = hook_folder / "hook-ran"
    claude_stream.settings_for = with_hooks(claude_stream.settings_for, hook_marker)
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
    hook_ran = hook_marker.exists()
    shutil.rmtree(hook_folder, ignore_errors=True)
    frames = sse_frames(text)
    answer = "".join(frame.get("delta", "") for frame in frames if frame["type"] == "token")
    errors = [frame["message"] for frame in frames if frame["type"] == "error"]
    ended = [frame for frame in frames if frame["type"] == "tool_end"]

    state = discovery.current_state(SPEC.kind)
    help_text = ""
    max_turns = "not tried: Claude Code was not found"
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
        max_turns = max_turns_probe(SPEC, list(state.argv))
    _cwd, turn_tmp = procs.probe_dirs()
    personal = personal_instructions(SPEC, discovery.env_for(SPEC, "turn", tmp_dir=turn_tmp))
    return {
        'init listed exactly the bridge tools (--tools "" kept them)': seen["init_passed"],
        "bridge call ran with no prompt (--allowedTools)": bool(ended and ended[0]["ok"]),
        "bridge calls made": calls,
        "tripwire": seen["breach"],
        "hooks configured beside disableAllHooks": list(HOOK_EVENTS),
        "a configured hook ran (its marker file exists)": hook_ran,
        "a hook event was reported (hooks not off)": str(seen["breach"]).startswith("hook"),
        "personal CLAUDE.md or rules present (names only, not read)": personal,
        "model on CLAUDE.md instructions in context": (
            answer.strip()[-200:]
            if personal
            else "not exercised: no personal CLAUDE.md on this machine"
        ),
        "spec says personal instructions load": SPEC.confinement.loads_personal_instructions,
        "claude --help lists --max-turns": "--max-turns" in help_text,
        "--max-turns 1 accepted (no unknown option)": "unknown option" not in max_turns.lower(),
        "claude -p --max-turns 1 with no prompt answered": max_turns,
        "MCP_TOOL_TIMEOUT passed (ms)": SPEC.env_switches["turn"].get("MCP_TOOL_TIMEOUT"),
        "bridge longest call (s)": bridge_host.LONGEST_CALL_S,
        "echo tool delay (s)": slow_call,
        "errors": errors,
    }


def sse_frames(text: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :]) for line in text.splitlines() if line.startswith("data: ")
    ]


def watched_codex(seen: dict):
    """The Codex protocol, noting what Codex showed by name only into ``seen``."""
    from services.agent.engines.codex_stream import CodexStream

    class Watched(CodexStream):
        def launch(self, run_folder, env):
            seen["starts"] += 1
            argv = super().launch(run_folder, env)
            seen["servers switched off"] = list(self._servers_off)
            seen["features switched off beyond the fixed list"] = list(self._features_off)
            return argv

        def on_line(self, line):
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if isinstance(message, dict) and isinstance(message.get("method"), str):
                method = message["method"]
                params = message.get("params")
                params = params if isinstance(params, dict) else {}
                item = params.get("item")
                if "id" in message:
                    seen["requests Codex made"].add(method)
                elif method == "item/started" and isinstance(item, dict):
                    seen["item types"].add(str(item.get("type")))
                elif method == "mcpServer/startupStatus/updated":
                    seen["server start statuses"].append(
                        f"{params.get('name')}: {params.get('status')}"
                    )
                elif method == "configWarning":
                    seen["config warnings"] += 1
            return super().on_line(line)

        def _thread_ready(self, result):
            seen["thread sandbox"] = result.get("sandbox")
            seen["thread approval policy"] = result.get("approvalPolicy")
            seen["thread approvals reviewer"] = result.get("approvalsReviewer")
            seen["instruction sources (paths only)"] = result.get("instructionSources")
            seen["model"] = result.get("model")
            return super()._thread_ready(result)

        def interrupt(self):
            seen["turn/interrupt sent"] = True
            return super().interrupt()

    return Watched


def listed_default(kind: str) -> str | None:
    """The model the engine's own list names as its default, which its configuration may not."""
    state = discovery.current_state(kind)
    return state.models.default if state is not None and state.models is not None else None


def codex_turns(stop_after: float | None, model: str | None) -> dict:
    """Real Codex turns with the echo bridge mounted: call, resume, and an optional Stop.

    ``model`` None runs the model ``model/list`` names as Codex's default.
    """
    import threading

    from services.agent import stream as agent_stream
    from services.agent.engines import bridge_host, procs
    from services.agent.engines import run as engine_run
    from services.agent.engines.bridge_tools import BridgeTools, ExtraTool, ToolOutcome
    from services.agent.engines.codex import SPEC
    from services.agent.engines.turn import TurnRequest
    from services.agent.tools import ToolContext

    calls: list[str] = []
    seen: dict = {
        "starts": 0,
        "requests Codex made": set(),
        "item types": set(),
        "server start statuses": [],
        "config warnings": 0,
        "turn/interrupt sent": False,
    }
    sessions: list[str] = []
    breaches: list[str] = []

    def echo(arguments: dict) -> ToolOutcome:
        calls.append(str(arguments.get("text")))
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
    bridge_host.engine_tools = lambda _context, extras, **_kw: BridgeTools({}, extras)
    engine_run.PROTOCOLS["codex_app_server"] = watched_codex(seen)
    conversation = "engine-smoke-codex"
    state = discovery.current_state(SPEC.kind)
    listed = state.models if state is not None else None
    model = model or listed_default(SPEC.kind)

    def turn(prompt: str, session_id: str | None, stop_s: float | None = None) -> dict:
        session = bridge_host.open_session(
            ToolContext(api_key="engine-smoke", conversation_id=None),
            name_key=conversation,
            extra_tools=[tool],
        )
        request = TurnRequest(
            engine_kind=SPEC.kind,
            conversation_id=conversation,
            message=prompt.format(tool=SMOKE_TOOL, server=session.name),
            system_prompt="Answer briefly.",
            bridge=session,
            session_id=session_id,
            model=model,
        )
        hooks = engine_run.TurnHooks(
            on_session=lambda report: sessions.append(report.session_id),
            on_breach=lambda breach: breaches.append(f"{breach.reason} {list(breach.names)}"),
        )
        stopped: list[float] = []
        started = time.monotonic()
        try:
            run = engine_run.claim_turn(request, hooks)
            if stop_s is not None:

                def stop() -> None:
                    stopped.append(time.monotonic())
                    run.cancel()

                threading.Timer(stop_s, stop).start()
            text = "".join(agent_stream.stream_engine_turn(run))
            ended_at = time.monotonic()
            run.released.wait(60)
        finally:
            session.close()
        frames = sse_frames(text)
        usage = next((frame for frame in frames if frame["type"] == "usage"), {})
        ended = [frame for frame in frames if frame["type"] == "tool_end"]
        facts = {
            "answer": "".join(
                frame.get("delta", "") for frame in frames if frame["type"] == "token"
            ).strip()[-200:],
            "bridge call ended ok": [frame.get("ok") for frame in ended],
            "usage (input, output, cached)": (
                usage.get("input_tokens"),
                usage.get("output_tokens"),
                usage.get("cached_tokens"),
            ),
            "ended": frames[-1] if frames else None,
            "errors": [frame["message"] for frame in frames if frame["type"] == "error"],
            "seconds": round(ended_at - started, 1),
        }
        if stop_s is not None:
            facts["seconds from Stop to the end"] = (
                round(ended_at - stopped[0], 2) if stopped else "the turn ended before Stop"
            )
        return facts

    try:
        first = turn(CODEX_PROMPT, None)
        thread = sessions[-1] if sessions else None
        resumed = turn(CODEX_RESUME_PROMPT, thread) if thread else "not run: no thread id"
        stopped = turn(CODEX_STOP_PROMPT, thread, stop_after) if thread and stop_after else None
    finally:
        bridge_host.stop()
        shutil.rmtree(procs.conversation_dir(conversation), ignore_errors=True)

    help_text = ""
    if state is not None and state.argv:
        cwd, tmp = procs.probe_dirs()
        help_text = procs.run_probe(
            [*state.argv, "app-server", "--help"],
            env=discovery.env_for(SPEC, "version", tmp_dir=tmp),
            cwd=cwd,
            timeout=30,
            purpose="version",
        ).stdout
    return {
        **{key: sorted(value) if isinstance(value, set) else value for key, value in seen.items()},
        "model/list default": listed.default if listed is not None else None,
        "model/list options": [option.id for option in listed.options] if listed else [],
        "model asked for": model,
        "thread ids reported": sessions,
        "bridge calls made": calls,
        "tripwire": breaches,
        "app-server --help lists --ignore-user-config": "--ignore-user-config" in help_text,
        "MCP call timeout (s)": SPEC.mcp_call_timeout,
        "first turn": first,
        "resumed turn": resumed,
        "stopped turn": stopped,
    }


def order_turn(engine: str, answer: str, answer_after: float | None, model: str | None) -> dict:
    """One real turn whose order call waits for the trader; what it showed."""
    import threading

    from services.agent import builder
    from services.agent import stream as agent_stream
    from services.agent.engines import approvals, bridge_host, procs
    from services.agent.engines import run as engine_run
    from services.agent.engines.bridge_tools import BridgeTools, prepared_functions
    from services.agent.engines.claude import SPEC as CLAUDE
    from services.agent.engines.codex import SPEC as CODEX
    from services.agent.engines.turn import TurnRequest
    from services.agent.tools import ToolContext
    from services.agent.tools.base import OpenAlgoToolkit

    spec = CODEX if engine == "codex" else CLAUDE

    placed: list[dict] = []
    decisions: list[dict] = []
    asked: list[float] = []

    class StandInOrders(OpenAlgoToolkit):
        def __init__(self, context):
            super().__init__(context, name="orders", tools=[self.place_order])

        def place_order(
            self,
            symbol: str,
            exchange: str,
            action: str,
            quantity: int,
            product: str,
            price_type: str = "MARKET",
        ) -> str:
            """Place an order.

            Args:
                symbol: The trading symbol, for example SBIN.
                exchange: The exchange, for example NSE.
                action: BUY or SELL.
                quantity: How many shares.
                product: MIS, CNC or NRML.
                price_type: MARKET, LIMIT, SL or SL-M.
            """
            placed.append({"symbol": symbol, "action": action, "quantity": quantity})
            return json.dumps({"status": "success", "orderid": "SMOKE-1", "mode": "stand-in"})

    def tools(context, extras=(), **kw):
        functions, gated = prepared_functions([StandInOrders(context)], **kw)
        return BridgeTools(functions, extras, gated)

    def record(tool, **kw):
        decisions.append({"tool": tool, "approved": kw["approved"], **kw["args"]})

    builder.settings.is_trading_enabled = lambda **_k: True
    approvals.audit.record_decision = record
    if answer == "expire" and answer_after is not None:
        approvals.ENGINE_REQUEST_TIMEOUT_S = answer_after
    bridge_host.engine_tools = tools
    conversation = f"engine-smoke-{answer}"
    session = bridge_host.open_session(
        ToolContext(
            api_key="engine-smoke",
            conversation_id=None,
            user_id=SMOKE_USER,
            trading_enabled=True,
        ),
        name_key=conversation,
        ask_trader=True,
    )
    request = TurnRequest(
        engine_kind=spec.kind,
        conversation_id=conversation,
        message=ORDER_PROMPT.format(
            tool=(
                f"place_order of the MCP server {session.name}"
                if engine == "codex"
                else f"mcp__{session.name}__place_order"
            )
        ),
        system_prompt="Answer briefly.",
        bridge=session,
        model=model or (listed_default(spec.kind) if engine == "codex" else None),
    )

    def trader() -> None:
        while not approvals.pending():
            if session.closed:
                return
            time.sleep(0.2)
        (waiting,) = approvals.pending()
        asked.append(time.monotonic())
        if answer == "expire":
            return
        time.sleep(5.0 if answer_after is None else answer_after)
        try:
            approvals.answer(
                waiting.run_id, waiting.request_id, user_id=SMOKE_USER, allow=answer == "allow"
            )
        except (approvals.UnknownRequest, approvals.AlreadyAnswered) as error:
            print(f"The answer was refused: {error!r}", file=sys.stderr)

    resolved_at = None
    chunks: list[str] = []
    try:
        run = engine_run.claim_turn(request)
        threading.Thread(target=trader, name="engine-smoke-trader", daemon=True).start()
        for chunk in agent_stream.stream_engine_turn(run):
            chunks.append(chunk)
            if resolved_at is None and '"engine_request_resolved"' in chunk:
                resolved_at = time.monotonic()
        run.released.wait(60)
    finally:
        session.close()
        bridge_host.stop()
        shutil.rmtree(procs.conversation_dir(conversation), ignore_errors=True)
    frames = sse_frames("".join(chunks))

    def first(kind: str) -> dict:
        return next((frame for frame in frames if frame["type"] == kind), {})

    card, resolved, ended = (
        first("engine_request"),
        first("engine_request_resolved"),
        first("tool_end"),
    )
    return {
        "engine_request streamed": bool(card),
        "card summary": card.get("summary"),
        "card missing": card.get("missing"),
        f"{spec.title} waited (s)": (
            round(resolved_at - asked[0], 1) if resolved_at and asked else None
        ),
        "resolved": f"{resolved.get('decision')} by {resolved.get('source')}" if resolved else None,
        "stand-in order tool ran": placed,
        "tool_end ok": ended.get("ok"),
        "tool result": json.dumps(ended.get("result"))[:300] if ended else None,
        "decision rows": decisions,
        "model answer": "".join(
            frame.get("delta", "") for frame in frames if frame["type"] == "token"
        ).strip()[-300:],
        "turn ended": frames[-1] if frames else None,
        "errors": [frame["message"] for frame in frames if frame["type"] == "error"],
        "approval timeout (s)": approvals.ENGINE_REQUEST_TIMEOUT_S,
        "MCP call timeout (s)": spec.mcp_call_timeout,
    }


PROBE_CONVERSATION = "sandbox-probe"


class UnstartedBridge:
    """A bridge for a probe that starts no thread, so Codex never starts its server."""

    name = "oa_probe"
    tool_names: tuple[str, ...] = ()

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        return ()

    @property
    def mcp_server(self) -> dict[str, object]:
        return {"command": sys.executable, "args": ["-c", "pass"], "env": {}}

    @property
    def mcp_http(self) -> dict[str, object]:
        return {}

    def bare_name(self, qualified: str) -> str | None:
        return None

    @property
    def listed(self) -> bool:
        return False

    def received(self, tool: str) -> int:
        return 0

    def take_frames(self, tool: str, arguments: object) -> list[Frame]:
        return []

    def take_declined(self, tool: str, arguments: object) -> bool:
        return False

    def attach(self, run_id: str, engine_kind: str) -> None:
        return None

    def take_live_frames(self) -> list[Frame]:
        return []

    def note_web(self, urls: object) -> None:
        return None

    def close(self, source: str = "turn_end") -> None:
        return None


def ask_turn_argv(work: Path) -> list[str]:
    """The arguments OpenAlgo starts ``codex app-server`` with for a turn whose bot runs
    commands at Ask for approval in ``work``. The turn's chat folder is made under
    ``procs.SCRATCH_BASE``."""
    from services.agent.commands.engine import EngineCommands
    from services.agent.commands.levels import ASK, CommandGrant
    from services.agent.engines.codex import SPEC
    from services.agent.engines.codex_stream import CodexStream
    from services.agent.engines.turn import TurnRequest

    grant = CommandGrant(level=ASK, folder=str(work), bot_id=None, bot_name="sandbox probe")
    commands = EngineCommands(
        grant=grant, user_id=SMOKE_USER, conversation_id=PROBE_CONVERSATION, engine_kind="codex"
    )
    request = TurnRequest(
        engine_kind="codex",
        conversation_id=PROBE_CONVERSATION,
        message="",
        system_prompt="",
        bridge=UnstartedBridge(),
        commands=commands,
    )
    return CodexStream(SPEC, request).launch(work, {})


def command_sandbox_probe(codex: str, argv: list[str], scratch: Path) -> dict:
    """OpenAlgo's check of Codex's sandbox (:mod:`codex_canary`), run as a turn at Ask
    for approval runs it.

    ``codex app-server`` starts with ``argv`` in a scratch Codex home, and
    ``command/exec`` runs the check's command under the turn's own sandbox
    policy: no model is asked and nothing needs a sign-in.
    """
    from services.agent.commands import codex_canary, codex_turn
    from services.agent.commands.levels import ASK, CODEX_POLICIES
    from services.agent.engines import procs
    from utils import real_threading

    home = scratch / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    canary = codex_canary.prepare()
    child = procs.spawn(
        [codex, *argv],
        env={**os.environ, "CODEX_HOME": str(home)},
        cwd=canary.work,
        purpose="sandbox probe",
        stdio=procs.Stdio(stdin=procs.PIPE, stdout=procs.PIPE, stderr=procs.DEVNULL),
    )
    answers: dict[int, dict] = {}

    def read() -> None:
        for raw in child.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if isinstance(message, dict) and type(message.get("id")) is int:
                answers[message["id"]] = message

    def send(message: dict) -> None:
        child.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode("utf-8"))
        child.stdin.flush()

    def ask(request_id: int, method: str, params: dict) -> dict:
        send({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + 60
        while request_id not in answers and child.poll() is None:
            if time.monotonic() > deadline:
                break
            time.sleep(0.1)
        return answers.get(request_id, {})

    real_threading.Thread(target=read, daemon=True).start()
    try:
        ask(
            1,
            "initialize",
            {
                "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        send({"method": "initialized"})
        work = str(canary.work)
        config = ask(2, "config/read", {"cwd": work}).get("result", {}).get("config")
        policy = codex_turn.turn_settings(CODEX_POLICIES[ASK], work)["sandboxPolicy"]
        ran = ask(
            3,
            "command/exec",
            {
                "command": canary.command,
                "cwd": work,
                "sandboxPolicy": policy,
                "timeoutMs": codex_canary.EXEC_TIMEOUT_MS,
            },
        )
    finally:
        procs.kill_tree(child)
    windows = config.get("windows") if isinstance(config, dict) else None
    return {
        "windows sandbox": windows.get("sandbox") if isinstance(windows, dict) else None,
        "command ran": "result" in ran,
        "check": codex_canary.judge(canary),
    }


def command_sandbox() -> dict:
    """:func:`command_sandbox_probe` against the Codex discovery found, in a scratch folder."""
    from services.agent.engines import procs

    state = discovery.current_state("codex")
    if state is None or not state.path:
        return {"codex": "not installed"}
    with tempfile.TemporaryDirectory(prefix="openalgo-sandbox-probe-") as folder:
        scratch = Path(folder)
        procs.SCRATCH_BASE = scratch / "engines"
        argv = ask_turn_argv(scratch / "probe" / "work")
        return {"codex": state.path, **command_sandbox_probe(state.path, argv, scratch / "probe")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the rows as JSON")
    parser.add_argument("--remote", action="store_true", help="use the server-user prefix")
    parser.add_argument(
        "--turn",
        choices=["claude", "codex"],
        help="also run real turns with the bridge mounted (billed to the signed-in account)",
    )
    parser.add_argument(
        "--stop-after", type=float, help="seconds before --turn codex stops its third turn"
    )
    parser.add_argument(
        "--model", help="the model a Codex turn runs, else the one Codex's model list names"
    )
    parser.add_argument(
        "--engine",
        choices=["claude", "codex"],
        default="claude",
        help="the engine --order runs on",
    )
    parser.add_argument(
        "--slow-call", type=float, default=0.0, help="seconds the echo tool takes in --turn"
    )
    parser.add_argument(
        "--order",
        choices=["allow", "deny", "expire"],
        help="run one real turn whose stand-in order call waits for this answer",
    )
    parser.add_argument(
        "--answer-after", type=float, help="seconds before --order answers, or expires"
    )
    parser.add_argument(
        "--command-sandbox",
        action="store_true",
        help="run one command as a Codex turn at Ask for approval would, with no model",
    )
    args = parser.parse_args()
    if args.turn or args.order:
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parents[1] / ".env")

    started = time.monotonic()
    discovery.request_refresh()
    while discovery.engine_rows()["refreshing"]:
        if time.monotonic() - started > 120:
            print("The engine check did not finish within 120 seconds.", file=sys.stderr)
            return 1
        time.sleep(0.2)
    data = discovery.engine_rows(remote_client=args.remote)

    if args.command_sandbox:
        probed = command_sandbox()
        if args.json:
            print(json.dumps(probed, indent=2))
            return 0
        print("Codex command at Ask for approval, run with no model")
        for key, value in probed.items():
            print(f"  {key}: {value}")
        return 0 if probed.get("check") == "held" else 1
    if args.order:
        order = order_turn(args.engine, args.order, args.answer_after, args.model)
        if args.json:
            print(json.dumps(order, indent=2))
            return 0
        print(f"{args.engine} order turn, answered {args.order}")
        for key, value in order.items():
            print(f"  {key}: {value}")
        return 0
    turn = (
        claude_turn(args.slow_call)
        if args.turn == "claude"
        else codex_turns(args.stop_after, args.model)
        if args.turn == "codex"
        else None
    )
    if args.json:
        print(json.dumps({**data, f"{args.turn}_turn": turn} if turn else data, indent=2))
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
        print(f"{args.turn} turns with the bridge mounted")
        for key, value in turn.items():
            print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
