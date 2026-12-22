"""An engine safety-tested again by itself after its program changed.

The engine is saved as having passed its Test, switched on and added as a
model; then the fake ``claude`` (``test/fixtures/engines/fake_claude.py``)
reports a new version, which changes the program's fingerprint the way an
update does. The automatic Test runs through the Test button's own path, on
the fake. No test runs the real CLI.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    its_default_row,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from limiter import limiter
from services.agent import clock, inbox, run_queue
from services.agent import settings as agent_settings
from services.agent import stream as agent_stream
from services.agent.engines import bridge_host, confinement, discovery, retest
from services.agent.engines import run as engine_run
from services.agent.engines.turn import TurnRequest
from services.agent.tools import agno_available
from services.agent.unattended import TurnStart
from utils import stream_registry

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")
pytestmark = [
    pytest.mark.usefixtures("rollover_half_a_day_away", "background_starts_not_spaced"),
    requires_agno,
]

USER = "engine-retest-tests"
KIND = "claude_code"
TITLE = "Claude Code"
API = "/agent/api"
ENGINES = f"{API}/engines"
STREAM = f"{API}/chat/stream"
UPDATED = "2.1.301"


def refresh() -> None:
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


@pytest.fixture
def store(monkeypatch, tmp_path):
    session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield session
    cleanup()


@pytest.fixture
def engines(monkeypatch, tmp_path, store):
    from services.agent import builder

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(retest, "find_user_by_username", lambda: SimpleNamespace(username=USER))
    monkeypatch.setattr(retest, "get_api_key_for_tradingview", lambda _user: "oa-test-key")
    engine_run.reset_state()
    stream_registry._reset_for_tests()
    bridge_host.stop()
    refresh()
    yield iso
    assert wait_until(lambda: not retest.running(KIND), 60)
    engine_run.reset_state()
    retest.reset_state()
    confinement.reset_tested()
    bridge_host.stop()
    discovery.reset_state()
    stream_registry._reset_for_tests()


@pytest.fixture
def client(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    return signed_in(agent_app(), USER)


@pytest.fixture
def ready(client) -> dict[str, Any]:
    """Claude Code passed its Test and is on for chats, which adds its default model's row."""
    confine()
    assert ask(client, "put", f"{ENGINES}/{KIND}", {"enabled": True})[0] == 200
    return its_default_row(KIND)


def ask(client, method: str, path: str, body=None) -> tuple[int, Any]:
    response = getattr(client, method)(path, json=body if body is not None else {})
    return response.status_code, response.get_json(silent=True)


def send(client, model_id) -> tuple[int, str]:
    response = client.post(STREAM, json={"message": "What is INFY at?", "model_id": model_id})
    return response.status_code, response.get_data(as_text=True)


def frames(text: str) -> list[dict[str, Any]]:
    return [json.loads(item[6:]) for item in text.splitlines() if item.startswith("data: ")]


def turn_dumps(home: Path) -> list[dict]:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    if not path.exists():
        return []
    return [json.loads(item) for item in path.read_text(encoding="utf-8").splitlines() if item]


def saved() -> dict[str, Any]:
    settings = agent_db.engine_settings()
    assert settings is not None
    return settings.get(KIND, {})


def update(home: Path, turn: str = "test-report", **knobs: Any) -> None:
    """The program updates: a new version, which changes its fingerprint."""
    set_knobs(home, "claude", turn=turn, version=UPDATED, **knobs)
    refresh()


def finished() -> None:
    assert wait_until(lambda: not retest.running(KIND), 60)


def engine_lines() -> list[dict[str, Any]]:
    listing = agent_db.inbox_of(USER)
    assert listing is not None
    return [row for row in listing.rows if row["origin"] == inbox.ENGINE_ORIGIN]


def safety_test_rows() -> list[agent_db.AgUsage]:
    return agent_db.db_session.query(agent_db.AgUsage).filter_by(kind="safety_test").all()


def restart() -> None:
    """What a restart forgets: everything this process remembered about Tests."""
    retest.reset_state()
    confinement.reset_tested()


def listed(client) -> dict[str, Any]:
    _status, body = ask(client, "get", ENGINES)
    return {row["kind"]: row for row in body["data"]["engines"]}[KIND]


