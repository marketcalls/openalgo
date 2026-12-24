"""What one press of Set up on an engine's row does, step by step, and how it goes on after
a closed page or a restart.

The engines are the offline fakes and the download is a stand-in: no test reaches a real
program, a real sign-in or the network.
"""

from __future__ import annotations

import threading
import time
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
    install_fakes,
    isolate,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

import blueprints.agent as agent_routes
from database import agent_engine_tests_db, agent_engines_db
from limiter import limiter
from services.agent import settings as agent_settings
from services.agent.engines import (
    bridge_host,
    confinement,
    device_login,
    discovery,
    retest,
    standalone,
)
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.engines import spec as engine_spec
from services.agent.engines.acp import opencode
from services.agent.engines.spec import ENGINE_KINDS, get_spec
from services.agent.engines.status import SignInStatus
from services.agent.tools import agno_available
from utils import stream_registry

pytestmark = [
    pytest.mark.usefixtures("rollover_half_a_day_away", "background_starts_not_spaced"),
    pytest.mark.skipif(not agno_available(), reason="the agno package is not installed"),
]

USER = "engine-set-up"
ENGINES = "/agent/api/engines"
CHATS = sorted(engine_chat.CHAT_ENGINES)
OWN = "opencode"
UNREACHABLE = "The download of OpenCode failed: ConnectError."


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
    monkeypatch.setattr(retest, "_look_again", lambda: None)
    monkeypatch.setattr(confinement, "_test", ends("pass"))
    monkeypatch.setattr(standalone, "_states", {})
    engine_run.reset_state()
    engine_chat.reset_state()
    device_login.reset_state()
    stream_registry._reset_for_tests()
    set_knobs(iso.home, "claude", status="out")
    set_knobs(iso.home, "codex", status="out", login="approve")
    refresh()
    yield iso
    assert wait_until(lambda: not any(map(retest.running, ENGINE_KINDS)), 60)
    device_login.reset_state()
    engine_run.reset_state()
    engine_chat.reset_state()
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


@pytest.fixture
def downloads(monkeypatch, engines) -> Downloads:
    """OpenAlgo's own OpenCode, its download played by the test."""
    played = Downloads(engines)
    monkeypatch.setattr(standalone, "install", played.install)
    return played


class Downloads:
    def __init__(self, engines) -> None:
        self.engines = engines
        self.started = 0
        self.fails: str | None = None
        self.go_on = threading.Event()
        self.go_on.set()

    def install(self, _spec, *, progress, **_knobs) -> None:
        self.started += 1
        progress(40_000_000)
        assert self.go_on.wait(30)
        if self.fails is not None:
            raise standalone.InstallRefused(self.fails)
        install_fakes(self.engines.bin, ("opencode",))


def ends(result: str) -> Callable[..., confinement.SafetyTestResult]:
    def ended(plan) -> confinement.SafetyTestResult:
        if result == "pass":
            confine(plan.spec.kind)
        return confinement.SafetyTestResult(
            result, f"It ended {result}.", reason="It ran a command.", reached=True
        )

    return ended


def found(monkeypatch, tmp_path: Path, **state: Any) -> None:
    """Discovery found every engine of the registry in this state: installed and signed in
    unless it says otherwise."""
    program = tmp_path / "engine-program"
    program.write_text("program", encoding="utf-8")
    known: dict[str, Any] = {
        "installed": True,
        "path": str(program),
        "argv": (str(program),),
        "version": "999.0.0",
        "sign_in": SignInStatus(signed_in=True),
        **state,
    }
    states = tuple(discovery.EngineState(kind, **known) for kind in ENGINE_KINDS)
    generation = discovery._Generation(states, (), time.time(), time.monotonic())
    monkeypatch.setattr(discovery, "_generation", generation)
    monkeypatch.setattr(discovery, "never_runs_here", lambda _spec, _platform=None: None)


NOT_THERE: dict[str, Any] = {
    "installed": False,
    "path": None,
    "argv": (),
    "version": None,
    "sign_in": None,
}
SIGNED_OUT: dict[str, Any] = {"sign_in": SignInStatus(signed_in=False)}


