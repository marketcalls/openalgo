"""The monthly spend limit: which turns it stops, when it warns, and what it leaves alone.

Every agent table lives in a scratch SQLite file and the spend is booked into
the real ledger by hand. No test calls a model.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import settings as agent_settings
from services.agent import spend_cap, usage_ledger
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "spend-cap-tests"
METERED = "openai/gpt-4o-mini"
PLAN = "chatgpt/gpt-5.2"
MID_DECEMBER = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    agent_settings._settings_cache.clear()
    spend_cap._reset_for_tests()
    yield
    spend_cap._reset_for_tests()
    agent_settings._settings_cache.clear()
    cleanup()


def limit(dollars: str) -> None:
    agent_settings.update({agent_settings.KEY_MONTHLY_SPEND_LIMIT_USD: dollars})


def spent(dollars: float, *, billing: str = "metered") -> None:
    frame = {"type": "usage", "input_tokens": 1000, "output_tokens": 200, "billing": billing}
    frame["cost_usd"] = dollars
    assert usage_ledger.book(frame, kind=usage_ledger.TURN, conversation_id=None, source="you")


class TestTheSetting:
    def test_there_is_no_limit_until_one_is_set(self, store):
        assert agent_settings.get_monthly_spend_limit() == Decimal("0")
        assert spend_cap.limited() is False

    def test_a_limit_is_kept_in_cents_and_may_not_be_negative(self, store):
        limit("12.345")

        assert agent_settings.get_monthly_spend_limit() == Decimal("12.35")
        assert agent_settings.get_all()["monthly_spend_limit_usd"] == "12.35"
        with pytest.raises(ValueError, match="at least 0"):
            limit("-1")

    def test_an_unreadable_store_leaves_the_limit_unknown_and_stops_nothing(
        self, store, monkeypatch
    ):
        monkeypatch.setattr(agent_settings, "_load_all", lambda **_k: agent_settings._EMPTY)

        assert agent_settings.get_monthly_spend_limit() is None
        assert spend_cap.limited() is False
        assert spend_cap.check(METERED) == spend_cap.Verdict()


class TestCheck:
    @pytest.fixture(autouse=True)
    def december_ledger(self):
        # Book the rows in the same IST month as the fixed spending checks.
        with patch.object(agent_db, "datetime", wraps=datetime) as clock:
            clock.now.return_value = MID_DECEMBER
            yield

    def test_with_no_limit_nothing_is_read_or_refused(self, store, monkeypatch):
        monkeypatch.setattr(usage_ledger, "this_month", _must_not_run)
        spent(500.0)

        assert spend_cap.check(METERED) == spend_cap.Verdict()

    def test_a_metered_turn_under_the_limit_starts_quietly(self, store):
        limit("10")
        spent(7.99)

        assert spend_cap.check(METERED, now=MID_DECEMBER) == spend_cap.Verdict()

    def test_a_metered_turn_at_the_limit_is_refused_with_the_figures_and_the_way_out(self, store):
        limit("10")
        spent(6.0)
        spent(4.0)

        verdict = spend_cap.check(METERED, now=MID_DECEMBER)

        assert verdict.refusal == (
            "This month's API model spend, $10.00, has reached your $10.00 monthly limit. "
            "Raise the limit in Agent settings, or ask with a ChatGPT plan model or an "
            "engine. The limit resets on 1 January."
        )

    def test_a_plan_model_answers_past_the_limit(self, store):
        limit("10")
        spent(25.0)

        assert spend_cap.check(PLAN, now=MID_DECEMBER) == spend_cap.Verdict()

    def test_plan_and_engine_usage_does_not_count_toward_the_limit(self, store):
        limit("10")
        spent(40.0, billing="subscription")
        spent(40.0, billing="engine")

        assert spend_cap.check(METERED, now=MID_DECEMBER).refusal is None

    def test_last_months_spend_does_not_count(self, store):
        limit("10")
        spent(25.0)

        assert spend_cap.check(METERED, now=MID_DECEMBER).refusal is not None
        assert spend_cap.check(METERED, now=datetime(2027, 1, 2, tzinfo=UTC)).refusal is None

    def test_an_unreadable_ledger_refuses_rather_than_guess(self, store, monkeypatch):
        limit("10")
        monkeypatch.setattr(agent_db, "usage_since", lambda _since: None)

        assert spend_cap.check(METERED).refusal == spend_cap.UNREADABLE

    def test_the_warning_comes_at_80_percent_once_a_month(self, store):
        limit("10")
        spent(8.0)

        first = spend_cap.check(METERED, now=MID_DECEMBER)
        second = spend_cap.check(METERED, now=MID_DECEMBER)

        assert first == spend_cap.Verdict(
            notice=(
                "This month's API model spend is $8.00 of your $10.00 monthly limit. New "
                "messages to API models stop at the limit."
            )
        )
        assert second == spend_cap.Verdict()

    def test_the_month_ends_at_ist_midnight(self, store):
        limit("10")
        spent(10.0)

        last_ist_minute = datetime(2026, 12, 31, 18, 29, tzinfo=UTC)
        verdict = spend_cap.check(METERED, now=last_ist_minute)

        assert verdict.refusal is not None and verdict.refusal.endswith("resets on 1 January.")


def _must_not_run(*_args: Any, **_kwargs: Any) -> None:
    raise AssertionError("the ledger was read with no limit set")


@pytest.fixture
def chat(store, monkeypatch) -> Iterator[Any]:
    """A signed-in client on a default metered model whose answers are recorded.

    The model is a local one so it resolves with no stored key; it is still
    billed as metered, which is all the limit asks of it.
    """
    runs: list[dict[str, Any]] = []

    def stream_run(*_args: Any, **kwargs: Any) -> Iterator[str]:
        runs.append(kwargs)
        yield 'data: {"type": "done", "reason": "stop"}\n\n'

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    stream_registry._reset_for_tests()
    created, failure = agent_db.create_model(
        {
            "provider_kind": "ollama",
            "model_name": "llama3.1",
            "display_name": "Llama 3.1",
            "base_url": "http://127.0.0.1:11434",
        }
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    assert agent_db.set_default_model(created["id"]) == (True, None)
    yield signed_in(agent_app(), USER), runs
    stream_registry._reset_for_tests()


def ask(client: Any, message: str = "How did NIFTY close?") -> tuple[int, str]:
    response = client.post("/agent/api/chat/stream", json={"message": message})
    return response.status_code, response.get_data(as_text=True)


def frames(text: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def test_a_chat_at_the_limit_is_refused_before_anything_is_stored(chat):
    client, runs = chat
    limit("5")
    spent(5.0)

    status, text = ask(client)

    assert status == 409
    body = json.loads(text)
    assert body["kind"] == "config"
    assert body["message"].startswith("This month's API model spend, $5.00, has reached")
    assert runs == []
    assert agent_db.list_conversations(USER) == []


def test_a_chat_near_the_limit_answers_with_the_warning_first(chat):
    client, runs = chat
    limit("5")
    spent(4.5)

    status, text = ask(client)

    assert status == 200 and len(runs) == 1
    [notice, done] = frames(text)
    assert notice == {
        "type": "notice",
        "level": "warning",
        "message": (
            "This month's API model spend is $4.50 of your $5.00 monthly limit. New messages "
            "to API models stop at the limit."
        ),
    }
    assert done["type"] == "done"

    _status, again = ask(client, "And BANKNIFTY?")
    assert [frame["type"] for frame in frames(again)] == ["done"]


def test_a_chat_with_no_limit_never_reads_the_ledger(chat, monkeypatch):
    client, runs = chat
    monkeypatch.setattr(usage_ledger, "this_month", _must_not_run)

    status, _text = ask(client)

    assert status == 200 and len(runs) == 1
