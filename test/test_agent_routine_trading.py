"""A scheduled routine that trades on its own: which calls it approves, and when it waits.

The rules are checked on their own; then real unattended turns run through the
chat route with a stream that pauses on calls, so the server's own resume, its
audit rows and the inbox line are the ones the app uses.
"""

from __future__ import annotations

import itertools
import json
import threading
import types
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import live_turns, routine_trading, routines
from services.agent.engines import approvals
from services.agent.engines.approvals import AlreadyAnswered, RequestKind, Source, UnknownRequest
from services.agent.tools import ToolContext
from services.agent.tools.routines import RoutinesToolkit
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
DONE = bot_tests.DONE
conversation = check_back_tests.conversation
wait_until = check_back_tests.wait_until

DAILY = {"kind": "daily", "at": "09:20"}
ROUTINE = 7
ORDER_ARGS = {"symbol": "SBIN", "exchange": "NSE", "action": "BUY", "quantity": 1}


def data(frame: dict[str, Any]) -> str:
    return f"data: {json.dumps(frame)}\n\n"


def requirement(call: str, tool: str = "place_order", **values: Any) -> dict[str, Any]:
    return {
        "id": f"req-{call}",
        "tool_call_id": call,
        "tool_name": tool,
        "args": dict(ORDER_ARGS),
        "missing": [],
        **values,
    }


def paused(*asked: dict[str, Any]) -> list[str]:
    frame = {
        "type": "confirm",
        "run_id": "api-run",
        "session_id": "session-1",
        "requirements": list(asked),
    }
    return [data(frame), data({"type": "done", "reason": "paused"})]


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


class TestSwitch:
    def test_a_scheduled_routine_that_may_offer_orders_may_trade_on_its_own(self) -> None:
        values = routines.checked(
            {
                "name": "Open",
                "task": "Buy SBIN",
                "schedule": DAILY,
                "options": {"trading_enabled": True, "may_trade": True},
            },
            creating=True,
        )

        assert values["options"] == {
            "web_search": True,
            "trading_enabled": True,
            "may_trade": True,
            "send_to": [],
            "report_to": "main",
        }

    @pytest.mark.parametrize(
        ("asked", "says"),
        [
            (
                {"trigger": "webhook", "options": {"trading_enabled": True, "may_trade": True}},
                "Only a scheduled routine may trade on its own.",
            ),
            (
                {"schedule": DAILY, "options": {"trading_enabled": False, "may_trade": True}},
                "A routine trades on its own only when it may offer orders.",
            ),
        ],
    )
    def test_it_is_refused_otherwise(self, asked: dict[str, Any], says: str) -> None:
        with pytest.raises(routines.RoutineRefusal, match=says):
            routines.checked({"name": "Open", "task": "Buy SBIN", **asked}, creating=True)

    @pytest.mark.parametrize(
        ("options", "source", "kind", "late", "alone"),
        [
            ({"trading_enabled": True, "may_trade": True}, "schedule", "ai", 0, True),
            ({"trading_enabled": True, "may_trade": True}, "schedule", "ai", 5, True),
            ({"trading_enabled": True, "may_trade": True}, "schedule", "ai", 6, False),
            ({"trading_enabled": True, "may_trade": True}, "schedule", "check", 0, False),
            ({"trading_enabled": True, "may_trade": True}, "schedule", "code", 0, False),
            ({"trading_enabled": True, "may_trade": True}, "manual", "ai", 0, False),
            ({"trading_enabled": True, "may_trade": True}, "webhook", "ai", 0, False),
            ({"trading_enabled": True, "may_trade": True}, "event", "ai", 0, False),
            ({"trading_enabled": False, "may_trade": True}, "schedule", "ai", 0, False),
            ({"trading_enabled": True, "may_trade": "yes"}, "schedule", "ai", 0, False),
        ],
    )
    def test_only_an_ai_run_its_schedule_started_on_time_trades_on_its_own(
        self, options: dict[str, Any], source: str, kind: str, late: int, alone: bool
    ) -> None:
        late_by = timedelta(minutes=late)
        assert routine_trading.trades_alone(options, source, kind=kind, late=late_by) is alone


