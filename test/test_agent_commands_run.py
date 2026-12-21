"""Running a command: the shell, the scrubbed environment, the limits, Stop, and the API tool.

Every command is harmless: ``echo``, a sleep, or a marker file in a temporary
folder. The API tool's card is answered through the same request registry an
engine's card is.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import psutil
import pytest
from agent_engines_harness import scratch_agent_db

from database import agent_commands_db, agent_db, agent_vault
from services.agent import inbox
from services.agent.commands import asking, levels, rules, runner, sandbox, settings, shell
from services.agent.engines import approvals, procs
from services.agent.frames import EngineRequest, EngineRequestResolved, ToolOutput
from services.agent.live_frames import LIVE_KEY, LiveFrames
from services.agent.tools import ToolContext
from services.agent.tools.commands import CommandsToolkit
from utils import install_kind, real_threading

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
USER = "run-tests"
#: A command naming each of OpenAlgo's secrets (:mod:`services.agent.commands.floor`).
SECRET_COMMANDS: dict[str, Callable[[], str]] = {
    "env": lambda: "cat .env",
    "database": lambda: "sqlite3 openalgo.db .dump",
    "vault": lambda: f"dir db/{agent_vault.FOLDER_NAME}",
    "engines": lambda: f"dir {procs.scratch_root_path()}",
    "sign-in": lambda: "cat ~/.codex/auth.json",
}
SECRETS = {
    "API_KEY_PEPPER": "pepper-0123456789abcdef",
    "DATABASE_URL": "sqlite:///secret.db",
    "BROKER_API_SECRET": "broker-secret-xyz",
    "OPENALGO_API_KEY": "oa-live-key-123",
}


def say(text: str) -> str:
    return f"Write-Output '{text}'" if WINDOWS else f"echo '{text}'"


def sleep_for(seconds: int) -> str:
    return f"Start-Sleep -Seconds {seconds}" if WINDOWS else f"sleep {seconds}"


@pytest.fixture(autouse=True)
def no_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sandbox, "ready", lambda timeout=0: sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX)
    )


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    made = tmp_path / "work"
    made.mkdir()
    return made


class TestTheShell:
    def test_windows_runs_powershell_and_elsewhere_bash_or_sh(self) -> None:
        found = shell.find()

        if WINDOWS:
            assert found.name in ("pwsh", "powershell")
            assert shell.line(found, "x")[-2:] == ["-Command", shell.POWERSHELL_PRELUDE + "x"]
        else:
            assert found.name in ("bash", "sh")
            assert shell.line(found, "x")[1:] == ["-c", "x"]

    def test_the_environment_keeps_only_the_passed_names(self) -> None:
        given = {**SECRETS, "PATH": "/bin", "HOME": "/home/me"}

        env = shell.environment("/work/.home", "/run-temp", "marker", given)

        assert set(env) <= set(shell.PASSED_ENV) | set(shell.OWN_FOLDER_ENV) | {shell.MARKER_ENV}
        assert env["HOME"] == "/work/.home" and env["TMP"] == "/run-temp"
        for value in SECRETS.values():
            assert value not in env.values()

    def test_home_lasts_between_commands_and_temp_does_not(self, folder: Path) -> None:
        keep = (
            "Set-Content -Path (Join-Path $HOME 'kept.txt') -Value 'kept'; "
            "Set-Content -Path (Join-Path $env:TEMP 'gone.txt') -Value 'gone'; "
            "Write-Output $env:TEMP"
            if WINDOWS
            else 'echo kept > "$HOME/kept.txt"; echo gone > "$TMPDIR/gone.txt"; echo "$TMPDIR"'
        )

        first = runner.run(keep, str(folder), seconds=60, run_id="h")
        temp = first.output.strip().splitlines()[-1]

        assert first.exit_code == 0, first
        assert (folder / shell.HOME_FOLDER / "kept.txt").is_file()
        assert not Path(temp, "gone.txt").exists()


class TestTheRunner:
    def test_a_command_runs_in_its_folder_and_reports_its_exit_code(self, folder: Path) -> None:
        marker = "New-Item -ItemType File made.txt | Out-Null" if WINDOWS else "touch made.txt"

        result = runner.run(f"{marker}; {say('done')}; exit 3", str(folder), seconds=60, run_id="a")

        assert (result.exit_code, result.stopped, result.not_started) == (3, "", "")
        assert "done" in result.output
        assert (folder / "made.txt").is_file()

    def test_no_secret_of_openalgo_s_environment_reaches_a_command(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in SECRETS.items():
            monkeypatch.setenv(name, value)
        listing = (
            "Get-ChildItem env: | ForEach-Object { $_.Name + '=' + $_.Value }" if WINDOWS else "env"
        )

        result = runner.run(listing, str(folder), seconds=60, run_id="b")

        assert result.exit_code == 0, result
        for name, value in SECRETS.items():
            assert name not in result.output and value not in result.output

    def test_output_streams_while_it_runs_and_its_middle_is_cut_when_long(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(runner, "HEAD_BYTES", 64)
        monkeypatch.setattr(runner, "TAIL_BYTES", 64)
        pieces: list[str] = []
        loop = (
            "1..400 | ForEach-Object { Write-Output ('line ' + $_) }"
            if WINDOWS
            else "for i in $(seq 1 400); do echo line $i; done"
        )

        result = runner.run(loop, str(folder), seconds=60, run_id="c", on_output=pieces.append)

        assert "line 400" in "".join(pieces)
        assert "line 1" in result.output and "line 400" in result.output
        assert "bytes cut" in result.output

    def test_a_command_is_stopped_at_its_time_limit(self, folder: Path) -> None:
        started = time.monotonic()

        result = runner.run(sleep_for(60), str(folder), seconds=2, run_id="d")

        assert result.stopped == runner.STOPPED_FOR_TIME and result.exit_code is None
        assert time.monotonic() - started < 30

    def test_stop_kills_the_whole_tree(self, folder: Path) -> None:
        pid_file = folder / "child.pid"
        (folder / "child.py").write_text(
            "import os, time\nopen('child.pid', 'w').write(str(os.getpid()))\ntime.sleep(120)\n",
            encoding="utf-8",
        )
        python = sys.executable.replace("\\", "/")
        command = (
            f"Start-Process -NoNewWindow -FilePath '{python}' -ArgumentList 'child.py'; "
            f"{sleep_for(120)}"
            if WINDOWS
            else f'"{python}" child.py & {sleep_for(120)}'
        )
        box: dict[str, runner.Result] = {}
        thread = real_threading.Thread(
            target=lambda: box.update(
                result=runner.run(command, str(folder), seconds=120, run_id="e")
            )
        )
        thread.start()
        deadline = time.monotonic() + 60
        while not pid_file.is_file() or not pid_file.read_text():
            assert time.monotonic() < deadline, "the child never started"
            time.sleep(0.1)
        child_pid = int(pid_file.read_text())

        assert runner.stop_run("e") == 1
        thread.join(30)

        assert box["result"].stopped == runner.STOPPED_BY_TRADER
        deadline = time.monotonic() + 15
        while psutil.pid_exists(child_pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _alive(child_pid)

    def test_a_command_past_its_memory_is_stopped(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(runner, "MEMORY_MB", 1)
        monkeypatch.setattr(runner, "MEMORY_EVERY_SECONDS", 0.0)

        result = runner.run(sleep_for(60), str(folder), seconds=60, run_id="m")

        assert result.stopped == runner.STOPPED_FOR_MEMORY and result.exit_code is None

    def test_its_job_or_its_limits_hold_its_memory_and_its_processes(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        held: list[tuple[int, int | None]] = []
        made = runner.process_tree.job_for

        def job_for(pid: int, processes: int, memory: int | None = None) -> int | None:
            held.append((processes, memory))
            return made(pid, processes, memory)

        monkeypatch.setattr(runner.process_tree, "job_for", job_for)

        runner.run(say("x"), str(folder), seconds=30, run_id="j")
        line = runner.limited(["sh", "-c", "true"])

        assert held == [(runner.PROCESSES, runner.MEMORY_BYTES)]
        if WINDOWS:
            assert line == ["sh", "-c", "true"]
        else:
            assert line[:5] == [sys.executable, "-I", "-S", "-c", runner.LIMITS_BOOTSTRAP]
            data = runner.NO_DATA_LIMIT if MACOS else runner.MEMORY_BYTES
            assert line[5] == str(data) and int(line[6]) >= runner.TASKS
            assert line[7:] == ["sh", "-c", "true"]

    @pytest.mark.skipif(not WINDOWS, reason="the Job Object's memory limit is Windows only")
    def test_the_job_refuses_memory_past_its_limit(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        command = (
            "try { $kept = [byte[]]::new(600MB); Write-Output 'allocated' } "
            "catch [System.OutOfMemoryException] { Write-Output 'refused' }"
        )

        room = runner.run(command, str(folder), seconds=60, run_id="w1")
        monkeypatch.setattr(runner, "MEMORY_BYTES", 400 * 1024 * 1024)
        held = runner.run(command, str(folder), seconds=60, run_id="w2")

        assert (room.output, held.output) == ("allocated", "refused")

    @pytest.mark.skipif(WINDOWS, reason="Windows holds the limits in the Job Object")
    def test_the_limits_reach_the_command(self, folder: Path) -> None:
        import resource

        python = sys.executable
        read = "import resource as r; print(r.getrlimit(r.RLIMIT_DATA)[0], r.getrlimit(r.RLIMIT_NPROC)[0])"

        result = runner.run(f"'{python}' -c '{read}'", str(folder), seconds=30, run_id="l")

        data, tasks = (int(value) for value in result.output.split())
        assert tasks >= runner.TASKS
        if MACOS:
            assert data == resource.getrlimit(resource.RLIMIT_DATA)[0]
        else:
            assert data == runner.MEMORY_BYTES

    @pytest.mark.skipif(not MACOS, reason="the kernel that refuses a data limit is macOS's")
    def test_macos_refuses_a_data_limit_so_none_is_claimed(self) -> None:
        import resource

        own = resource.getrlimit(resource.RLIMIT_DATA)
        try:
            resource.setrlimit(resource.RLIMIT_DATA, (runner.MEMORY_BYTES, own[1]))
        except (ValueError, OSError):
            refused = True
        else:
            refused = False
            resource.setrlimit(resource.RLIMIT_DATA, own)

        assert refused, "this macOS holds a data limit: ask for it in runner.limited"
        assert runner.KERNEL_HOLDS_DATA_LIMIT is False

    def test_a_missing_folder_runs_nothing(self, tmp_path: Path) -> None:
        result = runner.run(say("x"), str(tmp_path / "nowhere"), seconds=5, run_id="f")

        assert result.not_started and result.exit_code is None

    @pytest.mark.parametrize("container", [False, True])
    def test_a_refusing_sandbox_runs_nothing_and_says_why_here(
        self, folder: Path, container: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            sandbox,
            "ready",
            lambda timeout=0: sandbox.Status(sandbox.REFUSING, sandbox.USERNS_REFUSED),
        )
        monkeypatch.setattr(install_kind, "in_container", lambda: container)

        result = runner.run(say("x"), str(folder), seconds=5, run_id="g")

        expected = settings.CONTAINER_BWRAP_REFUSED if container else runner.SANDBOX_REFUSED
        assert result.not_started == expected


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="bubblewrap is Linux only")
def test_the_sandbox_line_hides_openalgo_and_binds_only_the_folder() -> None:
    line = sandbox.wrap("/usr/bin/bwrap", "/work", ["/bin/sh", "-c", "x"], ["/opt/openalgo"])

    assert line[line.index("--bind") + 1 : line.index("--bind") + 3] == ["/work", "/work"]
    assert ["--tmpfs", "/opt/openalgo"] == line[
        line.index("/opt/openalgo") - 1 : line.index("/opt/openalgo") + 1
    ]
    assert "--die-with-parent" in line and "--unshare-pid" in line


class _Answerer:
    """Answers the card as the trader would, from another thread, once it is shown."""

    def __init__(self, decision: str, remember: bool = False) -> None:
        self.decision = decision
        self.remember = remember
        self.frames: list[Any] = []

    def __call__(self, frame: Any) -> None:
        self.frames.append(frame)
        if isinstance(frame, EngineRequest):
            real_threading.Thread(target=self._answer, args=(frame,)).start()

    def _answer(self, frame: EngineRequest) -> None:
        asking.answer(
            frame.run_id,
            frame.request_id,
            user_id=USER,
            allow=self.decision == "allow",
            remember_it=self.remember,
        )


class _Live(LiveFrames):
    def __init__(self, seen: Any) -> None:
        super().__init__()
        self._seen = seen
        self._stopped = False

    def send(self, frame: Any) -> bool:
        self._seen(frame)
        return True

    def stopped(self) -> bool:
        return self._stopped


CHAT = 1


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    chat, failure = agent_db.create_conversation(USER)
    assert chat is not None and chat["id"] == CHAT, failure
    approvals.reset_state()
    yield
    approvals.reset_state()
    cleanup()


def toolkit(level: str, folder: Path, live: LiveFrames | None) -> CommandsToolkit:
    """The commands tool of a built-in bot turn at ``level``, stored as the bot's level so
    each call reads it."""
    stored = agent_commands_db.stored_commands(None, USER)
    agent_commands_db.save_commands(
        None, USER, replace(stored, on=True, level=level, approval=level), []
    )
    grant = levels.CommandGrant(level=level, folder=str(folder), bot_id=None, bot_name="Built-in")
    extras = {LIVE_KEY: live} if live is not None else {}
    context = ToolContext(
        api_key="oa-test",
        user_id=USER,
        conversation_id=CHAT,
        run_id="run-1",
        commands=grant,
        extras=extras,
    )
    made = CommandsToolkit(context)
    if live is not None:
        live.started("call-1")
    return made


@pytest.mark.usefixtures("store")
class TestTheApiTool:
    def test_a_key_the_command_prints_is_hidden_live_and_in_its_result(self, folder: Path) -> None:
        key = "sk-" + "a1B2c3D4e5F6g7H8i9J0"
        seen = _Answerer("allow")
        tools = toolkit("full", folder, _Live(seen))

        said = tools.run_command(say(key))

        live = "".join(frame.text for frame in seen.frames if isinstance(frame, ToolOutput))
        assert live and key not in live
        assert key not in said and "Exit code 0." in said

    def test_openalgo_s_keys_a_command_reads_are_hidden_live_in_its_result_and_record(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pepper = "5f3c" * 16
        monkeypatch.setenv("API_KEY_PEPPER", pepper)
        (folder / "copy.env").write_text(
            f"API_KEY_PEPPER = '{pepper}'\nBROKER_API_SECRET=\"s3cr3tvalue98765\"\n"
            f"APP_KEY=9f8e7d6c5b4a3928\nsaw {pepper}\n",
            encoding="utf-8",
        )
        reading = "Get-Content copy.env" if WINDOWS else "cat copy.env"
        seen = _Answerer("allow")
        tools = toolkit("full", folder, _Live(seen))

        said = tools.run_command(f"{reading}; echo BROKER_API_KEY=kite1234abcd")

        live = "".join(frame.text for frame in seen.frames if isinstance(frame, ToolOutput))
        (row,) = agent_commands_db.list_runs(USER, None, 5)
        hidden = (pepper[:16], pepper[-16:], "s3cr3tvalue98765", "9f8e7d6c5b4a3928", "kite1234abcd")
        for shown in (live, said, str(row["command"])):
            assert [secret for secret in hidden if secret in shown] == []
        assert "saw" in live and "saw" in said

    def test_in_a_container_a_level_lowered_below_full_access_mid_turn_runs_nothing(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = _Answerer("allow")
        tools = toolkit("full", folder, _Live(seen))
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        stored = agent_commands_db.stored_commands(None, USER)
        agent_commands_db.save_commands(
            None, USER, replace(stored, level="ask", approval="ask"), []
        )

        said = tools.run_command(say("hello"))

        assert "nothing ran" in said and "hello" not in said
        assert not any(isinstance(frame, EngineRequest) for frame in seen.frames)
        (row,) = agent_commands_db.list_runs(USER, None, 5)
        assert (row["outcome"], row["level"]) == ("refused", "ask")

    def test_full_access_runs_at_once_and_records_it(self, folder: Path) -> None:
        seen = _Answerer("allow")
        tools = toolkit("full", folder, _Live(seen))

        said = tools.run_command(say("hello"))

        assert "Exit code 0." in said and "hello" in said
        assert not any(isinstance(frame, EngineRequest) for frame in seen.frames)
        assert any(isinstance(frame, ToolOutput) for frame in seen.frames)
        (row,) = agent_commands_db.list_runs(USER, None, 5)
        assert (row["approved_by"], row["outcome"], row["exit_code"], row["level"]) == (
            "level",
            "ran",
            0,
            "full",
        )

    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_ask_and_approve_for_me_show_a_card_the_trader_allows(
        self, folder: Path, level: str
    ) -> None:
        seen = _Answerer("allow")
        tools = toolkit(level, folder, _Live(seen))

        said = tools.run_command(say("approved"))

        (card,) = [frame for frame in seen.frames if isinstance(frame, EngineRequest)]
        assert card.kind == "command" and card.args["command"] == say("approved")
        assert card.args["folder"] == str(folder) and card.args["bot"] == "Built-in"
        assert card.args["may_save"] is True
        assert any(isinstance(frame, EngineRequestResolved) for frame in seen.frames)
        assert "approved" in said
        assert agent_commands_db.list_runs(USER, None, 5)[0]["approved_by"] == "trader"

    def test_a_denied_command_does_not_run_and_is_recorded(self, folder: Path) -> None:
        marker = "New-Item -ItemType File ran.txt" if WINDOWS else "touch ran.txt"
        tools = toolkit("ask", folder, _Live(_Answerer("deny")))

        said = tools.run_command(marker)

        assert "did not allow" in said
        assert not (folder / "ran.txt").exists()
        row = agent_commands_db.list_runs(USER, None, 5)[0]
        assert (row["approved_by"], row["outcome"]) == ("denied", "denied")

    def test_always_allow_saves_the_exact_command_and_the_next_one_runs_without_a_card(
        self, folder: Path
    ) -> None:
        first = _Answerer("allow", remember=True)
        toolkit("ask", folder, _Live(first)).run_command(say("again"))
        second = _Answerer("deny")

        said = toolkit("ask", folder, _Live(second)).run_command(say("again"))
        other = _Answerer("deny")
        refused = toolkit("ask", folder, _Live(other)).run_command(say("again") + " ")

        assert rules.allows(USER, None, "api", str(folder), say("again"))
        assert not any(isinstance(frame, EngineRequest) for frame in second.frames)
        assert "again" in said
        assert agent_commands_db.list_runs(USER, None, 5)[1]["approved_by"] == "saved"
        assert any(isinstance(frame, EngineRequest) for frame in other.frames)
        assert "did not allow" in refused

    def test_a_card_is_answered_once(self, folder: Path) -> None:
        answers: list[str] = []

        def answer_twice(frame: Any) -> None:
            if not isinstance(frame, EngineRequest):
                return

            def both() -> None:
                for allow in (True, False):
                    try:
                        asking.answer(frame.run_id, frame.request_id, user_id=USER, allow=allow)
                        answers.append("answered")
                    except inbox.Refused as refused:
                        answers.append(f"refused {refused.status}")

            real_threading.Thread(target=both).start()

        toolkit("ask", folder, _Live(answer_twice)).run_command(say("once"))

        assert answers == ["answered", "refused 409"]

    def test_a_turn_with_no_stream_cannot_show_a_card_and_runs_nothing(self, folder: Path) -> None:
        said = toolkit("ask", folder, None).run_command(say("x"))

        assert "did not allow" in said

    def test_saving_a_command_holding_a_key_is_refused_and_the_card_stays_open(
        self, folder: Path
    ) -> None:
        command = "echo sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
        outcome: dict[str, Any] = {}

        def remember_it(frame: Any) -> None:
            if not isinstance(frame, EngineRequest):
                return
            assert frame.args["may_save"] is False
            try:
                asking.answer(
                    frame.run_id, frame.request_id, user_id=USER, allow=True, remember_it=True
                )
            except asking.SaveRefused:
                outcome["refused"] = True
            asking.answer(frame.run_id, frame.request_id, user_id=USER, allow=False)

        toolkit("ask", folder, _Live(remember_it)).run_command(command)

        assert outcome == {"refused": True}
        assert agent_commands_db.list_rules(USER, None) == []

    def test_stop_denies_a_command_still_waiting(self, folder: Path) -> None:
        def stop_instead(frame: Any) -> None:
            if isinstance(frame, EngineRequest):
                real_threading.Thread(target=asking.stop_turn, args=(frame.run_id,)).start()

        said = toolkit("ask", folder, _Live(stop_instead)).run_command(say("x"))

        assert "did not allow" in said

    @pytest.mark.parametrize("saved", [False, True], ids=["asked", "saved"])
    @pytest.mark.parametrize("level", ["full", "ask", "auto"])
    @pytest.mark.parametrize("secret", sorted(SECRET_COMMANDS))
    def test_a_command_naming_one_of_openalgo_s_secrets_never_runs(
        self, folder: Path, monkeypatch: pytest.MonkeyPatch, secret: str, level: str, saved: bool
    ) -> None:
        monkeypatch.setattr(asking, "saved", lambda _user, _call: saved)
        marker = "New-Item -ItemType File ran.txt" if WINDOWS else "touch ran.txt"
        seen = _Answerer("allow")

        said = toolkit(level, folder, _Live(seen)).run_command(
            f"{marker}; {SECRET_COMMANDS[secret]()}"
        )

        assert "OpenAlgo never runs a command that names" in said
        assert not (folder / "ran.txt").exists()
        assert not any(isinstance(frame, EngineRequest) for frame in seen.frames)
        (row,) = agent_commands_db.list_runs(USER, None, 5)
        assert (row["approved_by"], row["outcome"]) == ("denied", "refused")


def test_the_live_line_says_a_command_runs_without_showing_it() -> None:
    from services.agent import tool_phrases
    from services.agent.engines import bridge_calls

    phrase, step = tool_phrases.tool_phrase(bridge_calls.RUN_COMMAND, {"command": "git pull"})

    assert (phrase, step) == ("Running a command on this computer", "working")


def test_stop_reaches_the_commands_of_a_steered_turn_s_later_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from services.agent import stream as agent_stream

    stopped: list[str] = []
    cancelled: list[str] = []
    monkeypatch.setattr(agent_stream.agent_steering, "run_to_cancel", lambda _run_id: "r2")
    monkeypatch.setattr(agent_stream.command_asking, "stop_turn", stopped.append)

    agent_stream.request_cancel(SimpleNamespace(cancel_run=cancelled.append), "r1")

    assert sorted(stopped) == ["r1", "r2"]
    assert cancelled == ["r2"]
