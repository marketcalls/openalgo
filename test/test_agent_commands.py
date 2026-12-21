"""Bots run commands: the setting, saved commands, the record, the routes and the grant.

Every agent table lives in a scratch SQLite file. The commands that run are
harmless (``echo``, a marker file in a temporary folder).
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import sys
import tempfile
import types
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent_commands as command_routes
from database import agent_commands_db, agent_db
from database.agent_commands_db import CommandRun
from limiter import limiter
from services.agent import bots, builder, inbox, live_turns, switches
from services.agent import tools as agent_tools
from services.agent.commands import asking, codex_turn, levels, rules, runner, sandbox, settings
from services.agent.commands import engine as command_engine
from services.agent.commands.output import MAX_HELD_CHARS, HeldLines
from services.agent.engines import approvals
from services.agent.engines import chat as engine_chat
from services.agent.safety.audit import REDACTED
from services.agent.tools import ToolContext
from utils import install_kind

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "commands-tests"
OTHER = "someone-else"
API = "/agent/api/commands"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    workspaces = tmp_path / "db" / "agent_workspaces"
    monkeypatch.setattr(settings, "WORKSPACES", workspaces)
    monkeypatch.setattr(sandbox, "status", lambda: sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX))
    monkeypatch.setattr(install_kind, "in_container", lambda: False)
    yield tmp_path
    cleanup()


@pytest.fixture
def client(store: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    app = agent_app()
    app.register_blueprint(command_routes.agent_commands_bp)
    return signed_in(app, USER)


def new_bot(user: str = USER, **values: Any) -> int:
    created, failure = agent_db.create_bot(
        user, bots.checked({"name": "Ops desk", **values}, creating=True)
    )
    assert created is not None, failure
    return int(created["id"])


def chat(user: str = USER, bot_id: int | None = None) -> int:
    created, failure = agent_db.create_conversation(user, title="t", bot_id=bot_id)
    assert created is not None, failure
    return int(created["id"])


def outside(tmp_path: Path) -> str:
    folder = tmp_path / "elsewhere"
    folder.mkdir(exist_ok=True)
    return str(folder)


class TestTheLevels:
    def test_the_store_and_the_service_name_the_same_levels(self) -> None:
        assert agent_db.COMMAND_LEVELS == levels.LEVELS == ("ask", "auto", "full")

    def test_an_api_model_asks_at_every_level_but_full_access(self) -> None:
        from services.agent import approval_levels as al

        verdicts = [al.decide(level, al.ToolClass.COMMAND, levels.API) for level in levels.LEVELS]

        assert verdicts == [al.Verdict.ASK, al.Verdict.ASK, al.Verdict.RUN]

    @pytest.mark.parametrize("level", ["ask", "auto"])
    def test_a_codex_command_below_full_access_writes_in_its_folder_and_not_in_temp(
        self, level: str
    ) -> None:
        policy = levels.CODEX_POLICIES[level].turn_sandbox("/work")

        assert policy["type"] == "workspaceWrite" and policy["writableRoots"] == ["/work"]
        assert policy["excludeSlashTmp"] is True and policy["excludeTmpdirEnvVar"] is True


@pytest.mark.usefixtures("store")
class TestApproveForMe:
    @pytest.mark.parametrize(
        ("kind", "version", "level"),
        [
            ("claude_code", "2.1.345", "auto"),
            ("claude_code", "2.1.400", "auto"),
            ("claude_code", "2.1.300", "ask"),
            ("claude_code", None, "ask"),
            ("codex", "0.174.0", "auto"),
            ("codex", "0.169.0", "ask"),
        ],
    )
    def test_an_engine_older_than_the_one_checked_asks(
        self, monkeypatch: pytest.MonkeyPatch, kind: str, version: str | None, level: str
    ) -> None:
        monkeypatch.setattr(command_engine, "installed_version", lambda _kind: version)
        grant = levels.CommandGrant(level="auto", folder="/x", bot_id=None, bot_name="b")

        assert command_engine.engine_grant(grant, kind).level == level

    def test_other_levels_are_kept_whatever_the_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(command_engine, "installed_version", lambda _kind: None)
        for level in ("ask", "full"):
            grant = levels.CommandGrant(level=level, folder="/x", bot_id=None, bot_name="b")
            assert command_engine.engine_grant(grant, "claude_code") is grant


@pytest.mark.usefixtures("store")
class TestTheSetting:
    def test_commands_are_off_for_a_new_bot_and_the_built_in_bot(self) -> None:
        bot_id = new_bot()

        for owner in (bot_id, None):
            stored = agent_commands_db.stored_commands(owner, USER)
            assert (stored.on, stored.level, stored.folder) == (False, "ask", None)

    def test_turning_commands_on_starts_at_ask_in_the_bot_s_own_folder(self) -> None:
        bot_id = new_bot()
        agent_db.db_session.query(agent_db.AgBot).filter_by(id=bot_id).update(
            {agent_db.AgBot.command_level: "full", agent_db.AgBot.approval_level: None}
        )
        agent_db.db_session.commit()

        shown = settings.update(bot_id, USER, {"on": True})

        assert (shown["on"], shown["level"], shown["own_folder"]) == (True, "ask", True)
        assert shown["folder"] == str(settings.WORKSPACES / f"bot-{bot_id}")
        assert "broker session" in shown["warning"] and ".env" in shown["warning"]

    def test_turning_commands_off_and_on_keeps_the_bot_s_approval_level(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True})

        full = settings.update(bot_id, USER, {"level": "full"})
        settings.update(bot_id, USER, {"on": False})
        again = settings.update(bot_id, USER, {"on": True})

        assert (full["level"], again["level"]) == ("full", "full")
        assert again["approval_level"] == "full"

    def test_the_built_in_bot_keeps_its_setting_on_its_own_row_with_its_history(self) -> None:
        settings.update(None, USER, {"on": True, "level": "full"})

        stored = agent_commands_db.stored_commands(None, USER)
        assert (stored.on, stored.level) == (True, "full")
        row = agent_db.builtin_bot()
        assert (bool(row.commands_on), str(row.command_level)) == (True, "full")
        keys = [key for (key,) in agent_db.db_session.query(agent_db.AgSetting.key)]
        assert not [key for key in keys if "command" in key]
        changes = agent_db.bot_changes(USER, agent_db.BUILTIN_BOT_KEY) or []
        assert {change["field"] for change in changes} >= {"commands_on", "command_level"}

    def test_a_stored_level_outside_the_list_reads_as_ask(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True})
        agent_db.db_session.query(agent_db.AgBot).filter_by(id=bot_id).update(
            {agent_db.AgBot.command_level: "yolo"}
        )
        agent_db.db_session.commit()

        assert agent_commands_db.stored_commands(bot_id, USER).level == "ask"

    @pytest.mark.parametrize(
        "body",
        [
            {"on": "true"},
            {"on": 1},
            {"level": "custom"},
            {"level": None},
            {"folder": 3},
            {"folder": "relative/path"},
            {"folder": " /padded"},
            {"surprise": True},
        ],
    )
    def test_a_body_of_the_wrong_type_or_shape_is_refused(self, body: dict) -> None:
        bot_id = new_bot()

        with pytest.raises(ValueError):
            settings.update(bot_id, USER, body)

        assert agent_commands_db.stored_commands(bot_id, USER).on is False

    def test_a_folder_inside_openalgo_or_holding_it_is_refused(self) -> None:
        root = settings.PROJECT_ROOT

        for folder in (root, root / "db", root.parent, root / "db" / "agent_workspaces" / "x"):
            assert settings.folder_refusal(str(folder)) is not None

    def test_a_bot_s_own_folder_is_outside_openalgo_so_a_relative_path_misses_its_keys(
        self, tmp_path: Path
    ) -> None:
        local = {"LOCALAPPDATA": str(tmp_path / "local"), "XDG_DATA_HOME": str(tmp_path / "data")}

        for found in (settings.workspaces_root(), settings.workspaces_root(local)):
            own = str(found / "bot-1")
            assert settings.folder_refusal(own) is None
            assert not str(found).startswith(str(settings.PROJECT_ROOT))
        assert str(settings.workspaces_root(local)).startswith(str(tmp_path))

    def test_a_stored_folder_inside_openalgo_runs_no_command(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True})
        inside = str(settings.PROJECT_ROOT / "db" / "agent_workspaces" / "x")
        agent_db.db_session.query(agent_db.AgBot).filter_by(id=bot_id).update(
            {agent_db.AgBot.command_folder: inside}
        )
        agent_db.db_session.commit()

        assert settings.grant_for(bot_id, "Ops", None, USER) is None

    def test_ask_names_what_codex_runs_without_asking(self) -> None:
        (ask,) = [level for level in settings.view(None, USER)["levels"] if level["level"] == "ask"]

        assert "Codex runs the commands it counts as read-only without asking" in ask["hint"]
        assert ".env and the database" in ask["hint"]

    def test_a_change_is_in_the_bot_s_history(self) -> None:
        bot_id = new_bot()

        settings.update(bot_id, USER, {"on": True, "level": "full"})

        history = agent_db.bot_changes(USER, bot_id) or []
        assert {row["summary"] for row in history} >= {
            "Commands: off to on",
            "Approval level: Ask for approval to Full access",
        }

    def test_another_trader_s_bot_is_not_found(self) -> None:
        bot_id = new_bot(OTHER)

        with pytest.raises(agent_commands_db.BotNotFound):
            settings.update(bot_id, USER, {"on": True})

    def test_the_setting_says_on_this_computer_that_openalgo_s_folder_is_not_hidden(
        self,
    ) -> None:
        assert settings.NOT_HIDDEN in settings.view(None, USER)["notes"]


BOX_STATES = [
    sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX),
    sandbox.Status(sandbox.OFF, sandbox.NO_BWRAP),
    sandbox.Status(sandbox.REFUSING, sandbox.SELF_CHECK_FAILED, "/usr/bin/bwrap"),
    sandbox.Status(sandbox.REFUSING, sandbox.USERNS_REFUSED, "/usr/bin/bwrap"),
    sandbox.Status(sandbox.CHECKING),
    sandbox.Status(sandbox.ON, None, "/usr/bin/bwrap"),
]


def link_folder(link: Path, target: Path) -> None:
    """``link`` made a junction (Windows) or a symbolic link to ``target``."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class TestTheFolderItNames:
    @pytest.fixture
    def root(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        made = tmp_path / "openalgo"
        (made / "db").mkdir(parents=True)
        monkeypatch.setattr(settings, "PROJECT_ROOT", made)
        return made

    def test_a_link_or_junction_into_openalgo_is_seen_through(
        self, root: Path, tmp_path: Path
    ) -> None:
        into = tmp_path / "into"
        link_folder(into, root)
        holding = tmp_path / "holding"
        link_folder(holding, tmp_path)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        away = tmp_path / "away"
        link_folder(away, elsewhere)

        assert settings.folder_refusal(str(into)) is not None
        assert settings.folder_refusal(str(into / "work")) is not None
        assert settings.folder_refusal(str(holding / "openalgo" / "db")) is not None
        assert settings.folder_refusal(str(away / "work")) is None

    def test_a_folder_reaching_where_backtests_and_routines_run_is_refused(
        self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import routine_code
        from services.agent.backtest import runner

        temp = tmp_path / "system" / "temp"
        temp.mkdir(parents=True)
        monkeypatch.setattr(tempfile, "tempdir", str(temp))
        running = temp / f"{runner.SCRATCH_PREFIX}abc123"
        running.mkdir()

        assert settings.folder_refusal(str(temp)) is not None
        assert settings.folder_refusal(str(tmp_path / "system")) is not None
        assert settings.folder_refusal(str(running)) is not None
        assert (
            settings.folder_refusal(str(temp / f"{routine_code.SCRATCH_PREFIX}x" / "y")) is not None
        )
        assert settings.folder_refusal(str(temp / "pytest-of-trader" / "work")) is None
        assert settings.folder_refusal(str(tmp_path / "elsewhere")) is None

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
    @pytest.mark.parametrize(
        "form",
        [
            "{root}.\\work",
            "{root} \\work",
            "{root}\\db.\\x",
            "\\\\?\\{root}\\work",
            "//?/{root}\\work",
            "\\\\localhost\\{drive}$\\{rest}\\work",
            "\\\\.\\{root}\\work",
            "{root}\\db::$INDEX_ALLOCATION",
            "{root}\\db:hidden",
        ],
        ids=["dot", "space", "inner-dot", "long", "long-slash", "share", "device", "stream", "ads"],
    )
    def test_a_windows_path_that_names_a_folder_in_disguise_is_refused(
        self, root: Path, form: str
    ) -> None:
        drive, rest = str(root)[0], str(root)[3:]
        folder = form.format(root=root, drive=drive, rest=rest)

        assert settings.folder_refusal(folder) is not None

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
    def test_a_plain_windows_path_outside_openalgo_is_kept_in_any_case(
        self, root: Path, tmp_path: Path
    ) -> None:
        plain = str(tmp_path / "Elsewhere" / "Work.v2")

        assert settings.folder_refusal(plain) is None
        assert settings.folder_refusal(str(root).upper() + "\\WORK") is not None


PEPPER = "5f3c" * 16
CUT_VALUE = "K7M2P9R4T6V3X8Z5" * 4


def _shows_part_of(value: str, text: str) -> bool:
    return any(value[at : at + 4] in text for at in range(len(value) - 3))


class TestSecretsAreHidden:
    @pytest.mark.parametrize("cut", ["start", "end"])
    def test_a_secret_across_the_cut_of_a_finished_command_shows_none_of_itself(
        self, monkeypatch: pytest.MonkeyPatch, cut: str
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", CUT_VALUE)
        monkeypatch.setattr(runner, "HEAD_BYTES", 64)
        monkeypatch.setattr(runner, "TAIL_BYTES", 64)
        for inside in range(1, len(CUT_VALUE)):
            if cut == "start":
                written = "h" * (64 - inside) + CUT_VALUE + "m" * 300
            else:
                written = "h" * 300 + CUT_VALUE + "t" * (64 - len(CUT_VALUE) + inside)
            output = runner._Output(None)
            try:
                output._keep(written.encode())
                shown = output.shown()
            finally:
                output.discard()

            assert "bytes cut" in shown
            assert not _shows_part_of(CUT_VALUE, shown), (inside, shown)

    def test_a_secret_across_the_cut_of_a_codex_command_s_result_shows_none_of_itself(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", CUT_VALUE)
        for inside in range(1, len(CUT_VALUE)):
            written = CUT_VALUE + "y" * (codex_turn.MAX_SHOWN_OUTPUT - inside)

            shown = codex_turn.shown_output(written)

            assert not _shows_part_of(CUT_VALUE, shown), (inside, shown[:80])

    @pytest.mark.parametrize(
        ("ends", "begins"),
        [
            (" api_key=", "ZZsecretvalue123456\n"),
            (' {"api_key": "', 'ZZsecretvalue123456"}\n'),
            (" Authorization: Bearer ", "abcdefghijklmnop1234\n"),
        ],
        ids=["equals", "json", "header"],
    )
    def test_a_name_ending_a_line_cut_at_the_length_held_still_hides_its_value(
        self, ends: str, begins: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.safety.audit import secret_name_kind

        for name in [name for name in os.environ if secret_name_kind(name) is not None]:
            monkeypatch.delenv(name)
        held = HeldLines()

        shown = [held.feed("x" * MAX_HELD_CHARS + ends), held.feed(begins), held.flush()]

        assert begins.strip('"}\n')[:8] not in "".join(shown)
        assert "".join(shown).startswith("x" * 100) and shown[1].endswith("\n")

    def test_a_secret_cut_across_two_pieces_of_output_is_hidden_whole(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
        output = f"API_KEY_PEPPER = '{PEPPER}'\ncopied {PEPPER}\nlast"
        held = HeldLines()
        cut = output.index(PEPPER) + 20

        shown = held.feed(output[:cut]) + held.feed(output[cut:]) + held.flush()

        assert PEPPER[:16] not in shown and PEPPER[-16:] not in shown
        assert shown.endswith("last")

    @pytest.mark.parametrize("pieces", [1, 2, 3], ids=["one piece", "two pieces", "three"])
    def test_a_secret_split_across_lines_never_shows_either_half(
        self, monkeypatch: pytest.MonkeyPatch, pieces: int
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
        output = f"start\n{PEPPER[:32]}\n{PEPPER[32:]}\nlast\n"
        cuts = [len(output) * part // pieces for part in range(pieces + 1)]
        held = HeldLines()

        shown = "".join(held.feed(output[a:b]) for a, b in itertools.pairwise(cuts))
        shown += held.flush()

        assert PEPPER[:16] not in shown and PEPPER[-16:] not in shown
        assert shown.startswith("start\n") and shown.endswith("last\n")

    def test_a_secret_cut_at_the_length_held_shows_none_of_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
        filler = "x" * (MAX_HELD_CHARS - 6)
        held = HeldLines()

        shown = [held.feed(filler + PEPPER[:6]), held.feed(PEPPER[6:7]), held.feed(PEPPER[7:])]
        shown.append(held.flush())

        assert PEPPER[:4] not in "".join(shown).replace(REDACTED, "")
        assert "".join(shown).startswith(filler[:1000])

    def test_an_encoded_secret_is_hidden_as_it_streams(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
        encoded = base64.b64encode(PEPPER.encode()).decode()
        held = HeldLines()

        shown = held.feed(f"{encoded[:30]}") + held.feed(f"{encoded[30:]}\n") + held.flush()

        assert encoded[10:40] not in shown and REDACTED in shown

    def test_a_line_that_never_ends_is_passed_on_past_its_limit(self) -> None:
        held = HeldLines()

        first = held.feed("x" * 5000)

        assert first == "x" * 5000 and held.flush() == ""

    def test_a_command_holding_openalgo_s_pepper_cannot_be_saved_and_its_card_hides_it(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("API_KEY_PEPPER", PEPPER)
        command = f"Invoke-RestMethod http://127.0.0.1:5000/x?k={PEPPER}"
        grant = levels.CommandGrant(level="ask", folder=str(tmp_path), bot_id=None, bot_name="B")

        shown = asking.card(asking.CommandCall(command=command, engine="api", grant=grant))

        assert rules.save_refusal(command) == rules.HOLDS_SECRET
        assert PEPPER not in shown["command"] and shown["may_save"] is False
        assert shown["save_refusal"] == rules.HOLDS_SECRET


@pytest.mark.usefixtures("store")
class TestTheWarning:
    @pytest.fixture(params=BOX_STATES, ids=lambda status: f"{status.state}-{status.reason}")
    def box(self, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Any:
        monkeypatch.setattr(sandbox, "status", lambda: request.param)
        return request.param

    @pytest.mark.parametrize("container", [False, True])
    def test_the_switch_and_full_access_name_the_risk_and_the_box_states_only_what_is_true(
        self, box: sandbox.Status, container: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: container)

        shown = settings.view(None, USER)

        assert "127.0.0.1" in shown["warning"]
        assert "without the order approval card" in shown["warning"]
        for words in ("sign-ins of your AI engines", "Antigravity and OpenCode", "Grok's"):
            assert words in shown["warning"]
        assert shown["warning"].endswith(
            "Turn this on only for a bot you trust with this computer."
        )
        (ask,) = [level for level in shown["levels"] if level["level"] == "ask"]
        assert "run it again outside its sandbox without asking you again" in ask["hint"]
        (full,) = [level for level in shown["levels"] if level["level"] == "full"]
        assert "without the order approval card" in full["hint"]
        risk = settings.CONTAINER_FULL_RISK if container else settings.FULL_RISK
        assert full["hint"] == risk
        assert shown["full_access_confirmation"] == (risk if container else None)
        notes = shown["notes"]
        assert settings.ENGINES_NOT_BOXED in notes
        for risk in (
            settings.ENGINE_CHILDREN,
            settings.ENGINE_SETTINGS_PERSIST,
            settings.ALWAYS_ALLOW_TRUSTS_FILES,
            settings.VAULT_READABLE,
            settings.DISK_NOT_CAPPED,
        ):
            assert risk in notes
        assert (settings.MEMORY_CAP_PARTIAL in notes) is not settings.IS_WINDOWS
        assert (settings.IN_CONTAINER in notes) is container
        assert (settings.CONTAINER_FULL_ONLY in notes) is container
        assert (settings.HIDDEN in notes) is (box.state == sandbox.ON)
        unboxed = box.state == sandbox.OFF
        assert (settings.NOT_HIDDEN in notes) is unboxed
        no_bwrap = box.reason == sandbox.NO_BWRAP
        assert (settings.INSTALL_BWRAP in notes) is (no_bwrap and not container)
        if box.state == sandbox.REFUSING:
            assert (settings.REFUSING[box.reason or ""] in notes) is not container
            assert (settings.CONTAINER_BWRAP_REFUSED in notes) is container
        if box.state == sandbox.ON:
            assert "sign-ins in your home folder are not hidden" in settings.HIDDEN

    @pytest.mark.parametrize("windows", [True, False])
    def test_only_windows_says_codex_runs_commands_in_its_windows_sandbox(
        self, box: sandbox.Status, windows: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "IS_WINDOWS", windows)

        notes = settings.view(None, USER)["notes"]

        assert (settings.CODEX_WINDOWS_SANDBOX in notes) is windows

    @pytest.mark.parametrize("windows", [True, False])
    def test_every_computer_says_what_the_floor_refuses_and_what_it_cannot_see(
        self, box: sandbox.Status, windows: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "IS_WINDOWS", windows)

        notes = settings.view(None, USER)["notes"]

        assert settings.FLOOR in notes and settings.CODEX_SANDBOX_CHECKED in notes
        for words in (
            "a .env file",
            "its key vault",
            "sign-in folder",
            "words only",
            "read-only commands at Ask for approval",
            "own reviewer approves",
            "every Claude Code and Codex command at Full access",
        ):
            assert words in settings.FLOOR

    def test_each_level_below_full_access_names_codex_s_way_out_of_its_sandbox(self) -> None:
        assert "again outside its sandbox without asking you" in settings.LEVEL_HINTS["ask"]
        assert "outside Codex's sandbox, Codex's own reviewer" in settings.LEVEL_HINTS["auto"]

    def test_in_a_container_full_access_says_in_one_sentence_what_a_command_can_do(
        self,
    ) -> None:
        for words in (
            "without a sandbox",
            "without approval cards",
            "OpenAlgo's own files",
            ".env",
            "broker keys",
            "could place an order without the order approval card",
        ):
            assert words in settings.CONTAINER_FULL_RISK
        assert settings.CONTAINER_FULL_RISK.count(". ") == 0
        assert settings.CONTAINER_FULL_RISK.endswith(".")

    def test_a_box_that_cannot_start_refuses_and_never_runs_unboxed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sandbox.sys, "platform", "linux")
        monkeypatch.setattr(sandbox.shutil, "which", lambda _name: "/usr/bin/bwrap")
        monkeypatch.setattr(
            sandbox._subprocess,
            "run",
            lambda *_a, **_k: types.SimpleNamespace(returncode=1),
        )

        found = sandbox._detect()

        assert (found.state, found.reason) == (sandbox.REFUSING, sandbox.USERNS_REFUSED)

    def test_no_bubblewrap_runs_commands_unboxed_with_the_warning(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sandbox.sys, "platform", "linux")
        monkeypatch.setattr(sandbox.shutil, "which", lambda _name: None)

        assert sandbox._detect() == sandbox.Status(sandbox.OFF, sandbox.NO_BWRAP)


@pytest.mark.usefixtures("store")
class TestTheGrant:
    def context(self, conversation_id: int | None) -> ToolContext:
        return ToolContext(api_key="oa-test", user_id=USER, conversation_id=conversation_id)

    def test_no_grant_while_commands_are_off(self) -> None:
        bot_id = new_bot()

        granted = settings.granted(
            self.context(chat(bot_id=bot_id)), bot_id, "Ops", trades_alone=False
        )

        assert granted.commands is None and granted.commands_enabled is False

    def test_a_bot_with_commands_off_names_its_switch_and_its_commands_page(self) -> None:
        bot_id = new_bot()

        granted = settings.granted(
            self.context(chat(bot_id=bot_id)), bot_id, "Ops", trades_alone=False
        )

        assert switches.Switch.BOT_COMMANDS in switches.off_for(granted)
        assert switches.place(switches.Switch.BOT_COMMANDS, bot_id).path == (
            f"/agent?bot={bot_id}&settings=commands"
        )
        told = builder.switches_told(replace(granted, bot_id=bot_id))
        assert any('"Run commands" [bot_commands]' in line for line in told.lines)

    def test_the_built_in_bot_names_it_on_the_trading_panel_too(self) -> None:
        context = replace(self.context(None), surface="chart")

        granted = settings.granted(context, None, "OpenAlgo", trades_alone=False)

        assert switches.Switch.BOT_COMMANDS in switches.off_for(granted)
        assert switches.place(switches.Switch.BOT_COMMANDS).path == "/agent?settings=commands"

    def test_a_voice_turn_runs_no_command_with_commands_on_whatever_its_model(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": "full"})
        context = replace(self.context(chat(bot_id=bot_id)), surface="voice")

        granted = settings.granted(context, bot_id, "Ops", trades_alone=False)

        assert granted.commands is None
        assert "commands" not in {spec.key for spec in agent_tools.select_specs(granted)}
        for kind in ("claude_code", "codex"):
            assert engine_chat.engine_commands(granted, kind) is None

    def test_a_voice_turn_does_not_name_it_since_it_runs_no_command(self) -> None:
        bot_id = new_bot()
        context = replace(self.context(chat(bot_id=bot_id)), surface="voice")

        granted = settings.granted(context, bot_id, "Ops", trades_alone=False)

        assert switches.Switch.BOT_COMMANDS.value not in granted.switches_off

    def test_a_bot_with_commands_on_or_trading_alone_does_not_name_it(self) -> None:
        bot_id = new_bot(may_trade=True)
        context = self.context(chat(bot_id=bot_id))

        alone = settings.granted(context, bot_id, "Ops", trades_alone=True)
        settings.update(bot_id, USER, {"on": True})
        on = settings.granted(context, bot_id, "Ops", trades_alone=False)

        assert switches.Switch.BOT_COMMANDS.value not in alone.switches_off
        assert switches.Switch.BOT_COMMANDS.value not in on.switches_off

    def test_a_chat_follows_its_bot_until_it_has_its_own_level(self) -> None:
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True})
        conversation = chat(bot_id=bot_id)

        first = settings.granted(self.context(conversation), bot_id, "Ops", trades_alone=False)
        agent_commands_db.set_conversation_level(conversation, USER, "ask")
        second = settings.granted(self.context(conversation), bot_id, "Ops", trades_alone=False)

        assert first.commands is not None and first.commands.level == "ask"
        assert second.commands is not None and second.commands.level == "ask"
        assert Path(second.commands.folder).is_dir()

    def test_a_chat_level_cannot_turn_commands_on(self) -> None:
        bot_id = new_bot()
        conversation = chat(bot_id=bot_id)
        agent_commands_db.set_conversation_level(conversation, USER, "full")

        granted = settings.granted(self.context(conversation), bot_id, "Ops", trades_alone=False)

        assert granted.commands is None

    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_a_run_that_trades_alone_runs_no_command_at_any_level(self, level: str) -> None:
        bot_id = new_bot(may_trade=True)
        settings.update(bot_id, USER, {"on": True, "level": level})

        granted = settings.granted(
            self.context(chat(bot_id=bot_id)), bot_id, "Ops", trades_alone=True
        )

        assert granted.commands is None
        offered = {spec.key for spec in agent_tools.select_specs(granted)}
        assert "commands" not in offered

    def test_the_toolkit_is_offered_only_with_a_grant_and_never_to_an_engine(self) -> None:
        bot_id = new_bot(toolkits=["market"])
        settings.update(bot_id, USER, {"on": True})
        bot = bots.by_id(bot_id, USER)
        assert bot is not None
        base = bots.scoped(self.context(chat(bot_id=bot_id)), bot)
        granted = settings.granted(base, bot_id, bot.name, trades_alone=False)

        assert "commands" in {spec.key for spec in agent_tools.select_specs(granted)}
        assert "commands" not in {spec.key for spec in agent_tools.select_specs(base)}
        assert "commands" not in agent_tools.engine_keys()
        assert "commands" not in bots.toolkit_choices()

    @pytest.mark.parametrize("level", levels.LEVELS)
    def test_in_a_container_commands_run_only_at_full_access(
        self, level: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": level, settings.CONFIRMED_FIELD: True})
        conversation = chat(bot_id=bot_id)

        granted = settings.granted(self.context(conversation), bot_id, "Ops", trades_alone=False)

        if level == levels.FULL:
            assert granted.commands is not None and granted.commands.level == levels.FULL
            assert switches.Switch.BOT_COMMAND_LEVEL.value not in granted.switches_off
            return
        assert granted.commands is None
        assert settings.grant_for(bot_id, "Ops", None, USER) is None
        assert "commands" not in {spec.key for spec in agent_tools.select_specs(granted)}
        for kind in ("claude_code", "codex"):
            assert engine_chat.engine_commands(granted, kind) is None
        assert switches.Switch.BOT_COMMAND_LEVEL in switches.off_for(granted)
        assert switches.Switch.BOT_COMMANDS not in switches.off_for(granted)
        assert switches.place(switches.Switch.BOT_COMMAND_LEVEL, bot_id).path == (
            f"/agent?bot={bot_id}&settings=commands"
        )
        told = builder.switches_told(replace(granted, bot_id=bot_id))
        assert any('"Full access" [bot_command_level]' in line for line in told.lines)

    def test_in_a_container_a_chat_below_full_access_names_its_own_level_menu(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        settings.update(bot_id, USER, {"on": True, "level": "full", settings.CONFIRMED_FIELD: True})
        conversation = chat(bot_id=bot_id)
        agent_commands_db.set_conversation_level(conversation, USER, "ask")

        granted = settings.granted(self.context(conversation), bot_id, "Ops", trades_alone=False)

        assert granted.commands is None
        assert granted.switches_off >= {switches.Switch.CHAT_COMMAND_LEVEL.value}
        assert switches.Switch.BOT_COMMAND_LEVEL.value not in granted.switches_off
        menu = switches.place(switches.Switch.CHAT_COMMAND_LEVEL, bot_id)
        assert menu.where == "this chat"
        assert menu.path == ""
        told = builder.switches_told(replace(granted, bot_id=bot_id))
        assert any('"Full access" [chat_level] in this chat.' in line for line in told.lines)

    def test_the_grant_never_comes_from_a_stored_session_state(self) -> None:
        grant = levels.CommandGrant(level="full", folder="/x", bot_id=None, bot_name="b")

        rebuilt = ToolContext.from_session_state({"api_key": "k", "commands": grant})

        assert rebuilt.commands is None


@pytest.mark.usefixtures("store")
class TestSavedCommands:
    def test_only_the_exact_command_in_the_exact_folder_and_kind_matches(self, store: Path) -> None:
        folder = outside(store)
        rules.save(USER, None, "api", folder, "git status")

        assert rules.allows(USER, None, "api", folder, "git status")
        for command in (
            "git status ",
            "git status && git push",
            "git",
            "Git status",
            "git  status",
        ):
            assert not rules.allows(USER, None, "api", folder, command), command
        assert not rules.allows(USER, None, "codex", folder, "git status")
        assert not rules.allows(USER, None, "api", folder + "x", "git status")
        assert not rules.allows(OTHER, None, "api", folder, "git status")
        assert not rules.allows(USER, new_bot(), "api", folder, "git status")

    def test_a_command_holding_a_key_is_never_saved(self, store: Path) -> None:
        command = "curl -H 'Authorization: Bearer sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6'"

        with pytest.raises(ValueError, match="key or password"):
            rules.save(USER, None, "api", outside(store), command)

    @pytest.mark.parametrize("control", ["\u202e", "\u2066", "\u200f"])
    def test_a_command_that_reorders_how_it_is_shown_is_refused(self, control: str) -> None:
        command = f"echo {control}cod.exe"

        assert rules.command_refusal(command) is not None
        assert rules.save_refusal(command) is not None

    def test_saving_twice_keeps_one_rule_and_the_list_has_a_cap(
        self, store: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = outside(store)
        first = rules.save(USER, None, "api", folder, "echo one")
        again = rules.save(USER, None, "api", folder, "echo one")
        monkeypatch.setattr(agent_commands_db, "MAX_RULES_PER_BOT", 2)
        rules.save(USER, None, "api", folder, "echo two")

        assert first.id == again.id
        with pytest.raises(ValueError, match="at most 2"):
            rules.save(USER, None, "api", folder, "echo three")

    def test_deleting_a_bot_deletes_its_rules_and_record(self, store: Path) -> None:
        bot_id = new_bot()
        rules.save(USER, bot_id, "api", outside(store), "echo one")
        agent_commands_db.record_run(_run(bot_id))

        removed, _message = agent_db.delete_bot(bot_id, USER)

        assert removed
        assert agent_commands_db.list_rules(USER, bot_id) == []
        assert agent_commands_db.list_runs(USER, bot_id, 10) == []


def _run(bot_id: int | None, **values: Any) -> CommandRun:
    return CommandRun(
        **{
            "user_id": USER,
            "bot_id": bot_id,
            "conversation_id": None,
            "run_id": "r1",
            "engine": "api",
            "command": "echo hi",
            "folder": "/w",
            "level": "full",
            "approved_by": "level",
            "outcome": "ran",
            "exit_code": 0,
            "duration_ms": 12,
            **values,
        }
    )


@pytest.mark.usefixtures("store")
class TestTheRecord:
    def test_the_record_keeps_the_latest_runs_newest_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(agent_commands_db, "RUNS_KEPT_PER_BOT", 3)
        for index in range(5):
            agent_commands_db.record_run(_run(None, command=f"echo {index}"))

        listed = agent_commands_db.list_runs(USER, None, 10)

        assert [row["command"] for row in listed] == ["echo 4", "echo 3", "echo 2"]
        assert set(listed[0]) >= {
            "command",
            "folder",
            "level",
            "approved_by",
            "outcome",
            "exit_code",
            "duration_ms",
            "conversation_id",
        }


class TestTheRoutes:
    def test_get_and_put_the_built_in_bot_s_setting(self, client: Any) -> None:
        got = client.get(f"{API}/bots/builtin")
        put = client.put(f"{API}/bots/builtin", json={"on": True, "level": "ask"})

        assert got.status_code == 200 and got.get_json()["data"]["on"] is False
        assert put.status_code == 200
        assert (put.get_json()["data"]["on"], put.get_json()["data"]["level"]) == (True, "ask")

    @pytest.mark.parametrize("body", [{"on": "true"}, {"level": "custom"}, ["on"], {"x": 1}])
    def test_wrong_json_is_a_400_and_changes_nothing(self, client: Any, body: Any) -> None:
        response = client.put(f"{API}/bots/builtin", json=body)

        assert response.status_code == 400
        assert agent_commands_db.stored_commands(None, USER).on is False

    def test_another_trader_s_bot_and_chat_answer_404(self, client: Any) -> None:
        theirs = new_bot(OTHER)

        assert client.get(f"{API}/bots/{theirs}").status_code == 404
        assert client.put(f"{API}/bots/{theirs}", json={"on": True}).status_code == 404
        assert client.get(f"{API}/bots/{theirs}/rules").status_code == 404
        assert client.get(f"{API}/bots/{theirs}/runs").status_code == 404
        level = client.put(f"{API}/conversations/{chat(OTHER)}/level", json={"level": "ask"})
        assert level.status_code == 404

    def test_rules_are_saved_listed_and_removed(self, client: Any, store: Path) -> None:
        body = {"engine": "api", "folder": outside(store), "command": "echo hi"}

        saved = client.post(f"{API}/bots/builtin/rules", json=body)
        listed = client.get(f"{API}/bots/builtin/rules")
        rule_id = saved.get_json()["data"]["id"]
        removed = client.delete(f"{API}/bots/builtin/rules/{rule_id}")
        again = client.delete(f"{API}/bots/builtin/rules/{rule_id}")

        assert saved.status_code == 201
        assert [rule["command"] for rule in listed.get_json()["data"]] == ["echo hi"]
        assert (removed.status_code, again.status_code) == (200, 404)

    def test_a_chat_s_own_level_is_set_and_cleared(self, client: Any) -> None:
        conversation = chat()

        set_level = client.put(f"{API}/conversations/{conversation}/level", json={"level": "ask"})
        bad = client.put(f"{API}/conversations/{conversation}/level", json={"level": "root"})
        cleared = client.put(f"{API}/conversations/{conversation}/level", json={"level": None})

        assert (set_level.status_code, bad.status_code, cleared.status_code) == (200, 400, 200)
        assert agent_commands_db.chat_level(conversation, USER) == agent_commands_db.ChatLevel(
            None, None
        )

    def test_a_chat_s_level_is_read_with_its_bot_s(self, client: Any) -> None:
        conversation = chat()
        client.put(f"{API}/bots/builtin", json={"on": True, "level": "full"})
        client.put(f"{API}/conversations/{conversation}/level", json={"level": "ask"})

        mine = client.get(f"{API}/conversations/{conversation}/level")
        theirs = client.get(f"{API}/conversations/{chat(OTHER)}/level")

        assert mine.get_json()["data"] == {
            "conversation_id": conversation,
            "level": "ask",
            "label": "Ask for approval",
            "command_level": "ask",
            "bot_on": True,
            "bot_level": "full",
            "bot_label": "Full access",
            "full_access_confirmation": None,
        }
        assert theirs.status_code == 404

    def test_in_a_container_a_chat_s_level_carries_what_full_access_must_confirm(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        conversation = chat()

        read = client.get(f"{API}/conversations/{conversation}/level")

        assert read.get_json()["data"]["full_access_confirmation"] == settings.CONTAINER_FULL_RISK

    def test_in_a_container_a_bot_moves_to_full_access_only_when_confirmed(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        client.put(f"{API}/bots/{bot_id}", json={"on": True})

        asked = client.put(f"{API}/bots/{bot_id}", json={"level": "full"})
        at_once = client.put(f"{API}/bots/{bot_id}", json={"on": True, "level": "full"})
        wrong = client.put(
            f"{API}/bots/{bot_id}", json={"level": "full", settings.CONFIRMED_FIELD: "yes"}
        )

        assert (asked.status_code, at_once.status_code, wrong.status_code) == (409, 409, 400)
        assert asked.get_json()["message"] == settings.CONTAINER_FULL_RISK
        assert agent_commands_db.stored_commands(bot_id, USER).level == "ask"
        assert settings.grant_for(bot_id, "Ops", {"command_level": None}, USER) is None
        confirmed = client.put(
            f"{API}/bots/{bot_id}", json={"level": "full", settings.CONFIRMED_FIELD: True}
        )
        again = client.put(f"{API}/bots/{bot_id}", json={"level": "full"})
        assert (confirmed.status_code, again.status_code) == (200, 200)
        grant = settings.grant_for(bot_id, "Ops", None, USER)
        assert grant is not None and grant.level == levels.FULL
        recorded = [
            row
            for row in agent_db.bot_changes(USER, bot_id) or []
            if row["field"] == settings.FULL_ACCESS_CHANGE
        ]
        assert [(row["summary"], row["after"]) for row in recorded] == [
            ("Full access confirmed in a container", settings.CONTAINER_FULL_RISK)
        ]

    def test_in_a_container_a_chat_moves_to_full_access_only_when_confirmed(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        client.put(f"{API}/bots/{bot_id}", json={"on": True})
        conversation = chat(bot_id=bot_id)
        level = f"{API}/conversations/{conversation}/level"

        asked = client.put(level, json={"level": "full"})
        wrong = client.put(level, json={"level": "full", settings.CONFIRMED_FIELD: 1})

        assert (asked.status_code, wrong.status_code) == (409, 400)
        assert asked.get_json()["message"] == settings.CONTAINER_FULL_RISK
        assert client.get(level).get_json()["data"]["command_level"] is None
        confirmed = client.put(level, json={"level": "full", settings.CONFIRMED_FIELD: True})
        assert confirmed.status_code == 200
        assert client.get(level).get_json()["data"]["command_level"] == "full"
        recorded = [
            (row["summary"], row["after"])
            for row in agent_db.bot_changes(USER, bot_id) or []
            if row["field"] == settings.FULL_ACCESS_CHANGE
        ]
        assert recorded == [
            (
                f"Full access confirmed in a container for chat {conversation}",
                settings.CONTAINER_FULL_RISK,
            )
        ]

    def test_in_a_container_an_unconfirmed_bot_full_access_never_undoes_a_lower_level(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        bot = f"{API}/bots/{bot_id}"
        client.put(bot, json={"on": True})
        client.put(bot, json={"level": "full", settings.CONFIRMED_FIELD: True})
        client.put(bot, json={"level": "ask"})
        read = agent_commands_db.stored_commands
        stale = agent_commands_db.StoredCommands(on=True, level="full", folder=None)
        monkeypatch.setattr(agent_commands_db, "stored_commands", lambda *_args: stale)

        with pytest.raises(settings.FullAccessUnconfirmed):
            settings.update(bot_id, USER, {"level": "full"})

        assert read(bot_id, USER).level == "ask"

    def test_in_a_container_an_unconfirmed_full_access_never_undoes_a_lower_level(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(install_kind, "in_container", lambda: True)
        bot_id = new_bot()
        client.put(f"{API}/bots/{bot_id}", json={"on": True})
        conversation = chat(bot_id=bot_id)
        level = f"{API}/conversations/{conversation}/level"
        client.put(level, json={"level": "full", settings.CONFIRMED_FIELD: True})
        client.put(level, json={"level": "ask"})
        read = agent_commands_db.chat_level
        stale = agent_commands_db.ChatLevel(level="full", bot_id=bot_id)
        monkeypatch.setattr(agent_commands_db, "chat_level", lambda *_args: stale)

        with pytest.raises(settings.FullAccessUnconfirmed):
            settings.set_chat_level(conversation, USER, "full", confirmed_full=False)

        stored = read(conversation, USER)
        assert stored is not None and stored.level == "ask"

    def test_outside_a_container_full_access_needs_no_confirmation(self, client: Any) -> None:
        bot_id = new_bot()
        conversation = chat(bot_id=bot_id)

        bot = client.put(f"{API}/bots/{bot_id}", json={"on": True, "level": "full"})
        own = client.put(f"{API}/conversations/{conversation}/level", json={"level": "full"})

        assert (bot.status_code, own.status_code) == (200, 200)
        assert not [
            row
            for row in agent_db.bot_changes(USER, bot_id) or []
            if row["field"] == settings.FULL_ACCESS_CHANGE
        ]

    def test_the_runs_route_lists_the_record(self, client: Any) -> None:
        agent_commands_db.record_run(_run(None))

        response = client.get(f"{API}/bots/builtin/runs")

        assert response.status_code == 200
        assert response.get_json()["data"][0]["command"] == "echo hi"


def test_bot_files_and_the_bot_patch_cannot_carry_command_settings() -> None:
    assert not {"commands_on", "command_level", "command_folder"} & set(agent_db.BOT_FIELDS)


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="Linux may have bubblewrap")
def test_the_sandbox_is_off_where_it_cannot_hide_openalgo() -> None:
    sandbox.reset_for_tests()
    try:
        assert sandbox.status() == sandbox.Status(sandbox.OFF, sandbox.NOT_LINUX)
    finally:
        sandbox.reset_for_tests()


def _chunk(frame: dict[str, Any]) -> str:
    return f"data: {json.dumps(frame)}\n\n"


@pytest.mark.usefixtures("store")
class TestAnUnattendedTurn:
    def test_a_command_card_keeps_an_unattended_turn_waiting_as_any_card_does(self) -> None:
        turn = live_turns.LiveTurn(5, USER, True, waits_unwatched=True)
        turn.append(_chunk({"type": "start", "run_id": "r1"}))

        turn.append(_chunk({"type": "engine_request", "request_id": "q1", "kind": "command"}))

        assert turn.abandoned is False and turn.waits_on_trader is True

    def test_a_followed_turn_s_command_card_is_any_other_card(self) -> None:
        turn = live_turns.LiveTurn(5, USER, True)

        turn.append(_chunk({"type": "engine_request", "request_id": "q1", "kind": "command"}))

        assert turn.abandoned is True


@pytest.mark.usefixtures("store")
class TestTheInbox:
    def _ask(self, conversation: int) -> approvals.PendingRequest:
        grant = levels.CommandGrant(level="ask", folder="/x", bot_id=None, bot_name="b")
        call = asking.CommandCall(command="git pull", engine="api", grant=grant)
        asker = approvals.Asker(asking.session_of("r1"), "r1", USER, conversation, "api")
        request = approvals.open_request(asker, asking.request_ask(call), asking.ended)
        asking.opened(request)
        return request

    def test_a_command_card_is_an_inbox_item_that_shows_the_command(self) -> None:
        conversation = chat()
        try:
            request = self._ask(conversation)

            listing = agent_db.inbox_of(USER)
            assert listing is not None
            (item,) = listing.rows
            assert (item["kind"], item["conversation_id"]) == ("approval", conversation)
            assert item["request_id"] == request.request_id
            assert item["card"]["kind"] == "command"
            assert item["card"]["args"]["command"] == "git pull"
        finally:
            approvals.end_session(asking.session_of("r1"), approvals.Source.TURN_END)

    def test_answering_it_settles_the_item_and_a_second_answer_is_refused(self) -> None:
        request = self._ask(chat())

        asking.answer("r1", request.request_id, user_id=USER, allow=False)

        item = agent_db.inbox_item_of(USER, request_id=request.request_id)
        assert item is not None and item["state"] == agent_db.INBOX_SETTLED
        with pytest.raises(inbox.Refused) as refused:
            asking.answer("r1", request.request_id, user_id=USER, allow=False)
        assert refused.value.status == 409

    def test_a_turn_that_ends_first_settles_its_item(self) -> None:
        request = self._ask(chat())

        asking.stop_turn("r1")

        item = agent_db.inbox_item_of(USER, request_id=request.request_id)
        assert item is not None and item["state"] == agent_db.INBOX_SETTLED

    def test_remember_on_a_card_that_is_not_a_command_s_is_refused_as_not_found(self) -> None:
        asker = approvals.Asker("s", "r2", USER, chat(), "codex")
        ask = approvals.Ask(
            kind=approvals.RequestKind.ORDER,
            tool="place_order",
            server=None,
            args={},
            summary="",
            missing=(),
        )
        request = approvals.open_request(asker, ask, lambda _decision: None)
        try:
            with pytest.raises(inbox.Refused) as refused:
                asking.answer("r2", request.request_id, user_id=USER, allow=True, remember_it=True)
            assert refused.value.status == 404
        finally:
            approvals.end_session("s", approvals.Source.TURN_END)