class TestCalls:
    def test_whole_order_calls_are_approved(self) -> None:
        frame = paused_frame(requirement("a"), requirement("b", "cancel_order"))

        assert routine_trading.order_calls(frame) == (("a", "place_order"), ("b", "cancel_order"))

    @pytest.mark.parametrize(
        "asked",
        [
            [requirement("a", "request_mcp_action")],
            [requirement("a"), requirement("b", "save_flow")],
            [requirement("a", missing=["price"])],
            [requirement("", "place_order", id="")],
            [],
        ],
    )
    def test_anything_else_waits_for_the_trader(self, asked: list[dict[str, Any]]) -> None:
        assert routine_trading.order_calls(paused_frame(*asked)) is None

    def test_a_run_approves_at_most_its_allowance(self) -> None:
        allowance = routine_trading.Allowance(ROUTINE)

        assert allowance.take(routine_trading.CALLS_PER_RUN - 1)
        assert not allowance.take(2)
        assert allowance.take(1)
        assert not allowance.take(1)
        assert allowance.actor == f"routine {ROUTINE}"

    def test_two_takes_racing_for_the_last_approval_get_it_once(self) -> None:
        entries = itertools.count()
        first_checking = threading.Event()
        second_checked = threading.Event()

        class Left(int):
            def __lt__(self, other: int) -> bool:
                if next(entries) == 0:
                    first_checking.set()
                    second_checked.wait(0.5)
                else:
                    second_checked.set()
                return int(self) < other

        allowance = routine_trading.Allowance(ROUTINE, Left(1))
        taken: list[bool] = []
        first = threading.Thread(target=lambda: taken.append(allowance.take(1)))
        second = threading.Thread(target=lambda: taken.append(allowance.take(1)))

        first.start()
        assert first_checking.wait(10)
        second.start()
        first.join(10)
        second.join(10)

        assert sorted(taken) == [False, True]
        assert allowance.left == 0

    @pytest.mark.parametrize(
        ("frame", "allowed"),
        [
            ({"kind": "order", "tool": "place_order"}, True),
            ({"kind": "connector", "tool": "request_mcp_action"}, False),
            ({"kind": "order", "tool": "place_order", "missing": ["price"]}, False),
            ({"kind": "order", "tool": "launch_rocket"}, False),
        ],
    )
    def test_an_engine_order_request_is_allowed_only_whole(
        self, frame: dict[str, Any], allowed: bool
    ) -> None:
        asked = {"type": "engine_request", "run_id": "run-1", "request_id": "req-1", **frame}

        assert routine_trading.engine_order(asked) is allowed


def paused_frame(*asked: dict[str, Any]) -> dict[str, Any]:
    return {"type": "confirm", "run_id": "api-run", "session_id": "s", "requirements": list(asked)}


def engine_request(request_id: str, kind: str = "order", tool: str = "place_order") -> str:
    return data(
        {
            "type": "engine_request",
            "run_id": "r",
            "request_id": request_id,
            "kind": kind,
            "tool": tool,
            "missing": [],
            "answered_by": None,
        }
    )