def ask(client, method: str, path: str, body=None) -> tuple[int, Any]:
    response = getattr(client, method)(path, json=body if body is not None else {})
    return response.status_code, response.get_json(silent=True)


def listed(client, kind: str) -> dict[str, Any]:
    _status, body = ask(client, "get", ENGINES)
    return {row["kind"]: row for row in body["data"]["engines"]}[kind]


def press(client, kind: str, step: str) -> dict[str, Any]:
    """The trader presses Set up on the row that showed ``step``; the engine as answered."""
    status, body = ask(client, "post", f"{ENGINES}/{kind}/set-up", {"step": step})
    assert status == 202, body
    return body["data"]


def settled() -> None:
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


def tested(kind: str) -> None:
    assert retest.check() == kind
    assert wait_until(lambda: not retest.running(kind), 60)


def restart() -> None:
    """OpenAlgo stopped and started: only what is saved is left."""
    standalone._states.clear()
    device_login.reset_state()
    retest.reset_state()
    confinement.reset_tested()
    discovery.reset_state()
    refresh()


def nothing_started(kind: str) -> None:
    assert agent_engine_tests_db.kept_request(kind) is None
    assert device_login.status(kind).state == "idle"
    assert retest.check() is None


# --- the step the button is at ----------------------------------------------------------


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_only_a_release_that_says_so_is_installed_by_set_up(client, monkeypatch, tmp_path, kind):
    found(monkeypatch, tmp_path, **NOT_THERE)
    release = get_spec(kind).release
    light = kind in engine_chat.CHAT_ENGINES and release is not None and release.set_up_installs

    assert listed(client, kind)["set_up_step"] == ("install" if light else None)
    assert light is (kind == OWN)


def test_a_release_is_not_installed_by_set_up_unless_it_says_so(client, monkeypatch, tmp_path):
    assert engine_spec.Release("1.0", (), {}).set_up_installs is False
    found(monkeypatch, tmp_path, **NOT_THERE)
    spec = get_spec(OWN)
    assert spec.release is not None
    heavy = replace(spec, release=replace(spec.release, set_up_installs=False))
    monkeypatch.setattr(opencode, "SPEC", heavy)
    begun: list[str] = []

    def begin(began: engine_spec.EngineSpec, _done: object) -> bool:
        begun.append(began.kind)
        return True

    monkeypatch.setattr(standalone, "start_install", begin)

    row = listed(client, OWN)
    assert row["own_copy"]["state"] == "absent" and row["set_up_step"] is None
    press(client, OWN, "install")
    assert begun == []

    assert ask(client, "post", f"{ENGINES}/{OWN}/install")[0] == 202
    assert begun == [OWN]


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_only_a_sign_in_openalgo_may_start_is_started_by_set_up(
    client, monkeypatch, tmp_path, kind
):
    found(monkeypatch, tmp_path, **SIGNED_OUT)
    starts = kind in engine_chat.CHAT_ENGINES and get_spec(kind).sign_in.started_by_openalgo

    assert listed(client, kind)["set_up_step"] == ("sign_in" if starts else None)


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_an_engine_signed_in_that_never_passed_is_at_its_test(client, monkeypatch, tmp_path, kind):
    found(monkeypatch, tmp_path)
    chats = kind in engine_chat.CHAT_ENGINES

    assert listed(client, kind)["set_up_step"] == ("test" if chats else None)


@pytest.mark.parametrize(
    "state",
    [
        {"outdated": True},
        {"installed": None, "reason": "It did not answer."},
        {"available": False, "installed": False},
        {**NOT_THERE, "cli_path": "/opt/mine/opencode"},
        {"sign_in": SignInStatus(signed_in=None)},
    ],
    ids=["outdated", "not answering", "not here", "own path missing", "sign-in not known"],
)
@pytest.mark.parametrize("kind", CHATS)
def test_an_engine_that_needs_a_look_first_has_no_step(client, monkeypatch, tmp_path, kind, state):
    found(monkeypatch, tmp_path, **state)

    assert listed(client, kind)["set_up_step"] is None
    for step in ("install", "sign_in", "test"):
        press(client, kind, step)
    nothing_started(kind)
    assert standalone._states == {}


