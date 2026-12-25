"""The usage ledger: what each answer and summary used, kept by IST month.

Every agent table lives in a scratch SQLite file. No test calls a model: the
streams are written by hand and the summary model is a stub.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as Event
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import catalog, compaction, usage_ledger
from services.agent.frames import Usage
from services.agent.stream import EventTranslator

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "ledger-tests"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def conversation() -> int:
    row, failure = agent_db.create_conversation(USER, surface="chat", title="Spend")
    assert row is not None, failure
    return int(row["id"])


def rows() -> list[agent_db.AgUsage]:
    return agent_db.db_session.query(agent_db.AgUsage).order_by(agent_db.AgUsage.id).all()


def usage(**fields: Any) -> dict[str, Any]:
    frame = {"type": "usage", "input_tokens": 1200, "output_tokens": 300, "billing": "metered"}
    frame.update(fields)
    return frame


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def booked_at(moment: datetime, **fields: Any) -> None:
    usage_ledger.book(usage(**fields), kind=usage_ledger.TURN, conversation_id=None, source="you")
    newest = rows()[-1]
    newest.ts = moment.astimezone(UTC).replace(tzinfo=None)
    agent_db.db_session.commit()


class TestBook:
    def test_a_frame_is_booked_with_its_tokens_cost_and_billing(self, store):
        chat = conversation()

        booked = usage_ledger.book(
            usage(cached_tokens=200, reasoning_tokens=40, cost_usd=0.0042, model="gpt-4o-mini"),
            kind=usage_ledger.TURN,
            conversation_id=chat,
            source="you",
            run_id="run-1",
        )

        assert booked
        [row] = rows()
        assert (row.kind, row.billing, row.model, row.conversation_id, row.run_id) == (
            "turn",
            "metered",
            "gpt-4o-mini",
            chat,
            "run-1",
        )
        assert (row.input_tokens, row.output_tokens, row.cached_tokens, row.reasoning_tokens) == (
            1200,
            300,
            200,
            40,
        )
        assert row.cost_usd == pytest.approx(0.0042)

    def test_nothing_is_booked_for_a_stream_that_reported_nothing(self, store):
        assert not usage_ledger.book(
            None, kind=usage_ledger.TURN, conversation_id=None, source="you"
        )
        assert not usage_ledger.book(
            usage(input_tokens=0, output_tokens=0),
            kind=usage_ledger.TURN,
            conversation_id=None,
            source="you",
        )
        assert rows() == []

    def test_an_unknown_billing_kind_counts_as_money_spent(self, store):
        usage_ledger.book(
            usage(billing="mystery", cost_usd=0.5),
            kind=usage_ledger.TURN,
            conversation_id=None,
            source="you",
        )

        assert rows()[0].billing == "metered"
        month = usage_ledger.this_month()
        assert month is not None and month.spent_usd == pytest.approx(0.5)

    @pytest.mark.parametrize("cost", [float("nan"), float("inf"), -1.0, True, "cheap"])
    def test_a_cost_that_is_not_a_price_is_booked_as_unknown(self, store, cost):
        usage_ledger.book(
            usage(cost_usd=cost), kind=usage_ledger.TURN, conversation_id=None, source="you"
        )

        assert rows()[0].cost_usd is None

    def test_negative_or_unreadable_counts_are_booked_as_zero(self, store):
        usage_ledger.book(
            usage(input_tokens=-5, output_tokens="many", cost_usd=0.1),
            kind=usage_ledger.TURN,
            conversation_id=None,
            source="you",
        )

        row = rows()[0]
        assert (row.input_tokens, row.output_tokens) == (0, 0)

    @pytest.mark.parametrize(
        "kind", [usage_ledger.TURN, usage_ledger.COMPACTION, usage_ledger.MEMORY]
    )
    def test_every_kind_the_ledger_names_is_booked(self, store, kind):
        assert usage_ledger.book(usage(), kind=kind, conversation_id=None, source="you")

        assert [row.kind for row in rows()] == [kind]

    def test_an_unknown_kind_is_refused(self, store):
        assert not usage_ledger.book(usage(), kind="guess", conversation_id=None, source="you")
        assert rows() == []


class TestMonth:
    def test_the_month_is_the_ist_calendar_month(self):
        just_after = datetime(2026, 12, 1, 0, 10, tzinfo=usage_ledger.MONTH_ZONE)

        assert usage_ledger.month_start(just_after) == datetime(2026, 11, 30, 18, 30)
        assert usage_ledger.month_start(just_after.astimezone(UTC)) == datetime(
            2026, 11, 30, 18, 30
        )

    def test_only_this_months_rows_count(self, store):
        start = datetime(2026, 12, 1, tzinfo=usage_ledger.MONTH_ZONE)
        booked_at(start - timedelta(seconds=1), cost_usd=5.0)
        booked_at(start, cost_usd=1.25)
        booked_at(start + timedelta(days=20), cost_usd=0.75)

        month = usage_ledger.this_month(start + timedelta(days=21))

        assert month is not None
        assert month.month == "2026-12"
        assert month.spent_usd == pytest.approx(2.0)

    def test_only_metered_usage_is_money_spent(self, store):
        usage_ledger.book(
            usage(cost_usd=0.3), kind=usage_ledger.TURN, conversation_id=None, source="you"
        )
        usage_ledger.book(usage(), kind=usage_ledger.TURN, conversation_id=None, source="you")
        usage_ledger.book(
            usage(billing="subscription", input_tokens=9000),
            kind=usage_ledger.TURN,
            conversation_id=None,
            source="you",
        )
        usage_ledger.book(
            usage(billing="engine", input_tokens=7000),
            kind=usage_ledger.TURN,
            conversation_id=None,
            source="you",
        )

        month = usage_ledger.this_month()

        assert month is not None
        assert month.spent_usd == pytest.approx(0.3)
        assert month.unpriced == 1
        assert month.by_billing["subscription"].input_tokens == 9000
        assert month.by_billing["engine"].input_tokens == 7000
        assert month.by_billing["metered"].rows == 2

    def test_deleting_a_chat_leaves_what_it_spent_in_the_month(self, store):
        chat = conversation()
        usage_ledger.book(
            usage(cost_usd=0.9), kind=usage_ledger.TURN, conversation_id=chat, source="you"
        )

        assert agent_db.delete_conversation(chat, USER)

        month = usage_ledger.this_month()
        assert month is not None and month.spent_usd == pytest.approx(0.9)

    def test_an_empty_month_spent_nothing(self, store):
        month = usage_ledger.this_month()

        assert month is not None
        assert (month.spent_usd, month.unpriced, dict(month.by_billing)) == (0.0, 0, {})


class TestStreams:
    def drive(self, chat: int, frames: list[dict[str, Any]]) -> list[str]:
        recorder = agent_routes._TurnRecorder()
        return list(
            agent_routes._record_stream(
                iter([sse(frame) for frame in frames]), recorder, chat, USER, source="you"
            )
        )

    def test_a_stream_books_its_last_usage_frame_once(self, store):
        chat = conversation()

        self.drive(
            chat,
            [
                {"type": "start", "run_id": "run-7", "session_id": "s"},
                {"type": "token", "delta": "NIFTY is "},
                usage(input_tokens=500, output_tokens=20, cost_usd=0.001),
                usage(input_tokens=1500, output_tokens=90, cost_usd=0.004),
                {"type": "done", "reason": "stop"},
            ],
        )

        [row] = rows()
        assert (row.input_tokens, row.output_tokens, row.run_id) == (1500, 90, "run-7")
        assert row.cost_usd == pytest.approx(0.004)

    def test_a_message_sent_mid_answer_does_not_lose_the_streams_usage(self, store):
        chat = conversation()

        self.drive(
            chat,
            [
                {"type": "token", "delta": "Looking at NIFTY"},
                usage(billing="engine", input_tokens=800),
                {"type": "steered", "content": "and BANKNIFTY"},
                {"type": "token", "delta": "Both are up"},
                usage(billing="engine", input_tokens=1900),
                {"type": "done", "reason": "stop"},
            ],
        )

        [row] = rows()
        assert (row.billing, row.input_tokens) == ("engine", 1900)

    def test_a_stream_with_no_usage_books_nothing(self, store):
        self.drive(conversation(), [{"type": "token", "delta": "hi"}, {"type": "done"}])

        assert rows() == []

    def test_a_stream_the_client_left_still_books_what_it_used(self, store):
        chat = conversation()
        recorder = agent_routes._TurnRecorder()
        frames = [usage(input_tokens=640, cost_usd=0.002), {"type": "token", "delta": "x"}]
        stream = agent_routes._record_stream(
            iter([sse(frame) for frame in frames]), recorder, chat, USER, source="you"
        )

        next(stream)
        stream.close()

        assert rows()[0].input_tokens == 640


def completed(input_tokens: int, *, metrics_input: int) -> list[Event]:
    return [
        Event(
            event="ModelRequestCompleted",
            model="gpt-4o-mini",
            input_tokens=input_tokens,
            output_tokens=20,
            total_tokens=input_tokens + 20,
            cache_read_tokens=0,
            reasoning_tokens=0,
            time_to_first_token=0.2,
        ),
        Event(
            event="RunCompleted",
            metrics=Event(
                input_tokens=metrics_input,
                output_tokens=40,
                total_tokens=metrics_input + 40,
                cache_read_tokens=0,
                reasoning_tokens=0,
                time_to_first_token=0.2,
                cost=0.25,
            ),
        ),
    ]


def last_usage(translator: EventTranslator, events: list[Any]) -> Usage:
    frames = [frame for event in events for frame in translator.translate(event)]
    return [frame for frame in frames if isinstance(frame, Usage)][-1]


class TestResumedRuns:
    def test_a_resumed_run_reports_only_the_calls_it_made(self):
        translator = EventTranslator(1, model="gpt-4o-mini", resumed=True)

        frame = last_usage(translator, completed(2000, metrics_input=3000))

        assert (frame.input_tokens, frame.output_tokens) == (2000, 20)
        assert frame.cost_usd != 0.25

    def test_a_run_that_was_not_resumed_still_reports_the_runs_total(self):
        translator = EventTranslator(1, model="gpt-4o-mini")

        frame = last_usage(translator, completed(2000, metrics_input=3000))

        assert (frame.input_tokens, frame.output_tokens) == (3000, 40)


class SummaryModel:
    def __init__(self, model_id: str, *, fail: bool = False) -> None:
        self.id = model_id
        self.fail = fail

    def response_stream(self, messages):
        from agno.models.response import ModelResponse, ModelResponseEvent

        yield ModelResponse(content="The trader asked about NIFTY.")
        yield ModelResponse(
            event=ModelResponseEvent.model_request_completed.value,
            input_tokens=4000,
            output_tokens=120,
            cache_read_tokens=1000,
            reasoning_tokens=None,
        )
        if self.fail:
            raise RuntimeError("provider down")


class TestSummaries:
    def test_a_summary_is_booked_as_compaction_and_priced(self, store, monkeypatch):
        chat = conversation()
        priced: list[dict[str, Any]] = []

        def price(model, **counts):
            priced.append({"model": model, **counts})
            return 0.0031

        monkeypatch.setattr(catalog, "estimate_cost", price)

        text = compaction._ask(
            SummaryModel("gpt-4o-mini"), "summarise", chat, by=compaction.BY_AUTO
        )

        assert text == "The trader asked about NIFTY."
        [row] = rows()
        assert (row.kind, row.billing, row.conversation_id) == ("compaction", "metered", chat)
        assert (row.input_tokens, row.output_tokens, row.cached_tokens) == (4000, 120, 1000)
        assert row.cost_usd == pytest.approx(0.0031)
        assert priced == [
            {
                "model": "gpt-4o-mini",
                "input_tokens": 4000,
                "output_tokens": 120,
                "cached_tokens": 1000,
            }
        ]

    def test_a_summary_on_a_plan_model_is_booked_without_a_price(self, store, monkeypatch):
        monkeypatch.setattr(catalog, "estimate_cost", lambda *_args, **_kwargs: 0.0)

        compaction._ask(
            SummaryModel("chatgpt/gpt-5.3-instant"),
            "summarise",
            conversation(),
            by=compaction.BY_AUTO,
        )

        [row] = rows()
        assert (row.billing, row.cost_usd) == ("subscription", None)

    def test_a_summary_that_failed_still_books_what_it_used(self, store, monkeypatch):
        monkeypatch.setattr(catalog, "estimate_cost", lambda *_args, **_kwargs: 0.002)

        with pytest.raises(RuntimeError):
            compaction._ask(
                SummaryModel("gpt-4o-mini", fail=True),
                "summarise",
                conversation(),
                by=compaction.BY_AUTO,
            )

        assert rows()[0].input_tokens == 4000

    def test_a_price_table_that_fails_books_the_tokens_unpriced(self, store, monkeypatch):
        def broken(*_args, **_kwargs):
            raise RuntimeError("no price table")

        monkeypatch.setattr(catalog, "estimate_cost", broken)

        compaction._ask(
            SummaryModel("gpt-4o-mini"), "summarise", conversation(), by=compaction.BY_AUTO
        )

        [row] = rows()
        assert (row.input_tokens, row.cost_usd) == (4000, None)


def test_the_usage_route_reports_this_month(store, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    usage_ledger.book(
        usage(cost_usd=1.5), kind=usage_ledger.TURN, conversation_id=None, source="you"
    )
    client = signed_in(agent_app(), USER)

    response = client.get("/agent/api/usage")

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["month"] == datetime.now(usage_ledger.MONTH_ZONE).strftime("%Y-%m")
    assert data["spent_usd"] == pytest.approx(1.5)
    assert data["by_billing"]["metered"]["input_tokens"] == 1200


def test_the_usage_route_says_when_the_ledger_cannot_be_read(store, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_db, "usage_since", lambda _since: None)

    response = signed_in(agent_app(), USER).get("/agent/api/usage")

    assert response.status_code == 500
    assert response.get_json()["status"] == "error"