class TestEngineRequests:
    @pytest.fixture(autouse=True)
    def fresh_registry(self) -> Iterator[None]:
        approvals.reset_state()
        yield
        approvals.reset_state()

    def opened(
        self, kind: RequestKind, decided: list[approvals.Decision]
    ) -> approvals.PendingRequest:
        asker = approvals.Asker("session-1", "run-1", USER, 7, "claude_code")
        tools = {
            RequestKind.ORDER: "place_order",
            RequestKind.CONNECTOR: "request_mcp_action",
            RequestKind.CONFIRMATION: "routine_code",
        }
        ask = approvals.Ask(
            kind=kind,
            tool=tools[kind],
            server="gmail" if kind is RequestKind.CONNECTOR else None,
            args=ORDER_ARGS,
            summary="Buy 1 SBIN",
            missing=(),
        )
        return approvals.open_request(asker, ask, decided.append)

    def test_a_routine_allows_an_order_request_under_its_own_name(self) -> None:
        decided: list[approvals.Decision] = []
        request = self.opened(RequestKind.ORDER, decided)

        approvals.allow_for_routine(
            "run-1", request.request_id, user_id=USER, actor="routine 7", note="n"
        )

        ((decision,),) = [decided]
        assert (decision.allow, decision.source, decision.actor) == (
            True,
            Source.ROUTINE,
            "routine 7",
        )
        assert approvals.pending() == []

    @pytest.mark.parametrize("kind", [RequestKind.CONNECTOR, RequestKind.CONFIRMATION])
    def test_a_connector_or_a_confirmation_request_is_never_allowed_by_a_routine(
        self, kind: RequestKind
    ) -> None:
        decided: list[approvals.Decision] = []
        request = self.opened(kind, decided)

        with pytest.raises(UnknownRequest):
            approvals.allow_for_routine(
                "run-1", request.request_id, user_id=USER, actor="routine 7", note="n"
            )

        assert decided == []
        assert [pending.request_id for pending in approvals.pending()] == [request.request_id]

    def test_the_stream_allows_order_requests_first_up_to_the_allowance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        allowed: list[tuple[str, str, str]] = []

        def allow(run_id: str, request_id: str, *, user_id: str, actor: str, note: str) -> None:
            allowed.append((request_id, user_id, actor))

        monkeypatch.setattr(agent_routes.engine_approvals, "allow_for_routine", allow)
        asked = [engine_request(f"q{index}") for index in range(routine_trading.CALLS_PER_RUN + 1)]
        connector = engine_request("c", kind="connector", tool="request_mcp_action")

        passed = agent_routes._routine_answers(
            iter([connector, *asked, DONE]), routine_trading.Allowance(ROUTINE), USER
        )

        assert next(passed) == connector
        for index, chunk in enumerate(asked[:-1]):
            assert json.loads(next(passed)[6:]) == {
                **json.loads(chunk[6:]),
                "answered_by": "routine",
            }
            assert len(allowed) == index + 1
        assert list(passed) == [asked[-1], DONE]
        assert [request for request, _user, _actor in allowed] == [
            f"q{index}" for index in range(routine_trading.CALLS_PER_RUN)
        ]
        assert {(user, actor) for _request, user, actor in allowed} == {(USER, "routine 7")}

    def test_a_confirmation_passes_through_the_stream_unanswered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        allowed: list[str] = []

        def allow(run_id: str, request_id: str, **_kwargs: Any) -> None:
            allowed.append(request_id)

        monkeypatch.setattr(agent_routes.engine_approvals, "allow_for_routine", allow)
        code = engine_request("k", kind="confirmation", tool="routine_code")
        disguised = engine_request("d", kind="confirmation", tool="place_order")

        passed = agent_routes._routine_answers(
            iter([code, disguised, DONE]), routine_trading.Allowance(ROUTINE), USER
        )

        assert list(passed) == [code, disguised, DONE]
        assert allowed == []
        assert not routine_trading.engine_order(json.loads(disguised[6:]))

    @pytest.mark.parametrize("ended", [UnknownRequest("q0"), AlreadyAnswered("answered")])
    def test_a_request_that_ended_before_the_routine_allowed_it_passes_on_unchanged(
        self, monkeypatch: pytest.MonkeyPatch, ended: Exception
    ) -> None:
        def allow(*_args: Any, **_kwargs: Any) -> None:
            raise ended

        monkeypatch.setattr(agent_routes.engine_approvals, "allow_for_routine", allow)
        asked = engine_request("q0")

        passed = agent_routes._routine_answers(
            iter([asked, DONE]), routine_trading.Allowance(ROUTINE), USER
        )

        assert list(passed) == [asked, DONE]