@pytest.mark.parametrize("state", [NOT_THERE, SIGNED_OUT, {}], ids=["gone", "signed out", "ready"])
@pytest.mark.parametrize("kind", CHATS)
def test_set_up_starts_nothing_on_an_engine_the_trader_switched_off(
    client, monkeypatch, tmp_path, kind, state
):
    found(monkeypatch, tmp_path)
    confine(kind)
    assert agent_engines_db.set_enabled(kind, False) is agent_engines_db.SwitchSaved.SAVED
    found(monkeypatch, tmp_path, **state)

    row = listed(client, kind)
    assert row["switched_off"] is True and row["set_up_step"] is None
    for step in ("install", "sign_in", "test"):
        press(client, kind, step)
    nothing_started(kind)
    assert standalone._states == {}
    assert listed(client, kind)["enabled"] is False


@pytest.mark.parametrize("kind", CHATS)
def test_a_failed_or_ready_engine_has_no_step(client, monkeypatch, tmp_path, kind):
    found(monkeypatch, tmp_path)
    confine(kind)
    assert listed(client, kind)["set_up_step"] is None
    assert agent_engines_db.switch_off_unconfined(kind, "It ran a command.")
    assert listed(client, kind)["set_up_step"] is None
    press(client, kind, "test")
    nothing_started(kind)


@pytest.mark.parametrize("shown", ["install", "sign_in", "test"])
@pytest.mark.parametrize("kind", CHATS)
def test_a_press_takes_only_the_step_its_row_showed(client, monkeypatch, tmp_path, kind, shown):
    """A page left open while the engine moved on starts nothing its row did not say."""
    states: dict[str, dict[str, Any]] = {"install": NOT_THERE, "sign_in": SIGNED_OUT, "test": {}}
    monkeypatch.setattr(device_login, "_launch", lambda *_a: None)
    for now, state in states.items():
        if now == shown:
            continue
        found(monkeypatch, tmp_path, **state)
        press(client, kind, shown)
        nothing_started(kind)
        assert standalone._states == {}


@pytest.mark.parametrize("body", [{}, {"step": None}, {"step": "everything"}, {"step": ["test"]}])
def test_a_press_without_a_step_says_to_load_the_page_again(client, monkeypatch, tmp_path, body):
    found(monkeypatch, tmp_path)

    status, answer = ask(client, "post", f"{ENGINES}/codex/set-up", body)

    assert status == 400 and "Load this page again" in answer["message"]
    nothing_started("codex")


# --- installing -------------------------------------------------------------------------


def test_one_press_installs_opencode_and_its_test_follows_by_itself(client, engines, downloads):
    before = listed(client, OWN)
    assert (before["installed"], before["set_up_step"]) == (False, "install")
    assert before["tests_after_sign_in"] is True
    downloads.go_on.clear()

    row = press(client, OWN, "install")
    assert row["own_copy"]["state"] == "installing" and row["set_up_step"] is None
    assert row["test_refusal"] == "OpenAlgo is installing OpenCode."
    assert wait_until(lambda: listed(client, OWN)["own_copy"]["done"] == 40_000_000, 10)
    assert retest.check() is None
    downloads.go_on.set()
    assert wait_until(lambda: listed(client, OWN)["test_waiting"], 60)
    tested(OWN)

    row = listed(client, OWN)
    assert row["last_test"]["result"] == "pass" and row["last_test"]["automatic"] is True
    assert row["enabled"] is True and row["set_up_step"] is None
    assert downloads.started == 1 and retest.check() is None
    offered = {ai["key"] for ai in ask(client, "get", "/agent/api/model-catalog")[1]["data"]}
    assert f"engine:{OWN}" in offered


