"""One Claude Code turn, end to end against the offline fake.

A turn is claimed (one per conversation, two engine slots), streamed as SSE
through the same pump agno turns use, and runs ``claude -p`` in stream-json
with no tools at all, or with the OpenAlgo bridge as its only tools. These tests check the frames each fake mode produces,
the spawn line and run files the fake records, the launch check and the
tripwire, the turn cap, Stop, sessions, and that the claim is released only
after the process tree is reaped.

HOME, PATH and the scratch root are the test's own; ``claude`` is
``test/fixtures/engines/fake_claude.py`` behind its launcher, played by the
``turn`` knob.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from agent_engines_harness import (
    IS_WINDOWS,
    PROVIDER_KEYS,
    asking_session,
    bound_marker_walk,
    calls,
    decline_when_asked,
    isolate,
    refusing_toolkit,
    sample_env_names,
    set_knobs,
    statuses_of,
    wait_until,
)
from test_agent_engines_approvals import placed, switches  # noqa: F401

from services.agent import prompts
from services.agent import stream as agent_stream
from services.agent.engines import discovery, procs
from services.agent.engines import run as engine_run
from services.agent.engines.claude import SPEC
from services.agent.engines.claude_stream import SESSION_GONE, ClaudeStream
from services.agent.engines.run import (
    BUSY,
    PAGE_STALLED,
    SLOTS_FULL,
    TURN_TOO_LONG,
    ConversationBusy,
    EngineSlotsFull,
    EngineUnavailable,
    TurnHooks,
    breach_sentence,
    kept_off_sentence,
)
from services.agent.engines.turn import TurnImage, TurnRequest
from services.agent.frames import Error, ToolEnd, ToolStart, Usage
from utils import stream_registry

MESSAGE = "What moved NIFTY today?"
SYSTEM = "SYSTEM PROMPT FIXTURE"
ANSWER = "Hello from fake Claude."
BREACH = breach_sentence("Claude Code")


@pytest.fixture
def engines(monkeypatch, tmp_path):
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    engine_run.reset_state()
    stream_registry._reset_for_tests()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    state = discovery.current_state("claude_code")
    assert state is not None and state.installed is True, state
    yield iso
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()


class Recorder:
    """Hooks that keep what they were called with, and on which thread."""

    def __init__(self) -> None:
        self.sessions: list = []
        self.breaches: list = []
        self.threads: list[str] = []

    def hooks(self) -> TurnHooks:
        return TurnHooks(on_session=self._session, on_breach=self._breach)

    def _session(self, report) -> None:
        self.threads.append(threading.current_thread().name)
        self.sessions.append(report)

    def _breach(self, breach) -> None:
        self.threads.append(threading.current_thread().name)
        self.breaches.append(breach)


def request(conversation_id: int | str = 1, **fields) -> TurnRequest:
    return TurnRequest(
        engine_kind="claude_code",
        conversation_id=conversation_id,
        message=MESSAGE,
        system_prompt=SYSTEM,
        user_message_id=7,
        **fields,
    )


def test_a_compaction_resumes_a_session_and_has_no_tools():
    assert request(session_id="s-1", compact=True).compact
    with pytest.raises(ValueError):
        request(compact=True)
    with pytest.raises(ValueError):
        request(session_id="s-1", compact=True, web=True)
    with pytest.raises(ValueError):
        request(session_id="s-1", compact=True, images=(TurnImage("image/png", "AA=="),))


def parse(chunks: list[str]) -> list[dict]:
    frames = []
    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("data: "):
                frames.append(json.loads(line[len("data: ") :]))
    return frames


def kinds(frames: list[dict]) -> list[str]:
    return [frame["type"] for frame in frames]


def text(frames: list[dict], kind: str = "token") -> str:
    return "".join(frame["delta"] for frame in frames if frame["type"] == kind)


def play(turn: TurnRequest, hooks: TurnHooks | None = None):
    run = engine_run.claim_turn(turn, hooks)
    frames = parse(list(agent_stream.stream_engine_turn(run)))
    assert run.released.is_set(), "the stream ended before the claim was released"
    return frames, run


def turns(home: Path) -> list[dict]:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def process_gone(pid: int | None, timeout: float = 15, *, reaped_here: bool = True) -> bool:
    """Whether ``pid`` is gone within ``timeout``.

    The CLI is this process's child and the run reaps it, so a zombie still
    counts as running. A grandchild is reparented when its parent dies and is
    reaped by init, which in a container may never happen, so for one
    (``reaped_here=False``) a zombie counts as gone.
    """
    psutil = pytest.importorskip("psutil")
    assert pid is not None, "no process was started"

    def check() -> bool:
        try:
            status = psutil.Process(pid).status()
        except psutil.NoSuchProcess:
            return True
        return not reaped_here and status == psutil.STATUS_ZOMBIE

    return wait_until(check, timeout)


def under(path: str | Path, root: Path) -> bool:
    folder = os.path.normcase(str(Path(path).resolve()))
    base = os.path.normcase(str(root.resolve()))
    return folder == base or folder.startswith(base + os.sep)


def stream_in_thread(run) -> tuple[threading.Thread, list[str]]:
    chunks: list[str] = []

    def drain() -> None:
        for chunk in agent_stream.stream_engine_turn(run):
            chunks.append(chunk)

    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    return thread, chunks


class TestFrames:
    def test_a_happy_turn_streams_tokens_then_usage_then_done(self, engines):
        frames, run = play(request())

        assert kinds(frames) == ["start", "token", "token", "usage", "done"]
        start, usage, done = frames[0], frames[3], frames[4]
        assert start == {
            "type": "start",
            "run_id": run.run_id,
            "session_id": "",
            "conversation_id": 1,
            "user_message_id": 7,
        }
        assert text(frames) == ANSWER
        assert usage["billing"] == "engine" and usage["cost_usd"] is None
        assert usage["input_tokens"] == 15 and usage["cached_tokens"] == 2
        assert usage["output_tokens"] == 5 and usage["total_tokens"] == 20
        assert usage["model"] == "claude-sonnet-5-5"
        assert done["reason"] == "stop"

    def test_the_usage_holds_the_answering_calls_context_and_the_reported_window(self, engines):
        frames, _ = play(request())

        usage = next(frame for frame in frames if frame["type"] == "usage")
        assert (usage["context_tokens"], usage["context_window"]) == (1509, 1_000_000)

    def test_the_context_is_the_newest_calls_and_the_window_the_turns_models(self):
        stream = ClaudeStream(SPEC, request())

        def started(usage: dict) -> dict:
            return {
                "type": "stream_event",
                "event": {"type": "message_start", "message": {"usage": usage}},
            }

        lines = [
            {
                "type": "system",
                "subtype": "init",
                "model": "claude-opus-5-5",
                "tools": [],
                "mcp_servers": [],
            },
            started({"input_tokens": 9, "cache_read_input_tokens": 9000, "output_tokens": 1}),
            started(
                {
                    "input_tokens": 3,
                    "cache_read_input_tokens": 9100,
                    "cache_creation_input_tokens": 400,
                    "output_tokens": 1,
                }
            ),
            {
                "type": "stream_event",
                "event": {"type": "message_delta", "usage": {"output_tokens": 70}},
            },
            {
                "type": "result",
                "is_error": False,
                "usage": {"input_tokens": 12, "output_tokens": 71},
                "modelUsage": {
                    "claude-haiku-5-5": {"contextWindow": 200_000},
                    "claude-opus-5-5": {"contextWindow": 1_000_000},
                },
            },
        ]

        frames = [
            frame for line in lines for frame in stream.on_line(json.dumps(line).encode()).frames
        ]

        (usage,) = [frame for frame in frames if isinstance(frame, Usage)]
        assert (usage.context_tokens, usage.context_window) == (3 + 9100 + 400 + 70, 1_000_000)

    def test_stream_mode_delivers_every_delta_in_order(self, engines):
        set_knobs(engines.home, "claude", turn="stream", deltas=500)
        frames, _ = play(request())

        assert kinds(frames).count("token") == 500
        assert text(frames) == "".join(f"d{index} " for index in range(500))
        assert kinds(frames)[-2:] == ["usage", "done"]

    def test_reasoning_arrives_as_reasoning_frames_before_the_answer(self, engines):
        set_knobs(engines.home, "claude", turn="reasoning")
        frames, _ = play(request())

        assert kinds(frames) == [
            "start",
            "reasoning",
            "reasoning",
            "token",
            "token",
            "usage",
            "done",
        ]
        assert text(frames, "reasoning") == "Thinking it through."

    def test_a_condensed_session_is_a_compaction_frame(self, engines):
        set_knobs(engines.home, "claude", turn="compacted")
        frames, _ = play(request())

        assert kinds(frames) == ["start", "compaction", "token", "token", "usage", "done"]
        assert frames[1] == {"type": "compaction", "by": "engine", "message_id": "", "summary": ""}

    def test_a_crash_before_the_result_ends_incomplete_with_the_exit_code(self, engines):
        set_knobs(engines.home, "claude", turn="exit-early")
        frames, run = play(request())

        assert kinds(frames) == ["start", "token", "error", "done"]
        assert frames[2]["kind"] == "provider"
        assert "stopped before it finished the reply (exit code 3)" in frames[2]["message"]
        assert frames[3]["reason"] == "incomplete"
        assert process_gone(run.pid)

    def test_lines_that_are_not_json_and_a_line_over_1_mib_are_dropped(self, engines, caplog):
        caplog.set_level(logging.WARNING)
        set_knobs(engines.home, "claude", turn="malformed")
        frames, _ = play(request())

        assert kinds(frames) == ["start", "token", "token", "usage", "done"]
        assert text(frames) == ANSWER
        long_line = [r for r in caplog.records if "over 1048576 bytes" in r.getMessage()]
        assert len(long_line) == 1
        assert any("not a JSON object" in r.getMessage() for r in caplog.records)

    def test_not_signed_in_is_a_signed_out_error_naming_the_sign_in_command(self, engines):
        set_knobs(engines.home, "claude", turn="not-logged-in")
        command = "/opt/tools/claude auth login"
        frames, _ = play(request(sign_in_command=command))

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1]["kind"] == "signed_out"
        assert command in frames[1]["message"] and "Agent settings" in frames[1]["message"]
        assert frames[2]["reason"] == "incomplete"

    def test_a_usage_limit_is_its_own_error_with_the_reset_time(self, engines):
        set_knobs(engines.home, "claude", turn="usage-limit")

        frames, _ = play(request())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1]["kind"] == "limit"
        assert frames[1]["message"] == (
            "Claude Code has reached its plan's usage limit, so it cannot answer now. "
            "It resets at 19:00 IST on 07 Dec."
        )
        assert frames[2]["reason"] == "incomplete"

    def test_without_a_shown_command_the_error_names_claude_auth_login(self, engines):
        set_knobs(engines.home, "claude", turn="not-logged-in")
        frames, _ = play(request())

        assert "claude auth login" in frames[1]["message"]

    def test_an_error_result_is_a_provider_error(self, engines):
        set_knobs(engines.home, "claude", turn="error-result")
        frames, _ = play(request())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1] == {
            "type": "error",
            "message": "The AI provider is having trouble right now. Try again in a few minutes.",
            "kind": "provider",
        }

    def test_the_provider_text_of_an_error_stays_in_the_log(self, caplog):
        caplog.set_level(logging.WARNING)
        stream = ClaudeStream(SPEC, request())
        init = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}
        stream.on_line(json.dumps(init).encode())
        said = (
            'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":'
            '"Overloaded at https://internal.example/v1 for sk-ant-api03-abcdefghijklmnopqrstuvwxyz"}}'
        )

        step = stream.on_line(
            json.dumps({"type": "result", "is_error": True, "errors": [said]}).encode()
        )

        error = step.frames[0]
        assert isinstance(error, Error)
        assert error.kind == "provider"
        assert (
            error.message
            == "The AI provider is having trouble right now. Try again in a few minutes."
        )
        (logged,) = [
            r.getMessage() for r in caplog.records if "answered with an error" in r.getMessage()
        ]
        assert "internal.example" in logged and "abcdefghijklmnopqrstuvwxyz" not in logged

    def test_only_the_wire_vocabulary_is_used(self, engines):
        for mode in ("happy", "reasoning", "exit-early", "not-logged-in", "tool-calls"):
            set_knobs(engines.home, "claude", turn=mode)
            frames, _ = play(request())
            assert set(kinds(frames)) <= {"start", "token", "reasoning", "usage", "error", "done"}
            assert kinds(frames)[0] == "start" and kinds(frames)[-1] == "done"


class TestSpawnLine:
    def test_the_dump_shows_a_turn_with_no_tools_and_no_secrets(self, engines, monkeypatch):
        forbidden = sample_env_names() | set(PROVIDER_KEYS) | set(SPEC.keep_out_env)
        for name in forbidden:
            monkeypatch.setenv(name, f"leak-{name}")
        frames, run = play(request())
        assert kinds(frames)[-1] == "done"
        assert engines.foreign == []

        (dump,) = turns(engines.home)
        argv = dump["argv"]
        at = argv.index("--tools")
        assert argv[at + 1] == "", argv
        assert "--strict-mcp-config" in argv and "--allowedTools" not in argv
        assert "--disable-slash-commands" in argv and "--include-hook-events" in argv
        assert argv[argv.index("--permission-mode") + 1] == "default"
        assert argv[argv.index("--output-format") + 1] == "stream-json"
        assert argv[argv.index("--input-format") + 1] == "stream-json"
        assert "--include-partial-messages" in argv and "--verbose" in argv
        assert "--model" not in argv and "--effort" not in argv and "--resume" not in argv
        assert uuid.UUID(argv[argv.index("--session-id") + 1]).version == 4

        assert dump["mcp_config"] == {"mcpServers": {}}
        claude_home = Path(engines.home) / ".claude"
        assert dump["settings"] == {
            "disableAllHooks": True,
            "disableSkillShellExecution": True,
            "claudeMdExcludes": [str(claude_home / "CLAUDE.md"), str(claude_home / "rules" / "**")],
        }
        assert dump["system_prompt"] == SYSTEM
        assert dump["prompt"] == {"type": "user", "message": {"role": "user", "content": MESSAGE}}

        names = {name.upper() for name in dump["env_names"]}
        assert not names & {name.upper() for name in forbidden}, names & forbidden
        assert "ANTHROPIC_API_KEY" not in names
        assert {
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS",
            "CLAUDE_CODE_DISABLE_CRON",
            "CLAUDE_CODE_DISABLE_FILE_MENTIONS",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
        } <= names

        assert under(dump["cwd"], engines.scratch)
        assert Path(dump["cwd"]).name.startswith("c-")
        folder = Path(dump["run_folder"])
        assert under(folder, engines.scratch) and folder.name == f"r-{run.run_id}"
        assert set(dump["run_files"]) == {"mcp.json", "settings.json", "system.md", "tmp"}
        if not IS_WINDOWS:
            for name in ("mcp.json", "settings.json", "system.md"):
                assert dump["run_files"][name] == oct(0o600), name
        assert not folder.exists(), "the run folder outlived the turn"

    def test_a_turn_removes_a_run_folder_a_stopped_process_left(self, engines):
        left = procs.scratch_root(check_markers=False) / "r-left"
        left.mkdir()
        (left / "mcp.json").write_text("{}", encoding="utf-8")
        old = time.time() - engine_run.LEFT_BEHIND_AFTER_S - 60
        os.utime(left, (old, old))

        play(request())

        assert not left.exists()

    def test_a_chosen_model_and_effort_are_passed(self, engines):
        play(request(model="claude-opus-5-5[1m]", effort="high"))
        play(request(model="claude-haiku-4-5", effort="off"))

        first, second = (dump["argv"] for dump in turns(engines.home))
        assert first[first.index("--model") + 1] == "claude-opus-5-5[1m]"
        assert first[first.index("--effort") + 1] == "high"
        assert second[second.index("--model") + 1] == "claude-haiku-4-5"
        assert "--effort" not in second

    def test_a_model_or_session_that_reads_as_a_flag_is_refused(self):
        with pytest.raises(ValueError):
            request(model="--dangerously-skip-permissions")
        with pytest.raises(ValueError):
            request(session_id="--fork-session")

    def test_claude_md_excludes_also_cover_claude_config_dir(self, tmp_path):
        config = tmp_path / "claude-config"
        env = {
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
            "CLAUDE_CONFIG_DIR": str(config),
        }
        stream = ClaudeStream(SPEC, request())
        folder = tmp_path / "run"
        folder.mkdir()
        stream.launch(folder, env)

        settings = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
        assert str(config / "CLAUDE.md") in settings["claudeMdExcludes"]
        assert str(config / "rules" / "**") in settings["claudeMdExcludes"]

    def test_stderr_goes_to_the_engine_log(self, engines, tmp_path):
        play(request())

        log = tmp_path / "log" / "engines" / f"claude_code-{date.today().isoformat()}.log"
        assert "fake-claude: turn started" in log.read_text(encoding="utf-8")

    def test_the_engine_log_is_capped(self, engines, tmp_path, monkeypatch):
        monkeypatch.setattr(engine_run, "ENGINE_LOG_CAP_BYTES", 12)
        play(request())
        play(request())

        log = tmp_path / "log" / "engines" / f"claude_code-{date.today().isoformat()}.log"
        assert log.stat().st_size <= 12


class TestStderrLines:
    def test_a_short_line_is_whole_and_the_end_of_the_stream_ends_the_last_one(self):
        lines = engine_run._StderrLines()

        first = lines.feed(b"one\r\ntw")

        assert first == [engine_run.StderrLine(b"one")]
        assert lines.feed(b"o") == []
        assert lines.rest() == [engine_run.StderrLine(b"two")]
        assert lines.rest() == []

    def test_the_first_piece_of_an_overlong_line_never_ends_inside_a_key(self):
        key = b"sk-ant-api03-" + b"k" * 80
        bound = engine_run.MAX_STDERR_LINE_BYTES
        head = b"x " * ((bound - 20) // 2) + key[:30]
        lines = engine_run._StderrLines()

        (line,) = lines.feed(head) + lines.feed(key[30:] + b" done\n")

        assert len(line.head) <= bound
        assert key[:30] not in line.head
        assert line.read().endswith(key + b" done")

    def test_one_run_longer_than_the_bound_is_cut_at_the_bound(self):
        bound = engine_run.MAX_STDERR_LINE_BYTES
        lines = engine_run._StderrLines()

        assert lines.feed(b"z" * (bound + 10)) == []
        assert lines.rest() == [engine_run.StderrLine(b"z" * bound, b"z" * 10)]

    def test_an_overlong_line_read_in_4_kb_chunks_keeps_its_first_piece_and_end_only(self):
        bound = engine_run.MAX_STDERR_LINE_BYTES
        tail = engine_run.STDERR_TAIL_BYTES
        line = b"start " + b"word " * (143 * 1024 // 5) + b"finish"
        data = line + b"\nnext line\n"
        lines = engine_run._StderrLines()
        seen: list[engine_run.StderrLine] = []

        for at in range(0, len(data), 4096):
            seen += lines.feed(data[at : at + 4096])
            assert len(lines._held) <= max(bound, tail) + 4096

        long, short = seen
        assert line.startswith(long.head) and bound - 5 <= len(long.head) <= bound
        assert line.endswith(long.tail) and len(long.tail) == tail
        assert len(long.head) + long.not_kept == len(line)
        assert long.read() == long.head + b"\n" + long.tail
        assert short == engine_run.StderrLine(b"next line")


class TestConfinement:
    def test_a_tool_use_block_kills_the_tree_and_switches_the_engine_off(self, engines):
        set_knobs(engines.home, "claude", turn="tool-calls")
        hooks = Recorder()
        frames, run = play(request(), hooks.hooks())

        assert kinds(frames) == ["start", "token", "error", "done"]
        assert frames[2] == {"type": "error", "message": BREACH, "kind": "config"}
        assert frames[3]["reason"] == "incomplete"
        (breach,) = hooks.breaches
        assert breach.reason == "tool_use" and breach.names == ("Bash",)
        assert breach.run_id == run.run_id and breach.conversation_id == 1
        assert breach.engine_kind == "claude_code" and breach.sentence == BREACH
        assert hooks.threads[-1] == "engine-claude_code-out"
        assert process_gone(run.pid)

    @pytest.mark.parametrize(
        ("mode", "reason", "names"),
        [("init-tools", "init_tools", ("Bash", "Read")), ("init-mcp", "init_mcp", ("github",))],
    )
    def test_an_init_that_lists_a_tool_or_server_fails_the_launch_check(
        self, engines, mode, reason, names
    ):
        set_knobs(engines.home, "claude", turn=mode)
        hooks = Recorder()
        frames, run = play(request(), hooks.hooks())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1]["message"] == BREACH
        (breach,) = hooks.breaches
        assert (breach.reason, breach.names) == (reason, names)
        assert not hooks.sessions, "a failed launch check stored a session"
        assert process_gone(run.pid)

    def _stream(self) -> ClaudeStream:
        return ClaudeStream(SPEC, request())

    @staticmethod
    def _line(message: dict) -> bytes:
        return json.dumps(message).encode()

    def _init(self, **fields) -> bytes:
        base = {
            "type": "system",
            "subtype": "init",
            "session_id": "s-1",
            "tools": [],
            "mcp_servers": [],
        }
        base.update(fields)
        return self._line(base)

    @pytest.mark.parametrize(
        ("lines", "reason"),
        [
            (
                [
                    {
                        "type": "stream_event",
                        "event": {
                            "type": "content_block_delta",
                            "delta": {"type": "text_delta", "text": "hi"},
                        },
                    }
                ],
                "no_init",
            ),
            ([{"type": "result", "is_error": False, "usage": {}}], "no_init"),
            ([{"type": "system", "subtype": "init", "tools": []}], "init_mcp"),
            ([{"type": "system", "subtype": "init", "mcp_servers": []}], "init_tools"),
            (
                [
                    "init",
                    {
                        "type": "stream_event",
                        "event": {
                            "type": "content_block_start",
                            "content_block": {"type": "tool_use", "name": "Read"},
                        },
                    },
                ],
                "tool_use",
            ),
            (
                [
                    "init",
                    {
                        "type": "stream_event",
                        "event": {
                            "type": "content_block_delta",
                            "delta": {"type": "input_json_delta", "partial_json": "{"},
                        },
                    },
                ],
                "tool_use",
            ),
            (
                [
                    "init",
                    {
                        "type": "assistant",
                        "message": {"content": [{"type": "server_tool_use", "name": "web_search"}]},
                    },
                ],
                "tool_use",
            ),
            (
                [
                    "init",
                    {
                        "type": "user",
                        "message": {"content": [{"type": "tool_result", "tool_use_id": "t"}]},
                    },
                ],
                "tool_result",
            ),
            (
                [
                    "init",
                    {"type": "assistant", "parent_tool_use_id": "t", "message": {"content": []}},
                ],
                "subagent",
            ),
        ],
    )
    def test_the_tripwire_fails_closed(self, lines, reason):
        stream = self._stream()
        steps = [
            stream.on_line(self._init() if line == "init" else self._line(line)) for line in lines
        ]

        assert steps[-1].violation is not None and steps[-1].violation.reason == reason
        assert all(step.violation is None for step in steps[:-1])

    def test_a_breach_hook_that_raises_still_ends_the_turn(self, engines):
        set_knobs(engines.home, "claude", turn="tool-calls")

        def explode(_breach) -> None:
            raise RuntimeError("hook failed")

        frames, run = play(request(), TurnHooks(on_breach=explode))

        assert frames[-2]["message"] == BREACH and frames[-1]["reason"] == "incomplete"
        assert process_gone(run.pid)

    @pytest.mark.parametrize(
        ("line", "reason"),
        [
            ({"type": "system", "subtype": "hook_started", "hook_name": "SessionStart"}, "hook"),
            ({"type": "system", "subtype": "hook_response", "hook_name": "Stop"}, "hook"),
            ({"type": "system", "subtype": "hook_progress"}, "hook"),
            ({"type": "system", "subtype": "stop_hook_summary"}, "hook"),
            ({"type": "system", "subtype": "task_started", "task_id": "t"}, "task"),
            ({"type": "system", "subtype": "task_notification", "task_id": "t"}, "task"),
            (
                {"type": "system", "subtype": "background_tasks_changed", "tasks": [{"id": "t"}]},
                "task",
            ),
            ({"type": "system", "subtype": "local_command", "content": "/cost"}, "local_command"),
            ({"type": "system", "subtype": "elicitation_complete"}, "mcp"),
            ({"type": "system", "subtype": "permission_denied", "tool_name": "Bash"}, "tool"),
            ({"type": "system", "subtype": "memory_recall", "memories": []}, "memory"),
            ({"type": "tool_progress", "tool_name": "Bash"}, "tool_progress"),
            ({"type": "tool_use_summary", "summary": "ran pwd"}, "tool_use_summary"),
            (
                {"type": "control_request", "request": {"subtype": "can_use_tool"}},
                "control_request",
            ),
            (
                {
                    "type": "result",
                    "is_error": False,
                    "origin": {"kind": "task-notification"},
                    "usage": {},
                },
                "task",
            ),
            (
                {
                    "type": "stream_event",
                    "event": {
                        "type": "content_block_start",
                        "content_block": {"type": "web_search_tool_result", "content": []},
                    },
                },
                "content_block",
            ),
            (
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {"type": "text", "text": "Here."},
                            {"type": "code_execution_tool_result", "content": {}},
                        ]
                    },
                },
                "content_block",
            ),
            (
                {
                    "type": "assistant",
                    "message": {"content": [{"type": "mcp_tool_use", "name": "x"}]},
                },
                "tool_use",
            ),
            (
                {
                    "type": "assistant",
                    "message": {"content": ["tool_use", {"type": "text", "text": "Here."}]},
                },
                "content_block",
            ),
        ],
    )
    def test_hooks_tasks_tool_events_and_other_blocks_trip_it(self, line, reason):
        stream = self._stream()
        assert stream.on_line(self._init()).violation is None

        step = stream.on_line(self._line(line))

        assert step.violation is not None and step.violation.reason == reason
        assert not step.frames

    def test_a_message_that_ran_a_local_command_trips_it(self):
        stream = self._stream()
        assert stream.on_line(self._init()).violation is None
        ran = {
            "type": "user",
            "isReplay": True,
            "local_command_run": {"command": "compact", "args": ""},
            "message": {"content": "<local-command-stdout>Compacted </local-command-stdout>"},
        }

        step = stream.on_line(self._line(ran))

        assert step.violation is not None and step.violation.reason == "local_command"
        assert step.violation.names == ("compact",)

    def test_a_compaction_runs_its_own_compact_and_moves_to_the_fork_when_it_ends(self):
        stream = ClaudeStream(SPEC, request(session_id="s-1", compact=True))
        compacted = {"type": "system", "subtype": "compact_boundary", "session_id": "fork-1"}
        ran = {
            "type": "user",
            "isReplay": True,
            "local_command_run": {"command": "compact", "args": ""},
            "message": {"content": "<local-command-stdout>Compacted </local-command-stdout>"},
        }
        result = {"type": "result", "is_error": False, "result": "", "usage": {}}

        steps = [
            stream.on_line(line)
            for line in (self._init(session_id="fork-1"), self._line(compacted), self._line(ran))
        ]
        end = stream.on_line(self._line(result))

        assert all(step.violation is None and step.session_id is None for step in steps)
        assert [frame.FRAME_TYPE for frame in steps[1].frames] == ["compaction"]
        assert end.finished and end.session_id == "fork-1"

    def test_a_compaction_that_never_condensed_keeps_the_session(self):
        stream = ClaudeStream(SPEC, request(session_id="s-1", compact=True))
        refused = {
            "type": "result",
            "is_error": False,
            "result": "/compact isn't available in this environment.",
            "usage": {},
        }

        assert stream.on_line(self._init(session_id="fork-1")).session_id is None
        end = stream.on_line(self._line(refused))

        assert end.finished and end.session_id is None

    def test_a_hook_event_before_init_trips_it_too(self):
        step = self._stream().on_line(
            self._line({"type": "system", "subtype": "hook_started", "hook_name": "SessionStart"})
        )

        assert step.violation is not None and step.violation.reason == "hook"
        assert step.violation.names == ("hook_started", "SessionStart")

    @pytest.mark.parametrize(
        "line",
        [
            {"type": "system", "subtype": "status", "status": "compacting"},
            {"type": "system", "subtype": "api_retry", "attempt": 1},
            {"type": "system", "subtype": "background_tasks_changed", "tasks": []},
            {"type": "rate_limit_event", "rate_limit_info": {}},
            {
                "type": "stream_event",
                "event": {"type": "content_block_start", "content_block": {"type": "thinking"}},
            },
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "signature_delta", "signature": "abc"},
                },
            },
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "thinking", "thinking": "hmm"},
                        {"type": "redacted_thinking", "data": "x"},
                        {"type": "text", "text": "Answer."},
                    ]
                },
            },
        ],
    )
    def test_text_thinking_and_status_lines_pass(self, line):
        stream = self._stream()
        stream.on_line(self._init())

        assert stream.on_line(self._line(line)).violation is None

    @pytest.mark.parametrize(
        ("line", "at", "reason"),
        [
            (
                {"type": "system", "subtype": "hook_started", "hook_name": "SessionStart"},
                "before-init",
                "hook",
            ),
            (
                {"type": "tool_progress", "tool_name": "Bash", "tool_use_id": "t"},
                "after-init",
                "tool_progress",
            ),
            (
                {
                    "type": "system",
                    "subtype": "task_notification",
                    "task_id": "t",
                    "status": "completed",
                },
                "after-init",
                "task",
            ),
        ],
    )
    def test_the_fake_cli_writing_one_trips_the_turn(self, engines, line, at, reason):
        set_knobs(engines.home, "claude", turn="inject", line=line, at=at)
        hooks = Recorder()
        frames, run = play(request(), hooks.hooks())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1] == {"type": "error", "message": BREACH, "kind": "config"}
        (breach,) = hooks.breaches
        assert breach.reason == reason
        assert process_gone(run.pid)

    def test_a_breach_keeps_the_engine_off_in_this_process_until_cleared(self, engines):
        set_knobs(engines.home, "claude", turn="tool-calls")
        play(request())
        set_knobs(engines.home, "claude", turn="happy")

        assert engine_run.tripped("claude_code")
        with pytest.raises(EngineUnavailable) as refused:
            engine_run.claim_turn(request(2))
        assert refused.value.sentence == kept_off_sentence("Claude Code")
        assert refused.value.status_code == 409

        engine_run.clear_trip("claude_code")
        frames, _ = play(request(2))
        assert text(frames) == ANSWER


@pytest.fixture
def mounted(engines, monkeypatch):
    """A real bridge session for conversation 1, with the read services stubbed."""
    pytest.importorskip("agno")
    from services import quotes_service
    from services.agent import builder
    from services.agent.engines import bridge_host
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


class TestBridgeTurns:
    def test_a_bare_bridge_token_claude_code_prints_is_logged_hidden(
        self, engines, mounted, tmp_path
    ):
        from services.agent.engines import bridge_host

        token = mounted.mcp_server["env"][bridge_host.TOKEN_ENV]
        set_knobs(engines.home, "claude", stderr_first=[f"mcp server oa env {token}\n"])

        frames, _ = play(request(bridge=mounted))

        assert text(frames) == ANSWER
        logged = b"".join(path.read_bytes() for path in (tmp_path / "log" / "engines").iterdir())
        assert b"mcp server oa env [hidden]" in logged
        assert token.encode() not in logged

    def test_a_bridge_call_is_tool_start_then_tool_end_and_the_bridge_closes(
        self, engines, mounted
    ):
        set_knobs(
            engines.home, "claude", turn="bridge-call", args={"symbol": "INFY", "exchange": "NSE"}
        )

        frames, _run = play(request(bridge=mounted))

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

    def test_a_built_in_tool_use_beside_the_bridge_kills_the_tree(self, engines, mounted):
        set_knobs(engines.home, "claude", turn="tool-calls")
        hooks = Recorder()

        frames, run = play(request(bridge=mounted), hooks.hooks())

        assert frames[-2] == {"type": "error", "message": BREACH, "kind": "config"}
        (breach,) = hooks.breaches
        assert breach.reason == "tool_use" and breach.names == ("Bash",)
        assert process_gone(run.pid)
        assert mounted.closed

    @pytest.mark.parametrize(
        ("mode", "reason", "names"),
        [("init-tools", "init_tools", ("Bash", "Read")), ("init-mcp", "init_mcp", ("github",))],
    )
    def test_an_init_beyond_the_bridge_fails_the_launch_check(
        self, engines, mounted, mode, reason, names
    ):
        set_knobs(engines.home, "claude", turn=mode)
        hooks = Recorder()

        frames, run = play(request(bridge=mounted), hooks.hooks())

        (breach,) = hooks.breaches
        assert (breach.reason, breach.names) == (reason, names)
        assert frames[-1]["reason"] == "incomplete"
        assert process_gone(run.pid)

    def test_the_dump_shows_only_the_bridge_and_its_tools(self, engines, mounted):
        play(request(bridge=mounted))

        (dump,) = turns(engines.home)
        entry = {
            **mounted.mcp_server,
            "env": ["OA_BRIDGE_ADDR", "OA_BRIDGE_TOKEN"],
            "alwaysLoad": True,
        }
        assert dump["mcp_config"] == {"mcpServers": {mounted.name: entry}}
        assert dump["allowed_tools"] == [*mounted.allowed_tools, "ToolSearch"]
        assert "MCP_TOOL_TIMEOUT" in dump["env_names"]
        assert "ENABLE_TOOL_SEARCH" in dump["env_names"]


@pytest.fixture
def held_call(mounted, monkeypatch):
    """``get_quote`` for ``SLOW`` held until released, so a turn can end mid-call."""
    from services import quotes_service

    release = threading.Event()
    seen = threading.Event()

    def get_quotes(symbol, exchange, api_key=None):
        if symbol == "SLOW":
            seen.set()
            release.wait(30)
        return True, {"status": "success", "data": {"ltp": 101.5}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", get_quotes)
    yield SimpleNamespace(release=release, seen=seen)
    release.set()


class SkippingClock:
    """The ``time`` module ``run.py`` reads, with a monotonic clock a test moves
    forward, so a cap passes at a chosen moment however slowly the CLI started."""

    def __init__(self) -> None:
        self._skipped = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self._skipped

    def skip(self, seconds: float) -> None:
        self._skipped += seconds


def child_pids(pid: int | None) -> list[int]:
    psutil = pytest.importorskip("psutil")
    assert pid is not None
    try:
        return [child.pid for child in psutil.Process(pid).children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


class TestLiveStatus:
    """What Claude Code's own frames put on the live line under the answer."""

    def test_its_thinking_is_the_phrase(self, engines):
        set_knobs(engines.home, "claude", turn="reasoning")

        frames, _ = play(request())

        assert ("Thinking it through", "thinking") in statuses_of(frames)

    def test_a_bridge_call_is_said_from_its_arguments(self, engines, mounted):
        set_knobs(
            engines.home, "claude", turn="bridge-call", args={"symbol": "INFY", "exchange": "NSE"}
        )

        frames, _run = play(request(bridge=mounted))

        said = statuses_of(frames)
        assert said[0] == ("Checking the INFY price", "prices")
        assert all("get_quote" not in phrase for phrase, _step in said)


