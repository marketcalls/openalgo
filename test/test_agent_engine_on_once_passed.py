"""An engine that passed its safety Test is on for chats, with no switch to turn on.

Every engine that answers chats follows one rule. An upgrade turns on an engine that
passed and was never on; one the trader switched off stays off, whatever is set to it.
Nothing here changes a default, bot or routine model.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db
from sqlalchemy.exc import OperationalError

import blueprints.agent as agent_routes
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


@pytest.fixture
def starts(signed_in, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Start OpenAlgo's agent tables as an update's first start does."""
    monkeypatch.setattr(agent_db, "reseal_secrets", lambda: None)
    monkeypatch.setattr(agent_db, "hold_secrets_for_masking", lambda: None)
    return agent_db.init_db


def saved_engine(kind: str, *, enabled: bool, confinement: str) -> None:
    """A row as an earlier release left it, its switch not used since its Test."""
    passed = confinement == "confined"
    agent_db.db_session.add(
        agent_db.AgEngine(
            kind=kind,
            enabled=enabled,
            confinement=confinement,
            confined_fingerprint=PROGRAM if passed else None,
            confined_at=agent_db.utcnow() if passed else None,
        )
    )
    agent_db.db_session.commit()


def passed_a_while_ago(kind: str, *, then_switched: bool) -> None:
    """``kind`` passed its Test an hour ago, and its switch was used since or was not."""
    then = agent_db.utcnow() - timedelta(hours=1)
    agent_db.db_session.query(agent_db.AgEngine).filter_by(kind=kind).update(
        {"confined_at": then, "updated_at": then + timedelta(milliseconds=40)},
        synchronize_session=False,
    )
    agent_db.db_session.commit()
    if then_switched:
        assert agent_engines_db.set_enabled(kind, True) is agent_engines_db.SwitchSaved.SAVED
        assert agent_engines_db.set_enabled(kind, False) is agent_engines_db.SwitchSaved.SAVED


def saved_on(kind: str, enabled: bool) -> None:
    row = agent_db.db_session.query(agent_db.AgEngine).filter_by(kind=kind).one()
    row.enabled = enabled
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
    for enabled in (False, True):
        saved_on(kind, enabled)
        assert in_the_picker() == set()
        assert engine_chat.turn_refusal(spec) == engine_run.kept_off_sentence(spec.title)

    assert agent_engines_db.record_confined(kind, PROGRAM)
    assert in_the_picker() == {kind}
    assert engine_chat.turn_refusal(spec) is None


@pytest.mark.parametrize("state", ["untested", "cannot_confine"])
@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_that_has_not_passed_is_not_offered_even_while_on(signed_in, kind, state):
    saved_engine(kind, enabled=True, confinement=state)
    row = model_row("engine", f"{kind}/default")
    agent_db.record_model_test(row, True, None)
    title = get_spec(kind).title
    refusal = {
        "untested": confinement.untested_turn_sentence(title),
        "cannot_confine": engine_run.kept_off_sentence(title),
    }

    assert in_the_picker() == set()
    assert agent_db.ready_engine_fingerprints() == {}
    assert engine_chat.turn_refusal(get_spec(kind)) == refusal[state]


@pytest.mark.parametrize("kind", KINDS)
def test_an_updated_engine_waiting_for_its_test_leaves_the_picker_while_on(signed_in, kind):
    assert agent_engines_db.record_confined(kind, PROGRAM)
    assert in_the_picker() == {kind}

    assert agent_engines_db.mark_untested(kind)

    assert agent_engines_db.engine_switch(kind).enabled is True
    assert in_the_picker() == set()


@pytest.mark.parametrize("kind", KINDS)
def test_signing_out_takes_it_out_of_the_picker_and_signing_in_brings_it_back(signed_in, kind):
    assert agent_engines_db.record_confined(kind, PROGRAM)

    signed_in[kind] = False
    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(get_spec(kind)) is not None

    signed_in[kind] = True
    assert in_the_picker() == {kind}


@pytest.mark.parametrize("model", ["default", "a-model-the-trader-picked"])
@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_the_trader_switched_off_stays_off_after_the_upgrade(starts, kind, model):
    saved_engine(kind, enabled=False, confinement="confined")
    row = model_row("engine", f"{kind}/{model}")
    agent_db.record_model_test(row, False, "It is switched off.")

    starts()
    starts()

    spec = get_spec(kind)
    assert agent_engines_db.engine_switch(kind).enabled is False
    assert engine_chat.switched_off(spec) is True
    assert engine_chat.turn_refusal(spec) == confinement.off_sentence(spec.title)
    assert in_the_picker() == set() and agent_db.ready_engine_fingerprints() == {}
    (kept,) = agent_db.list_models()
    assert (int(kept["id"]), kept["last_test_ok"]) == (row, False)


