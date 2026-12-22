"""An engine that passed its safety Test is on for chats, with no switch to turn on.

Every engine that answers chats follows one rule, an install that kept an engine off
before the rule included. Nothing here changes a default, bot or routine model.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from database import agent_db, agent_engines_db
from services.agent import model_catalog
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement, discovery
from services.agent.engines import run as engine_run
from services.agent.engines.spec import get_spec
from services.agent.engines.status import SignInStatus
from services.agent.tools import agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

KINDS = sorted(engine_chat.CHAT_ENGINES)
USER = "engine-on-tests"
PROGRAM = "2.1.0:made-up"


@pytest.fixture
def signed_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[dict[str, bool | None]]:
    """Every engine installed and signed in; a kind mapped to False is signed out."""
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    states: dict[str, bool | None] = {}
    monkeypatch.setattr(discovery, "never_runs_here", lambda _spec: None)
    monkeypatch.setattr(
        discovery,
        "current_state",
        lambda kind: SimpleNamespace(
            sign_in=SignInStatus(signed_in=states.get(kind, True)), models=None
        ),
    )
    monkeypatch.setattr(engine_run, "unavailable_sentence", lambda _spec: None)
    monkeypatch.setattr(engine_run, "trip_reason", lambda _kind: None)
    monkeypatch.setattr(confinement, "fingerprint_matches", lambda _kind, saved: saved == PROGRAM)
    yield states
    cleanup()


def saved_engine(kind: str, *, enabled: bool, confinement: str) -> None:
    """A row as an earlier release left it."""
    agent_db.db_session.add(
        agent_db.AgEngine(
            kind=kind,
            enabled=enabled,
            confinement=confinement,
            confined_fingerprint=PROGRAM if confinement == "confined" else None,
        )
    )
    agent_db.db_session.commit()


def model_row(provider: str, name: str) -> int:
    created, failure = agent_db.create_model(
        {"provider_kind": provider, "model_name": name, "display_name": name, "enabled": True}
    )
    assert created is not None, failure
    return int(created["id"])


def in_the_picker() -> set[str]:
    """The engines the one model picker offers, on the Agent page and beside the chart."""
    return {ai.key.partition(":")[2] for ai in model_catalog.EngineModels().ais([])}


def default_id() -> int | None:
    return next((int(row["id"]) for row in agent_db.list_models() if row["is_default"]), None)


@pytest.mark.parametrize("kind", KINDS)
def test_a_pass_turns_it_on_a_fail_blocks_it_and_a_later_pass_restores_it(signed_in, kind):
    spec = get_spec(kind)
    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(spec) == confinement.untested_turn_sentence(spec.title)

    assert agent_engines_db.record_confined(kind, PROGRAM)
    assert agent_engines_db.engine_switch(kind).enabled is True
    assert in_the_picker() == {kind}
    assert engine_chat.turn_refusal(spec) is None

    assert agent_engines_db.switch_off_unconfined(kind, "It ran a command.")
    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(spec) == engine_run.kept_off_sentence(spec.title)

    assert agent_engines_db.record_confined(kind, PROGRAM)
    assert in_the_picker() == {kind}
    assert engine_chat.turn_refusal(spec) is None


@pytest.mark.parametrize("kind", KINDS)
def test_signing_out_takes_it_out_of_the_picker_and_signing_in_brings_it_back(signed_in, kind):
    assert agent_engines_db.record_confined(kind, PROGRAM)

    signed_in[kind] = False
    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(get_spec(kind)) is not None

    signed_in[kind] = True
    assert in_the_picker() == {kind}


@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_an_earlier_release_kept_off_is_on_after_the_upgrade(signed_in, kind):
    saved_engine(kind, enabled=False, confinement="confined")
    row = model_row("engine", f"{kind}/default")
    agent_db.record_model_test(row, False, "It is switched off.")

    assert engine_chat.turn_on_passed_engines() == [kind]

    assert in_the_picker() == {kind}
    assert engine_chat.turn_refusal(get_spec(kind)) is None
    assert agent_db.ready_engine_fingerprints() == {kind: PROGRAM}
    assert [int(found["id"]) for found in agent_db.list_models()] == [row]


def test_an_install_with_only_that_engine_can_chat_after_the_upgrade(signed_in):
    saved_engine("codex", enabled=False, confinement="confined")
    assert agent_db.ready_engine_fingerprints() == {}

    engine_chat.turn_on_passed_engines()

    (row,) = agent_db.list_models()
    assert row["model_name"] == "codex/default" and row["is_default"] is False
    assert agent_db.ready_engine_fingerprints() == {"codex": PROGRAM}


def test_the_upgrade_turns_on_no_engine_that_has_not_passed(signed_in):
    saved_engine("codex", enabled=False, confinement="untested")
    saved_engine("claude_code", enabled=False, confinement="cannot_confine")

    assert engine_chat.turn_on_passed_engines() == []

    assert not agent_engines_db.engine_switch("codex").enabled
    assert not agent_engines_db.engine_switch("claude_code").enabled
    assert in_the_picker() == set() and agent_db.list_models() == []


def test_the_upgrade_runs_once_so_an_engine_a_client_turns_off_later_stays_off(signed_in):
    saved_engine("codex", enabled=False, confinement="confined")
    engine_chat.turn_on_passed_engines()

    assert agent_engines_db.set_enabled("codex", False) is agent_engines_db.SwitchSaved.SAVED
    assert engine_chat.turn_on_passed_engines() == []

    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(get_spec("codex")) == confinement.off_sentence("Codex")


def test_an_upgrade_cut_short_is_finished_by_the_next_start(signed_in, monkeypatch):
    saved_engine("codex", enabled=False, confinement="confined")
    with monkeypatch.context() as patched:
        patched.setattr(
            agent_engines_db, "set_enabled", lambda *_: agent_engines_db.SwitchSaved.FAILED
        )
        assert engine_chat.turn_on_passed_engines() == []

    assert engine_chat.turn_on_passed_engines() == ["codex"]
    assert len(agent_db.list_models()) == 1


def test_starting_openalgo_runs_the_upgrade(signed_in, monkeypatch):
    saved_engine("codex", enabled=False, confinement="confined")
    monkeypatch.setattr(agent_db, "reseal_secrets", lambda: None)
    monkeypatch.setattr(agent_db, "hold_secrets_for_masking", lambda: None)

    agent_db.init_db()

    assert agent_engines_db.engine_switch("codex").enabled is True


def test_no_default_bot_or_routine_model_changes(signed_in):
    api_model = model_row("openai", "gpt-5.4")
    agent_db.record_model_test(api_model, True, None)
    assert default_id() == api_model
    bot = agent_db.AgBot(user_id=USER, name="Scanner", model_id=api_model)
    routine = agent_db.AgRoutine(
        user_id=USER, name="Open", task="Look", schedule={}, options={"model_id": api_model}
    )
    agent_db.db_session.add_all([bot, routine])
    agent_db.db_session.commit()
    saved_engine("codex", enabled=False, confinement="confined")

    engine_chat.turn_on_passed_engines()
    agent_engines_db.record_confined("claude_code", PROGRAM)
    engine_chat.record_engine_rows(get_spec("claude_code"), by_trader=True)

    agent_db.db_session.expire_all()
    assert default_id() == api_model
    assert agent_db.db_session.query(agent_db.AgBot).one().model_id == api_model
    assert agent_db.db_session.query(agent_db.AgRoutine).one().options == {"model_id": api_model}