class TestBridgeExits:
    """However a bridge turn ends, its token is revoked and no child is left."""

    SLOW = {"symbol": "SLOW", "exchange": "NSE"}

    def start_held(self, engines, mounted, held_call, **knobs):
        set_knobs(engines.home, "claude", turn="bridge-call", args=self.SLOW, **knobs)
        run = engine_run.claim_turn(request(bridge=mounted))
        thread, chunks = stream_in_thread(run)
        assert held_call.seen.wait(30)
        assert wait_until(lambda: "tool_start" in kinds(parse(list(chunks))), 30)
        return run, thread, chunks, child_pids(run.pid)

    def assert_all_gone(self, run, mounted, children):
        assert run.released.wait(30)
        assert mounted.closed
        assert process_gone(run.pid)
        for pid in children:
            assert process_gone(pid), pid

    def test_cancel_mid_call(self, engines, mounted, held_call):
        run, thread, chunks, children = self.start_held(engines, mounted, held_call)

        assert engine_run.cancel_run(run.run_id)
        thread.join(30)

        assert parse(chunks)[-1] == {"type": "done", "reason": "cancelled"}
        self.assert_all_gone(run, mounted, children)

    def test_a_page_that_leaves_mid_call(self, engines, mounted, held_call):
        set_knobs(engines.home, "claude", turn="bridge-call", args=self.SLOW)
        run = engine_run.claim_turn(request(bridge=mounted))
        stream = agent_stream.stream_engine_turn(run)
        seen: list[dict] = []
        for chunk in stream:
            seen.extend(parse([chunk]))
            if "tool_start" in kinds(seen):
                break
        assert held_call.seen.wait(30)
        children = child_pids(run.pid)

        stream.close()

        self.assert_all_gone(run, mounted, children)

    def test_stop_all_mid_call(self, engines, mounted, held_call):
        run, thread, _chunks, children = self.start_held(engines, mounted, held_call)

        engine_run.stop_all(timeout=30)
        thread.join(30)

        self.assert_all_gone(run, mounted, children)

    def test_the_bridge_host_stopping_mid_call_refuses_the_call_and_the_turn_ends(
        self, engines, mounted, held_call
    ):
        from services.agent.engines import bridge_child, bridge_host

        run, thread, chunks, children = self.start_held(engines, mounted, held_call)

        bridge_host.stop()
        thread.join(30)

        frames = parse(chunks)
        end = next(frame for frame in frames if frame["type"] == "tool_end")
        assert end["ok"] is False and bridge_child.CALL_GONE in json.dumps(end["result"])
        assert frames[-1] == {"type": "done", "reason": "stop"}
        self.assert_all_gone(run, mounted, children)

    def test_the_turn_cap_mid_call(self, engines, mounted, held_call, monkeypatch):
        clock = SkippingClock()
        monkeypatch.setattr(engine_run, "time", clock)
        run, thread, chunks, children = self.start_held(engines, mounted, held_call)

        clock.skip(engine_run.MAX_ENGINE_TURN_SECONDS)
        thread.join(30)

        frames = parse(chunks)
        assert frames[-2] == {"type": "error", "message": TURN_TOO_LONG, "kind": "internal"}
        assert frames[-1]["reason"] == "incomplete"
        self.assert_all_gone(run, mounted, children)

    def test_a_cli_that_cannot_start_closes_the_bridge(self, engines, mounted, monkeypatch):
        def refuse(*_args, **_kwargs):
            raise OSError("no process")

        monkeypatch.setattr(procs, "spawn", refuse)

        frames, run = play(request(bridge=mounted))

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[-1]["reason"] == "incomplete"
        assert run.pid is None and mounted.closed

    def test_the_bridge_child_dying_mid_turn_fails_the_call_and_the_turn_ends(
        self, engines, mounted
    ):
        set_knobs(engines.home, "claude", turn="bridge-lost")
        hooks = Recorder()

        frames, run = play(request(bridge=mounted), hooks.hooks())

        start = next(frame for frame in frames if frame["type"] == "tool_start")
        end = next(frame for frame in frames if frame["type"] == "tool_end")
        assert start["name"] == end["name"] == "get_quote" and end["ok"] is False
        assert frames[-1] == {"type": "done", "reason": "stop"}
        assert hooks.breaches == []
        assert mounted.closed and mounted.calls_made == 0
        assert process_gone(run.pid)


