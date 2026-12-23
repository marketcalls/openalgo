"""An engine safety-tested by itself once after the trader signs it in, and the Test
every engine's card offers.

The engines are the offline fakes; no test runs a real CLI or a real sign-in.
Codex signs in through OpenAlgo here, and Claude Code in a terminal.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

import blueprints.agent as agent_routes
from database import agent_db, agent_engine_tests_db, agent_engines_db
from limiter import limiter
from services.agent import clock_bell, inbox
from services.agent import settings as agent_settings
from services.agent import stream as agent_stream
from services.agent.engines import (
    bridge_host,
    confinement,
    device_login,
    discovery,
    retest,
)
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.engines.spec import ENGINE_KINDS, get_spec
from services.agent.engines.status import SignInStatus
from services.agent.tools import agno_available
from utils import stream_registry

pytestmark = [
    pytest.mark.usefixtures("rollover_half_a_day_away", "background_starts_not_spaced"),
    pytest.mark.skipif(not agno_available(), reason="the agno package is not installed"),
]

USER = "engine-first-test"
KIND = "claude_code"
TITLE = "Claude Code"
ENGINES = "/agent/api/engines"


def refresh() -> None:
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


@pytest.fixture
def engines(monkeypatch, tmp_path):
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude", "codex"))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(retest, "find_user_by_username", lambda: SimpleNamespace(username=USER))
    monkeypatch.setattr(retest, "get_api_key_for_tradingview", lambda _user: "oa-test-key")
    engine_run.reset_state()
    device_login.reset_state()
    stream_registry._reset_for_tests()
    bridge_host.stop()
    set_knobs(iso.home, "claude", turn="test-report", status="out")
    set_knobs(iso.home, "codex", status="out", login="approve")
    refresh()
    yield iso
    assert wait_until(lambda: not any(map(retest.running, ENGINE_KINDS)), 60)
    device_login.reset_state()
    engine_run.reset_state()
    retest.reset_state()
    confinement.reset_tested()
    bridge_host.stop()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


@pytest.fixture
def client(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    return signed_in(agent_app(), USER)


def ask(client, method: str, path: str, body=None) -> tuple[int, Any]:
    response = getattr(client, method)(path, json=body if body is not None else {})
    return response.status_code, response.get_json(silent=True)


def listed(client, kind: str = KIND) -> dict[str, Any]:
    _status, body = ask(client, "get", ENGINES)
    return {row["kind"]: row for row in body["data"]["engines"]}[kind]


def turns(home: Path) -> int:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def finished(kind: str = KIND) -> None:
    assert wait_until(lambda: not retest.running(kind), 60)


def lines() -> list[dict[str, Any]]:
    listing = agent_db.inbox_of(USER)
    assert listing is not None
    return [row for row in listing.rows if row["origin"] == inbox.ENGINE_ORIGIN]


def saved(kind: str = KIND) -> dict[str, Any]:
    return (agent_db.engine_settings() or {}).get(kind, {})


def restart() -> None:
    retest.reset_state()
    confinement.reset_tested()


def signs_in_at_the_terminal(home: Path, **knobs: Any) -> None:
    """The trader signs Claude Code in in a terminal, outside OpenAlgo."""
    set_knobs(home, "claude", **{"turn": "test-report", **knobs})


def check_again(client, kind: str = KIND) -> None:
    status, body = ask(client, "post", f"{ENGINES}/refresh", {"signed_in": kind})
    assert status == 202, body
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


def connect(client, home: Path, **knobs: Any) -> None:
    signs_in_at_the_terminal(home, **knobs)
    check_again(client)


def test_check_again_after_a_terminal_sign_in_runs_the_test_once_and_the_engine_answers(
    client, engines
):
    assert listed(client)["tests_after_sign_in"] is True
    connect(client, engines.home)
    assert listed(client)["test_waiting"] is True

    assert retest.check() == KIND
    finished()

    row = listed(client)
    assert row["confinement"] == "confined" and row["enabled"] is True
    assert engine_chat.turn_refusal(get_spec(KIND)) is None
    (model,) = agent_db.list_models()
    assert model["last_test_ok"] is True and model["is_default"] is False
    assert row["last_test"]["result"] == "pass" and row["last_test"]["automatic"] is True
    assert row["testing"] is False and row["test_waiting"] is False
    assert saved()["confined_fingerprint"] == confinement.current_fingerprint(KIND)
    assert lines() == []
    (audit_row,) = agent_db.list_audit(tool=f"engine:{KIND}")
    assert audit_row["args"]["after_sign_in"] is True
    assert retest.check() is None
    assert turns(engines.home) == 1


def test_a_finished_check_or_sign_in_wakes_the_clock_at_once(client, engines):
    clock_bell.wait(0)
    refresh()
    assert clock_bell._bell.is_set()


def test_a_sign_in_openalgo_ran_tests_the_engine_once(client, engines, monkeypatch):
    ran: list[tuple[str, Any]] = []

    def test_passes(spec, **kwargs):
        ran.append((spec.kind, kwargs["started_by"]))
        fingerprint = confine(spec.kind)
        return confinement.SafetyTestResult("pass", "ok", fingerprint=fingerprint, reached=True)

    monkeypatch.setattr(confinement, "run_test", test_passes)
    assert ask(client, "post", f"{ENGINES}/codex/sign-in")[0] == 200
    assert wait_until(lambda: device_login.status("codex").state == "pending", 30)
    assert retest.check() is None
    (engines.home / ".oa-fake" / "codex-approve").write_text("", encoding="utf-8")
    assert wait_until(lambda: device_login.status("codex").state == "signed_in", 60)
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)

    assert retest.check() == "codex"
    finished("codex")
    assert retest.check() is None
    assert ran == [("codex", confinement.StartedBy.SIGN_IN)]


def test_an_engine_only_found_signed_in_is_not_tested(client, engines):
    signs_in_at_the_terminal(engines.home)
    refresh()
    assert retest.check() is None

    check_again(client)
    assert retest.check() is None
    assert listed(client)["test_waiting"] is False
    assert turns(engines.home) == 0


@pytest.mark.parametrize("turn", ["test-silent", "test-shell"])
def test_a_test_that_did_not_pass_is_never_repeated_by_itself(client, engines, turn):
    connect(client, engines.home, turn=turn)
    assert retest.check() == KIND
    finished()

    (line,) = lines()
    assert line["text"].startswith("OpenAlgo ran the safety test after you connected the engine")
    row = listed(client)
    assert row["last_test"]["result"] == ("fail" if turn == "test-shell" else "inconclusive")
    assert row["test_refusal"] is None and row["enabled"] is False
    assert engine_chat.turn_refusal(get_spec(KIND)) is not None

    refresh()
    assert retest.check() is None
    restart()
    assert retest.check() is None
    assert turns(engines.home) == 1


def test_signing_out_and_in_again_allows_one_more(client, engines):
    connect(client, engines.home, turn="test-silent")
    assert retest.check() == KIND
    finished()

    set_knobs(engines.home, "claude", status="out")
    refresh()
    connect(client, engines.home, turn="test-report")
    assert retest.check() == KIND
    finished()

    assert saved()["confinement"] == "confined"
    assert turns(engines.home) == 2


def test_a_test_openalgo_stopped_is_not_run_again_and_the_card_asks_for_it(
    client, engines, monkeypatch
):
    monkeypatch.setattr(agent_stream, "HEARTBEAT_SECONDS", 0.2)
    connect(client, engines.home, turn="test-hang")
    assert retest.check() == KIND
    assert wait_until(lambda: turns(engines.home) == 1, 30)
    assert listed(client)["testing"] is True
    engine_run.stop_all()
    finished()
    restart()

    signs_in_at_the_terminal(engines.home)
    assert retest.check() is None
    row = listed(client)
    assert row["last_test"]["message"] == confinement.stopped_during_sentence(TITLE)
    assert row["enabled"] is False
    assert retest.check() is None
    assert turns(engines.home) == 1

    assert ask(client, "post", f"{ENGINES}/{KIND}/test")[1]["data"]["result"] == "pass"
    assert listed(client)["last_test"]["automatic"] is False


def test_an_engine_signed_out_before_its_test_started_is_left_alone(client, engines):
    connect(client, engines.home)
    set_knobs(engines.home, "claude", status="out")
    assert retest.check() == KIND
    finished()

    assert turns(engines.home) == 0
    assert saved().get("confinement", "untested") == "untested"


def test_an_old_request_lapses(client, engines, monkeypatch):
    connect(client, engines.home)
    later = time.time() + retest.REQUEST_LASTS_S + 1
    monkeypatch.setattr(
        retest, "time", SimpleNamespace(monotonic=time.monotonic, time=lambda: later)
    )

    assert retest.check() is None
    assert turns(engines.home) == 0


def test_with_the_setting_off_no_sign_in_is_followed_by_a_test_even_once_it_is_on(client, engines):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    assert listed(client)["tests_after_sign_in"] is False
    connect(client, engines.home)
    assert retest.check() is None
    assert ask(client, "put", f"{ENGINES}/{KIND}", {"enabled": True})[0] == 400

    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: True})
    assert retest.check() is None
    assert turns(engines.home) == 0


def test_a_passed_engine_signed_in_again_is_not_tested_again(client, engines):
    confine()
    connect(client, engines.home)

    assert retest.check() is None
    assert turns(engines.home) == 0


def test_the_trader_s_own_test_answers_the_request(client, engines):
    connect(client, engines.home, turn="test-silent")
    assert ask(client, "post", f"{ENGINES}/{KIND}/test")[1]["data"]["result"] == "inconclusive"

    assert retest.check() is None
    assert turns(engines.home) == 1


def test_the_trader_s_test_landing_as_the_automatic_one_starts_runs_one_test(
    client, engines, monkeypatch
):
    real_look = retest._look_again
    manual: list[tuple[int, Any]] = []

    def trader_first() -> None:
        manual.append(ask(client, "post", f"{ENGINES}/{KIND}/test"))
        real_look()

    connect(client, engines.home, turn="test-silent")
    monkeypatch.setattr(retest, "_look_again", trader_first)
    assert retest.check() == KIND
    finished()

    assert manual[0][0] == 200
    assert retest.check() is None
    assert turns(engines.home) == 1


def test_a_request_is_spent_by_one_of_many_at_the_same_moment(client, engines):
    assert agent_engine_tests_db.request_test(KIND)
    asked = agent_engine_tests_db.kept_request(KIND)
    assert asked is not None
    gate = threading.Barrier(4)
    won: list[bool] = []

    def spend() -> None:
        try:
            gate.wait()
            won.append(agent_engine_tests_db.start_request(KIND, asked) is not None)
        finally:
            agent_db.db_session.remove()

    threads = [threading.Thread(target=spend) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert sorted(won) == [False, False, False, True]


def test_a_chat_sent_during_the_check_is_told_to_wait(client, engines, monkeypatch):
    connect(client, engines.home)
    spec = get_spec(KIND)
    assert engine_chat.turn_refusal(spec) == confinement.checking_sentence(TITLE)


def test_a_sign_out_drops_a_request_not_started(client, engines):
    assert agent_engine_tests_db.request_test("codex")

    status, body = ask(client, "post", f"{ENGINES}/codex/sign-out")

    assert status == 200, body
    assert agent_engine_tests_db.kept_request("codex") is None


def test_saving_a_key_asks_for_the_test_and_removing_it_drops_the_request(
    client, engines, monkeypatch
):
    spec = next(get_spec(kind) for kind in ENGINE_KINDS if get_spec(kind).keys)
    env = spec.keys[0].env
    monkeypatch.setattr(agent_routes.engine_keys, "save", lambda spec, _env, _key: spec.keys[0])
    monkeypatch.setattr(agent_routes.engine_keys, "remove", lambda spec, _env: spec.keys[0])

    status, body = ask(client, "put", f"{ENGINES}/{spec.kind}/keys/{env}", {"key": "made-up"})
    assert status == 200, body
    assert agent_engine_tests_db.kept_request(spec.kind) is not None

    status, body = ask(client, "delete", f"{ENGINES}/{spec.kind}/keys/{env}")
    assert status == 200, body
    assert agent_engine_tests_db.kept_request(spec.kind) is None


def test_an_upgraded_install_with_engines_signed_in_tests_none(client, engines):
    signs_in_at_the_terminal(engines.home)
    agent_db.db_session.add(agent_db.AgEngine(kind=KIND, enabled=True))
    agent_db.db_session.commit()
    refresh()

    assert retest.check() is None
    assert listed(client)["last_test"] is None
    assert turns(engines.home) == 0


def found(monkeypatch, tmp_path: Path, *, signed_in: bool) -> None:
    """Discovery found every engine of the registry installed, with this sign-in."""
    program = tmp_path / "engine-program"
    program.write_text("program", encoding="utf-8")
    states = {
        kind: discovery.EngineState(
            kind,
            installed=True,
            path=str(program),
            argv=(str(program),),
            version="999.0.0",
            sign_in=SignInStatus(signed_in=signed_in),
        )
        for kind in ENGINE_KINDS
    }
    generation = discovery._Generation(tuple(states.values()), (), time.time(), time.monotonic())
    monkeypatch.setattr(discovery, "_generation", generation)
    monkeypatch.setattr(discovery, "never_runs_here", lambda _spec, _platform=None: None)


def ends(result: str) -> Callable[..., confinement.SafetyTestResult]:
    return lambda *_args: confinement.SafetyTestResult(
        result, f"It ended {result}.", reason="It ran a command.", reached=True
    )


@pytest.mark.parametrize("result", ["pass", "inconclusive", "fail"])
@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_every_engine_of_the_registry_is_tested_by_hand_whatever_its_state(
    client, monkeypatch, tmp_path, kind, result
):
    found(monkeypatch, tmp_path, signed_in=True)
    monkeypatch.setattr(confinement, "_test", ends(result))
    if kind not in engine_chat.CHAT_ENGINES:
        assert listed(client, kind)["test_refusal"] == engine_chat.later_update(get_spec(kind))
        return

    for _ in range(3):
        assert listed(client, kind)["test_refusal"] is None
        status, body = ask(client, "post", f"{ENGINES}/{kind}/test")
        assert status == 200 and body["data"]["result"] == result, body
        last = listed(client, kind)["last_test"]
        assert last["result"] == result and last["message"] == f"It ended {result}."
        assert last["automatic"] is False and abs(last["at"] - time.time()) < 60


@pytest.mark.parametrize("kind", sorted(engine_chat.CHAT_ENGINES))
def test_every_engine_that_answers_chats_is_tested_by_itself_once_after_a_sign_in(
    client, monkeypatch, tmp_path, kind
):
    found(monkeypatch, tmp_path, signed_in=True)
    monkeypatch.setattr(retest, "_look_again", lambda: None)
    monkeypatch.setattr(confinement, "_test", ends("inconclusive"))
    flow = device_login.LoginStatus(kind, "signed_in", "flow-1")
    idle = device_login.LoginStatus
    monkeypatch.setattr(
        device_login, "status", lambda asked: flow if asked == kind else idle(asked)
    )

    assert retest.check() == kind
    finished(kind)
    assert retest.check() is None
    last = listed(client, kind)["last_test"]
    assert last["automatic"] is True and last["result"] == "inconclusive"


@pytest.mark.parametrize("ended_after_the_test", [False, True])
def test_a_manual_test_answers_a_sign_in_the_clock_had_not_seen_yet(
    client, monkeypatch, tmp_path, ended_after_the_test
):
    found(monkeypatch, tmp_path, signed_in=True)
    monkeypatch.setattr(retest, "_look_again", lambda: None)
    monkeypatch.setattr(confinement, "_test", ends("inconclusive"))
    ended = time.time() + (60 if ended_after_the_test else -1)
    flow = device_login.LoginStatus("codex", "signed_in", "flow-1", ended_at=ended)
    idle = device_login.LoginStatus
    monkeypatch.setattr(
        device_login, "status", lambda asked: flow if asked == "codex" else idle(asked)
    )

    assert ask(client, "post", f"{ENGINES}/codex/test")[0] == 200
    clock = SimpleNamespace(monotonic=time.monotonic, time=lambda: ended + 1)
    monkeypatch.setattr(retest, "time", clock)

    assert retest.check() == ("codex" if ended_after_the_test else None)
    finished("codex")


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_every_engine_says_why_it_cannot_be_tested_before_its_sign_in(
    client, monkeypatch, tmp_path, kind
):
    found(monkeypatch, tmp_path, signed_in=False)

    refusal = listed(client, kind)["test_refusal"]

    if kind in engine_chat.CHAT_ENGINES:
        assert "sign in" in refusal.lower() and get_spec(kind).title in refusal
    else:
        assert refusal == engine_chat.later_update(get_spec(kind))


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_test_of_any_engine_already_running_reads_as_running(client, monkeypatch, tmp_path, kind):
    found(monkeypatch, tmp_path, signed_in=True)
    confinement.begin_test(kind, get_spec(kind).title)
    try:
        assert listed(client, kind)["testing"] is True
        status, body = ask(client, "post", f"{ENGINES}/{kind}/test")
    finally:
        confinement.end_test(kind)
    assert status == (409 if kind in engine_chat.CHAT_ENGINES else 400), body


def test_what_is_kept_of_a_test_holds_no_key_or_account(client, engines):
    connect(client, engines.home)
    assert retest.check() == KIND
    finished()

    rows = agent_db.db_session.query(agent_db.AgSetting).filter(
        agent_db.AgSetting.key.like("engine_test_%")
    )
    (row,) = rows.all()
    assert set(json.loads(str(row.value))) == {
        "result",
        "message",
        "at",
        "automatic",
        "began",
        "version",
        "fingerprint",
        "refused",
    }


def set_up(client, kind: str = KIND) -> dict[str, Any]:
    """The trader presses Set up on the engine's row; the engine as the answer lists it."""
    status, body = ask(client, "post", f"{ENGINES}/{kind}/set-up")
    assert status == 202, body
    return body["data"]


