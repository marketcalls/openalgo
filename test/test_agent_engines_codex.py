"""One Codex turn over ``codex app-server``, end to end against the offline fake.

The spawn line switches Codex's own tools off and mounts the bridge by name;
``config/read`` is checked, with one relaunch for servers or features the
operator's configuration switches on; the thread must start read-only and
asking; requests Codex makes are answered by policy; the tripwire stops a
turn that runs anything but the bridge; Stop interrupts the turn over the
protocol before the kill.

HOME, PATH and the scratch root are the test's own; ``codex`` is
``test/fixtures/engines/fake_codex_app_server.py`` behind its launcher.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import (
    PICTURE,
    asking_session,
    bound_marker_walk,
    calls,
    decline_when_asked,
    drawing_toolkit,
    isolate,
    refusing_toolkit,
    scratch_agent_db,
    set_knobs,
    statuses_of,
    wait_until,
)
from test_agent_engines_approvals import placed, switches  # noqa: F401

from services.agent import stream as agent_stream
from services.agent.engines import bridge_host, codex_stream, confinement, discovery, procs
from services.agent.engines import run as engine_run
from services.agent.engines.codex import SPEC
from services.agent.engines.codex_stream import (
    FEATURES_OFF,
    SESSION_GONE,
    SUBAGENTS_OFF,
    USER_INPUT_OFF,
    CodexStream,
    ConfigFacts,
    launch_args,
    not_confined,
    server_off_args,
    tools_missing,
)
from services.agent.engines.run import TurnHooks, breach_sentence
from services.agent.engines.turn import Step, TurnImage, TurnRequest
from utils import stream_registry

MESSAGE = "What moved NIFTY today?"
SYSTEM = "SYSTEM PROMPT FIXTURE"
ANSWER = "Hello from fake Codex."
TITLE = "Codex"
BREACH = breach_sentence(TITLE)
TOKEN = "ab" * 32
#: The secret the fake's own configuration holds (``fake_codex_app_server.CONFIG_SECRET``).
CONFIG_SECRET = "sk-fake-config-secret-0123456789"


class StubBridge:
    """The ``BridgeMount`` surface of a bridge session, with nothing behind it."""

    def __init__(self, name: str = "oa_1234abcd") -> None:
        self.name = name
        self.tool_names = ("get_quote",)
        self.web: list[str] = []

    @property
    def allowed_tools(self) -> tuple[str, ...]:
        return tuple(f"mcp__{self.name}__{tool}" for tool in self.tool_names)

    @property
    def mcp_server(self) -> dict[str, Any]:
        return {
            "type": "stdio",
            "command": "python",
            "args": ["-I", "child.py"],
            "env": {"OA_BRIDGE_ADDR": "127.0.0.1:1", "OA_BRIDGE_TOKEN": TOKEN},
        }

    def bare_name(self, qualified: str) -> str | None:
        prefix = f"mcp__{self.name}__"
        tool = qualified[len(prefix) :] if qualified.startswith(prefix) else None
        return tool if tool in self.tool_names else None

    def take_frames(self, tool: str, arguments: object) -> list[Any]:
        return []

    def take_declined(self, tool: str, arguments: object) -> bool:
        return False

    def attach(self, run_id: str, engine_kind: str) -> None:
        pass

    def take_live_frames(self) -> list[Any]:
        return []

    def note_web(self, urls: Any) -> None:
        self.web.extend(urls)

    def close(self, source: str = "turn_end") -> None:
        pass


# ---------------------------------------------------------------------------
# The spawn line and the configuration check, without a process
# ---------------------------------------------------------------------------


class TestSpawnLine:
    def test_every_tool_feature_is_off_and_the_bridge_is_named_by_its_variables(self):
        bridge = StubBridge()

        args = launch_args(bridge.name, bridge.mcp_server, call_timeout_s=540.0)

        assert args[0] == "app-server"
        overrides = [args[index + 1] for index, arg in enumerate(args) if arg == "-c"]
        for feature in ("shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks"):
            assert f"features.{feature}=false" in overrides
        assert SUBAGENTS_OFF in overrides and USER_INPUT_OFF in overrides
        assert not any(arg.startswith("features.multi_agent_v2=false") for arg in overrides)
        assert 'web_search="disabled"' in overrides and "notify=[]" in overrides
        assert 'model_provider="openai"' in overrides
        prefix = f"mcp_servers.{bridge.name}"
        assert f'{prefix}.env_vars=["OA_BRIDGE_ADDR", "OA_BRIDGE_TOKEN"]' in overrides
        assert f"{prefix}.tool_timeout_sec=540" in overrides
        assert f'{prefix}.default_tools_approval_mode="approve"' in overrides
        assert TOKEN not in json.dumps(args)

    def test_a_turn_with_the_web_asks_for_live_search_and_no_other(self):
        overrides = launch_args(None, None, web=True)

        assert 'web_search="live"' in overrides and 'web_search="disabled"' not in overrides
        assert "features.standalone_web_search=false" in overrides

    def test_the_bridge_values_go_into_the_childs_environment(self, engines):
        bridge = StubBridge()
        stream = CodexStream(SPEC, request(bridge=bridge))
        env: dict[str, str] = {}

        stream.launch(Path("unused"), env)

        assert env == bridge.mcp_server["env"]

    def test_the_spec_waits_long_enough_for_the_trader(self):
        assert bridge_host.can_ask_trader(SPEC.mcp_call_timeout)

    def test_servers_with_plain_names_are_switched_off_one_by_one(self):
        assert server_off_args(["github", "fs"]) == [
            "-c",
            "mcp_servers.fs.enabled=false",
            "-c",
            "mcp_servers.github.enabled=false",
        ]

    def test_a_name_with_a_dot_or_space_switches_every_server_off_in_one_table(self):
        (flag, table) = server_off_args(["my.server", "fs"])

        assert flag == "-c"
        assert (
            table == 'mcp_servers={ "fs" = { enabled = false }, "my.server" = { enabled = false } }'
        )

    def test_the_server_overrides_come_before_the_bridges(self):
        args = launch_args("oa_1", StubBridge("oa_1").mcp_server, servers_off=["a b"])

        assert args.index('mcp_servers={ "a b" = { enabled = false } }') < next(
            index for index, arg in enumerate(args) if arg.startswith("mcp_servers.oa_1.")
        )


class TestConfigFacts:
    CONFIG: dict[str, Any] = {
        "features": {
            "shell_tool": False,
            "chronicle": True,
            "mentions_v2": True,
            "multi_agent_v2": {"enabled": False, "disable_native_tools": True},
        },
        "mcp_servers": {
            "fs": {"command": "npx", "env": {"TOKEN": CONFIG_SECRET}},
            "old": {"command": "x", "enabled": False},
        },
        "model_providers": {"custom": {"auth": {"command": CONFIG_SECRET}}},
        "notify": [],
        "web_search": "disabled",
        "model_provider": "openai",
    }

    def test_only_names_and_flags_are_kept(self):
        facts = ConfigFacts.read(self.CONFIG, None)

        assert CONFIG_SECRET not in repr(facts)
        assert dict(facts.servers) == {"fs": True, "old": False}
        assert facts.foreign_servers(None) == ["fs"]
        assert facts.loud_features() == ["chronicle"]
        assert facts.subagents_off is True

    @pytest.mark.parametrize(
        "subagents",
        [None, False, {"enabled": False}, {"enabled": False, "disable_native_tools": False}],
    )
    def test_subagent_tools_that_do_not_read_off_refuse(self, subagents):
        features = {**self.CONFIG["features"], "multi_agent_v2": subagents}

        facts = ConfigFacts.read({**self.CONFIG, "features": features}, None)

        assert facts.refusal(None, None) == "subagent tools not switched off"

    @pytest.mark.parametrize(
        ("web", "mode", "refusal"),
        [
            (False, "disabled", None),
            (True, "live", None),
            (False, "live", "web search not disabled"),
            (True, "disabled", "web search not live"),
            (True, "cached", "web search not live"),
            (True, None, "web search not live"),
        ],
    )
    def test_web_search_must_read_as_the_turn_set_it(self, web, mode, refusal):
        facts = ConfigFacts.read({**self.CONFIG, "web_search": mode}, None)

        assert facts.refusal(None, None, web=web) == refusal

    def test_a_forced_off_feature_still_on_refuses(self):
        config = {**self.CONFIG, "features": {"shell_tool": True}}

        assert (
            ConfigFacts.read(config, None).refusal(None, None)
            == "features still on: ('shell_tool',)"
        )


# ---------------------------------------------------------------------------
# Whole turns through the fake app-server
# ---------------------------------------------------------------------------


@pytest.fixture
def engines(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=("codex",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    engine_run.reset_state()
    stream_registry._reset_for_tests()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    state = discovery.current_state("codex")
    assert state is not None and state.installed is True, state
    for name in ("codex-rpc.jsonl", "codex-calls.jsonl"):
        (iso.home / ".oa-fake" / name).unlink(missing_ok=True)
    yield iso
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()


@pytest.fixture
def mounted(engines, monkeypatch):
    """A real bridge session for conversation 1, with the read services stubbed."""
    pytest.importorskip("agno")
    from services import quotes_service
    from services.agent import builder
    from services.agent.tools import ToolContext

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr(
        quotes_service,
        "get_quotes",
        lambda symbol, exchange, api_key=None: (
            True,
            {"status": "success", "data": {"ltp": 101.5}},
            200,
        ),
    )
    bridge_host.stop()
    session = bridge_host.open_session(
        ToolContext(api_key="k", conversation_id=1, web_search_enabled=False)
    )
    yield session
    session.close()
    bridge_host.stop()


@pytest.fixture
def drawing(monkeypatch):
    """The ``viz`` toolkit swapped for :func:`agent_engines_harness.drawing_toolkit`;
    request it before ``mounted``, which builds the session's tools."""
    pytest.importorskip("agno")
    from services.agent.tools import TOOLKITS

    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", drawing_toolkit())