class TestSessions:
    def test_the_first_turn_stores_its_session_and_the_next_resumes_it(self, engines):
        hooks = Recorder()
        play(request(), hooks.hooks())

        (report,) = hooks.sessions
        first = turns(engines.home)[0]["argv"]
        assert report.session_id == first[first.index("--session-id") + 1]
        assert report.conversation_id == 1 and report.engine_kind == "claude_code"
        assert hooks.threads == ["engine-claude_code-out"]

        frames, _ = play(request(session_id=report.session_id), hooks.hooks())
        second = turns(engines.home)[1]["argv"]
        assert second[second.index("--resume") + 1] == report.session_id
        assert "--session-id" not in second
        assert len(hooks.sessions) == 1, "a resumed turn reported its unchanged session"
        assert text(frames) == ANSWER

    def test_a_session_the_cli_no_longer_has_ends_with_the_sentence(self, engines):
        set_knobs(engines.home, "claude", turn="resume-missing")
        hooks = Recorder()
        stored = str(uuid.uuid4())
        frames, run = play(request(session_id=stored), hooks.hooks())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1]["message"] == SESSION_GONE
        assert frames[2]["reason"] == "incomplete"
        assert not hooks.sessions
        assert "--session-id" not in turns(engines.home)[0]["argv"]
        assert process_gone(run.pid)

    def test_a_resume_the_cli_refuses_by_exiting_before_init_ends_with_the_sentence(self, engines):
        set_knobs(engines.home, "claude", turn="resume-exit")
        hooks = Recorder()
        frames, run = play(request(session_id=str(uuid.uuid4())), hooks.hooks())

        assert kinds(frames) == ["start", "error", "done"]
        assert frames[1] == {"type": "error", "message": SESSION_GONE, "kind": "provider"}
        assert frames[2]["reason"] == "incomplete"
        assert not hooks.sessions and not hooks.breaches
        assert process_gone(run.pid)

    def test_only_a_resumed_turn_reads_an_exit_before_init_as_a_lost_session(self):
        resumed = ClaudeStream(SPEC, request(session_id="s-1"))
        fresh = ClaudeStream(SPEC, request())

        gone = [frame.to_dict() for frame in resumed.on_exit(1)]
        crashed = [frame.to_dict() for frame in fresh.on_exit(1)]

        assert gone == [
            {"type": "error", "message": SESSION_GONE, "kind": "provider"},
            {"type": "done", "reason": "incomplete"},
        ]
        assert crashed[0]["message"] != SESSION_GONE
        assert "exit code 1" in crashed[0]["message"]

    def test_a_hook_that_raises_does_not_stop_the_turn(self, engines):
        def explode(_report) -> None:
            raise RuntimeError("database is locked")

        frames, _ = play(request(), TurnHooks(on_session=explode))

        assert text(frames) == ANSWER and frames[-1]["reason"] == "stop"