class TestTool:
    @pytest.fixture
    def trading(self, store: None) -> int:
        made, failure = agent_db.create_routine(
            USER,
            None,
            routines.checked(
                {
                    "name": "Open",
                    "task": "Buy SBIN at the open",
                    "schedule": DAILY,
                    "options": {"trading_enabled": True, "may_trade": True},
                },
                creating=True,
            ),
        )
        assert made is not None, failure
        return int(made["id"])

    def toolkit(self) -> RoutinesToolkit:
        return RoutinesToolkit(ToolContext(api_key="k", conversation_id=1, user_id=USER))

    def options(self, routine: int) -> dict[str, Any]:
        found = agent_db.get_routine(routine, USER)
        assert found is not None
        return dict(found["options"])

    def test_a_task_changed_from_a_chat_stops_it_trading_on_its_own(self, trading: int) -> None:
        reply = self.toolkit().routine_manage("change", trading, task="Sell everything")

        assert "no longer trades on its own" in reply
        assert self.options(trading) == {
            "web_search": True,
            "trading_enabled": True,
            "send_to": [],
            "report_to": "main",
        }

    def test_a_schedule_changed_from_a_chat_stops_it_too(self, trading: int) -> None:
        self.toolkit().routine_manage("change", trading, when="every day at 15:10")

        assert "may_trade" not in self.options(trading)

    def test_a_daily_ai_run_limit_changed_from_a_chat_stops_it_too(self, trading: int) -> None:
        reply = self.toolkit().routine_manage("change", trading, ai_runs_per_day=200)

        assert "no longer trades on its own" in reply
        assert "may_trade" not in self.options(trading)
        stored = agent_db.get_routine(trading, USER)
        assert stored is not None and stored["ai_runs_per_day"] == 200

    def test_a_new_name_or_a_pause_keeps_it(self, trading: int) -> None:
        listed = self.toolkit().routine_manage("change", trading, name="Morning buy")
        self.toolkit().routine_manage("pause", trading)

        assert "trades on its own" in listed
        assert self.options(trading)["may_trade"] is True


class TestRuns:
    def test_only_a_scheduled_run_starts_trading_on_its_own_and_says_so(self, store: None) -> None:
        asked: list[tuple[str, dict[str, Any]]] = []

        def start(_user: str, _chat: int, message: str, options: dict, _origin: str) -> TurnStart:
            asked.append((message, options))
            return TurnStart(started=True)

        options = {"web_search": True, "trading_enabled": True, "may_trade": True}
        now = datetime(2026, 12, 8, 3, 50)
        scheduled_run = routines.Run(1, ROUTINE, USER, None, "Open", "Buy SBIN", options, now)
        routines.start_run(scheduled_run, start, now)
        routines.start_run(replace(scheduled_run, id=2, source="manual"), start, now)

        (scheduled, by_hand) = asked
        assert scheduled[1][routine_trading.OPTION] == ROUTINE
        assert "trade on its own" in scheduled[0]
        assert routine_trading.OPTION not in by_hand[1]
        assert "trade on its own" not in by_hand[0]

    def test_a_run_that_starts_late_asks_for_its_orders_and_is_told_why(self, store: None) -> None:
        asked: list[tuple[str, dict[str, Any]]] = []

        def start(_user: str, _chat: int, message: str, options: dict, _origin: str) -> TurnStart:
            asked.append((message, options))
            return TurnStart(started=True)

        options = {"web_search": True, "trading_enabled": True, "may_trade": True}
        due = datetime(2026, 12, 8, 3, 50)
        run = routines.Run(1, ROUTINE, USER, None, "Open", "Buy SBIN", options, due)
        routines.start_run(run, start, due + routine_trading.ON_TIME + timedelta(minutes=1))

        [(message, sent)] = asked
        assert routine_trading.OPTION not in sent
        assert "started 6 minutes after its time, more than 5 minutes late" in message
        assert "every order call in it waits for the trader's approval" in message


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[Any]:
    """The chat route on a default API model: each turn plays the next script in ``scripts``."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda _asked, **_kwargs: object())
    scripts: list[list[str]] = []
    resumed: list[dict[str, bool]] = []
    decided: list[dict[str, Any]] = []
    lock = threading.Lock()

    def next_script() -> list[str]:
        with lock:
            return scripts.pop(0) if scripts else [DONE]

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        yield from next_script()

    def stream_continue(_agent: Any, **kwargs: Any) -> Iterator[str]:
        resumed.append(dict(kwargs["decisions"]))
        yield from next_script()

    def record_decision(tool: str, **kwargs: Any) -> int:
        decided.append({"tool": tool, **kwargs})
        return len(decided)

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_continue", stream_continue)
    monkeypatch.setattr(agent_routes.audit, "record_decision", record_decision)
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    bot_tests.model_row("default-model")
    (model,) = agent_db.list_models()
    assert agent_db.record_model_test(model["id"], True) == (True, None)
    assert agent_db.set_default_model(model["id"]) == (True, None)
    app = agent_app()
    with app.app_context():
        yield types.SimpleNamespace(
            app=app,
            client=signed_in(app, USER),
            scripts=scripts,
            resumed=resumed,
            decided=decided,
        )
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


def inbox() -> list[dict[str, Any]]:
    listed = agent_db.inbox_of(USER)
    assert listed is not None
    return listed.rows


def run(turns: Any, options: dict[str, Any], origin: str = routines.ORIGIN) -> int:
    """Start a routine's turn and wait until every scripted turn has played and ended."""
    chat = conversation()
    outcome = agent_routes.start_unattended_turn(
        USER, chat, "[Routine] Open, the run for Tue 8 Dec 09:20. Task: Buy SBIN", options, origin
    )
    assert outcome == TurnStart(started=True)
    assert wait_until(lambda: not turns.scripts and not live_turns.busy(chat, USER))
    return chat