@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_that_passed_and_was_never_on_is_on_after_the_upgrade(starts, kind):
    saved_engine(kind, enabled=False, confinement="confined")
    assert agent_db.ready_engine_fingerprints() == {}

    starts()

    assert in_the_picker() == {kind}
    assert engine_chat.turn_refusal(get_spec(kind)) is None
    (row,) = agent_db.list_models()
    assert row["model_name"] == f"{kind}/default" and row["is_default"] is False
    assert agent_db.ready_engine_fingerprints() == {kind: PROGRAM}


@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_on_before_the_upgrade_stays_on_with_its_models(starts, kind):
    saved_engine(kind, enabled=True, confinement="confined")
    rows = [model_row("engine", f"{kind}/{model}") for model in ("default", "picked")]
    for row in rows:
        agent_db.record_model_test(row, True, None)
    assert agent_db.set_default_model(rows[1])[0]
    before = agent_db.list_models()

    starts()

    assert agent_db.list_models() == before
    assert default_id() == rows[1]
    assert agent_engines_db.engine_switch(kind).enabled is True
    assert engine_chat.switched_off(get_spec(kind)) is False
    assert engine_chat.turn_refusal(get_spec(kind)) is None
    assert in_the_picker() == {kind}


def test_a_name_that_only_looks_like_the_engine_s_does_not_count_as_its_model(signed_in):
    model_row("engine", "claudeXcode/default")
    model_row("openai", "claude_code/default")

    assert agent_engines_db.was_on("claude_code") is False
    assert agent_engines_db.was_on("claudeXcode") is True


def test_an_engine_switched_off_whose_models_the_trader_deleted_stays_off(starts):
    saved_engine("codex", enabled=False, confinement="confined")
    chat, failure = agent_db.create_conversation(USER, title="Earlier")
    assert chat is not None, failure
    agent_db.db_session.add(
        agent_db.AgEngineSession(conversation_id=int(chat["id"]), engine_kind="codex")
    )
    agent_db.db_session.commit()

    starts()

    assert agent_engines_db.engine_switch("codex").enabled is False
    assert in_the_picker() == set() and agent_db.list_models() == []


@pytest.mark.parametrize("kind", KINDS)
def test_an_engine_switched_off_with_its_chats_and_models_deleted_stays_off(starts, kind):
    assert agent_engines_db.record_confined(kind, PROGRAM, on=False)
    passed_a_while_ago(kind, then_switched=True)
    row = model_row("engine", f"{kind}/default")
    chat, failure = agent_db.create_conversation(USER, title="Earlier", model_id=row)
    assert chat is not None, failure
    agent_engines_db.pin_conversation(int(chat["id"]), kind)
    assert agent_db.delete_conversation(int(chat["id"]), USER)[0]
    assert agent_db.delete_model(row)[0]
    assert agent_engines_db.was_on(kind) is False

    starts()

    spec = get_spec(kind)
    assert agent_engines_db.engine_switch(kind).enabled is False
    assert engine_chat.turn_refusal(spec) == confinement.off_sentence(spec.title)
    assert in_the_picker() == set() and agent_db.list_models() == []


def test_an_engine_that_passed_long_ago_and_was_never_switched_is_on_after_the_upgrade(starts):
    assert agent_engines_db.record_confined("codex", PROGRAM, on=False)
    passed_a_while_ago("codex", then_switched=False)

    starts()

    assert in_the_picker() == {"codex"}


def test_a_passed_engine_with_no_time_of_its_test_stays_off(starts):
    saved_engine("codex", enabled=False, confinement="confined")
    agent_db.db_session.query(agent_db.AgEngine).update({"confined_at": None})
    agent_db.db_session.commit()

    starts()

    assert in_the_picker() == set() and agent_db.list_models() == []


def test_the_upgrade_turns_on_no_engine_that_has_not_passed(signed_in):
    saved_engine("codex", enabled=False, confinement="untested")
    saved_engine("claude_code", enabled=False, confinement="cannot_confine")

    assert engine_chat.turn_on_passed_engines() == []

    assert not agent_engines_db.engine_switch("codex").enabled
    assert not agent_engines_db.engine_switch("claude_code").enabled
    assert agent_db.list_models() == []
    for kind in ("codex", "claude_code"):
        saved_on(kind, True)
    assert in_the_picker() == set()