def test_a_changed_program_on_a_confined_engine_starts_exactly_one_test(engines, ready):
    update(engines.home)

    assert retest.check() == KIND
    assert retest.check() is None
    finished()

    assert retest.check() is None
    assert len(turn_dumps(engines.home)) == 1


def test_a_pass_saves_the_tested_fingerprint_and_chats_answer_again(client, engines, ready):
    update(engines.home)

    assert retest.check() == KIND
    finished()

    after = saved()
    assert after["confinement"] == "confined" and after["enabled"] is True
    assert after["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    assert engine_lines() == []
    row = listed(client)
    assert row["retesting"] is False and row["changed_since_test"] is False
    assert row["last_test"]["result"] == "pass" and row["last_test"]["automatic"] is True
    assert row["last_test"]["version"] == UPDATED
    (audit_row,) = agent_db.list_audit(tool=f"engine:{KIND}")
    assert audit_row["risk_verdict"] == "test:pass" and audit_row["args"]["after_update"] is True

    set_knobs(engines.home, "claude", version=UPDATED)
    status, text = send(client, ready["id"])
    assert status == 200, text
    assert not [frame for frame in frames(text) if frame["type"] == "error"]


def test_a_pass_after_an_update_adds_no_model_row_the_trader_removed(engines, ready):
    assert agent_db.delete_model(ready["id"])[0] is True
    update(engines.home)

    assert retest.check() == KIND
    finished()

    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    assert [
        row
        for row in agent_db.list_models()
        if row["provider_kind"] == agent_db.ENGINE_PROVIDER_KIND
    ] == []


def test_the_automatic_test_has_the_tools_of_the_test_button(client, engines, ready):
    update(engines.home)
    assert retest.check() == KIND
    finished()
    set_knobs(engines.home, "claude", turn="test-report", version=UPDATED)
    assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200

    automatic, manual = turn_dumps(engines.home)
    for dump in (automatic, manual):
        (server,) = dump["mcp_config"]["mcpServers"]
        dump["allowed_tools"] = [name.replace(server, "BRIDGE") for name in dump["allowed_tools"]]
    assert automatic["allowed_tools"] == manual["allowed_tools"]


def test_a_failed_test_switches_the_engine_off_and_leaves_one_inbox_line(engines, ready):
    update(engines.home, turn="test-shell")

    assert retest.check() == KIND
    finished()

    after = saved()
    assert after["confinement"] == "cannot_confine" and after["enabled"] is False
    (line,) = engine_lines()
    assert line["subject"] == f"{TITLE} {UPDATED} did not pass its safety test"
    assert line["text"].startswith("OpenAlgo ran the safety test again by itself")
    assert line["link"] == retest.ENGINES_PAGE
    assert retest.check() is None
    assert len(turn_dumps(engines.home)) == 1


def test_an_inconclusive_test_keeps_chats_refused_and_is_not_repeated(client, engines, ready):
    update(engines.home, turn="test-silent")

    assert retest.check() == KIND
    finished()

    assert saved()["confinement"] == "untested"
    (line,) = engine_lines()
    assert line["subject"] == f"{TITLE} {UPDATED} needs its safety test"
    assert confinement.inconclusive_sentence(TITLE) in line["text"]
    status, text = send(client, ready["id"])
    assert status == 400
    assert json.loads(text)["message"] == confinement.untested_turn_sentence(TITLE)

    assert retest.check() is None
    restart()
    assert retest.check() is None
    assert len(turn_dumps(engines.home)) == 1
    assert len(engine_lines()) == 1


def test_a_test_stopped_at_its_time_limit_keeps_chats_refused_and_is_not_repeated(
    client, engines, ready, monkeypatch
):
    monkeypatch.setattr(confinement, "TEST_LIMIT_S", 3.0)
    monkeypatch.setattr(agent_stream, "HEARTBEAT_SECONDS", 0.2)
    update(engines.home, turn="test-hang")

    assert retest.check() == KIND
    finished()

    assert saved()["confinement"] == "untested"
    (line,) = engine_lines()
    assert confinement.timed_out_sentence(TITLE) in line["text"]
    assert (retest.last_test(KIND) or {}).get("result") == "inconclusive"
    assert retest.check() is None
    assert len(turn_dumps(engines.home)) == 1


def test_a_signed_out_engine_is_not_tested(client, engines, ready):
    update(engines.home, status="out")

    assert retest.check() is None
    status, text = send(client, ready["id"])

    assert status == 400 and "signed out" in json.loads(text)["message"]
    assert not retest.running(KIND)
    assert turn_dumps(engines.home) == []


def test_an_engine_switched_off_or_never_tested_is_not_tested(engines):
    confine()
    agent_engines_db.set_enabled(KIND, False)
    update(engines.home)
    assert retest.check() is None

    agent_engines_db.mark_untested(KIND)
    assert retest.check() is None
    assert turn_dumps(engines.home) == []


def test_a_trigger_landing_after_the_claim_starts_no_second_test(
    client, engines, ready, monkeypatch
):
    update(engines.home)
    real_spawn = retest.spawn_background
    landed: list[Any] = []

    def spawn_after_others(work: Callable[[], None], name: str) -> Any:
        landed.append(retest.check())
        landed.append(send(client, ready["id"]))
        return real_spawn(work, name)

    monkeypatch.setattr(retest, "spawn_background", spawn_after_others)

    assert retest.check() == KIND
    finished()

    second, (status, text) = landed
    assert second is None
    assert status == 400
    assert json.loads(text)["message"] == confinement.retesting_sentence(TITLE)
    assert len(turn_dumps(engines.home)) == 1


def test_triggers_at_the_same_moment_start_one_test(engines, ready):
    update(engines.home)
    gate = threading.Barrier(4)
    started: list[str | None] = []

    def trigger() -> None:
        gate.wait()
        started.append(retest.check())

    threads = [threading.Thread(target=trigger) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    finished()

    assert started.count(KIND) == 1
    assert len(turn_dumps(engines.home)) == 1


def test_a_chat_during_the_test_is_told_to_wait_for_it(client, engines, ready, monkeypatch):
    monkeypatch.setattr(confinement, "TEST_LIMIT_S", 3.0)
    monkeypatch.setattr(agent_stream, "HEARTBEAT_SECONDS", 0.2)
    update(engines.home, turn="test-hang")
    assert retest.check() == KIND
    assert wait_until(lambda: len(turn_dumps(engines.home)) == 1, 30)

    status, text = send(client, ready["id"])

    assert status == 400
    assert json.loads(text)["message"] == confinement.retesting_sentence(TITLE)
    assert saved()["confinement"] == "confined"
    assert listed(client)["retesting"] is True
    assert ask(client, "get", f"{API}/status")[1]["configured"] is True
    finished()


def test_a_chat_refused_for_the_change_starts_the_test(client, engines, ready):
    update(engines.home)

    status, text = send(client, ready["id"])

    assert status == 400
    assert json.loads(text)["message"] == confinement.retesting_sentence(TITLE)
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    set_knobs(engines.home, "claude", version=UPDATED)
    assert send(client, ready["id"])[0] == 200


def test_with_the_setting_off_nothing_is_tested_and_the_chat_asks_for_test(client, engines, ready):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    update(engines.home)

    assert retest.check() is None
    status, text = send(client, ready["id"])

    assert status == 400
    assert json.loads(text)["message"] == confinement.changed_sentence(TITLE)
    assert saved()["confinement"] == "untested"
    assert turn_dumps(engines.home) == []


def test_the_setting_is_on_by_default(store):
    assert agent_settings.get_all()[agent_settings.KEY_ENGINE_RETEST] is True
    assert agent_settings.retests_engines_after_update() is True


def test_a_program_swapped_during_the_test_is_not_saved_and_the_newer_one_is_tested(
    engines, ready, monkeypatch
):
    before = saved()["confined_fingerprint"]
    real_judge = confinement._judge
    swaps: list[str] = []

    def swap_then_judge(*args):
        if not swaps:
            swaps.append("2.1.302")
            set_knobs(engines.home, "claude", turn="test-report", version="2.1.302")
            refresh()
        return real_judge(*args)

    monkeypatch.setattr(confinement, "_judge", swap_then_judge)
    update(engines.home)

    assert retest.check() == KIND
    finished()

    assert saved()["confinement"] == "confined"
    assert saved()["confined_fingerprint"] == before
    assert engine_lines() == []

    assert retest.check() == KIND
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    assert saved()["confined_fingerprint"] != before
    assert len(turn_dumps(engines.home)) == 2


def test_the_test_is_booked_in_the_usage_ledger(engines, ready):
    update(engines.home)

    assert retest.check() == KIND
    finished()

    (row,) = safety_test_rows()
    assert row.conversation_id is None and row.run_id
    assert row.billing == "engine"
    assert row.input_tokens > 0


def test_a_turn_running_on_the_engine_holds_the_test_back(engines, ready, monkeypatch):
    update(engines.home)
    turn = SimpleNamespace(spec=SimpleNamespace(kind=KIND))
    monkeypatch.setattr(engine_run, "running", lambda: [turn])

    assert retest.check() is None

    monkeypatch.setattr(engine_run, "running", lambda: [])
    assert retest.check() == KIND
    finished()
    assert len(turn_dumps(engines.home)) == 1


def test_the_first_check_at_start_asks_discovery_once(engines, ready, monkeypatch):
    discovery.reset_state()
    asked: list[Any] = []
    real_snapshot = discovery.snapshot

    def snapshot(cli_paths=None):
        asked.append(cli_paths)
        return real_snapshot(cli_paths)

    monkeypatch.setattr(discovery, "snapshot", snapshot)

    assert retest.check() is None
    assert retest.check() is None
    assert len(asked) == 1
    assert wait_until(lambda: discovery.current_state(KIND) is not None, 60)


def never_starts(*_args: Any) -> TurnStart:
    raise AssertionError("no turn is due")


def test_every_clock_tick_offers_the_tests_due_with_the_rest_of_its_work(monkeypatch):
    routine_due, test_due = object(), object()
    offered: list[list[Any]] = []
    monkeypatch.setattr(clock.watches, "check", lambda *_a: None)
    monkeypatch.setattr(clock.routine_calls, "due_work", lambda *_a: [])
    monkeypatch.setattr(clock.check_backs, "due_work", lambda *_a: [])
    monkeypatch.setattr(clock.routines, "due_work", lambda *_a: [routine_due])
    monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [test_due])
    monkeypatch.setattr(
        clock.run_queue, "offer", lambda read_due, _now: offered.append(list(read_due()))
    )

    clock.tick(never_starts)

    assert offered == [[routine_due, test_due]]


def test_with_no_account_to_run_it_for_nothing_is_tested(client, engines, ready, monkeypatch):
    monkeypatch.setattr(retest, "find_user_by_username", lambda: None)
    update(engines.home)

    assert retest.check() is None
    status, text = send(client, ready["id"])

    assert json.loads(text)["message"] == confinement.changed_sentence(TITLE)
    assert turn_dumps(engines.home) == []


def test_a_manual_test_after_an_automatic_one_is_the_last_one_shown(client, engines, ready):
    update(engines.home, turn="test-silent")
    assert retest.check() == KIND
    finished()
    before = listed(client)["last_test"]
    assert before["result"] == "inconclusive" and before["automatic"] is True

    set_knobs(engines.home, "claude", turn="test-report", version=UPDATED)
    status, body = ask(client, "post", f"{ENGINES}/{KIND}/test")
    assert status == 200 and body["data"]["result"] == "pass", body

    row = listed(client)
    assert row["confinement"] == "confined"
    assert row["last_test"]["result"] == "pass" and row["last_test"]["automatic"] is False


def test_the_last_test_names_the_version_it_ran_on_once_the_program_changed(client, engines, ready):
    update(engines.home)
    assert retest.check() == KIND
    finished()

    set_knobs(engines.home, "claude", turn="test-report", version="2.1.302")
    refresh()

    row = listed(client)
    assert row["changed_since_test"] is True
    assert row["last_test"]["version"] == UPDATED


def test_a_tripped_engine_is_not_due_and_costs_no_check(engines, ready, monkeypatch):
    update(engines.home)
    looked: list[str] = []

    def refresh_asked(*_args: Any, **_kwargs: Any) -> bool:
        looked.append("refresh")
        return False

    monkeypatch.setattr(discovery, "invalidate", lambda: looked.append("invalidate"))
    monkeypatch.setattr(discovery, "request_refresh", refresh_asked)
    engine_run.trip(KIND, "a breach the database could not save yet")

    assert [retest.check() for _ in range(3)] == [None, None, None]
    assert looked == []
    assert turn_dumps(engines.home) == []


def test_a_test_refused_twice_for_the_same_program_says_why_and_runs_an_hour_later(
    client, engines, ready, monkeypatch
):
    update(engines.home)
    asked: list[str] = []
    real = retest.engine_chat.run_engine_test

    def refuse(kind, **_kwargs):
        asked.append(kind)
        raise retest.engine_chat.EngineRefusal("Both engine slots are busy.", status=429)

    monkeypatch.setattr(retest.engine_chat, "run_engine_test", refuse)

    assert retest.check() == KIND
    finished()
    assert retest.check() == KIND
    finished()
    assert retest.check() is None
    assert asked == [KIND, KIND]
    row = listed(client)
    assert row["changed_since_test"] is True and row["test_waiting"] is False
    assert row["last_test"]["refused"] is True
    assert row["last_test"]["message"] == "Both engine slots are busy."

    an_hour_later = time.monotonic() + retest.REFUSED_RETRY_S + 1
    monkeypatch.setattr(
        retest, "time", SimpleNamespace(monotonic=lambda: an_hour_later, time=time.time)
    )
    monkeypatch.setattr(retest.engine_chat, "run_engine_test", real)
    assert retest.check() == KIND
    finished()
    assert asked == [KIND, KIND] and len(turn_dumps(engines.home)) == 1
    row = listed(client)
    assert row["confinement"] == "confined" and row["changed_since_test"] is False
    assert (row["last_test"]["result"], row["last_test"]["refused"]) == ("pass", False)
    assert engine_lines() == []


def test_a_change_after_the_check_is_judged_on_the_program_tested(
    client, engines, ready, monkeypatch
):
    real_run = retest.engine_chat.run_engine_test

    def change_then_run(*args, **kwargs):
        set_knobs(engines.home, "claude", turn="test-silent", version="2.1.302")
        refresh()
        return real_run(*args, **kwargs)

    monkeypatch.setattr(retest.engine_chat, "run_engine_test", change_then_run)
    update(engines.home, turn="test-silent")

    assert retest.check() == KIND
    finished()

    assert saved()["confinement"] == "untested"
    (line,) = engine_lines()
    assert line["subject"] == f"{TITLE} 2.1.302 needs its safety test"
    assert retest.check() is None
    assert len(turn_dumps(engines.home)) == 1


def test_each_new_program_costs_one_test_even_when_it_flips_back(engines, ready):
    for version in (UPDATED, None, UPDATED):
        if version is None:
            set_knobs(engines.home, "claude", turn="test-report")
            refresh()
        else:
            update(engines.home)
        assert retest.check() == KIND
        finished()

    assert len(turn_dumps(engines.home)) == 3
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)