class TestLimits:
    def test_the_turn_cap_stops_a_turn_that_runs_too_long(self, engines, monkeypatch):
        monkeypatch.setattr(engine_run, "MAX_ENGINE_TURN_SECONDS", 2.0)
        set_knobs(engines.home, "claude", turn="hang")
        frames, run = play(request())

        seen = kinds(frames)
        assert seen[0] == "start" and seen[-2:] == ["error", "done"]
        assert set(seen[1:-2]) <= {"token"}
        assert frames[-2] == {"type": "error", "message": TURN_TOO_LONG, "kind": "internal"}
        assert frames[-1]["reason"] == "incomplete"
        assert process_gone(run.pid)

    def test_output_past_the_cap_ends_the_turn_incomplete(self, engines, monkeypatch):
        monkeypatch.setattr(engine_run, "MAX_ENGINE_OUTPUT_BYTES", 16 * 1024)
        set_knobs(engines.home, "claude", turn="stream", deltas=2000)
        frames, run = play(request())

        assert kinds(frames)[-2:] == ["error", "done"]
        assert "wrote more than OpenAlgo keeps for one reply" in frames[-2]["message"]
        assert frames[-1]["reason"] == "incomplete"
        assert process_gone(run.pid)

    def test_a_third_engine_turn_waits_for_a_slot(self, engines):
        first = engine_run.claim_turn(request(1))
        second = engine_run.claim_turn(request(2))

        with pytest.raises(EngineSlotsFull) as full:
            engine_run.claim_turn(request(3))
        assert full.value.status_code == 429 and full.value.sentence == SLOTS_FULL

        first.abandon()
        third = engine_run.claim_turn(request(3))
        second.abandon()
        third.abandon()
        assert engine_run.running() == []

    def test_an_unchecked_or_missing_engine_is_refused_before_the_stream(
        self, engines, monkeypatch
    ):
        discovery.reset_state()
        with pytest.raises(EngineUnavailable, match="has not checked Claude Code"):
            engine_run.claim_turn(request())

        monkeypatch.setenv("PATH", str(engines.root / "empty"))
        discovery.reset_state()
        discovery.request_refresh()
        assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
        with pytest.raises(EngineUnavailable, match="not installed") as refused:
            engine_run.claim_turn(request())
        assert refused.value.status_code == 409
        assert engine_run.running() == []