def test_the_upgrade_runs_once_so_an_engine_a_client_turns_off_later_stays_off(signed_in):
    saved_engine("codex", enabled=False, confinement="confined")
    engine_chat.turn_on_passed_engines()

    assert agent_engines_db.set_enabled("codex", False) is agent_engines_db.SwitchSaved.SAVED
    assert engine_chat.turn_on_passed_engines() == []

    assert in_the_picker() == set()
    assert engine_chat.turn_refusal(get_spec("codex")) == confinement.off_sentence("Codex")


def test_the_model_the_upgrade_adds_never_takes_the_place_of_a_deleted_pick(starts):
    """With no default, a chat app's chat and a routine's run follow the last pick."""
    picked = model_row("engine", "claude_code/default")
    agent_db.set_setting(agent_db.SETTING_LAST_PICKED_MODEL, str(picked))
    assert agent_db.delete_model(picked)[0]
    saved_engine("codex", enabled=False, confinement="confined")

    starts()

    assert len(agent_db.list_models()) == 1
    assert agent_db.get_setting(agent_db.SETTING_LAST_PICKED_MODEL) is None
    assert agent_routes._last_pick(USER, None) is None


def test_the_models_the_upgrade_adds_have_no_id_a_deleted_model_had(starts):
    """A browser remembers the id it picked last, and cannot know that model is gone."""
    kept = model_row("openai", "gpt-5.4")
    deleted = {model_row("openai", name) for name in ("gpt-5.4-mini", "gpt-5.5")}
    for row in deleted:
        assert agent_db.delete_model(row)[0]
    for kind in ("codex", "claude_code"):
        saved_engine(kind, enabled=False, confinement="confined")

    starts()

    ids = [int(row["id"]) for row in agent_db.list_models()]
    assert len(set(ids)) == 3 and kept in ids
    assert not deleted & set(ids)
    assert in_the_picker() == {"codex", "claude_code"}


def test_the_upgrade_keeps_a_pick_that_still_exists(starts):
    picked = model_row("engine", "claude_code/default")
    agent_db.set_setting(agent_db.SETTING_LAST_PICKED_MODEL, str(picked))
    saved_engine("codex", enabled=False, confinement="confined")

    starts()

    assert agent_db.get_setting(agent_db.SETTING_LAST_PICKED_MODEL) == str(picked)


def test_an_upgrade_cut_short_is_finished_by_the_next_start(starts, monkeypatch):
    saved_engine("codex", enabled=False, confinement="confined")
    session = agent_db.db_session()
    with monkeypatch.context() as patched:

        def disk_full() -> None:
            raise OperationalError("COMMIT", None, Exception("database or disk is full"))

        patched.setattr(session, "commit", disk_full)
        with pytest.raises(OperationalError):
            engine_chat.turn_on_passed_engines()
    assert agent_db.list_models() == []
    assert agent_engines_db.engine_switch("codex").enabled is False

    starts()

    assert agent_engines_db.engine_switch("codex").enabled is True
    assert len(agent_db.list_models()) == 1


@pytest.mark.parametrize("pinned_to", ["openai", "engine"])
def test_no_default_bot_or_routine_model_changes(starts, pinned_to):
    pin = model_row("openai", "gpt-5.4") if pinned_to == "openai" else None
    if pin is None:
        pin = model_row("engine", "codex/default")
        saved_engine("codex", enabled=True, confinement="confined")
    agent_db.record_model_test(pin, True, None)
    assert agent_db.set_default_model(pin)[0]
    agent_engines_db.set_enabled("codex", False)
    saved_engine("opencode", enabled=False, confinement="confined")
    bot = agent_db.AgBot(user_id=USER, name="Scanner", model_id=pin)
    agent_db.db_session.add(bot)
    agent_db.db_session.commit()
    chat, failure = agent_db.create_conversation(USER, title="Open", model_id=pin)
    assert chat is not None, failure
    options = {"model_id": pin, "trading": True}
    agent_db.db_session.add(
        agent_db.AgRoutine(user_id=USER, name="Open", task="Look", schedule={}, options=options)
    )
    agent_db.db_session.commit()

    starts()
    agent_engines_db.record_confined("claude_code", PROGRAM)
    engine_chat.record_engine_rows(get_spec("claude_code"), by_trader=True)

    agent_db.db_session.expire_all()
    assert default_id() == pin
    assert agent_db.db_session.query(agent_db.AgBot).one().model_id == pin
    kept = agent_db.get_conversation(int(chat["id"]), USER)
    assert kept is not None and kept.model_id == pin
    assert agent_db.db_session.query(agent_db.AgRoutine).one().options == options
    assert in_the_picker() == {"claude_code", "opencode"}
    if pinned_to == "engine":
        assert engine_chat.turn_refusal(get_spec("codex")) == confinement.off_sentence("Codex")