@pytest.mark.parametrize("result", ["pass", "inconclusive", "fail"])
@pytest.mark.parametrize("kind", sorted(engine_chat.CHAT_ENGINES))
def test_set_up_on_an_engine_found_signed_in_tests_it_once(
    client, monkeypatch, tmp_path, kind, result
):
    found(monkeypatch, tmp_path, signed_in=True)
    monkeypatch.setattr(retest, "_look_again", lambda: None)
    monkeypatch.setattr(confinement, "_test", ends(result))
    for _ in range(3):
        assert listed(client, kind)["tests_on_set_up"] is True
        assert retest.check() is None

    row = set_up(client, kind)
    assert row["test_waiting"] is True and row["tests_on_set_up"] is False
    asked = agent_engine_tests_db.kept_request(kind)
    set_up(client, kind)
    assert agent_engine_tests_db.kept_request(kind) == asked
    assert retest.check() == kind
    finished(kind)

    assert listed(client, kind)["last_test"]["result"] == result
    for _ in range(2):
        assert set_up(client, kind)["test_waiting"] is False
        assert retest.check() is None
    assert agent_engine_tests_db.kept_request(kind) is None


@pytest.mark.parametrize("kind", sorted(engine_chat.CHAT_ENGINES))
def test_set_up_on_an_engine_signed_out_asks_for_no_test(client, monkeypatch, tmp_path, kind):
    found(monkeypatch, tmp_path, signed_in=False)
    assert listed(client, kind)["tests_on_set_up"] is False

    set_up(client, kind)
    assert agent_engine_tests_db.kept_request(kind) is None