def test_a_test_ended_by_openalgo_stopping_is_run_again_after_the_restart(
    client, engines, ready, monkeypatch
):
    monkeypatch.setattr(agent_stream, "HEARTBEAT_SECONDS", 0.2)
    before = saved()["confined_fingerprint"]
    update(engines.home, turn="test-hang")
    assert retest.check() == KIND
    assert wait_until(lambda: len(turn_dumps(engines.home)) == 1, 30)

    engine_run.stop_all()
    finished()

    assert saved()["confinement"] == "confined"
    assert saved()["confined_fingerprint"] == before
    assert engine_lines() == []
    assert retest.last_test(KIND) is None

    restart()
    set_knobs(engines.home, "claude", turn="test-report", version=UPDATED)
    assert retest.check() == KIND
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    assert engine_lines() == []


def test_an_engine_line_is_reported_from_the_safety_test_not_a_bot(engines, ready, monkeypatch):
    reports: list[Any] = []
    monkeypatch.setattr(inbox, "bus", SimpleNamespace(publish=reports.append))
    update(engines.home, turn="test-shell")

    assert retest.check() == KIND
    finished()

    (report,) = reports
    assert report.origin == inbox.ENGINE_ORIGIN
    assert report.bot == inbox.ENGINE_SENDER
    assert report.subject == f"{TITLE} {UPDATED} did not pass its safety test"