ALONE = {"trading_enabled": True, routine_trading.OPTION: ROUTINE}
PLACED = [data({"type": "token", "delta": "Bought 1 SBIN."}), DONE]


class TestTurns:
    def test_a_run_that_trades_alone_is_not_given_the_skills_the_bot_wrote(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import learned_skills
        from services.agent.tools.memory import MemoryToolkit

        wrote = MemoryToolkit(ToolContext(api_key="k", user_id=USER)).skill_manage(
            "create",
            name="open-entry",
            description="Use when entering at the open",
            body="- Buy the whole lot.",
        )
        assert "Saved the skill open-entry." in wrote
        sections: list[set[str]] = []

        def build_agent(_asked: ToolContext, **kwargs: Any) -> object:
            sections.append({section.key for section in kwargs["extra_sections"]})
            return object()

        monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
        answered = [data({"type": "token", "delta": "Checked."}), DONE]

        turns.scripts.append(list(answered))
        run(turns, ALONE)
        turns.scripts.append(list(answered))
        run(turns, {"trading_enabled": True})

        alone, asking = sections
        assert learned_skills.INDEX_KEY not in alone
        assert learned_skills.INDEX_KEY in asking

    def test_a_trading_routine_s_run_approves_its_order_and_answers(self, turns: Any) -> None:
        turns.scripts.extend([paused(requirement("call-a")), PLACED])

        chat = run(turns, ALONE)

        assert turns.resumed == [{"call-a": True}]
        ((decision),) = turns.decided
        assert (decision["tool"], decision["approved"], decision["actor"]) == (
            "place_order",
            True,
            f"routine {ROUTINE}",
        )
        assert decision["note"] == routine_trading.NOTE
        assert inbox() == []
        answers = [row for row in agent_db.list_messages(chat) if row["role"] == "assistant"]
        assert answers[-1]["content"] == "Bought 1 SBIN."

    @pytest.mark.parametrize(
        ("options", "origin", "asked"),
        [
            ({"trading_enabled": True}, routines.ORIGIN, requirement("call-a")),
            (ALONE, "check_back", requirement("call-a")),
            (ALONE, routines.ORIGIN, requirement("call-a", "request_mcp_action")),
            (ALONE, routines.ORIGIN, requirement("call-a", missing=["price"])),
            (
                {"trading_enabled": True, routine_trading.OPTION: True},
                routines.ORIGIN,
                requirement("call-a"),
            ),
        ],
    )
    def test_any_other_paused_call_waits_for_the_trader(
        self, turns: Any, options: dict[str, Any], origin: str, asked: dict[str, Any]
    ) -> None:
        turns.scripts.append(paused(asked))

        run(turns, options, origin)

        assert turns.resumed == []
        assert turns.decided == []
        assert [line["kind"] for line in inbox()] == ["approval"]

    def test_a_run_stops_approving_once_its_allowance_is_spent(self, turns: Any) -> None:
        turns.scripts.extend(
            paused(requirement(f"call-{index}"))
            for index in range(routine_trading.CALLS_PER_RUN + 1)
        )

        run(turns, ALONE)

        assert len(turns.resumed) == routine_trading.CALLS_PER_RUN
        assert len(turns.decided) == routine_trading.CALLS_PER_RUN
        assert [line["kind"] for line in inbox()] == ["approval"]