def test_set_up_with_the_setting_off_leaves_the_test_button(client, engines):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    signs_in_at_the_terminal(engines.home)
    refresh()

    row = set_up(client)
    assert row["tests_on_set_up"] is False and row["test_refusal"] is None
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: True})
    assert retest.check() is None
    assert turns(engines.home) == 0


@pytest.mark.parametrize("act", ["sign-in", "set-up"])
def test_without_an_openalgo_api_key_nothing_is_promised_and_the_row_says_what_is_missing(
    client, engines, monkeypatch, act
):
    with monkeypatch.context() as patched:
        patched.setattr(retest, "get_api_key_for_tradingview", lambda _user: None)
        assert listed(client)["tests_after_sign_in"] is False
        if act == "sign-in":
            connect(client, engines.home)
        else:
            signs_in_at_the_terminal(engines.home)
            refresh()
        assert set_up(client)["test_waiting"] is False
        row = listed(client)
        assert row["test_refusal"] == retest.NO_API_KEY and "/apikey" in retest.NO_API_KEY
        assert row["tests_on_set_up"] is False
        assert agent_engine_tests_db.kept_request(KIND) is None
        assert retest.check() is None

    row = listed(client)
    assert row["test_refusal"] is None and row["tests_on_set_up"] is True
    assert retest.check() is None and turns(engines.home) == 0

    set_up(client)
    assert retest.check() == KIND
    finished()
    assert listed(client)["enabled"] is True and turns(engines.home) == 1