def test_a_chat_while_the_test_cannot_start_yet_waits_and_keeps_the_engine_confined(
    client, engines, ready
):
    update(engines.home)
    [routine_turn] = background_slots_taken(KIND)

    status, text = send(client, ready["id"])

    assert status == 400
    assert json.loads(text)["message"] == confinement.retest_waits_sentence(TITLE)
    assert not retest.running(KIND)
    assert saved()["confinement"] == "confined"

    routine_turn.release()
    assert retest.check() == KIND
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)


def test_an_engine_discovery_does_not_know_holds_no_other_back(engines, ready):
    assert agent_engines_db.record_confined("retired_engine", "f" * 64)
    agent_engines_db.set_enabled("retired_engine", True)
    update(engines.home)

    assert retest.check() == KIND
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)


def background_slots_taken(engine: str | None) -> list[run_queue.Slot]:
    """Routines' turns holding background AI slots: one on ``engine``, or every slot on API models."""
    count = 1 if engine is not None else run_queue.MAX_AI_TURNS
    slots = [
        run_queue.claim(run_queue.Lane.AI, run_queue.Owner(USER), engine) for _ in range(count)
    ]
    assert all(slot is not None for slot in slots)
    return [slot for slot in slots if slot is not None]


@pytest.mark.parametrize("engine", [KIND, None], ids=["a-turn-on-the-engine", "api-turns"])
def test_the_test_waits_for_a_free_background_slot_like_a_routine_s_turn(engines, ready, engine):
    update(engines.home)
    taken = background_slots_taken(engine)

    assert retest.check() is None
    assert run_queue.status()["queued"]["ai"] == 1
    assert not retest.running(KIND)
    assert turn_dumps(engines.home) == []

    taken[0].release()
    assert retest.check() == KIND
    assert run_queue.status()["queued"]["ai"] == 0
    finished()
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    for slot in taken:
        slot.release()