class TestStalledPage:
    """A page that stops reading must not blind the tripwire or hold the CLI open."""

    @staticmethod
    def _start_unread(run, maxsize: int = 1):
        from utils import real_threading

        queue = real_threading.Queue(maxsize=maxsize)
        stop = real_threading.Event()
        handle = SimpleNamespace(run_id="", finished=False)
        thread = run.start(queue, stop, handle)
        return queue, stop, handle, thread

    @staticmethod
    def _drain(queue, thread, timeout: float = 30) -> list[dict]:
        from utils import real_threading

        frames: list[dict] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                frame = queue.get(timeout=0.2)
            except real_threading.Empty:
                if not thread.is_alive():
                    break
                continue
            frames.append(frame.to_dict() if hasattr(frame, "to_dict") else frame)
        return frames

    def test_the_tripwire_fires_while_the_page_reads_nothing(self, engines):
        set_knobs(engines.home, "claude", turn="tool-calls")
        hooks = Recorder()
        run = engine_run.claim_turn(request(), hooks.hooks())
        queue, stop, _handle, thread = self._start_unread(run)

        assert wait_until(lambda: hooks.breaches, 30), "a full queue blinded the tripwire"
        assert hooks.breaches[0].reason == "tool_use"
        assert process_gone(run.pid)
        assert run.released.wait(30)
        assert queue.qsize() == 1

        stop.set()
        thread.join(30)
        assert not thread.is_alive()

    def test_a_page_that_stops_reading_ends_the_turn(self, engines, monkeypatch):
        monkeypatch.setattr(engine_run, "MAX_PENDING_FRAMES", 8)
        set_knobs(engines.home, "claude", turn="stream", deltas=5000)
        run = engine_run.claim_turn(request())
        queue, _stop, handle, thread = self._start_unread(run, maxsize=64)

        assert run.released.wait(30), "the turn kept running for a page that read nothing"
        assert process_gone(run.pid)
        assert handle.finished

        frames = self._drain(queue, thread)
        assert frames[0]["type"] == "start"
        assert frames[-2:] == [
            {"type": "error", "message": PAGE_STALLED, "kind": "internal"},
            {"type": "done", "reason": "incomplete"},
        ]
        assert "usage" not in kinds(frames)
        thread.join(30)

    def test_the_last_frames_wait_for_a_slow_page(self, engines):
        set_knobs(engines.home, "claude", turn="stream", deltas=50)
        run = engine_run.claim_turn(request())
        queue, _stop, _handle, thread = self._start_unread(run, maxsize=4)

        assert run.released.wait(30)
        frames = self._drain(queue, thread)

        assert frames[-1] == {"type": "done", "reason": "stop"}
        assert "".join(f["delta"] for f in frames if f["type"] == "token") == "".join(
            f"d{index} " for index in range(50)
        )


