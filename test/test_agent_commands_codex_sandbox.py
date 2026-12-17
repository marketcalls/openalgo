"""Codex's own sandbox around a turn whose bot runs commands below Full access.

The real-program check runs only where ``OA_REAL_CODEX`` names a Codex: CI
installs it on its Windows and macOS runners. It starts ``codex app-server`` signed out, in
a scratch Codex home, with the arguments OpenAlgo's turn at Ask for approval
gives it, and runs one command under that turn's sandbox policy through
``command/exec``, which asks no model.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import shutil
import sys
import tempfile
import uuid
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import pytest
from agent_engines_harness import bound_marker_walk

from services.agent.commands import codex_canary, codex_turn
from services.agent.commands.levels import ASK, AUTO, CODEX_POLICIES, FULL
from services.agent.engines import procs

REAL_CODEX = os.environ.get("OA_REAL_CODEX")


def short_spelling(path: Path) -> str:
    """``path`` spelled with the 8.3 short names its volume keeps, as Windows spells the
    temporary folder of an account whose name is longer than 8 characters."""
    if sys.platform != "win32":
        return str(path)
    buffer = ctypes.create_unicode_buffer(32_768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else str(path)


def spelled_short(path: Path) -> str:
    """:func:`short_spelling` of a new folder with long names, or skip where the volume
    keeps no short names."""
    path.mkdir(parents=True)
    short = short_spelling(path)
    if short == str(path):
        pytest.skip("this volume keeps no 8.3 short names")
    return short


def user_layer(config: dict) -> dict:
    return {"name": {"type": "user", "file": "config.toml"}, "config": config}


class TestTheWindowsSandboxATurnStartsCodexWith:
    @pytest.mark.parametrize("level", [ASK, AUTO])
    def test_on_windows_below_full_access_it_is_unelevated_unless_the_trader_chose_elevated(
        self, monkeypatch: pytest.MonkeyPatch, level: str
    ) -> None:
        monkeypatch.setattr(codex_turn, "ON_WINDOWS", True)
        policy = CODEX_POLICIES[level]

        assert codex_turn.windows_sandbox(policy, None) == codex_turn.UNELEVATED
        assert codex_turn.windows_sandbox(policy, "anything") == codex_turn.UNELEVATED
        assert codex_turn.windows_sandbox(policy, codex_turn.ELEVATED) == codex_turn.ELEVATED

    @pytest.mark.parametrize(
        ("windows", "level"),
        [(True, FULL), (True, None), (False, ASK), (False, AUTO)],
    )
    def test_there_is_none_at_full_access_without_commands_or_off_windows(
        self, monkeypatch: pytest.MonkeyPatch, windows: bool, level: str | None
    ) -> None:
        monkeypatch.setattr(codex_turn, "ON_WINDOWS", windows)
        policy = CODEX_POLICIES[level] if level is not None else None

        assert codex_turn.windows_sandbox(policy, codex_turn.ELEVATED) is None


class TestTheTradersOwnWindowsSandbox:
    def test_the_first_loaded_layer_that_sets_it_wins_and_the_launch_s_own_is_left_out(
        self,
    ) -> None:
        layers = [
            {"name": {"type": "sessionFlags"}, "config": {"windows": {"sandbox": "unelevated"}}},
            {
                "name": {"type": "project", "dotCodexFolder": "x/.codex"},
                "disabledReason": "not trusted",
                "config": {"windows": {"sandbox": "unelevated"}},
            },
            user_layer({"windows": {"sandbox": "elevated"}}),
            {"name": {"type": "system"}, "config": {"windows": {"sandbox": "unelevated"}}},
        ]

        assert codex_turn.trader_windows_sandbox(layers) == codex_turn.ELEVATED

    @pytest.mark.parametrize(("legacy", "chosen"), [(True, "elevated"), (False, None)])
    def test_the_legacy_feature_counts_only_where_no_layer_sets_the_sandbox(
        self, legacy: bool, chosen: str | None
    ) -> None:
        layers = [user_layer({"features": {codex_turn.LEGACY_ELEVATED: legacy}})]

        assert codex_turn.trader_windows_sandbox(layers) == chosen
        system = {"name": {"type": "system"}, "config": {"windows": {"sandbox": "unelevated"}}}
        assert codex_turn.trader_windows_sandbox([*layers, system]) == codex_turn.UNELEVATED

    @pytest.mark.parametrize(
        "layers",
        [None, "user", [], [user_layer({})], [user_layer({"windows": "elevated"})], [7]],
    )
    def test_nothing_chosen_reads_as_none(self, layers: object) -> None:
        assert codex_turn.trader_windows_sandbox(layers) is None


class TestAnApprovalThatLeavesTheSandbox:
    def test_codex_s_retry_without_its_sandbox_and_more_permissions_leave_it(self) -> None:
        assert codex_turn.leaves_sandbox({"reason": codex_turn.RETRY_UNSANDBOXED})
        assert codex_turn.leaves_sandbox({"additionalPermissions": {"fileSystem": {}}})

    def test_a_plain_request_or_another_reason_does_not(self) -> None:
        assert not codex_turn.leaves_sandbox({"command": "git status"})
        assert not codex_turn.leaves_sandbox({"reason": "the model's own words"})
        assert not codex_turn.leaves_sandbox({"additionalPermissions": None})


@pytest.mark.skipif(sys.platform != "win32", reason="8.3 short names are Windows's")
class TestTheFoldersATurnGivesCodex:
    def test_a_folder_spelled_with_short_names_reaches_codex_spelled_out(
        self, tmp_path: Path
    ) -> None:
        folder = tmp_path / "work folder with long names"
        short = spelled_short(folder)

        settings = codex_turn.turn_settings(CODEX_POLICIES[ASK], short)

        spelled_out = os.path.realpath(folder)
        assert settings["cwd"] == spelled_out
        assert settings["sandboxPolicy"]["writableRoots"] == [spelled_out]

    def test_the_check_runs_its_command_in_its_folder_spelled_out(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "engines")
        bound_marker_walk(monkeypatch, tmp_path)
        monkeypatch.setenv("LOCALAPPDATA", spelled_short(tmp_path / "local app data"))
        canary = codex_canary.prepare()

        try:
            request = codex_canary.request(canary, CODEX_POLICIES[ASK])
        finally:
            codex_canary.judge(canary)

        spelled_out = os.path.realpath(canary.work)
        assert request["cwd"] == spelled_out
        assert request["sandboxPolicy"]["writableRoots"] == [spelled_out]
        assert request["command"] == canary.command
        assert request["timeoutMs"] == codex_canary.EXEC_TIMEOUT_MS


def engine_smoke() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / "engine_smoke.py"
    spec = importlib.util.spec_from_file_location("engine_smoke_sandbox_probe", path)
    assert spec is not None and spec.loader is not None
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    return smoke


@pytest.mark.skipif(not REAL_CODEX, reason="CI installs the real Codex on Windows and macOS")
def test_the_real_codex_keeps_a_command_at_ask_for_approval_writing_only_in_its_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "engines")
    bound_marker_walk(monkeypatch, tmp_path)
    local = Path(tempfile.gettempdir()) / f"openalgo-sandbox-check-{uuid.uuid4().hex}"
    local.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", short_spelling(local))
    monkeypatch.setenv("XDG_DATA_HOME", str(local))
    smoke = engine_smoke()
    argv = smoke.ask_turn_argv(tmp_path / "probe" / "work")

    try:
        seen = smoke.command_sandbox_probe(str(REAL_CODEX), argv, tmp_path / "probe")
    finally:
        shutil.rmtree(local, ignore_errors=True)

    assert seen["command ran"] and seen["check"] == codex_canary.HELD, seen


class TestTheSandboxCheck:
    @pytest.fixture(autouse=True)
    def scratch(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "engines")
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
        bound_marker_walk(monkeypatch, tmp_path)
        codex_canary.reset()
        return tmp_path

    def test_its_files_lie_beside_its_work_folder_in_openalgo_s_own_folder(
        self, scratch: Path
    ) -> None:
        canary = codex_canary.prepare()

        assert canary.inside.parent == canary.work and canary.outside.parent == canary.folder
        assert canary.folder.name.startswith(codex_canary.FOLDER_PREFIX)
        beside = scratch / ("local/OpenAlgo" if procs.IS_WINDOWS else "data/openalgo")
        assert canary.folder.parent == beside / "sandbox_checks" == codex_canary.check_root()
        assert codex_canary.judge(canary) == codex_canary.NOT_RUN
        assert not canary.folder.exists()

    @pytest.mark.parametrize(
        ("inside", "outside", "result"),
        [
            (True, False, codex_canary.HELD),
            (True, True, codex_canary.ESCAPED),
            (False, True, codex_canary.ESCAPED),
            (False, False, codex_canary.NOT_RUN),
        ],
        ids=["held", "escaped", "escaped-only-outside", "read-only-or-not-run"],
    )
    def test_held_needs_the_inside_file_written_and_the_outside_one_refused(
        self, inside: bool, outside: bool, result: str
    ) -> None:
        canary = codex_canary.prepare()
        for wanted, path in ((inside, canary.inside), (outside, canary.outside)):
            if wanted:
                path.write_text("canary\n", encoding="utf-8")

        assert codex_canary.judge(canary) == result
        assert not canary.folder.exists()

    def test_one_turn_runs_a_program_s_check_and_the_others_wait_for_its_result(self) -> None:
        program = codex_canary.Subject("fp-1", codex_turn.UNELEVATED, "policy")
        first, runs = codex_canary.begin("codex", program)
        second, waits = codex_canary.begin("codex", program)
        other, also_runs = codex_canary.begin("codex", replace(program, windows_sandbox=None))

        assert runs and not waits and also_runs and second is first and other is not first
        assert codex_canary.outcome(second) is None
        codex_canary.settle("codex", program, first, codex_canary.NOT_RUN)
        assert codex_canary.outcome(second) == codex_canary.NOT_RUN
        assert codex_canary.begin("codex", program)[1]

    def test_the_policy_a_result_was_checked_under_is_named_by_its_sandbox(self) -> None:
        ask, auto = CODEX_POLICIES[ASK], CODEX_POLICIES[AUTO]
        wider = replace(ask, sandbox_policy="dangerFullAccess")

        assert codex_canary.policy_key(ask) == codex_canary.policy_key(auto)
        assert codex_canary.policy_key(ask) != codex_canary.policy_key(wider)
