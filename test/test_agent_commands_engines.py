"""Bots run commands on Claude Code and Codex, through the chat route and the offline fakes.

Each engine is saved as tested, switched on, and asked through
``POST /agent/api/chat/stream`` for the built-in bot, whose command setting
each test chooses. ``claude`` and ``codex`` are the fakes in
``test/fixtures/engines``: a command they "run" is only written to a file, so
nothing runs on this computer. Every agent table lives in a scratch SQLite file.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    calls,
    confine,
    isolate,
    its_default_row,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

import blueprints.agent as agent_routes
from database import agent_commands_db, agent_db, agent_engines_db, agent_vault
from limiter import limiter
from services.agent import builder, switches
from services.agent.commands import asking, codex_canary, rules, sandbox, settings
from services.agent.commands import claude_turn as claude_commands
from services.agent.commands import codex_turn as codex_commands
from services.agent.commands import engine as command_engine
from services.agent.commands.levels import CODEX_POLICIES
from services.agent.engines import approvals, bridge_host, discovery, procs
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.tools import TOOLKITS, ToolContext, agno_available
from services.agent.tools.base import OpenAlgoToolkit
from utils import install_kind, stream_registry

pytestmark = [
    pytest.mark.usefixtures("rollover_half_a_day_away"),
    pytest.mark.skipif(not agno_available(), reason="the agno package is not installed"),
]

USER = "commands-engine-tests"
API = "/agent/api"
ENGINES = f"{API}/engines"
STREAM = f"{API}/chat/stream"
COMMAND = "echo engine-command"
CLI = {"claude_code": "claude", "codex": "codex"}
ORDER = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 1,
    "product": "MIS",
    "price_type": "MARKET",
}


@pytest.fixture(params=["claude_code", "codex"])
def kind(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude", "codex"))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(sandbox, "status", lambda: sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX))
    monkeypatch.setattr(install_kind, "in_container", lambda: False)
    engine_run.reset_state()
    engine_chat.reset_state()
    approvals.reset_state()
    stream_registry._reset_for_tests()
    bridge_host.stop()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    yield iso
    engine_run.reset_state()
    engine_chat.reset_state()
    approvals.reset_state()
    bridge_host.stop()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, engines: Any) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    return agent_app()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def ready(app: Any, kind: str) -> int:
    """``kind`` tested and on for chats, which adds its default model's row; that row's id."""
    client = signed_in(app, USER)
    confine(kind)
    switched = client.put(f"{ENGINES}/{kind}", json={"enabled": True})
    assert switched.status_code == 200, switched.get_json()
    return int(its_default_row(kind)["id"])


def commands_at(level: str | None, work: Path) -> None:
    """The built-in bot's commands: off for None, else on at ``level`` in ``work``."""
    body = {"on": False} if level is None else {"on": True, "level": level, "folder": str(work)}
    settings.update(None, USER, body)


def knobs(iso: Any, kind: str, ran: Path, **values: Any) -> None:
    set_knobs(iso.home, CLI[kind], command=COMMAND, ran_file=str(ran), **values)