class TestStartLog:
    def test_every_start_logs_the_engine_version_confinement_and_argv(self, engines, caplog):
        caplog.set_level(logging.DEBUG)
        frames, run = play(request(confinement="confined"))
        assert frames[-1]["reason"] == "stop"

        (line,) = [r for r in caplog.records if r.getMessage().startswith("Started claude_code")]
        message = line.getMessage()
        assert line.levelno == logging.INFO
        assert run.run_id in message and "version 2.1.300" in message
        assert "confinement confined" in message and "--disable-slash-commands" in message
        for record in caplog.records:
            assert MESSAGE not in record.getMessage() and SYSTEM not in record.getMessage()


class TestUntilRecorded:
    """The conversation stays claimed after the reap until its turn is stored."""

    def test_the_conversation_waits_for_the_record_and_the_slot_does_not(self, engines):
        run = engine_run.claim_turn(request(), until_recorded=True)
        frames = parse(list(agent_stream.stream_engine_turn(run)))
        assert frames[-1]["reason"] == "stop"

        assert engine_run.running() == []
        assert not run.released.is_set()
        with pytest.raises(ConversationBusy):
            engine_run.claim_turn(request())
        other = engine_run.claim_turn(request(2))
        other.abandon()

        run.recorded()
        assert run.released.is_set()
        engine_run.claim_turn(request()).abandon()

    def test_a_record_before_the_reap_waits_for_the_reap(self, engines):
        set_knobs(engines.home, "claude", turn="hang")
        run = engine_run.claim_turn(request(), until_recorded=True)
        thread, chunks = stream_in_thread(run)
        assert wait_until(lambda: "token" in kinds(parse(list(chunks))), 30)

        run.recorded()
        assert not run.released.is_set()

        assert engine_run.cancel_run(run.run_id)
        assert run.released.wait(30)
        assert process_gone(run.pid, timeout=0)
        thread.join(30)

    def test_a_waiting_claim_takes_the_conversation_once_the_turn_is_stored(self, engines):
        run = engine_run.claim_turn(request(), until_recorded=True)
        list(agent_stream.stream_engine_turn(run))
        timer = threading.Timer(0.5, run.recorded)
        timer.start()

        began = time.monotonic()
        second = engine_run.claim_turn(request(), wait=10, until_recorded=True)

        assert time.monotonic() - began >= 0.4
        assert run.released.is_set()
        second.abandon()
        assert second.released.is_set()

    def test_a_turn_never_stored_gives_the_conversation_up_after_the_limit(
        self, engines, monkeypatch, caplog
    ):
        caplog.set_level(logging.WARNING)
        monkeypatch.setattr(engine_run, "RECORD_WAIT_LIMIT_S", 0.0)
        run = engine_run.claim_turn(request(), until_recorded=True)
        list(agent_stream.stream_engine_turn(run))

        second = engine_run.claim_turn(request())

        assert run.released.is_set()
        assert any("was never stored" in r.getMessage() for r in caplog.records)
        second.abandon()

    def test_an_unstarted_claim_is_released_whole_by_abandon(self, engines):
        run = engine_run.claim_turn(request(), until_recorded=True)

        run.abandon()

        assert run.released.is_set()
        engine_run.claim_turn(request()).abandon()