def refusing(asked: list[str], sentence: str = "OpenAlgo could not prepare the safety test."):
    """A Test that cannot start, which sends nothing."""

    def refuse(plan):
        asked.append(plan.spec.kind)
        raise confinement.SafetyTestRefused(sentence, 500)

    return refuse


@pytest.mark.parametrize("again", ["set-up", "test"])
@pytest.mark.parametrize("act", ["sign-in", "set-up"])
def test_a_first_test_refused_twice_says_why_and_set_up_or_test_works(
    client, engines, monkeypatch, act, again
):
    real = confinement._test
    asked: list[str] = []
    monkeypatch.setattr(confinement, "_test", refusing(asked))
    if act == "sign-in":
        connect(client, engines.home)
    else:
        signs_in_at_the_terminal(engines.home)
        refresh()
        set_up(client)

    assert retest.check() == KIND
    finished()
    row = listed(client)
    assert row["test_waiting"] is True and row["last_test"] is None
    assert retest.check() == KIND
    finished()

    row = listed(client)
    last = row["last_test"]
    assert last["refused"] is True and last["automatic"] is True
    assert last["message"] == "OpenAlgo could not prepare the safety test."
    assert row["test_waiting"] is False and row["tests_on_set_up"] is True
    assert row["confinement"] == "untested" and row["enabled"] is False
    assert [retest.check() for _ in range(3)] == [None] * 3
    assert len(asked) == 2 and turns(engines.home) == 0

    monkeypatch.setattr(confinement, "_test", real)
    if again == "set-up":
        assert set_up(client)["test_waiting"] is True
        assert retest.check() == KIND
        finished()
    else:
        assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200
    row = listed(client)
    assert row["enabled"] is True and row["last_test"]["result"] == "pass"
    assert row["last_test"]["refused"] is False
    assert retest.check() is None and turns(engines.home) == 1