def test_an_install_that_failed_says_why_and_the_same_button_goes_on(client, engines, downloads):
    downloads.fails = UNREACHABLE
    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["own_copy"]["state"] == "failed", 30)
    settled()

    row = listed(client, OWN)
    assert row["own_copy"]["reason"] == UNREACHABLE and row["set_up_step"] == "install"
    assert row["test_waiting"] is False and retest.check() is None

    downloads.fails = None
    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["test_waiting"], 60)
    tested(OWN)
    assert listed(client, OWN)["enabled"] is True and downloads.started == 2


def test_an_install_cut_off_by_a_restart_starts_over_from_the_same_button(
    client, engines, downloads
):
    downloads.fails = "OpenAlgo stopped."
    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["own_copy"]["state"] == "failed", 30)
    restart()

    row = listed(client, OWN)
    assert (row["installed"], row["set_up_step"]) == (False, "install")
    assert row["own_copy"]["state"] == "absent" and row["test_waiting"] is False
    assert retest.check() is None

    downloads.fails = None
    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["test_waiting"], 60)
    tested(OWN)
    assert listed(client, OWN)["enabled"] is True


@pytest.mark.parametrize("missing", ["setting", "api key"])
def test_an_install_no_test_can_follow_leaves_the_engine_at_the_test_button(
    client, engines, downloads, monkeypatch, missing
):
    if missing == "setting":
        agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    else:
        monkeypatch.setattr(retest, "get_api_key_for_tradingview", lambda _user: None)
    before = listed(client, OWN)
    assert before["set_up_step"] == "install" and before["tests_after_sign_in"] is False

    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["installed"], 60)
    settled()

    row = listed(client, OWN)
    assert row["signed_in"] is True and row["set_up_step"] is None
    nothing_started(OWN)
    assert row["test_refusal"] == (retest.NO_API_KEY if missing == "api key" else None)


def test_a_heavy_or_vendor_install_is_never_started_by_set_up(client, engines, monkeypatch):
    begun: list[str] = []
    monkeypatch.setattr(standalone, "start_install", lambda spec, _done: begun.append(spec.kind))
    found(monkeypatch, engines.root, **NOT_THERE)

    for kind in ("claude_code", "codex", "antigravity", "grok"):
        press(client, kind, "install")

    assert begun == [] and engines.foreign == []


# --- signing in -------------------------------------------------------------------------


def test_one_press_starts_the_sign_in_and_the_test_follows_it(client, engines):
    assert listed(client, "codex")["set_up_step"] == "sign_in"

    row = press(client, "codex", "sign_in")
    assert row["signing_in"] is True and row["set_up_step"] is None
    assert wait_until(lambda: device_login.status("codex").state == "pending", 30)
    status, body = ask(client, "get", f"{ENGINES}/codex/sign-in")
    assert status == 200 and body["data"]["user_code"]
    assert retest.check() is None

    (engines.home / ".oa-fake" / "codex-approve").write_text("", encoding="utf-8")
    assert wait_until(lambda: device_login.status("codex").state == "signed_in", 60)
    settled()
    tested("codex")
    row = listed(client, "codex")
    assert (row["enabled"], row["signing_in"], row["set_up_step"]) == (True, False, None)


def test_a_sign_in_cancelled_or_cut_off_by_a_restart_starts_again_from_the_same_button(
    client, engines
):
    press(client, "codex", "sign_in")
    assert wait_until(lambda: device_login.status("codex").state == "pending", 30)
    first = device_login.status("codex").flow_id
    assert ask(client, "delete", f"{ENGINES}/codex/sign-in")[0] == 200
    assert wait_until(lambda: not device_login.status("codex").live, 60)
    settled()
    assert listed(client, "codex")["set_up_step"] == "sign_in"

    press(client, "codex", "sign_in")
    assert wait_until(lambda: device_login.status("codex").state == "pending", 30)
    second = device_login.status("codex").flow_id
    restart()
    row = listed(client, "codex")
    assert (row["signing_in"], row["set_up_step"]) == (False, "sign_in")

    press(client, "codex", "sign_in")
    assert device_login.status("codex").flow_id not in (first, second, None)
    assert retest.check() is None