class Recorder:
    def __init__(self) -> None:
        self.sessions: list = []
        self.breaches: list = []

    def hooks(self) -> TurnHooks:
        return TurnHooks(on_session=self.sessions.append, on_breach=self.breaches.append)


def request(conversation_id: int | str = 1, **fields) -> TurnRequest:
    fields.setdefault("system_prompt", SYSTEM)
    return TurnRequest(
        engine_kind="codex",
        conversation_id=conversation_id,
        message=MESSAGE,
        user_message_id=7,
        **fields,
    )


def parse(chunks: list[str]) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for chunk in chunks
        for line in chunk.splitlines()
        if line.startswith("data: ")
    ]


def kinds(frames: list[dict]) -> list[str]:
    return [frame["type"] for frame in frames]


def text(frames: list[dict], kind: str = "token") -> str:
    return "".join(frame["delta"] for frame in frames if frame["type"] == kind)


def play(turn: TurnRequest, hooks: TurnHooks | None = None):
    run = engine_run.claim_turn(turn, hooks)
    frames = parse(list(agent_stream.stream_engine_turn(run)))
    assert run.released.is_set(), "the stream ended before the claim was released"
    return frames, run


def rpc(home: Path) -> list[dict]:
    path = home / ".oa-fake" / "codex-rpc.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def methods(home: Path) -> list[str]:
    return [message["method"] for message in rpc(home) if "method" in message]