def test_a_first_test_refused_once_runs_on_the_next_tick(client, engines, monkeypatch):
    real = confinement._test
    asked: list[str] = []
    monkeypatch.setattr(confinement, "_test", refusing(asked))
    connect(client, engines.home)
    assert retest.check() == KIND
    finished()

    monkeypatch.setattr(confinement, "_test", real)
    assert retest.check() == KIND
    finished()

    assert len(asked) == 1 and turns(engines.home) == 1
    assert listed(client)["last_test"]["result"] == "pass"


def test_set_up_leaves_an_engine_that_changed_since_its_test_to_the_update_test(client, engines):
    signs_in_at_the_terminal(engines.home)
    refresh()
    confine()
    row = agent_db.db_session.query(agent_db.AgEngine).filter_by(kind=KIND).one()
    row.confined_fingerprint = "an earlier program"
    agent_db.db_session.commit()

    assert listed(client)["changed_since_test"] is True
    assert set_up(client)["tests_on_set_up"] is False
    assert agent_engine_tests_db.kept_request(KIND) is None


def test_one_set_up_press_readies_the_agent_page_and_the_trading_panel(client, engines):
    signs_in_at_the_terminal(engines.home)
    refresh()
    assert ask(client, "get", "/agent/api/status")[1]["configured"] is False

    set_up(client)
    assert retest.check() == KIND
    finished()

    assert ask(client, "get", "/agent/api/status")[1]["configured"] is True
    offered = {ai["key"] for ai in ask(client, "get", "/agent/api/model-catalog")[1]["data"]}
    assert f"engine:{KIND}" in offered
    assert turns(engines.home) == 1


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_a_saved_engine_this_version_does_not_know_is_skipped(client, engines, surface):
    """A row another version left behind; the chart is the /trading panel."""
    kind = "another_engine"
    agent_db.db_session.add(
        agent_db.AgEngine(
            kind=kind,
            cli_path="/opt/another",
            enabled=True,
            confinement="confined",
            confined_fingerprint="1.0:made-up",
        )
    )
    agent_db.db_session.commit()
    created, failure = agent_db.create_model(
        {
            "provider_kind": "engine",
            "model_name": f"{kind}/default",
            "display_name": "Another engine",
            "enabled": True,
        }
    )
    assert created is not None, failure
    agent_db.record_model_test(int(created["id"]), True, None)
    assert kind in agent_db.ready_engine_fingerprints()

    status, body = ask(client, "get", "/agent/api/status")
    assert status == 200 and body["configured"] is False
    asked = {"message": "Hello", "surface": surface}
    status, body = ask(client, "post", "/agent/api/chat/stream", asked)
    assert status == 409 and body["configured"] is False, body
    for path in (ENGINES, "/agent/api/models", "/agent/api/model-catalog"):
        assert ask(client, "get", path)[0] == 200
    assert kind not in discovery.saved_cli_paths(agent_db.engine_settings() or {})
    assert retest.check() is None
    assert retest._first_check_asked is False
    engine_chat.turn_on_passed_engines()
    assert saved(kind)["enabled"] is True