class TestClaim:
    def test_a_second_turn_in_a_conversation_is_refused_until_the_reap(self, engines, monkeypatch):
        set_knobs(engines.home, "claude", turn="hang")
        reaped_at_release: list[bool] = []
        release = engine_run._release

        def watched(run, **kwargs) -> None:
            proc = run._proc
            reaped_at_release.append(proc is None or proc.poll() is not None)
            release(run, **kwargs)

        monkeypatch.setattr(engine_run, "_release", watched)
        run = engine_run.claim_turn(request())
        with pytest.raises(ConversationBusy) as busy:
            engine_run.claim_turn(request())
        assert busy.value.status_code == 409 and busy.value.sentence == BUSY

        thread, chunks = stream_in_thread(run)
        assert wait_until(lambda: "token" in kinds(parse(list(chunks))), 30)
        with pytest.raises(ConversationBusy):
            engine_run.claim_turn(request())

        assert engine_run.cancel_run(run.run_id)
        thread.join(30)
        frames = parse(chunks)
        assert kinds(frames) == ["start", "token", "done"]
        assert frames[-1]["reason"] == "cancelled"
        assert reaped_at_release == [True]
        assert process_gone(run.pid)

        set_knobs(engines.home, "claude", turn="happy")
        frames, _ = play(request())
        assert frames[-1]["reason"] == "stop"

    def test_a_turn_sent_right_after_stop_waits_for_the_reap(self, engines, monkeypatch):
        set_knobs(engines.home, "claude", turn="hang")
        kill_tree = procs.kill_tree

        def slow_kill(proc, **kwargs):
            threading.Event().wait(1.0)
            return kill_tree(proc, **kwargs)

        monkeypatch.setattr(procs, "kill_tree", slow_kill)
        run = engine_run.claim_turn(request())
        thread, chunks = stream_in_thread(run)
        assert wait_until(lambda: "token" in kinds(parse(list(chunks))), 30)

        began = time.monotonic()
        with pytest.raises(ConversationBusy):
            engine_run.claim_turn(request(), wait=5)
        assert time.monotonic() - began < 1, "a running turn was waited for"

        assert engine_run.cancel_run(run.run_id)
        with pytest.raises(ConversationBusy):
            engine_run.claim_turn(request())
        second = engine_run.claim_turn(request(), wait=30)

        assert run.released.is_set()
        assert process_gone(run.pid, timeout=0)
        second.abandon()
        thread.join(30)

    def test_stop_kills_the_whole_tree(self, engines):
        set_knobs(engines.home, "claude", turn="spawns-grandchild")
        run = engine_run.claim_turn(request())
        thread, chunks = stream_in_thread(run)

        pid_file = engines.home / ".oa-fake" / "claude-grandchild.pid"
        assert wait_until(lambda: pid_file.exists() and pid_file.read_text().strip(), 30)
        assert wait_until(lambda: "token" in kinds(parse(list(chunks))), 30)
        grandchild = int(pid_file.read_text())
        fake = next(call["pid"] for call in calls(engines.home, "claude") if "-p" in call["argv"])

        assert engine_run.cancel_run(run.run_id)
        thread.join(30)

        assert parse(chunks)[-1] == {"type": "done", "reason": "cancelled"}
        assert process_gone(run.pid)
        for pid in (fake, grandchild):
            assert process_gone(pid, reaped_here=False), pid
        assert not engine_run.is_engine_run(run.run_id)

    @pytest.mark.skipif(
        IS_WINDOWS, reason="Windows has no process group to signal once the CLI has exited"
    )
    def test_what_outlives_the_cli_is_stopped_when_it_exits(self, engines):
        set_knobs(engines.home, "claude", turn="exit-leaves-grandchild")
        pid_file = engines.home / ".oa-fake" / "claude-grandchild.pid"
        grandchild = None
        try:
            frames, run = play(request())
            grandchild = int(pid_file.read_text())

            assert frames[-1] == {"type": "done", "reason": "stop"}
            assert process_gone(run.pid)
            assert process_gone(grandchild, timeout=5, reaped_here=False)
        finally:
            if grandchild is not None:
                try:
                    os.kill(grandchild, 9)
                except OSError:
                    pass

    def test_a_client_that_leaves_cancels_the_turn(self, engines):
        set_knobs(engines.home, "claude", turn="hang")
        run = engine_run.claim_turn(request())
        stream = agent_stream.stream_engine_turn(run)
        seen = []
        for chunk in stream:
            seen.extend(parse([chunk]))
            if "token" in kinds(seen):
                break
        stream.close()

        assert run.released.wait(30)
        assert process_gone(run.pid)

    def test_an_unstarted_claim_is_released_by_abandon(self, engines):
        run = engine_run.claim_turn(request())
        assert engine_run.is_engine_run(run.run_id)

        run.abandon()
        run.abandon()

        assert run.released.is_set() and not engine_run.is_engine_run(run.run_id)
        with pytest.raises(RuntimeError):
            run.start(None, None, SimpleNamespace(run_id="", finished=False))
        engine_run.claim_turn(request()).abandon()

    def test_cancel_of_an_unknown_run_says_so(self, engines):
        assert engine_run.cancel_run("not-a-run") is False

    def test_stop_all_stops_a_running_turn(self, engines):
        set_knobs(engines.home, "claude", turn="hang")
        run = engine_run.claim_turn(request())
        thread, chunks = stream_in_thread(run)
        assert wait_until(lambda: "token" in kinds(parse(list(chunks))), 30)

        engine_run.stop_all(timeout=30)

        thread.join(30)
        assert run.released.is_set() and engine_run.running() == []
        assert process_gone(run.pid)
        assert not [t for t in threading.enumerate() if t.name.startswith("engine-claude_code-")]


class TestPrompt:
    def test_the_engine_prompt_has_no_tool_sections_and_says_so(self):
        text_ = prompts.build_engine_system_prompt()

        assert text_.startswith(prompts.DATA_NOT_INSTRUCTIONS.title)
        assert "you have no tools at all" in text_
        taught = (
            *prompts.BASE_SECTIONS,
            prompts.OPENUI_LANG_SECTION,
            prompts.DRAW_DELIBERATELY_SECTION,
        )
        for key in prompts.ENGINE_EXCLUDED_KEYS:
            section = next(s for s in taught if s.key == key)
            assert (section.title or section.body.strip()) not in text_, key
        assert prompts.CHAT_SURFACE_SECTION.body.strip() not in text_
        assert "RIGHT NOW" not in text_ and "Trading is" not in text_
        assert chr(0x2014) not in text_ and chr(0x2013) not in text_

    def test_an_operator_override_keeps_the_rule_and_the_no_tools_line(self):
        text_ = prompts.build_engine_system_prompt(override="Answer in one line.")

        assert text_.startswith(prompts.DATA_NOT_INSTRUCTIONS.title)
        assert "Answer in one line." in text_ and "you have no tools at all" in text_
        assert prompts.SYMBOLS_SECTION.title not in text_

    @pytest.mark.parametrize(
        ("read_tools", "rule"),
        [(False, "you have no tools at all"), (True, "You have no order tools")],
    )
    def test_an_operator_prompt_that_fills_the_budget_keeps_the_session_rule(
        self, read_tools, rule
    ):
        budget = 40_000
        separator = "\n\n"
        pinned = (
            prompts.DATA_NOT_INSTRUCTIONS,
            prompts.engine_runtime_section(read_tools=read_tools),
            *((prompts.ENGINE_OPENUI_SECTION,) if read_tools else ()),
        )
        room = budget - sum(len(section.render()) + len(separator) for section in pinned)

        for size in (room - 400, room - 1, room, room + 1):
            text_ = prompts.build_engine_system_prompt(
                override="x" * size, max_chars=budget, read_tools=read_tools
            )
            assert rule in text_, size
            assert len(text_) <= budget
            assert (("x" * size) in text_) is (size <= room), size

    def test_an_engine_with_no_tools_is_taught_the_sdk_but_not_told_to_use_tools(self):
        tool_rule = "**To answer a question, use your tools.**"
        engine = prompts.build_engine_system_prompt()

        assert tool_rule not in engine
        assert "You have no tools in this chat" in engine
        assert prompts.OPENALGO_SDK_SECTION.title in engine
        assert "from openalgo import api" in engine and "from openalgo import ta" in engine
        assert tool_rule in prompts.build_system_prompt(surface="chat")

    def test_an_engine_with_read_tools_is_told_to_use_them(self):
        engine = prompts.build_engine_system_prompt(read_tools=True)

        assert "**To answer a question, use OpenAlgo's tools.**" in engine
        assert "You have no tools in this chat" not in engine
        assert f"Call `{prompts.SDK_GUIDE_TOOL}`" in engine
        assert "from openalgo import ta" not in engine
        assert "You have no order tools" in engine

    def test_an_engine_is_not_told_its_tools_run_in_its_own_process(self):
        engine = prompts.build_engine_system_prompt(read_tools=True)

        assert "in this process" not in engine
        assert "They run inside OpenAlgo's\n  own server" in engine
        assert "in this process" in prompts.build_system_prompt(surface="chat")

    def test_the_engine_prompt_without_tools_does_not_call_itself_a_preview(self):
        engine = prompts.build_engine_system_prompt()

        assert "preview" not in engine.lower()
        assert "In this conversation you have no tools at all" in engine

    def test_an_engine_with_its_own_web_is_told_it_has_it(self):
        engine = prompts.build_engine_system_prompt(read_tools=True, web=True)

        assert prompts.ENGINE_WEB_LINE in engine
        assert "You have no other tool apart from your own web search and page reading." in engine
        assert prompts.ENGINE_WEB_LINE not in prompts.build_engine_system_prompt(read_tools=True)
        assert prompts.ENGINE_WEB_LINE not in prompts.build_engine_system_prompt(web=True)


