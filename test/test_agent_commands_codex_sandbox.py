"""Codex's own sandbox around a turn whose bot runs commands below Full access.

The real-program check runs only where ``OA_REAL_CODEX`` names a Codex: CI
installs it on its Windows and macOS runners. It starts ``codex app-server`` signed out, in
a scratch Codex home, with the arguments OpenAlgo's turn at Ask for approval
gives it, and runs one command under that turn's sandbox policy through
``command/exec``, which asks no model.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType

import pytest
from agent_engines_harness import bound_marker_walk

from services.agent.commands import codex_turn
from services.agent.commands.levels import ASK, AUTO, CODEX_POLICIES, FULL
from services.agent.engines import procs

REAL_CODEX = os.environ.get("OA_REAL_CODEX")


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
    smoke = engine_smoke()
    argv = smoke.ask_turn_argv(tmp_path / "probe" / "work")

    seen = smoke.command_sandbox_probe(str(REAL_CODEX), argv, tmp_path / "probe")

    assert seen["command ran"] and seen["wrote in its folder"], seen
    assert seen["wrote outside its folder"] is False, seen