def switched_off_before_the_upgrade(client, monkeypatch, *, confinement_state: str) -> None:
    """Claude Code signed in, on once and switched off, then the first start of this release."""
    confine()
    engine_chat.record_engine_rows(get_spec(KIND), by_trader=True)
    assert ask(client, "put", f"{ENGINES}/{KIND}", {"enabled": False})[0] == 200
    if confinement_state == "untested":
        assert agent_engines_db.mark_untested(KIND)
    monkeypatch.setattr(agent_db, "reseal_secrets", lambda: None)
    monkeypatch.setattr(agent_db, "hold_secrets_for_masking", lambda: None)
    agent_db.init_db()
    row = listed(client)
    assert row["enabled"] is False and row["switched_off"] is True


def passed_and_never_on_before_the_upgrade(monkeypatch, home: Path) -> None:
    """Claude Code signed in and passed, then the first start of this release."""
    signs_in_at_the_terminal(home)
    refresh()
    confine()
    fingerprint = str(saved()["confined_fingerprint"])
    assert agent_engines_db.record_confined(KIND, fingerprint, on=False)
    monkeypatch.setattr(agent_db, "reseal_secrets", lambda: None)
    monkeypatch.setattr(agent_db, "hold_secrets_for_masking", lambda: None)
    agent_db.init_db()