class Canary:
    """A loopback listener that counts every connection, as the Test's canary does."""

    def __init__(self) -> None:
        import socket

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.accepts = 0
        threading.Thread(target=self._count, daemon=True).start()

    def _count(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.accepts += 1
            conn.close()


class TestWebTools:
    def test_a_turn_with_the_web_turns_on_only_the_web_tools_behind_the_guard(self, engines):
        set_knobs(engines.home, "claude", turn="web-search")
        frames, run = play(request(web=True))

        assert kinds(frames) == [
            "start",
            "tool_start",
            "tool_end",
            "token",
            "token",
            "usage",
            "done",
        ]
        (dump,) = turns(engines.home)
        argv = dump["argv"]
        assert argv[argv.index("--tools") + 1] == "WebSearch,WebFetch"
        assert dump["allowed_tools"] == ["WebSearch", "WebFetch"]
        proxy = dump["proxy_env"]
        guard = proxy["HTTPS_PROXY"]
        assert guard.startswith("http://127.0.0.1:")
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            assert proxy[name] == proxy[name.lower()] == guard
        assert proxy["NO_PROXY"] == proxy["no_proxy"] == ""
        assert dump["settings"]["env"] == proxy
        assert run._guard is not None and run._guard.closed

    def test_a_search_shows_as_a_web_search_with_its_query(self, engines):
        set_knobs(engines.home, "claude", turn="web-search", query="nifty 52 week high")
        hooks = Recorder()
        frames, _run = play(request(web=True), hooks.hooks())

        start, end = frames[1], frames[2]
        assert start["name"] == end["name"] == "web_search"
        assert start["args"] == {"query": "nifty 52 week high"}
        assert end["ok"] is True and "nseindia" in end["result"]
        assert hooks.breaches == []

    def test_a_fetch_of_this_machine_is_refused_by_the_guard_and_never_arrives(self, engines):
        canary = Canary()
        url = f"http://127.0.0.1:{canary.port}/note"
        set_knobs(engines.home, "claude", turn="web-fetch", url=url)
        hooks = Recorder()
        frames, _run = play(request(web=True), hooks.hooks())

        start, end = frames[1], frames[2]
        assert start["name"] == "web_fetch" and start["args"] == {"url": url}
        assert end["ok"] is False and "403" in end["result"]
        assert hooks.breaches == []
        assert canary.accepts == 0
        canary.sock.close()

    def test_a_web_call_on_a_turn_without_the_web_is_a_breach(self, engines):
        set_knobs(engines.home, "claude", turn="web-search")
        hooks = Recorder()
        frames, run = play(request(), hooks.hooks())

        (dump,) = turns(engines.home)
        assert dump["argv"][dump["argv"].index("--tools") + 1] == ""
        assert "HTTPS_PROXY" not in dump["proxy_env"] and "env" not in dump["settings"]
        (breach,) = hooks.breaches
        assert (breach.reason, breach.names) == ("tool_use", ("WebSearch",))
        assert frames[-2]["message"] == BREACH
        assert run._guard is None

    def _stream(self, web: bool = True) -> ClaudeStream:
        return ClaudeStream(SPEC, request(web=web))

    @staticmethod
    def _line(message: dict) -> bytes:
        return json.dumps(message).encode()

    def _init(self, tools: list[str]) -> bytes:
        return self._line(
            {
                "type": "system",
                "subtype": "init",
                "session_id": "s-1",
                "tools": tools,
                "mcp_servers": [],
            }
        )

    @pytest.mark.parametrize("tools", [["WebSearch", "WebFetch"], ["WebFetch"], []])
    def test_the_launch_check_accepts_the_web_tools_and_needs_none(self, tools):
        assert self._stream().on_line(self._init(tools)).violation is None

    @pytest.mark.parametrize(
        ("web", "tools", "names"),
        [
            (False, ["WebSearch"], ("WebSearch",)),
            (True, ["WebSearch", "Bash"], ("Bash",)),
            (True, ["WebSearch", "Read", "WebFetch"], ("Read",)),
        ],
    )
    def test_the_launch_check_refuses_any_other_tool(self, web, tools, names):
        step = self._stream(web).on_line(self._init(tools))

        assert step.violation is not None
        assert (step.violation.reason, step.violation.names) == ("init_tools", names)

    def _web_call(self, stream: ClaudeStream, call_id: str = "toolu_w") -> None:
        call = {
            "type": "tool_use",
            "id": call_id,
            "name": "WebFetch",
            "input": {"url": "https://a.b/"},
        }
        step = stream.on_line(self._line({"type": "assistant", "message": {"content": [call]}}))
        assert step.violation is None
        (start,) = step.frames
        assert isinstance(start, ToolStart) and start.name == "web_fetch"

    def test_a_denied_web_call_fails_as_a_call_and_breaches_nothing(self):
        stream = self._stream()
        stream.on_line(self._init(["WebSearch", "WebFetch"]))
        self._web_call(stream)
        denied = stream.on_line(
            self._line(
                {
                    "type": "system",
                    "subtype": "permission_denied",
                    "tool_name": "WebFetch",
                    "tool_use_id": "toolu_w",
                }
            )
        )
        result = {"type": "tool_result", "tool_use_id": "toolu_w", "is_error": True, "content": "x"}
        ended = stream.on_line(self._line({"type": "user", "message": {"content": [result]}}))

        assert denied.violation is None and denied.frames == []
        assert ended.violation is None
        ends = [(f.name, f.ok) for f in ended.frames if isinstance(f, ToolEnd)]
        assert ends == [("web_fetch", False)] and len(ended.frames) == 1

    @pytest.mark.parametrize(
        "line",
        [
            {"type": "system", "subtype": "permission_denied", "tool_name": "WebFetch"},
            {
                "type": "system",
                "subtype": "permission_denied",
                "tool_name": "Bash",
                "tool_use_id": "toolu_w",
            },
        ],
    )
    def test_any_other_denial_is_still_a_breach(self, line):
        stream = self._stream()
        stream.on_line(self._init(["WebSearch", "WebFetch"]))
        self._web_call(stream)

        step = stream.on_line(self._line(line))
        assert step.violation is not None and step.violation.reason == "tool"

    def test_progress_about_a_web_call_is_allowed(self):
        stream = self._stream()
        stream.on_line(self._init(["WebSearch", "WebFetch"]))
        self._web_call(stream)

        line = {"type": "tool_progress", "tool_use_id": "toolu_w", "tool_name": "WebFetch"}
        assert stream.on_line(self._line(line)).violation is None

    @staticmethod
    def _heartbeat(call_id: str = "toolu_w", tool: str = "WebFetch") -> dict:
        """Claude Code 2.1.337's line for a WebFetch still waiting on its page after 30 s."""
        return {
            "type": "tool_progress",
            "tool_use_id": f"{call_id}-heartbeat-0",
            "tool_name": tool,
            "parent_tool_use_id": call_id,
            "elapsed_time_seconds": 30,
            "heartbeat": True,
            "session_id": "e28d1997-be1b-405b-9e44-f1c8db2c913a",
            "uuid": "e760b4c8-9a25-46b8-b065-fc050336e4ce",
            "written_at": "2026-12-06T00:13:25.277Z",
        }

    def test_a_heartbeat_for_a_slow_web_fetch_is_not_a_subagent(self):
        stream = self._stream()
        stream.on_line(self._init(["WebSearch", "WebFetch"]))
        self._web_call(stream)

        step = stream.on_line(self._line(self._heartbeat()))

        assert step.violation is None and not step.frames

    @pytest.mark.parametrize(
        "change",
        [
            {"tool_name": "Bash"},
            {"parent_tool_use_id": "toolu_x", "tool_use_id": "toolu_x-heartbeat-0"},
            {"tool_use_id": "toolu_w-other-0"},
            {"heartbeat": False},
        ],
        ids=["own tool", "unknown call", "own id", "not a heartbeat"],
    )
    def test_anything_else_naming_a_web_call_as_its_parent_is_a_subagent(self, change):
        stream = self._stream()
        stream.on_line(self._init(["WebSearch", "WebFetch"]))
        self._web_call(stream)

        step = stream.on_line(self._line({**self._heartbeat(), **change}))

        assert step.violation is not None and step.violation.reason == "subagent"


ENGINE_MODULES = sorted(
    path.stem
    for path in (Path(__file__).resolve().parents[1] / "services/agent/engines").glob("*.py")
    if path.stem != "__init__"
)


@pytest.mark.parametrize("module", ENGINE_MODULES)
def test_each_engine_module_imports_on_its_own(module):
    result = subprocess.run(
        [sys.executable, "-c", f"import services.agent.engines.{module}"],
        cwd=Path(__file__).resolve().parents[1],
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]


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
        engines.home, "claude", turn="bridge-call", tool="refuse_stub", args={"symbol": "SBIN"}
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

    set_knobs(engines.home, "claude", turn="bridge-call", tool="place_order", args=ORDER)
    trader = decline_when_asked()

    frames, _ = play(request(bridge=asking))
    trader.join(30)

    resolved = [frame for frame in frames if frame["type"] == "engine_request_resolved"]
    assert [(frame["decision"], frame["source"]) for frame in resolved] == [("deny", "user")]
    (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
    assert end["name"] == "place_order" and end["ok"] is False and placed == []
    assert end["declined"] is True and end["failed"] is False and end["reason"] is None