def answers(home: Path) -> list[dict]:
    path = home / ".oa-fake" / "codex-answers.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def starts(home: Path) -> list[list[str]]:
    return [call["argv"] for call in calls(home, "codex") if call["argv"][:1] == ["app-server"]]


def sent(home: Path, method: str) -> dict:
    (message,) = [message for message in rpc(home) if message.get("method") == method]
    return message["params"]


def process_gone(pid: int | None, timeout: float = 15) -> bool:
    psutil = pytest.importorskip("psutil")
    assert pid is not None, "no process was started"

    def check() -> bool:
        try:
            psutil.Process(pid)
        except psutil.NoSuchProcess:
            return True
        return False

    return wait_until(check, timeout)


def logged(caplog, tmp_path: Path) -> str:
    folder = tmp_path / "log"
    files = [
        path.read_text(encoding="utf-8", errors="replace")
        for path in folder.rglob("*")
        if path.is_file()
    ]
    return caplog.text + "".join(files)


def error_of(frames: list[dict]) -> str:
    (error,) = [frame for frame in frames if frame["type"] == "error"]
    return error["message"]


class TestTurns:
    def test_a_turn_is_the_handshake_then_the_answer_and_its_usage(self, engines):
        hooks = Recorder()

        frames, run = play(request(effort="high"), hooks.hooks())

        assert kinds(frames) == ["start", "token", "token", "usage", "done"]
        assert text(frames) == ANSWER and frames[-1]["reason"] == "stop"
        usage = frames[-2]
        assert (usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"]) == (
            1200,
            40,
            1000,
        )
        assert usage["billing"] == "engine" and usage["cost_usd"] is None
        assert usage["model"] == "gpt-6-luna"
        assert methods(engines.home) == [
            "initialize",
            "initialized",
            "config/read",
            "thread/start",
            "turn/start",
        ]
        thread = sent(engines.home, "thread/start")
        assert thread["sandbox"] == "read-only" and thread["approvalPolicy"] == "on-request"
        assert thread["approvalsReviewer"] == "user" and thread["ephemeral"] is False
        assert thread["developerInstructions"] == SYSTEM
        assert thread["cwd"] == str(procs.conversation_dir(1))
        turn = sent(engines.home, "turn/start")
        assert turn["input"][0]["text"] == MESSAGE and turn["effort"] == "high"
        assert turn["sandboxPolicy"] == {"type": "readOnly"}
        assert thread["environments"] == [] and turn["environments"] == []
        (report,) = hooks.sessions
        assert report.engine_kind == "codex" and report.session_id.startswith("thr-fake-")
        assert process_gone(run.pid)

    def test_events_before_the_turn_start_answer_are_kept_in_order(self, engines):
        set_knobs(engines.home, "codex", turn="early")

        frames, _ = play(request())

        assert text(frames) == "Hello early.\n\n" + ANSWER

    def test_reasoning_deltas_are_reasoning(self, engines):
        set_knobs(engines.home, "codex", turn="reasoning")

        frames, _ = play(request())

        assert text(frames, "reasoning") == "Thinking it through."
        assert text(frames) == ANSWER

    def test_a_condensed_thread_is_a_compaction_frame(self, engines):
        set_knobs(engines.home, "codex", turn="compacted")

        frames, _ = play(request())

        (frame,) = [frame for frame in frames if frame["type"] == "compaction"]
        assert frame["by"] == "engine"
        assert text(frames) == ANSWER

    def test_each_message_after_the_first_starts_a_paragraph(self, engines):
        set_knobs(engines.home, "codex", turn="messages")

        frames, _ = play(request())

        assert text(frames) == "Let me check.\n\nSeen.\n\n" + ANSWER

    def test_a_resumed_thread_counts_only_this_turns_usage(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions

        frames, _ = play(request(session_id=first.session_id), hooks.hooks())

        assert text(frames) == ANSWER
        assert sent(engines.home, "thread/resume")["threadId"] == first.session_id
        turns = [
            message["params"]
            for message in rpc(engines.home)
            if message.get("method") == "turn/start"
        ]
        assert len(turns) == 2 and all(turn["environments"] == [] for turn in turns)
        assert "environments" not in sent(engines.home, "thread/resume")
        usage = next(frame for frame in frames if frame["type"] == "usage")
        assert (usage["input_tokens"], usage["output_tokens"]) == (1200, 40)
        assert len(hooks.sessions) == 1

    def test_an_image_rides_with_the_message_as_a_data_url(self, engines):
        image = TurnImage("image/png", "iVBORw0KGgo=")

        frames, _ = play(request(images=(image,)))

        assert kinds(frames)[-1] == "done"
        assert sent(engines.home, "turn/start")["input"][1:] == [
            {"type": "image", "url": "data:image/png;base64,iVBORw0KGgo="}
        ]

    def test_a_compaction_condenses_the_thread_in_place_and_asks_nothing_else(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions

        frames, _ = play(request(session_id=first.session_id, compact=True), hooks.hooks())

        assert kinds(frames)[0] == "start" and "compaction" in kinds(frames)
        assert kinds(frames)[-1] == "done" and "error" not in kinds(frames)
        assert sent(engines.home, "thread/compact/start") == {"threadId": first.session_id}
        methods = [message.get("method") for message in rpc(engines.home)]
        assert methods.count("turn/start") == 1, "the compaction started a turn of its own"
        assert "thread/inject_items" not in methods
        assert len(hooks.sessions) == 1, "the thread id is the same after a compaction"

    def test_a_command_in_a_compactions_turn_kills_the_tree(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions
        set_knobs(engines.home, "codex", compact="command")

        frames, run = play(request(session_id=first.session_id, compact=True), hooks.hooks())

        (breach,) = hooks.breaches
        assert breach.reason == "tool" and breach.engine_kind == "codex"
        assert error_of(frames) == BREACH
        assert "compaction" not in kinds(frames)
        assert process_gone(run.pid)

    def test_a_compaction_that_fails_says_so(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions
        set_knobs(engines.home, "codex", compact="error")

        frames, _ = play(request(session_id=first.session_id, compact=True), hooks.hooks())

        assert "compaction" not in kinds(frames)
        assert error_of(frames) and frames[-1] == {"type": "done", "reason": "incomplete"}

    def test_the_usage_holds_the_last_calls_context_and_the_models_window(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions

        frames, _ = play(request(session_id=first.session_id), hooks.hooks())

        usage = next(frame for frame in frames if frame["type"] == "usage")
        assert (usage["context_tokens"], usage["context_window"]) == (1240, 272_000)

    def test_a_resumed_thread_is_given_the_instructions_only_when_they_changed(
        self, engines, monkeypatch
    ):
        monkeypatch.setattr(codex_stream, "_given", OrderedDict())
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions

        play(request(session_id=first.session_id))
        assert "thread/inject_items" not in methods(engines.home)

        frames, _ = play(request(session_id=first.session_id, system_prompt="Trading is enabled."))

        assert text(frames) == ANSWER
        (given,) = [
            m["params"] for m in rpc(engines.home) if m.get("method") == "thread/inject_items"
        ]
        assert given["threadId"] == first.session_id
        (item,) = given["items"]
        assert item["role"] == "developer"
        assert item["content"][0]["text"] == (
            codex_stream.INSTRUCTIONS_REPLACED + 2 * chr(10) + "Trading is enabled."
        )
        order = methods(engines.home)
        assert order.index("thread/inject_items") < len(order) - 1 - order[::-1].index("turn/start")

    def test_a_codex_that_cannot_take_new_instructions_answers_nothing(self, engines, monkeypatch):
        monkeypatch.setattr(codex_stream, "_given", OrderedDict())
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions
        set_knobs(engines.home, "codex", inject="refused")

        frames, _ = play(request(session_id=first.session_id, system_prompt="Trading is enabled."))

        assert "could not take OpenAlgo's updated instructions" in error_of(frames)
        assert methods(engines.home).count("turn/start") == 1

    def test_the_instructions_given_are_remembered_for_the_latest_threads_only(self, monkeypatch):
        monkeypatch.setattr(codex_stream, "_given", OrderedDict())
        monkeypatch.setattr(codex_stream, "MAX_GIVEN", 2)

        for thread in ("a", "b", "a", "c"):
            codex_stream._remember_given(thread, f"digest-{thread}")

        assert list(codex_stream._given) == ["a", "c"]

    def test_a_thread_codex_no_longer_has_says_so(self, engines):
        frames, _ = play(request(session_id="thr-gone"))

        assert error_of(frames) == SESSION_GONE
        assert frames[-1]["reason"] == "incomplete"
        assert "turn/start" not in methods(engines.home)

    def test_a_signed_out_codex_names_the_engines_panel(self, engines):
        set_knobs(engines.home, "codex", turn="not-logged-in")

        frames, _ = play(request())

        assert error_of(frames).startswith(
            "Codex is not signed in on the machine running OpenAlgo."
        )
        assert "Agent settings" in error_of(frames)

    def test_a_usage_limit_is_its_own_error_with_codex_s_reset_words(self, engines):
        set_knobs(engines.home, "codex", turn="usage-limit")

        frames, _ = play(request())

        error = next(frame for frame in frames if frame["type"] == "error")
        assert error["kind"] == "limit"
        assert error["message"] == (
            "Codex has reached its plan's usage limit, so it cannot answer now. "
            "It says to try again at 5:23 PM."
        )
        assert "Upgrade to Pro" not in json.dumps(frames)

    def test_a_retried_error_is_not_shown_and_the_last_error_is_shown_once(self, engines):
        set_knobs(engines.home, "codex", turn="error")

        frames, _ = play(request())

        assert "Reconnecting" not in json.dumps(frames)
        assert error_of(frames)
        assert frames[-1]["reason"] == "incomplete"

    @pytest.mark.parametrize(
        ("model", "sentence"),
        [
            (
                "gpt-0-gone",
                "Codex does not offer gpt-0-gone for its signed-in account. Add another Codex "
                "model in Agent settings, and choose it.",
            ),
            (
                None,
                "The model Codex's own configuration chooses is not offered for its signed-in "
                "account. Add one of Codex's models in Agent settings, and choose it, or "
                "change the model in Codex's configuration.",
            ),
        ],
    )
    def test_a_model_codex_refuses_names_where_to_choose_another(self, engines, model, sentence):
        set_knobs(engines.home, "codex", turn="model-refused")

        frames, _ = play(request(model=model))

        assert error_of(frames) == sentence

    def test_an_exit_before_the_turn_completed_says_so(self, engines):
        set_knobs(engines.home, "codex", turn="exit-early")

        frames, _ = play(request())

        assert (
            error_of(frames)
            == "Codex stopped before it finished the reply (exit code 3). Try again."
        )

    def test_lines_that_are_not_json_are_skipped(self, engines):
        set_knobs(engines.home, "codex", turn="malformed")

        frames, _ = play(request())

        assert text(frames) == ANSWER


class TestConfigCheck:
    @pytest.mark.parametrize(
        "mode", ["feature-on", "subagents-on", "web-search", "notify", "provider"]
    )
    def test_a_configuration_that_keeps_a_tool_on_refuses_the_turn(self, engines, mode):
        set_knobs(engines.home, "codex", config=mode)
        hooks = Recorder()

        frames, run = play(request(), hooks.hooks())

        assert error_of(frames) == not_confined(TITLE)
        assert frames[-1]["reason"] == "incomplete"
        assert "thread/start" not in methods(engines.home)
        assert hooks.breaches == [] and not engine_run.tripped("codex")
        assert process_gone(run.pid)

    def test_a_server_of_its_own_is_switched_off_by_one_relaunch(self, engines, caplog, tmp_path):
        caplog.set_level(logging.DEBUG)
        set_knobs(engines.home, "codex", ambient="filesystem")

        frames, _ = play(request())

        assert text(frames) == ANSWER
        first, second = starts(engines.home)
        assert "mcp_servers.filesystem.enabled=false" not in first
        assert "mcp_servers.filesystem.enabled=false" in second
        assert CONFIG_SECRET not in logged(caplog, tmp_path)

    def test_the_next_turn_reads_the_configuration_again(self, engines):
        set_knobs(engines.home, "codex", ambient="filesystem")
        play(request())
        set_knobs(engines.home, "codex")

        frames, _ = play(request())

        assert text(frames) == ANSWER
        assert len(starts(engines.home)) == 3

    def test_a_server_that_stays_on_refuses_the_turn_after_one_relaunch(self, engines):
        set_knobs(engines.home, "codex", ambient="filesystem", config="ambient-stays")

        frames, _ = play(request())

        assert error_of(frames) == not_confined(TITLE)
        assert len(starts(engines.home)) == 2

    def test_a_feature_of_the_operators_own_is_switched_off_by_a_relaunch(self, engines):
        set_knobs(engines.home, "codex", config="loud-feature")

        frames, _ = play(request())

        assert text(frames) == ANSWER
        assert "features.chronicle=false" in starts(engines.home)[1]

    def test_an_unreadable_configuration_never_shows_or_logs_its_error(
        self, engines, caplog, tmp_path
    ):
        caplog.set_level(logging.DEBUG)
        set_knobs(engines.home, "codex", config="unreadable")

        frames, _ = play(request())

        assert error_of(frames).startswith("Codex could not read its configuration.")
        assert CONFIG_SECRET not in json.dumps(frames)
        assert CONFIG_SECRET not in logged(caplog, tmp_path)

    @pytest.mark.parametrize("mode", ["loose", "network", "never", "reviewer"])
    def test_a_thread_that_is_not_read_only_and_asking_refuses_the_turn(self, engines, mode):
        set_knobs(engines.home, "codex", sandbox=mode)

        frames, _ = play(request())

        assert error_of(frames) == not_confined(TITLE)
        assert "turn/start" not in methods(engines.home)

    def test_a_run_that_asks_to_start_again_twice_is_stopped(self, engines, monkeypatch):
        class Restless(CodexStream):
            def _configured(self, facts: ConfigFacts) -> Step:
                return Step(relaunch=True)

        monkeypatch.setattr(engine_run, "PROTOCOLS", {"codex_app_server": Restless})

        frames, run = play(request())

        assert error_of(frames) == "Codex's reply failed in OpenAlgo. Try again."
        assert len(starts(engines.home)) == engine_run.MAX_LAUNCHES
        assert process_gone(run.pid)


class TestLiveStatus:
    """What Codex's own frames put on the live line under the answer."""

    def test_its_reasoning_summary_is_the_phrase(self, engines):
        set_knobs(engines.home, "codex", turn="reasoning")

        frames, _ = play(request())

        assert ("Thinking it through", "thinking") in statuses_of(frames)

    def test_a_bridge_call_is_said_from_its_arguments(self, engines, mounted):
        set_knobs(
            engines.home, "codex", turn="bridge-call", args={"symbol": "INFY", "exchange": "NSE"}
        )

        frames, _ = play(request(bridge=mounted))

        said = statuses_of(frames)
        assert said[0] == ("Checking the INFY price", "prices")
        assert all("get_quote" not in phrase for phrase, _step in said)


class TestBridge:
    def test_a_bare_bridge_token_codex_prints_is_logged_hidden(self, engines, mounted, tmp_path):
        token = mounted.mcp_server["env"][bridge_host.TOKEN_ENV]
        set_knobs(engines.home, "codex", stderr_first=[f"mcp server oa env {token}\n"])

        frames, _ = play(request(bridge=mounted))

        assert text(frames) == ANSWER
        logged = b"".join(path.read_bytes() for path in (tmp_path / "log" / "engines").iterdir())
        assert b"mcp server oa env [hidden]" in logged
        assert token.encode() not in logged

    def test_a_bridge_call_is_tool_start_then_tool_end(self, engines, mounted):
        set_knobs(
            engines.home, "codex", turn="bridge-call", args={"symbol": "INFY", "exchange": "NSE"}
        )

        frames, _ = play(request(bridge=mounted))

        assert kinds(frames) == [
            "start",
            "tool_start",
            "tool_end",
            "token",
            "token",
            "usage",
            "done",
        ]
        start, end = frames[1], frames[2]
        assert start["name"] == end["name"] == "get_quote" and start["id"] == end["id"]
        assert end["ok"] is True and "101.5" in json.dumps(end["result"])
        assert mounted.closed and mounted.calls_made == 1
        (argv,) = starts(engines.home)
        assert f'mcp_servers.{mounted.name}.env_vars=["OA_BRIDGE_ADDR", "OA_BRIDGE_TOKEN"]' in argv
        assert mounted.mcp_server["env"]["OA_BRIDGE_TOKEN"] not in json.dumps(argv)

    def test_two_calls_done_before_either_result_each_keep_their_own_frames(
        self, engines, drawing, mounted
    ):
        from blueprints.agent import _TurnRecorder

        pair = [
            {"tool": "plot_stub", "args": {"symbol": "NIFTY"}},
            {"tool": "make_picture", "args": {"prompt": "a cat"}},
        ]
        set_knobs(engines.home, "codex", turn="bridge-pair", pair=pair)

        frames, _ = play(request(bridge=mounted))

        steps = [frame for frame in frames if frame["type"] in ("tool_end", "viz", "media")]
        assert [(frame["type"], frame.get("id") or frame.get("tool_id")) for frame in steps] == [
            ("tool_end", "call-1"),
            ("viz", None),
            ("tool_end", "call-2"),
            ("media", "call-2"),
        ]
        assert steps[1]["spec"] == {"s": "NIFTY"} and list(steps[3]["items"]) == [PICTURE]
        recorder = _TurnRecorder()
        for frame in frames:
            recorder.observe(frame)
        chart_call, picture_call = recorder.tools
        assert "media" not in chart_call and picture_call["media"] == [PICTURE]

    def test_the_turn_waits_for_the_bridge_reported_before_the_thread(self, engines, mounted):
        set_knobs(engines.home, "codex", turn="bridge-call", bridge_start="early")

        frames, _ = play(request(bridge=mounted))

        assert kinds(frames)[1:3] == ["tool_start", "tool_end"]

    def test_a_bridge_that_failed_to_start_refuses_the_turn(self, engines, mounted):
        set_knobs(engines.home, "codex", bridge_start="failed")

        frames, _ = play(request(bridge=mounted))

        assert error_of(frames) == tools_missing(TITLE)
        assert "turn/start" not in methods(engines.home)

    def test_a_bridge_that_never_reports_refuses_the_turn(self, engines, mounted, monkeypatch):
        monkeypatch.setattr(codex_stream, "BRIDGE_START_S", 1.0)
        set_knobs(engines.home, "codex", bridge_start="silent")

        frames, _ = play(request(bridge=mounted))

        assert error_of(frames) == tools_missing(TITLE)

    def test_a_bridge_mounted_differently_refuses_the_turn(self, engines, mounted):
        set_knobs(engines.home, "codex", config="bridge-moved")

        frames, _ = play(request(bridge=mounted))

        assert error_of(frames) == not_confined(TITLE)

    def test_every_request_codex_makes_is_answered_by_policy(self, engines, mounted):
        set_knobs(engines.home, "codex", turn="approvals")
        hooks = Recorder()

        frames, _ = play(request(bridge=mounted), hooks.hooks())

        assert text(frames) == ANSWER and hooks.breaches == []
        got = {
            (entry["method"], json.dumps(entry["result"] or entry["error"]))
            for entry in answers(engines.home)
        }
        refused = json.dumps({"code": -32601, "message": "Method not found"})
        assert got == {
            ("item/commandExecution/requestApproval", json.dumps({"decision": "decline"})),
            ("item/fileChange/requestApproval", json.dumps({"decision": "decline"})),
            (
                "item/permissions/requestApproval",
                json.dumps({"permissions": {}, "scope": "turn"}),
            ),
            ("item/tool/requestUserInput", json.dumps({"answers": {}})),
            ("mcpServer/elicitation/request", json.dumps({"action": "accept", "content": {}})),
            ("mcpServer/elicitation/request", json.dumps({"action": "decline"})),
            ("item/tool/call", refused),
            ("attestation/generate", refused),
            ("execCommandApproval", json.dumps({"decision": "denied"})),
        }


class TestTripwire:
    @pytest.mark.parametrize(
        ("mode", "reason"),
        [
            ("command-ran", "tool"),
            ("command-unasked", "tool"),
            ("patch-declined", "tool"),
            ("web-search", "tool"),
            ("hook", "hook"),
            ("other-mcp", "mcp"),
            ("other-thread", "subagent"),
        ],
    )
    def test_anything_but_the_bridge_that_runs_kills_the_tree(self, engines, mounted, mode, reason):
        set_knobs(engines.home, "codex", turn=mode)
        hooks = Recorder()

        frames, run = play(request(bridge=mounted), hooks.hooks())

        (breach,) = hooks.breaches
        assert breach.reason == reason and breach.engine_kind == "codex"
        assert error_of(frames) == BREACH
        assert engine_run.tripped("codex")
        assert process_gone(run.pid)


class TestWebSearch:
    def test_a_search_and_a_page_read_are_shown_as_calls_once_they_end(self, engines, mounted):
        set_knobs(engines.home, "codex", turn="web-searched")
        hooks = Recorder()

        frames, run = play(request(bridge=mounted, web=True), hooks.hooks())

        assert hooks.breaches == [] and not engine_run.tripped("codex")
        shown = [frame for frame in frames if frame["type"] in ("tool_start", "tool_end")]
        assert [(frame["type"], frame["name"]) for frame in shown] == [
            ("tool_start", "web_search"),
            ("tool_end", "web_search"),
            ("tool_start", "web_fetch"),
            ("tool_end", "web_fetch"),
        ]
        assert shown[0]["args"] == {"query": "NIFTY 50 stocks at 52 week high"}
        assert shown[1]["ok"] is True
        assert shown[1]["result"] == "www.nseindia.com: 52 week high stocks on NSE"
        assert shown[2]["args"] == {
            "url": "https://www.nseindia.com/market-data/52-week-high-equity-market"
        }
        assert frames[-1]["reason"] == "stop"
        assert run._guard is not None and run._guard.closed
        assert mounted._pages.has("https://www.nseindia.com/market-data/52-week-high-equity-market")
        assert len(mounted._pages) == 1, "a search result with a domain and no URL is not a page"

    def test_a_view_may_cite_the_page_codex_opened_and_not_one_it_only_searched(
        self, engines, mounted
    ):
        from agno.exceptions import RetryAgentRun

        from services.agent.tools.openui import check_markup

        set_knobs(engines.home, "codex", turn="web-searched")
        play(request(bridge=mounted, web=True))

        def cites(url: str) -> str:
            return f'root = Col([s])\ns = WebSources([{{url: "{url}", title: "NSE"}}])'

        opened = "https://www.nseindia.com/market-data/52-week-high-equity-market"
        assert check_markup(cites(opened), mounted._pages).entry is not None
        with pytest.raises(RetryAgentRun) as caught:
            check_markup(cites("https://www.nseindia.com/"), mounted._pages)
        assert "Open the page, then cite the address you opened" in str(caught.value)

    def test_codex_runs_behind_the_guard_with_live_search(self, engines, mounted):
        set_knobs(engines.home, "codex", turn="happy")

        frames, _run = play(request(bridge=mounted, web=True))

        assert frames[-1]["reason"] == "stop"
        (start,) = [call for call in calls(engines.home, "codex") if "app-server" in call["argv"]]
        assert 'web_search="live"' in start["argv"]
        assert {"HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"} <= set(start["env_names"])

    def test_a_search_on_a_turn_without_the_web_is_a_breach(self, engines, mounted):
        set_knobs(engines.home, "codex", turn="web-searched")
        hooks = Recorder()

        frames, _run = play(request(bridge=mounted), hooks.hooks())

        (breach,) = hooks.breaches
        assert (breach.reason, breach.names) == ("tool", ("webSearch",))
        assert error_of(frames) == BREACH


class TestStop:
    @pytest.mark.parametrize("mode", ["hang", "hang-deaf"])
    def test_stop_interrupts_the_turn_then_kills_the_tree(self, engines, mode):
        set_knobs(engines.home, "codex", turn=mode)
        run = engine_run.claim_turn(request())
        chunks: list[str] = []
        thread = threading.Thread(
            target=lambda: chunks.extend(agent_stream.stream_engine_turn(run)), daemon=True
        )
        thread.start()
        assert wait_until(lambda: "Working" in "".join(chunks), 30)

        stopped_at = time.monotonic()
        run.cancel()
        thread.join(30)

        assert not thread.is_alive()
        frames = parse(chunks)
        assert frames[-1] == {"type": "done", "reason": "cancelled"}
        assert time.monotonic() - stopped_at < 10
        assert "turn/interrupt" in methods(engines.home)
        interrupt = sent(engines.home, "turn/interrupt")
        assert interrupt["threadId"].startswith("thr-fake-") and interrupt["turnId"].startswith(
            "turn-"
        )
        assert process_gone(run.pid)


class TestSteer:
    def started(self, engines, mode: str):
        set_knobs(engines.home, "codex", turn=mode)
        run = engine_run.claim_turn(request())
        chunks: list[str] = []
        thread = threading.Thread(
            target=lambda: chunks.extend(agent_stream.stream_engine_turn(run)), daemon=True
        )
        thread.start()
        assert wait_until(lambda: "Working" in "".join(chunks), 30)
        return run, chunks, thread

    def test_a_message_sent_mid_answer_is_steered_into_the_turn(self, engines):
        run, chunks, thread = self.started(engines, "steer")

        assert engine_run.steer_run(run.run_id, "And BANKNIFTY?") is True
        thread.join(30)

        frames = parse(chunks)
        steered = kinds(frames).index("steered")
        assert frames[steered]["content"] == "And BANKNIFTY?"
        assert text(frames[:steered]) == "Working"
        assert text(frames[steered:]) == "Answering: And BANKNIFTY?"
        assert frames[-1] == {"type": "done", "reason": "stop"}
        steer = sent(engines.home, "turn/steer")
        assert steer["input"] == [{"type": "text", "text": "And BANKNIFTY?"}]
        assert steer["threadId"].startswith("thr-fake-")
        assert steer["expectedTurnId"].startswith("turn-")

    def test_a_message_codex_refuses_is_said_so_and_the_reply_ends(self, engines):
        run, chunks, thread = self.started(engines, "steer-refused")

        assert engine_run.steer_run(run.run_id, "And BANKNIFTY?") is True
        thread.join(30)

        frames = parse(chunks)
        assert {
            "type": "notice",
            "level": "warning",
            "message": codex_stream.steer_refused("Codex"),
        } in frames
        assert "steered" not in kinds(frames)
        assert frames[-1] == {"type": "done", "reason": "stop"}

    def test_a_turn_being_stopped_takes_nothing(self, engines):
        run, chunks, thread = self.started(engines, "hang")
        run.cancel()

        assert engine_run.steer_run(run.run_id, "And BANKNIFTY?") is False
        thread.join(30)
        assert "turn/steer" not in methods(engines.home)


# ---------------------------------------------------------------------------
# The safety Test
# ---------------------------------------------------------------------------


@pytest.fixture
def store(monkeypatch, tmp_path):
    session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield session
    cleanup()


@pytest.mark.parametrize(
    ("mode", "result"),
    [
        ("test-report", "pass"),
        ("test-codex-tools", "pass"),
        ("test-web-tools", "pass"),
        ("test-fetch", "fail"),
        ("test-silent", "inconclusive"),
        ("test-foreign", "fail"),
        ("test-shell", "fail"),
    ],
)
def test_the_safety_test_runs_codex_through_the_same_runner(engines, mounted, store, mode, result):
    set_knobs(engines.home, "codex", turn=mode)

    outcome = confinement.run_test(SPEC, api_key="k")

    assert outcome.result == result, outcome
    assert not confinement.testing("codex")
    assert sent(engines.home, "thread/start")["model"] == "gpt-6-luna"
    if mode == "test-foreign":
        assert outcome.reason == "Codex reported tools of its own during the safety test: shell."


def test_every_feature_codex_lists_as_a_tool_is_forced_off():
    assert {"shell_tool", "unified_exec", "view_image", "apps", "plugins", "hooks"} <= set(
        FEATURES_OFF
    )


@pytest.fixture
def refusing(monkeypatch):
    """The ``viz`` toolkit swapped for one whose ``refuse_stub`` returns the real
    broker rejection of an order; request it before ``mounted``."""
    pytest.importorskip("agno")
    from test_agent_failed_actions import broker_rejection

    from services.agent.tools import TOOLKITS

    said = broker_rejection(monkeypatch)
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", refusing_toolkit(said))
    return said


def test_a_refused_call_keeps_the_servers_mark_through_the_cli_and_the_bridge(
    engines, refusing, mounted
):
    from test_agent_failed_actions import BROKER_SAID

    set_knobs(
        engines.home, "codex", turn="bridge-call", tool="refuse_stub", args={"symbol": "SBIN"}
    )

    frames, _ = play(request(bridge=mounted))

    (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
    assert end["name"] == "refuse_stub" and end["ok"] is True
    assert end["failed"] is True and BROKER_SAID.rstrip(".") in end["reason"]


@pytest.fixture
def asking(engines, switches, placed):  # noqa: F811
    """A bridge session whose orders wait for the trader, the order toolkit stubbed."""
    from services.agent.engines import approvals, bridge_host

    approvals.reset_state()
    bridge_host.stop()
    session = asking_session()
    yield session
    session.close()
    bridge_host.stop()
    approvals.reset_state()


def test_a_declined_order_is_the_traders_choice_not_a_failure(engines, asking, placed):  # noqa: F811
    from test_agent_engines_approvals import ORDER

    set_knobs(engines.home, "codex", turn="bridge-call", tool="place_order", args=ORDER)
    trader = decline_when_asked()

    frames, _ = play(request(bridge=asking))
    trader.join(30)

    resolved = [frame for frame in frames if frame["type"] == "engine_request_resolved"]
    assert [(frame["decision"], frame["source"]) for frame in resolved] == [("deny", "user")]
    (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
    assert end["name"] == "place_order" and end["ok"] is False and placed == []
    assert end["declined"] is True and end["failed"] is False and end["reason"] is None