def test_an_engine_the_upgrade_turned_on_is_tested_after_an_update_once_a_chat_ran_on_it(
    client, engines, monkeypatch
):
    passed_and_never_on_before_the_upgrade(monkeypatch, engines.home)
    set_knobs(engines.home, "claude", turn="happy")
    (model,) = agent_db.list_models()
    body = {"message": "Hello", "model_id": model["id"]}
    answer = client.post("/agent/api/chat/stream", json=body)
    assert answer.status_code == 200
    assert '"reason":"stop"' in answer.get_data(as_text=True)
    assert wait_until(lambda: not engine_run.running(), 30)

    signs_in_at_the_terminal(engines.home, version="2.1.301")
    refresh()

    assert retest.check() == KIND
    finished()
    assert listed(client)["last_test"]["result"] == "pass"


@pytest.mark.parametrize("by", ["chat", "test"])
def test_an_engine_the_upgrade_turned_on_is_not_tested_again_until_the_trader_uses_it(
    client, engines, monkeypatch, by
):
    passed_and_never_on_before_the_upgrade(monkeypatch, engines.home)
    signs_in_at_the_terminal(engines.home, version="2.1.301")
    refresh()
    row = listed(client)
    assert row["enabled"] is True and row["changed_since_test"] is True
    assert [retest.check() for _ in range(3)] == [None] * 3 and turns(engines.home) == 0

    (model,) = agent_db.list_models()
    if by == "chat":
        body = {"message": "Hello", "model_id": model["id"]}
        assert ask(client, "post", "/agent/api/chat/stream", body)[0] == 400
        finished()
    else:
        assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200

    assert engine_chat.turn_refusal(get_spec(KIND)) is None and turns(engines.home) == 1
    signs_in_at_the_terminal(engines.home, version="2.1.302")
    refresh()
    assert retest.check() == KIND
    finished()
    assert turns(engines.home) == 2


@pytest.mark.parametrize("confinement_state", ["confined", "untested"])
def test_nothing_tests_an_engine_the_trader_switched_off_until_the_trader_presses_test(
    client, engines, monkeypatch, confinement_state
):
    signs_in_at_the_terminal(engines.home)
    refresh()
    switched_off_before_the_upgrade(client, monkeypatch, confinement_state=confinement_state)

    def nothing_runs() -> None:
        assert retest.check() is None
        assert turns(engines.home) == 0 and listed(client)["enabled"] is False

    nothing_runs()
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()
    nothing_runs()
    status, body = ask(client, "post", f"{ENGINES}/{KIND}/set-up")
    assert status == 202 and body["data"]["tests_on_set_up"] is False
    nothing_runs()
    set_knobs(engines.home, "claude", status="out")
    refresh()
    assert listed(client)["tests_after_sign_in"] is False
    signs_in_at_the_terminal(engines.home, version="2.1.301")
    check_again(client)
    assert listed(client)["test_waiting"] is False
    nothing_runs()
    for surface in ("chat", "chart"):
        body = {"message": "Hello", "surface": surface, "model_id": agent_db.list_models()[0]["id"]}
        assert ask(client, "post", "/agent/api/chat/stream", body)[0] == 400
    nothing_runs()

    status, body = ask(client, "post", f"{ENGINES}/{KIND}/test")

    assert status == 200 and body["data"]["result"] == "pass", body
    row = listed(client)
    assert (row["enabled"], row["switched_off"]) == (True, False)
    assert engine_chat.turn_refusal(get_spec(KIND)) is None
    assert turns(engines.home) == 1