def test_a_sign_in_that_cannot_start_says_why(client, engines, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise device_login.SignInRefused("too_many", "Two sign-ins are already running.")

    monkeypatch.setattr(device_login, "start", refuse)

    status, body = ask(client, "post", f"{ENGINES}/codex/set-up", {"step": "sign_in"})

    assert (status, body["message"]) == (409, "Two sign-ins are already running.")


def test_a_terminal_sign_in_is_never_started_by_set_up(client, engines):
    assert listed(client, "claude_code")["set_up_step"] is None
    press(client, "claude_code", "sign_in")
    nothing_started("claude_code")
    assert not any("login" in call["argv"] for call in calls(engines.home, "claude"))


def test_an_install_is_never_followed_by_a_sign_in(client, engines, downloads, monkeypatch):
    begun: list[str] = []
    monkeypatch.setattr(device_login, "start", lambda kind, **_k: begun.append(kind))
    press(client, OWN, "install")
    assert wait_until(lambda: listed(client, OWN)["installed"], 60)
    settled()
    assert begun == []


@pytest.mark.parametrize("kind", ["claude_code", "codex"])
def test_check_again_after_the_vendor_s_install_runs_the_test_of_one_found_signed_in(
    client, monkeypatch, tmp_path, engines, kind
):
    found(monkeypatch, tmp_path, **NOT_THERE)
    monkeypatch.setattr(discovery, "request_refresh", lambda *_a, **_k: True)
    assert listed(client, kind)["tests_after_sign_in"] is True

    assert ask(client, "post", f"{ENGINES}/refresh", {"signed_in": kind})[0] == 202
    assert retest.check() is None
    found(monkeypatch, tmp_path)

    tested(kind)
    assert listed(client, kind)["enabled"] is True


# --- the Test ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", CHATS)
def test_a_test_that_did_not_finish_runs_again_on_the_same_button(
    client, monkeypatch, tmp_path, kind
):
    found(monkeypatch, tmp_path)
    monkeypatch.setattr(confinement, "_test", ends("inconclusive"))
    press(client, kind, "test")
    tested(kind)
    row = listed(client, kind)
    assert row["last_test"]["result"] == "inconclusive" and row["set_up_step"] == "test"
    assert [retest.check() for _ in range(3)] == [None] * 3

    monkeypatch.setattr(confinement, "_test", ends("pass"))
    press(client, kind, "test")
    tested(kind)
    assert listed(client, kind)["enabled"] is True


def test_a_test_cut_off_by_a_restart_runs_again_on_the_same_button(client, monkeypatch, tmp_path):
    found(monkeypatch, tmp_path)
    press(client, "codex", "test")
    asked = agent_engine_tests_db.kept_request("codex")
    assert asked is not None and agent_engine_tests_db.start_request("codex", asked)
    retest.reset_state()

    row = listed(client, "codex")
    assert row["last_test"]["message"] == confinement.stopped_during_sentence("Codex")
    assert row["set_up_step"] == "test" and retest.check() is None

    press(client, "codex", "test")
    tested("codex")
    assert listed(client, "codex")["enabled"] is True


def test_a_press_that_could_not_be_saved_says_to_try_again(client, monkeypatch, tmp_path):
    found(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_engine_tests_db, "request_test", lambda *_a: False)

    status, body = ask(client, "post", f"{ENGINES}/codex/set-up", {"step": "test"})

    assert (status, body["message"]) == (500, "OpenAlgo could not set up Codex. Try again.")


@pytest.mark.parametrize("kind", CHATS)
def test_a_test_that_needs_another_model_leaves_the_choice_to_the_trader(
    client, monkeypatch, tmp_path, kind
):
    found(monkeypatch, tmp_path)
    refused = engine_chat._DefaultRefused("Its free usage limit is reached.", None)
    monkeypatch.setitem(engine_chat._default_refused, kind, refused)

    row = listed(client, kind)
    assert row["test_note"] is not None and row["set_up_step"] is None
    press(client, kind, "test")
    nothing_started(kind)


# --- two at the same moment -------------------------------------------------------------


def together(*acts: Callable[[], Any]) -> list[Any]:
    gate, answers = threading.Barrier(len(acts)), [None] * len(acts)

    def run(at: int, act: Callable[[], Any]) -> None:
        gate.wait(10)
        answers[at] = act()

    threads = [threading.Thread(target=run, args=each) for each in enumerate(acts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return answers


def another(client) -> Any:
    """A second page of the same trader."""
    return signed_in(client.application, USER)


def test_two_presses_at_once_install_once_and_both_see_it(client, engines, downloads):
    downloads.go_on.clear()
    pages = [client, another(client)]

    rows = together(*(lambda page=page: press(page, OWN, "install") for page in pages))

    assert [row["own_copy"]["state"] for row in rows] == ["installing"] * 2
    downloads.go_on.set()
    assert wait_until(lambda: listed(client, OWN)["test_waiting"], 60)
    tested(OWN)
    assert downloads.started == 1 and retest.check() is None


def test_two_presses_at_once_start_one_sign_in_and_both_see_it(client, engines):
    pages = [client, another(client)]

    rows = together(*(lambda page=page: press(page, "codex", "sign_in") for page in pages))

    assert [row["signing_in"] for row in rows] == [True, True]
    assert wait_until(lambda: device_login.status("codex").state == "pending", 30)
    seen = {ask(page, "get", f"{ENGINES}/codex/sign-in")[1]["data"]["user_code"] for page in pages}
    assert len(seen) == 1
    logins = [call for call in calls(engines.home, "codex") if "--device-auth" in call["argv"]]
    assert len(logins) == 1


def test_two_presses_at_once_run_one_test_and_both_see_it(client, monkeypatch, tmp_path):
    found(monkeypatch, tmp_path)
    ran, go_on = [], threading.Event()

    def slow(plan) -> confinement.SafetyTestResult:
        ran.append(plan)
        assert go_on.wait(30)
        return ends("inconclusive")(plan)

    monkeypatch.setattr(confinement, "_test", slow)
    pages = [client, another(client)]

    rows = together(*(lambda page=page: press(page, "codex", "test") for page in pages))
    assert [row["test_waiting"] or row["testing"] for row in rows] == [True, True]
    assert retest.check() == "codex"
    assert wait_until(lambda: len(ran) == 1, 30)
    assert all(press(page, "codex", "test")["testing"] for page in pages)
    status, body = ask(client, "post", f"{ENGINES}/codex/test")
    assert status == 409, body
    go_on.set()
    assert wait_until(lambda: not retest.running("codex"), 60)

    assert retest.check() is None and len(ran) == 1


def test_a_press_that_lands_as_a_test_by_hand_starts_asks_for_no_second_one(
    client, monkeypatch, tmp_path
):
    found(monkeypatch, tmp_path)
    monkeypatch.setattr(confinement, "_test", ends("inconclusive"))
    real = retest.ask_for_test
    by_hand: list[int] = []

    def test_by_hand_runs_first(spec, at=None):
        by_hand.append(ask(another(client), "post", f"{ENGINES}/{spec.kind}/test")[0])
        return real(spec, at)

    monkeypatch.setattr(retest, "ask_for_test", test_by_hand_runs_first)
    press(client, "codex", "test")

    assert by_hand == [200]
    assert listed(client, "codex")["test_waiting"] is False and retest.check() is None


def test_test_by_hand_beside_set_up_runs_one_test(client, monkeypatch, tmp_path):
    found(monkeypatch, tmp_path)
    ran: list[Any] = []

    def once(plan) -> confinement.SafetyTestResult:
        ran.append(plan)
        return ends("inconclusive")(plan)

    monkeypatch.setattr(confinement, "_test", once)
    press(client, "codex", "test")

    assert ask(client, "post", f"{ENGINES}/codex/test")[0] == 200

    assert retest.check() is None and len(ran) == 1