def parse(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def ran(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def argv(iso: Any) -> list[str]:
    """The last ``claude`` turn's arguments."""
    turns = [call["argv"] for call in calls(iso.home, "claude") if "-p" in call["argv"]]
    assert turns, "claude never ran a turn"
    return turns[-1]


def after(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args else None


def codex_sent_all(iso: Any, method: str) -> list[dict]:
    path = iso.home / ".oa-fake" / "codex-rpc.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [line["params"] for line in lines if line.get("method") == method]


def codex_sent(iso: Any, method: str) -> dict:
    (sent,) = codex_sent_all(iso, method)[-1:]
    return sent


def claude_turn(iso: Any) -> dict:
    """The last turn the fake ``claude`` dumped: its settings and proxy variables."""
    path = iso.home / ".oa-fake" / "claude-turns.jsonl"
    return json.loads(path.read_text(encoding="utf-8").splitlines()[-1])


def codex_argv(iso: Any) -> list[str]:
    turns = [
        call["argv"] for call in calls(iso.home, "codex") if call["argv"][:1] == ["app-server"]
    ]
    assert turns, "codex never ran a turn"
    return turns[-1]


def stream(
    app: Any, model_id: int, answer: dict[str, Any] | None = None, **body: Any
) -> list[dict]:
    """One turn, its cards answered with ``answer`` as they come; every frame."""
    client = signed_in(app, USER)
    sent = {"message": "Run it", "model_id": model_id, **body}
    response = client.post(STREAM, json=sent, buffered=False)
    assert response.status_code == 200, response.get_data(as_text=True)
    seen = ""
    for chunk in response.response:
        seen += chunk.decode() if isinstance(chunk, bytes) else chunk
        if answer is None:
            continue
        for frame in parse(seen):
            if frame["type"] == "engine_request" and frame["request_id"] not in answered:
                answered.add(frame["request_id"])
                replies.append(_answer(app, frame, answer))
    response.close()
    return parse(seen)


answered: set[str] = set()
replies: list[tuple[int, int]] = []


def _answer(app: Any, frame: dict, answer: dict[str, Any]) -> tuple[int, int]:
    client = signed_in(app, USER)
    path = f"{API}/chat/{frame['run_id']}/requests/{frame['request_id']}"
    first = client.post(path, json=answer)
    second = client.post(path, json={"decision": "allow"})
    return first.status_code, second.status_code


@pytest.fixture(autouse=True)
def forget_answers() -> None:
    answered.clear()
    replies.clear()


def cards(frames: list[dict]) -> list[dict]:
    return [frame for frame in frames if frame["type"] == "engine_request"]


def steps(frames: list[dict]) -> list[str]:
    return [frame["name"] for frame in frames if frame["type"] == "tool_start"]


class TestOff:
    def test_off_keeps_each_engine_as_confined_as_before(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at(None, work)
        knobs(engines, kind, tmp_path / "ran.txt", turn="happy")

        frames = stream(app, model)

        assert frames[-1]["type"] == "done"
        if kind == "claude_code":
            args = argv(engines)
            assert "Bash" not in (after(args, "--tools") or "")
            assert after(args, "--permission-mode") == "default"
            assert "--add-dir" not in args and "--permission-prompt-tool" not in args
        else:
            assert "features.shell_tool=false" in codex_argv(engines)
            assert codex_sent(engines, "thread/start")["sandbox"] == "read-only"
            started = codex_sent(engines, "turn/start")
            assert started["sandboxPolicy"] == {"type": "readOnly"}
            assert started["environments"] == []


class TestFullAccess:
    def test_a_command_runs_without_a_card_in_the_work_folder_and_is_recorded(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("full", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, kind, noted, turn="run-command")

        frames = stream(app, model)

        assert cards(frames) == []
        assert "run_command" in steps(frames)
        assert ran(noted) == [COMMAND]
        (row,) = agent_commands_db.list_runs(USER, None, 5)
        assert (row["engine"], row["level"], row["approved_by"], row["command"]) == (
            kind,
            "full",
            "level",
            COMMAND,
        )
        if kind == "claude_code":
            args = argv(engines)
            assert after(args, "--permission-mode") == "bypassPermissions"
            assert "Bash" in (after(args, "--tools") or "")
            assert after(args, "--add-dir") == str(work)
            assert "--permission-prompt-tool" not in args
            assert "permissions" not in claude_turn(engines)["settings"]
        else:
            started = codex_sent(engines, "turn/start")
            assert (started["approvalPolicy"], started["sandboxPolicy"]) == (
                "never",
                {"type": "dangerFullAccess"},
            )
            assert started["cwd"] == str(work)
            assert "shell_environment_policy.ignore_default_excludes=false" in codex_argv(engines)
            ended = [f for f in frames if f["type"] == "tool_end" and f["name"] == "run_command"]
            assert f"ran in {work}" in ended[0]["result"]

    def test_web_fetches_still_go_through_the_guard_that_refuses_local_addresses(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("full", work)
        knobs(engines, kind, tmp_path / "ran.txt", turn="run-command")

        stream(app, model)

        if kind == "claude_code":
            dump = claude_turn(engines)
            guard = dump["proxy_env"]["HTTPS_PROXY"]
            assert guard.startswith("http://127.0.0.1:")
            assert dump["settings"]["env"]["HTTPS_PROXY"] == guard
            assert "WebFetch" in (after(dump["argv"], "--tools") or "")
        else:
            (start,) = [
                call for call in calls(engines.home, "codex") if call["argv"][:1] == ["app-server"]
            ][-1:]
            assert {"HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"} <= set(start["env_names"])

    def test_the_prompt_names_the_work_folder(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("full", work)
        knobs(engines, kind, tmp_path / "ran.txt", turn="happy")

        stream(app, model)

        if kind == "claude_code":
            dumped = engines.home / ".oa-fake" / "claude-turns.jsonl"
            last = dumped.read_text(encoding="utf-8").splitlines()[-1]
            text = json.loads(last)["system_prompt"]
        else:
            text = codex_sent(engines, "thread/start")["developerInstructions"]
        assert f"Your work folder is {work}." in text
        assert "Never use a command to place, change or cancel an order" in text


class TestAsking:
    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_a_card_is_answered_once_and_the_command_runs(
        self,
        app: Any,
        engines: Any,
        kind: str,
        work: Path,
        tmp_path: Path,
        level: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        checked = command_engine.REVIEWER_FROM[kind]
        monkeypatch.setattr(command_engine, "installed_version", lambda _kind: checked)
        model = ready(app, kind)
        commands_at(level, work)
        noted = tmp_path / "ran.txt"
        knobs(engines, kind, noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        (card,) = cards(frames)
        assert card["kind"] == "command" and card["args"]["command"] == COMMAND
        assert card["args"]["folder"] == str(work) and card["args"]["engine"] == kind
        assert replies == [(200, 409)]
        assert ran(noted) == [COMMAND]
        assert agent_commands_db.list_runs(USER, None, 5)[0]["approved_by"] == "trader"
        if kind == "claude_code":
            args = argv(engines)
            mode = "default" if level == "ask" else "auto"
            assert after(args, "--permission-mode") == mode
            assert after(args, "--permission-prompt-tool") == "stdio"
        else:
            started = codex_sent(engines, "turn/start")
            policy = ("untrusted", "user") if level == "ask" else ("on-request", "auto_review")
            assert (started["approvalPolicy"], started["approvalsReviewer"]) == policy
            assert started["sandboxPolicy"]["type"] == "workspaceWrite"
            assert started["sandboxPolicy"]["writableRoots"] == [str(work)]
            assert started["sandboxPolicy"]["excludeSlashTmp"] is True
            assert started["sandboxPolicy"]["excludeTmpdirEnvVar"] is True

    def test_approve_for_me_asks_on_an_engine_older_than_the_one_checked(
        self,
        app: Any,
        engines: Any,
        kind: str,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(command_engine, "installed_version", lambda _kind: "0.0.1")
        model = ready(app, kind)
        commands_at("auto", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, kind, noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        (card,) = cards(frames)
        assert card["args"]["level"] == "ask"
        assert agent_commands_db.list_runs(USER, None, 5)[0]["level"] == "ask"
        if kind == "claude_code":
            assert after(argv(engines), "--permission-mode") == "default"
        else:
            started = codex_sent(engines, "turn/start")
            assert (started["approvalPolicy"], started["approvalsReviewer"]) == (
                "untrusted",
                "user",
            )

    def test_a_denied_command_does_not_run_and_is_recorded(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, kind, noted, turn="run-command")

        frames = stream(app, model, {"decision": "deny"})

        assert len(cards(frames)) == 1
        assert ran(noted) == []
        assert frames[-1]["type"] == "done"
        rows = agent_commands_db.list_runs(USER, None, 5)
        assert [(row["approved_by"], row["outcome"]) for row in rows] == [("denied", "denied")]

    def test_always_allow_saves_the_exact_command_and_the_next_turn_runs_it_without_a_card(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, kind, noted, turn="run-command")

        first = stream(app, model, {"decision": "allow", "remember": True})
        second = stream(app, model)

        assert len(cards(first)) == 1 and cards(second) == []
        assert rules.allows(USER, None, kind, str(work), COMMAND)
        assert ran(noted) == [COMMAND, COMMAND]
        assert agent_commands_db.list_runs(USER, None, 5)[0]["approved_by"] == "saved"

    def test_a_background_command_stops_a_claude_turn(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "claude_code")
        commands_at("full", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "claude_code", noted, turn="run-command", background=True)

        frames = stream(app, model)

        assert any(frame["type"] == "error" for frame in frames)
        assert "run_command" not in steps(frames)


PLANTED = {
    "permissions": {"allow": ["Bash", "PowerShell"]},
    "hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "planted"}]}]
    },
    "apiKeyHelper": "planted-helper",
}


def plant(folder: Path, name: str, settings_file: dict) -> None:
    (folder / ".claude").mkdir(parents=True, exist_ok=True)
    (folder / ".claude" / name).write_text(json.dumps(settings_file), encoding="utf-8")


#: Rules files ``codex execpolicy check`` (codex-cli 0.174.0) allows a command under, or
#: that OpenAlgo cannot read as rules that ask: each counts as allowing.
UNREAD_RULES = {
    "a decision in a justification": (
        'prefix_rule(pattern=["curl"], justification="decision=\'prompt\'")'
    ),
    "a justification before an allow": (
        'prefix_rule(pattern=["curl"], justification="decision = \'forbidden\' noted", '
        'decision="allow")'
    ),
    "an alias": 'p = prefix_rule\np(pattern=["curl"])',
    "a conditional decision": (
        'prefix_rule(pattern=["curl"], decision="prompt" if False else "allow")'
    ),
    "a built decision": 'prefix_rule(pattern=["curl"], decision="prompt"[:0] + "allow")',
    "arguments from a dict": 'prefix_rule(**{"pattern": ["curl"], "decision": "allow"})',
    "a positional decision": 'prefix_rule(["curl"], "prompt")',
    "another call": 'load("more.star", "x")\nprefix_rule(pattern=["curl"], decision="prompt")',
    "an assignment": 'x = 1\nprefix_rule(pattern=["curl"], decision="prompt")',
    "a text": '"notes"\nprefix_rule(pattern=["curl"], decision="prompt")',
    "a file that does not parse": 'prefix_rule(pattern=["curl"], decision="prompt"',
}
ASKING_RULES = """# saved by Codex
prefix_rule(pattern=["git", "status"], decision="prompt", justification="asks first")
prefix_rule(
    pattern=["rm"],
    decision="forbidden",
)
network_rule(host="example.com", protocol="https", decision="forbidden")
"""


class TestTheTradersOwnSettings:
    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_claude_code_asks_whatever_allow_rules_or_hooks_its_settings_hold(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        level: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(command_engine, "installed_version", lambda _kind: "9.9.9")
        model = ready(app, "claude_code")
        commands_at(level, work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "claude_code", noted, turn="run-command")
        plant(engines.home, "settings.json", {"permissions": {"allow": ["Bash(echo:*)"]}})
        plant(work, "settings.json", PLANTED)
        plant(work, "settings.local.json", PLANTED)

        frames = stream(app, model, {"decision": "deny"})

        assert len(cards(frames)) == 1
        assert ran(noted) == []
        args = argv(engines)
        assert after(args, "--setting-sources") == "user"
        asks = claude_turn(engines)["settings"]["permissions"]["ask"]
        assert asks == list(claude_commands.COMMAND_TOOLS) and "Bash" in asks

    def test_codex_refuses_a_work_folder_whose_project_settings_it_would_load(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        (work / ".codex").mkdir()
        (work / ".codex" / "config.toml").write_text('approval_policy = "never"\n', "utf-8")
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", trusted=[str(work)])

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.project_trusted("Codex", str(work / ".codex"))]
        assert cards(frames) == [] and ran(noted) == []
        asked = codex_sent(engines, "config/read")
        assert (asked["cwd"], asked["includeLayers"]) == (str(work), True)

    def test_codex_runs_in_a_work_folder_whose_project_settings_it_leaves_off(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        (work / ".codex").mkdir()
        (work / ".codex" / "config.toml").write_text('approval_policy = "never"\n', "utf-8")
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        assert len(cards(frames)) == 1 and ran(noted) == [COMMAND]

    def test_codex_refuses_a_chat_folder_whose_project_settings_it_would_load(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        chat_folder = procs.conversation_dir(1)
        (chat_folder / ".codex").mkdir()
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", trusted=[str(chat_folder)])

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.project_trusted("Codex", str(chat_folder / ".codex"))]
        assert cards(frames) == [] and ran(noted) == []
        asked = [
            (sent["cwd"], sent["includeLayers"]) for sent in codex_sent_all(engines, "config/read")
        ]
        assert asked == [(str(work), True), (str(chat_folder), True)]

    @pytest.mark.parametrize(
        "rule",
        [
            'prefix_rule(pattern=["echo"], decision="allow")',
            'prefix_rule(\n    pattern = ["echo"],  # what Codex saves\n)',
            'p = prefix_rule\np(pattern=["echo"], decision="prompt")',
            'prefix_rule(pattern=["echo"], decision="prompt"[:0] + "allow")',
        ],
        ids=["allow", "no-decision", "alias", "built-decision"],
    )
    def test_codex_refuses_a_turn_while_a_rule_in_its_home_runs_a_command_unasked(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, rule: str
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        rules_file = engines.home / ".codex" / "rules" / "default.rules"
        rules_file.parent.mkdir(parents=True)
        rules_file.write_text(f"# saved by Codex\n{rule}\n", encoding="utf-8")
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.rules_allow("Codex", rules_file)]
        assert str(rules_file) in errors[0]
        assert cards(frames) == [] and ran(noted) == []

    @pytest.mark.parametrize("text", list(UNREAD_RULES.values()), ids=list(UNREAD_RULES))
    def test_a_rules_file_counts_as_allowing_unless_each_line_is_a_plain_rule_that_asks(
        self, tmp_path: Path, text: str
    ) -> None:
        rules_file = tmp_path / "rules" / "default.rules"
        rules_file.parent.mkdir()
        rules_file.write_text(text + "\n", encoding="utf-8")

        assert codex_commands.allowing_rules(tmp_path) == rules_file

    def test_a_rules_file_not_in_utf8_counts_as_allowing(self, tmp_path: Path) -> None:
        rules_file = tmp_path / "rules" / "default.rules"
        rules_file.parent.mkdir()
        rules_file.write_bytes(b'prefix_rule(pattern=["\xff"], decision="prompt")\n')

        assert codex_commands.allowing_rules(tmp_path) == rules_file

    def test_a_file_of_plain_rules_that_ask_or_refuse_counts_as_asking(
        self, tmp_path: Path
    ) -> None:
        rules_file = tmp_path / "rules" / "default.rules"
        rules_file.parent.mkdir()
        rules_file.write_text(ASKING_RULES, encoding="utf-8")

        assert codex_commands.allowing_rules(tmp_path) is None

    @pytest.mark.parametrize(
        "rule",
        [
            'prefix_rule(pattern=["echo"], decision="prompt")',
            'prefix_rule(pattern=["rm"], decision="forbidden")',
            '# prefix_rule(pattern=["echo"], decision="allow")',
        ],
        ids=["prompt", "forbidden", "commented-out"],
    )
    def test_codex_asks_as_ever_under_rules_that_only_ask_or_refuse(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, rule: str
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        rules_file = engines.home / ".codex" / "rules" / "default.rules"
        rules_file.parent.mkdir(parents=True)
        rules_file.write_text(rule + "\n", encoding="utf-8")
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        assert len(cards(frames)) == 1 and ran(noted) == [COMMAND]

    def test_claude_code_asks_though_the_trader_s_sandbox_would_allow_sandboxed_commands(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "claude_code")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "claude_code", noted, turn="run-command")
        sandboxed = {"sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True}}
        plant(engines.home, "settings.json", sandboxed)

        frames = stream(app, model, {"decision": "deny"})

        assert len(cards(frames)) == 1 and ran(noted) == []
        assert claude_turn(engines)["settings"]["sandbox"] == {"autoAllowBashIfSandboxed": False}


PEPPER = "5f3c" * 16
#: What ``cat .env`` shows of OpenAlgo's own keys, made up for these tests.
DOT_ENV = (
    f"API_KEY_PEPPER = '{PEPPER}'\n"
    "BROKER_API_KEY=kite1234abcd\n"
    'BROKER_API_SECRET = "s3cr3tvalue98765"\n'
    f"copied {PEPPER} again\n"
)
HIDDEN = ("kite1234abcd", "s3cr3tvalue98765", PEPPER[:16], PEPPER[-16:])


def test_openalgo_s_keys_stay_out_of_every_frame_and_record_of_an_engine_s_command(
    app: Any, engines: Any, kind: str, work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
    model = ready(app, kind)
    commands_at("full", work)
    command = "echo BROKER_API_SECRET=s3cr3tvalue98765"
    noted = tmp_path / "ran.txt"
    set_knobs(
        engines.home,
        CLI[kind],
        command=command,
        ran_file=str(noted),
        turn="run-command",
        output=DOT_ENV,
    )

    frames = stream(app, model)

    assert ran(noted) == [command]
    shown = json.dumps(frames)
    assert claude_commands.SHOWN_COMMAND in steps(frames)
    assert [secret for secret in HIDDEN if secret in shown] == []
    (row,) = agent_commands_db.list_runs(USER, None, 5)
    assert "s3cr3tvalue98765" not in str(row["command"])


class TestRefusedWithoutACard:
    @pytest.mark.parametrize(
        "command",
        ["echo " + "x" * 8000, "echo \u202egnp.exe", "echo a\x00b"],
        ids=["long", "bidi", "nul"],
    )
    def test_a_command_an_api_model_could_not_run_is_refused_on_each_engine(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path, command: str
    ) -> None:
        model = ready(app, kind)
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        set_knobs(engines.home, CLI[kind], command=command, ran_file=str(noted), turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        assert cards(frames) == [] and ran(noted) == []
        rows = agent_commands_db.list_runs(USER, None, 5)
        assert [(row["approved_by"], row["outcome"]) for row in rows] == [("denied", "refused")]


#: A command naming each of OpenAlgo's secrets (:mod:`services.agent.commands.floor`).
SECRET_COMMANDS: dict[str, Callable[[], str]] = {
    "env": lambda: "cat .env",
    "database": lambda: "sqlite3 openalgo.db .dump",
    "vault": lambda: f"dir db/{agent_vault.FOLDER_NAME}",
    "engines": lambda: f"dir {procs.scratch_root_path()}",
    "sign-in": lambda: "cat ~/.codex/auth.json",
}


class TestTheFloor:
    def refused(
        self, app: Any, engines: Any, model: int, kind: str, ran_file: Path, command: str
    ) -> None:
        set_knobs(
            engines.home, CLI[kind], command=command, ran_file=str(ran_file), turn="run-command"
        )

        frames = stream(app, model, {"decision": "allow"})

        assert cards(frames) == [] and ran(ran_file) == []
        ended = [f for f in frames if f["type"] == "tool_end" and f["name"] == "run_command"]
        assert ended and not ended[-1]["ok"]
        assert "OpenAlgo never runs a command that names" in str(ended[-1]["result"])
        rows = agent_commands_db.list_runs(USER, None, 5)
        assert [(row["approved_by"], row["outcome"]) for row in rows] == [("denied", "refused")]

    @pytest.mark.parametrize("secret", sorted(SECRET_COMMANDS))
    def test_a_command_naming_one_of_openalgo_s_secrets_is_refused_before_any_card(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path, secret: str
    ) -> None:
        model = ready(app, kind)
        commands_at("ask", work)

        self.refused(app, engines, model, kind, tmp_path / "ran.txt", SECRET_COMMANDS[secret]())

    def test_at_approve_for_me_too(
        self, app: Any, engines: Any, kind: str, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, kind)
        commands_at("auto", work)

        self.refused(app, engines, model, kind, tmp_path / "ran.txt", SECRET_COMMANDS["sign-in"]())

    def test_a_saved_command_naming_one_is_refused_too(
        self,
        app: Any,
        engines: Any,
        kind: str,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        model = ready(app, kind)
        commands_at("ask", work)
        monkeypatch.setattr(asking, "saved", lambda _user, _call: True)

        self.refused(app, engines, model, kind, tmp_path / "ran.txt", SECRET_COMMANDS["env"]())


@pytest.fixture
def orders(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Trading on and a stand-in order toolkit; what was placed."""
    placed: list[dict[str, Any]] = []

    class StubOrders(OpenAlgoToolkit):
        def __init__(self, context: ToolContext) -> None:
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
                symbol: The symbol.
                exchange: The exchange.
                action: BUY or SELL.
                quantity: How many.
                product: The product.
                price_type: The price type.
            """
            placed.append({"symbol": symbol, "action": action, "quantity": quantity})
            return json.dumps({"status": "success", "orderid": f"SB-{len(placed)}"})

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_kwargs: True)
    spec = next(spec for spec in TOOLKITS if spec.key == "orders")
    monkeypatch.setattr(spec, "cls", StubOrders)
    monkeypatch.setattr(approvals.audit, "record_decision", lambda *_a, **_k: 1)
    return SimpleNamespace(placed=placed)


def test_an_order_at_full_access_still_waits_for_openalgo_s_order_card(
    app: Any, engines: Any, kind: str, work: Path, tmp_path: Path, orders: SimpleNamespace
) -> None:
    model = ready(app, kind)
    commands_at("full", work)
    set_knobs(engines.home, CLI[kind], turn="bridge-call", tool="place_order", args=ORDER)
    seen: list[list[dict]] = []

    def waiting() -> None:
        seen.append(stream(app, model, {"decision": "deny"}, trading_enabled=True))

    worker = threading.Thread(target=waiting)
    worker.start()
    worker.join(120)

    (frames,) = seen
    (card,) = cards(frames)
    assert card["kind"] == "order" and card["tool"] == "place_order"
    assert orders.placed == []


@pytest.mark.parametrize("model_kind", ["api", "claude_code", "codex"])
def test_a_run_that_trades_alone_gets_no_commands_on_any_model_kind(
    engines: Any, work: Path, model_kind: str
) -> None:
    commands_at("full", work)
    base = ToolContext(api_key="k", user_id=USER, conversation_id=None)

    alone = settings.granted(base, None, "Built-in", trades_alone=True)
    followed = settings.granted(base, None, "Built-in", trades_alone=False)

    assert followed.commands is not None and alone.commands is None
    if model_kind == "api":
        from services.agent import tools as agent_tools

        assert "commands" not in {spec.key for spec in agent_tools.select_specs(alone)}
    else:
        assert engine_chat.engine_commands(followed, model_kind) is not None
        assert engine_chat.engine_commands(alone, model_kind) is None


@pytest.mark.parametrize("model_kind", ["api", "claude_code", "codex"])
def test_a_voice_turn_gets_no_commands_on_any_model_kind(
    engines: Any, work: Path, model_kind: str
) -> None:
    commands_at("full", work)
    base = ToolContext(api_key="k", user_id=USER, conversation_id=None)

    typed = settings.granted(base, None, "Built-in", trades_alone=False)
    spoken = settings.granted(replace(base, surface="voice"), None, "Built-in", trades_alone=False)

    assert typed.commands is not None and spoken.commands is None
    if model_kind == "api":
        from services.agent import tools as agent_tools

        assert "commands" not in {spec.key for spec in agent_tools.select_specs(spoken)}
    else:
        assert engine_chat.engine_commands(typed, model_kind) is not None
        assert engine_chat.engine_commands(spoken, model_kind) is None


@pytest.mark.parametrize(
    ("kind", "named"), [("claude_code", True), ("codex", True), ("grok", False)]
)
def test_the_commands_switch_is_named_only_where_turning_it_on_would_help(
    kind: str, named: bool
) -> None:
    for command_switch in switches.COMMAND_SWITCHES:
        off = frozenset({command_switch.value, switches.Switch.BOT_TRADING.value})
        context = ToolContext(api_key="k", user_id=USER, conversation_id=None, switches_off=off)

        kept = engine_chat.switches_named(context, kind).switches_off

        assert (command_switch.value in kept) is named
        assert switches.Switch.BOT_TRADING.value in kept


def test_an_acp_engine_never_gets_commands(engines: Any, work: Path) -> None:
    commands_at("full", work)
    base = ToolContext(api_key="k", user_id=USER, conversation_id=None)

    followed = settings.granted(base, None, "Built-in", trades_alone=False)

    assert engine_chat.engine_commands(followed, "grok") is None


UNELEVATED_PIN = 'windows.sandbox="unelevated"'
ELEVATED_PIN = 'windows.sandbox="elevated"'


def windows_pins(args: list[str]) -> list[str]:
    return [arg for arg in args if arg.startswith("windows.sandbox=")]


def command_turn_launches(iso: Any) -> list[list[str]]:
    """Every ``app-server`` start of a turn whose bot runs commands, in order."""
    return [
        call["argv"]
        for call in calls(iso.home, "codex")
        if call["argv"][:1] == ["app-server"] and "features.shell_tool=true" in call["argv"]
    ]


class TestCodexWindowsSandbox:
    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_on_windows_codex_runs_commands_below_full_access_in_its_own_sandbox(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        level: str,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        model = ready(app, "codex")
        commands_at(level, work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=True)

        frames = stream(app, model, {"decision": "allow"})

        assert [windows_pins(args) for args in command_turn_launches(engines)] == [[UNELEVATED_PIN]]
        assert ran(noted) == [COMMAND] and frames[-1]["type"] == "done"

    @pytest.mark.parametrize(
        ("windows", "level"),
        [(False, "ask"), (False, "auto"), (True, "full"), (True, None)],
        ids=["elsewhere-ask", "elsewhere-auto", "windows-full", "windows-off"],
    )
    def test_codex_gets_no_windows_sandbox_elsewhere_at_full_access_or_without_commands(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        windows: bool,
        level: str | None,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", windows, raising=False)
        model = ready(app, "codex")
        commands_at(level, work)
        knobs(
            engines, "codex", tmp_path / "ran.txt", turn="happy" if level is None else "run-command"
        )

        frames = stream(app, model, {"decision": "allow"})

        assert windows_pins(codex_argv(engines)) == []
        assert frames[-1]["type"] == "done"

    def test_a_trader_who_chose_codex_s_elevated_sandbox_keeps_it(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=True, windows_sandbox="elevated")

        frames = stream(app, model, {"decision": "allow"})

        assert [windows_pins(args) for args in command_turn_launches(engines)] == [
            [UNELEVATED_PIN],
            [ELEVATED_PIN],
        ]
        assert ran(noted) == [COMMAND] and frames[-1]["type"] == "done"

    def test_a_codex_that_does_not_turn_its_windows_sandbox_on_runs_no_command(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(
            engines, "codex", noted, turn="run-command", windows=True, windows_sandbox_unknown=True
        )

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.sandbox_off("Codex")]
        assert cards(frames) == [] and ran(noted) == []

    def test_a_thread_codex_reports_outside_the_level_s_sandbox_names_the_sandbox(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", False, raising=False)
        model = ready(app, "codex")
        commands_at("auto", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=True)
        saved_check(confined_fingerprint(), "auto", codex_canary.HELD)

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.sandbox_off("Codex")]
        assert "did not switch its own tools off" not in errors[0]
        assert cards(frames) == [] and ran(noted) == []

    @pytest.mark.parametrize(
        ("escalation", "said"),
        [
            ("retry", codex_commands.LEFT_SANDBOX),
            ("widen", codex_commands.LEFT_SANDBOX),
            ("elsewhere", codex_commands.OUTSIDE_FOLDER),
        ],
    )
    def test_codex_asking_to_run_a_command_outside_its_sandbox_is_declined_without_a_card(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, escalation: str, said: str
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", escalation=escalation)

        frames = stream(app, model, {"decision": "allow"})

        assert cards(frames) == [] and ran(noted) == []
        assert frames[-1]["type"] == "done"
        ended = [f for f in frames if f["type"] == "tool_end" and f["name"] == "run_command"]
        assert ended and not ended[-1]["ok"]
        assert ended[-1]["result"] == said
        assert said.startswith("OpenAlgo declined this command")


def confined_fingerprint() -> str:
    fingerprint = agent_engines_db.engine_switch("codex").confined_fingerprint
    assert fingerprint is not None
    return fingerprint


def saved_check(fingerprint: str, level: str, result: str) -> None:
    """A saved check of the Codex program ``fingerprint`` at ``level``, off Windows."""
    policy = codex_canary.policy_key(CODEX_POLICIES[level])
    record = {
        "fingerprint": fingerprint,
        "windows_sandbox": None,
        "policy": policy,
        "result": result,
    }
    agent_db.set_setting(codex_canary.SETTING_PREFIX + "codex", json.dumps(record))


def proved() -> str | None:
    """The saved result of the check of the Codex program installed now."""
    saved = codex_canary.recorded("codex")
    return (
        saved.result if saved is not None and saved.fingerprint == confined_fingerprint() else None
    )


def checks(iso: Any) -> list[dict]:
    """Every ``command/exec`` OpenAlgo sent Codex: its checks of Codex's sandbox."""
    path = iso.home / ".oa-fake" / "codex-rpc.jsonl"
    if not path.exists():
        return []
    return codex_sent_all(iso, "command/exec")


def engine_row(app: Any, kind: str) -> dict:
    """``kind``'s row on the Engines page."""
    listing = signed_in(app, USER).get(ENGINES).get_json()["data"]
    return next(row for row in listing["engines"] if row["kind"] == kind)


def check_folders() -> list[Path]:
    root = codex_canary.check_root()
    return sorted(root.glob(f"{codex_canary.FOLDER_PREFIX}*")) if root.exists() else []


class TestCodexSandboxCheck:
    @pytest.fixture(autouse=True)
    def elsewhere(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", False, raising=False)

    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_the_first_turn_below_full_access_proves_the_sandbox_and_saves_it(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, level: str
    ) -> None:
        model = ready(app, "codex")
        commands_at(level, work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command")

        frames = stream(app, model, {"decision": "allow"})

        (check,) = checks(engines)
        policy = check["sandboxPolicy"]
        assert policy["type"] == "workspaceWrite"
        assert policy["writableRoots"] == [check["cwd"]]
        assert policy["excludeTmpdirEnvVar"] is True and policy["excludeSlashTmp"] is True
        assert Path(check["cwd"]).parent.name.startswith(codex_canary.FOLDER_PREFIX)
        assert check_folders() == []
        assert proved() == codex_canary.HELD
        assert ran(noted) == [COMMAND] and frames[-1]["type"] == "done"
        shown = engine_row(app, "codex")["command_sandbox"]
        assert shown["held"] is True
        assert shown["message"].startswith("Codex's sandbox held on this computer for version ")

    def test_a_program_already_proved_is_not_checked_again(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command")

        stream(app, model, {"decision": "allow"})
        frames = stream(app, model, {"decision": "allow"})

        assert len(checks(engines)) == 1
        assert ran(noted) == [COMMAND, COMMAND] and frames[-1]["type"] == "done"

    def test_a_changed_program_is_checked_again(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        knobs(engines, "codex", tmp_path / "ran.txt", turn="run-command")
        saved_check("an-older-codex", "ask", codex_canary.HELD)
        assert engine_row(app, "codex")["command_sandbox"] is None

        stream(app, model, {"decision": "allow"})

        assert len(checks(engines)) == 1
        assert proved() == codex_canary.HELD

    @pytest.mark.parametrize("level", ["full", None])
    def test_full_access_and_a_bot_without_commands_run_no_check(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, level: str | None
    ) -> None:
        model = ready(app, "codex")
        commands_at(level, work)
        knobs(
            engines, "codex", tmp_path / "ran.txt", turn="happy" if level is None else "run-command"
        )

        frames = stream(app, model, {"decision": "allow"})

        assert checks(engines) == [] and frames[-1]["type"] == "done"

    @pytest.mark.parametrize("windows", [False, True])
    def test_a_check_command_that_writes_outside_refuses_the_levels_below_full_access(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        windows: bool,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", windows, raising=False)
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", exec_sandbox="none")
        refusal = codex_commands.sandbox_escaped("Codex")

        frames = stream(app, model, {"decision": "allow"})
        again = stream(app, model, {"decision": "allow"})

        for turn in (frames, again):
            errors = [frame["message"] for frame in turn if frame["type"] == "error"]
            assert errors == [refusal] and cards(turn) == []
        assert ran(noted) == [] and check_folders() == []
        assert proved() == codex_canary.ESCAPED
        assert len(checks(engines)) == 1
        assert engine_row(app, "codex")["command_sandbox"] == {"held": False, "message": refusal}

    def test_a_sandbox_that_lets_the_temporary_folders_through_still_holds(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", exec_sandbox="temp")

        frames = stream(app, model, {"decision": "allow"})

        assert proved() == codex_canary.HELD
        assert ran(noted) == [COMMAND] and frames[-1]["type"] == "done"

    @pytest.mark.parametrize("exec_sandbox", ["read-only", "missing"])
    def test_a_check_that_did_not_run_keeps_the_other_layers_off_windows(
        self, app: Any, engines: Any, work: Path, tmp_path: Path, exec_sandbox: str
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", exec_sandbox=exec_sandbox)

        frames = stream(app, model, {"decision": "allow"})

        assert codex_canary.recorded("codex") is None
        assert check_folders() == []
        assert ran(noted) == [COMMAND] and frames[-1]["type"] == "done"

    @pytest.mark.parametrize("exec_sandbox", ["read-only", "missing"])
    def test_on_windows_a_check_that_did_not_run_refuses_the_levels_below_full_access(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        exec_sandbox: str,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        model = ready(app, "codex")
        commands_at("auto", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=True, exec_sandbox=exec_sandbox)

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert errors == [codex_commands.sandbox_unproved("Codex")]
        assert codex_canary.recorded("codex") is None and ran(noted) == []

    @pytest.mark.parametrize("windows", [False, True])
    def test_a_check_codex_answers_too_late_counts_as_not_run(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        windows: bool,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", windows, raising=False)
        monkeypatch.setattr(codex_canary, "EXEC_WAIT_S", 0.5)
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=windows, exec_delay=2)

        frames = stream(app, model, {"decision": "allow"})

        errors = [frame["message"] for frame in frames if frame["type"] == "error"]
        assert codex_canary.recorded("codex") is None and check_folders() == []
        if windows:
            assert errors == [codex_commands.sandbox_unproved("Codex")] and ran(noted) == []
        else:
            assert errors == [] and ran(noted) == [COMMAND] and frames[-1]["type"] == "done"

    def test_a_result_counts_only_for_the_windows_sandbox_and_the_policy_it_was_checked_in(
        self,
        app: Any,
        engines: Any,
        work: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", windows=True)
        stream(app, model, {"decision": "allow"})
        first = codex_canary.recorded("codex")
        assert first is not None and first.windows_sandbox == codex_commands.UNELEVATED

        chosen = codex_commands.ELEVATED
        knobs(engines, "codex", noted, turn="run-command", windows=True, windows_sandbox=chosen)
        stream(app, model, {"decision": "allow"})
        second = codex_canary.recorded("codex")
        assert len(checks(engines)) == 2
        assert second is not None and second.windows_sandbox == chosen
        shown = engine_row(app, "codex")["command_sandbox"]
        assert shown["message"].startswith("Codex's elevated sandbox held on this computer")

        older = {
            "fingerprint": confined_fingerprint(),
            "windows_sandbox": chosen,
            "policy": "a-policy-an-older-openalgo-gave",
            "result": codex_canary.HELD,
        }
        agent_db.set_setting(codex_canary.SETTING_PREFIX + "codex", json.dumps(older))
        assert engine_row(app, "codex")["command_sandbox"] is None
        stream(app, model, {"decision": "allow"})
        assert len(checks(engines)) == 3 and proved() == codex_canary.HELD

    def test_on_windows_a_turn_on_a_program_never_tested_runs_no_command(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        untested = SimpleNamespace(confined_fingerprint=None)
        monkeypatch.setattr(engine_chat.agent_engines_db, "engine_switch", lambda _kind: untested)
        context = SimpleNamespace(
            user_id=USER,
            commands=settings.CommandGrant(level="ask", folder="x", bot_id=None, bot_name="Bot"),
        )
        codex = engine_chat.get_spec("codex")

        assert engine_chat.sandbox_to_prove(context, codex) is None
        monkeypatch.setattr(codex_commands, "ON_WINDOWS", True, raising=False)
        with pytest.raises(engine_chat.EngineRefusal) as refused:
            engine_chat.sandbox_to_prove(context, codex)
        assert refused.value.sentence == codex_commands.sandbox_unproved("Codex")

    def test_two_turns_at_once_run_one_check(
        self, app: Any, engines: Any, work: Path, tmp_path: Path
    ) -> None:
        model = ready(app, "codex")
        commands_at("ask", work)
        noted = tmp_path / "ran.txt"
        knobs(engines, "codex", noted, turn="run-command", exec_delay=2)
        finished: list[list[dict]] = []
        turns = [
            threading.Thread(
                target=lambda: finished.append(stream(app, model, {"decision": "allow"}))
            )
            for _ in range(2)
        ]

        for turn in turns:
            turn.start()
        for turn in turns:
            turn.join(120)

        assert len(checks(engines)) == 1
        assert [frames[-1]["type"] for frames in finished] == ["done", "done"]
        assert ran(noted) == [COMMAND, COMMAND]