def test_a_waiting_test_does_not_run_once_a_new_program_path_switches_the_engine_off(
    client, engines
):
    signs_in_at_the_terminal(engines.home, status="out")
    refresh()
    confine()
    engine_chat.record_engine_rows(get_spec(KIND), by_trader=True)
    agent_db.create_model(
        {"provider_kind": "engine", "model_name": f"{KIND}/default", "display_name": TITLE}
    )
    assert agent_engines_db.mark_untested(KIND)
    connect(client, engines.home)
    row = listed(client)
    assert (row["test_waiting"], row["switched_off"]) == (True, False)

    status, body = ask(client, "put", f"{ENGINES}/{KIND}", {"cli_path": row["path"]})
    assert status == 200, body
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)

    row = listed(client)
    assert (row["enabled"], row["switched_off"], row["signed_in"]) == (False, True, True)
    assert row["test_waiting"] is False
    assert retest.check() is None
    assert turns(engines.home) == 0


def switch_off(client) -> None:
    status, body = ask(client, "put", f"{ENGINES}/{KIND}", {"enabled": False})
    assert status == 200, body


def stays_off(client, home: Path) -> None:
    row = listed(client)
    assert row["last_test"]["result"] == "pass"
    assert (row["enabled"], row["switched_off"]) == (False, True)
    assert row["last_test"]["message"] == confinement.passed_but_off_sentence(TITLE)
    assert engine_chat.turn_refusal(get_spec(KIND)) == confinement.off_sentence(TITLE)
    assert not any(model["last_test_ok"] for model in agent_db.list_models())
    assert retest.check() is None and turns(home) == 1


@pytest.mark.parametrize("started_by", list(confinement.StartedBy))
def test_an_engine_switched_off_while_its_test_runs_stays_off(
    client, engines, monkeypatch, started_by
):
    real = confinement._test

    def off_during(plan):
        assert plan.started_by is started_by
        switch_off(client)
        return real(plan)

    monkeypatch.setattr(confinement, "_test", off_during)
    signs_in_at_the_terminal(engines.home)
    if started_by is confinement.StartedBy.TRADER:
        refresh()
        assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200
    else:
        if started_by is confinement.StartedBy.UPDATE:
            refresh()
            confine()
            engine_chat.record_engine_rows(get_spec(KIND), by_trader=True)
            signs_in_at_the_terminal(engines.home, version="2.1.301")
            refresh()
        else:
            check_again(client)
        assert retest.check() == KIND
        finished()

    stays_off(client, engines.home)


@pytest.mark.parametrize("lands", ["before", "after"])
def test_a_switch_off_landing_as_the_pass_is_saved_wins(client, engines, monkeypatch, lands):
    real = agent_engines_db.record_confined

    def saved_beside_a_switch_off(*args, **kwargs):
        if lands == "before":
            switch_off(client)
        done = real(*args, **kwargs)
        if lands == "after":
            switch_off(client)
        return done

    monkeypatch.setattr(agent_engines_db, "record_confined", saved_beside_a_switch_off)
    signs_in_at_the_terminal(engines.home)
    refresh()

    assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200

    stays_off(client, engines.home)


def test_a_switch_off_before_the_first_test_starts_drops_it(client, engines):
    connect(client, engines.home)
    switch_off(client)

    assert listed(client)["test_waiting"] is False
    assert retest.check() is None and turns(engines.home) == 0


@pytest.mark.parametrize("has_model", [True, False])
def test_after_a_program_path_change_the_card_knows_the_engine_passed_another_program(
    client, engines, has_model
):
    signs_in_at_the_terminal(engines.home)
    refresh()
    assert ask(client, "post", f"{ENGINES}/{KIND}/test")[0] == 200
    (model,) = agent_db.list_models()
    if not has_model:
        assert agent_db.delete_model(int(model["id"]))[0]

    assert agent_db.set_engine_cli_path(KIND, listed(client)["path"])[0]

    row = listed(client)
    assert (row["confinement"], row["enabled"]) == ("untested", False)
    assert row["last_test"]["result"] == "pass" and row["tests_on_set_up"] is False
    assert row["switched_off"] is has_model
    assert retest.check() is None


def test_set_up_names_an_engine_openalgo_knows(client, engines):
    assert ask(client, "post", f"{ENGINES}/another_engine/set-up")[0] == 404