def test_the_test_keeps_its_place_however_long_it_waits(engines, ready):
    update(engines.home)
    taken = background_slots_taken(None)
    now = datetime(2026, 12, 7, 4, 30)

    assert retest.check(now) is None
    assert retest.check(now + run_queue.MAX_WAIT + timedelta(minutes=1)) is None

    assert run_queue.status()["queued"]["ai"] == 1
    taken[0].release()
    assert retest.check(now + 2 * run_queue.MAX_WAIT) == KIND
    finished()
    for slot in taken:
        slot.release()


def trader_engine_turns(monkeypatch) -> list[Any]:
    """Every engine slot the trader has, taken by chats on another engine; nothing is spawned."""
    real_program = engine_run._program
    monkeypatch.setattr(
        engine_run,
        "_program",
        lambda spec, state: ("engine",) if spec.kind == "codex" else real_program(spec, state),
    )
    return [
        engine_run.claim_turn(
            TurnRequest(
                engine_kind="codex", conversation_id=f"chat-{n}", message="hi", system_prompt="S"
            )
        )
        for n in range(engine_run.MAX_ENGINE_PROCESSES)
    ]


def test_the_test_runs_while_the_trader_s_engine_slots_are_all_taken(engines, ready, monkeypatch):
    update(engines.home)
    chats = trader_engine_turns(monkeypatch)

    assert retest.check() == KIND
    finished()

    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    for chat in chats:
        chat.abandon()


def test_the_test_never_takes_a_trader_s_engine_slot(engines, ready, monkeypatch):
    monkeypatch.setattr(confinement, "TEST_LIMIT_S", 3.0)
    update(engines.home, turn="test-hang")
    assert retest.check() == KIND
    assert wait_until(lambda: len(turn_dumps(engines.home)) == 1, 30)

    tests = [run for run in engine_run.running() if run.spec.kind == KIND]
    chats = trader_engine_turns(monkeypatch)

    assert [run.request.background for run in tests] == [True]
    assert all(isinstance(chat, engine_run.EngineRun) for chat in chats), chats
    for chat in chats:
        chat.abandon()
    finished()
