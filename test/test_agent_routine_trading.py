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
from collections.abc import Callable, Iterator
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
from services.agent.engines.approvals import RequestKind, Source, UnknownRequest
from services.agent.tools import ToolContext
from services.agent.tools.routines import RoutinesToolkit
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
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


@pytest.fixture
def routine_trades(monkeypatch: pytest.MonkeyPatch) -> None:
    """Routine ``ROUTINE`` of ``USER`` is on and still trades on its own, whatever the store holds."""
    monkeypatch.setattr(
        routine_trading,
        "still_trades",
        lambda routine_id, user_id: (routine_id, user_id) == (ROUTINE, USER),
    )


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


@pytest.mark.usefixtures("routine_trades")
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
        allowance = routine_trading.Allowance(ROUTINE, USER)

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

        allowance = routine_trading.Allowance(ROUTINE, USER, Left(1))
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


@pytest.mark.usefixtures("routine_trades")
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

    def opened_as(
        self, kind: RequestKind, tool: str, *, user: str = USER, chat: int = 7
    ) -> approvals.PendingRequest:
        asker = approvals.Asker("session-1", "run-1", user, chat, "claude_code")
        ask = approvals.Ask(
            kind=kind, tool=tool, server=None, args=ORDER_ARGS, summary="Buy 1 SBIN", missing=()
        )
        return approvals.open_request(asker, ask, lambda _decision: None)

    def test_the_chat_s_turn_takes_its_order_requests_up_to_the_allowance(self) -> None:
        allowance = routine_trading.Allowance(ROUTINE, USER)
        routine_trading.answer_in(7, USER, allowance)
        try:
            taken = [
                routine_trading.allowance_for(self.opened_as(RequestKind.ORDER, "place_order"))
                for _ in range(routine_trading.CALLS_PER_RUN + 1)
            ]
        finally:
            routine_trading.stop_answering(7, allowance)

        assert taken == [allowance] * routine_trading.CALLS_PER_RUN + [None]
        assert allowance.actor == f"routine {ROUTINE}"

    @pytest.mark.parametrize(
        ("kind", "tool"),
        [
            (RequestKind.CONNECTOR, "request_mcp_action"),
            (RequestKind.CONFIRMATION, "routine_code"),
            (RequestKind.CONFIRMATION, "place_order"),
        ],
    )
    def test_anything_but_an_order_request_waits_for_the_trader(
        self, kind: RequestKind, tool: str
    ) -> None:
        allowance = routine_trading.Allowance(ROUTINE, USER)
        routine_trading.answer_in(7, USER, allowance)
        try:
            assert routine_trading.allowance_for(self.opened_as(kind, tool)) is None
        finally:
            routine_trading.stop_answering(7, allowance)

        assert allowance.left == routine_trading.CALLS_PER_RUN

    def test_only_its_own_chat_s_and_trader_s_order_requests_are_taken_while_it_runs(
        self,
    ) -> None:
        allowance = routine_trading.Allowance(ROUTINE, USER)
        routine_trading.answer_in(7, USER, allowance)
        try:
            elsewhere = self.opened_as(RequestKind.ORDER, "place_order", chat=8)
            someone_else = self.opened_as(RequestKind.ORDER, "place_order", user=OTHER)
            assert routine_trading.allowance_for(elsewhere) is None
            assert routine_trading.allowance_for(someone_else) is None
        finally:
            routine_trading.stop_answering(7, allowance)

        after = self.opened_as(RequestKind.ORDER, "place_order")
        assert routine_trading.allowance_for(after) is None
        assert allowance.left == routine_trading.CALLS_PER_RUN


def trading_routine() -> int:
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


class TestRoutineChangedMidRun:
    @pytest.mark.parametrize(
        "change",
        [
            lambda routine: agent_db.delete_routine(routine, USER),
            lambda routine: agent_db.update_routine(routine, USER, {"enabled": False}),
            lambda routine: agent_db.update_routine(
                routine, USER, {"options": {"trading_enabled": True, "may_trade": False}}
            ),
        ],
        ids=["deleted", "paused", "switched-off"],
    )
    def test_a_routine_deleted_paused_or_switched_off_approves_no_more_orders(
        self, store: None, change: Callable[[int], Any]
    ) -> None:
        routine = trading_routine()
        allowance = routine_trading.Allowance(routine, USER)
        assert allowance.take(1)

        change(routine)

        assert not allowance.take(1)
        assert allowance.left == routine_trading.CALLS_PER_RUN - 1

    def test_a_pause_from_another_thread_counts_though_this_thread_read_the_routine(
        self, store: None
    ) -> None:
        routine = trading_routine()
        allowance = routine_trading.Allowance(routine, USER)
        held = agent_db.get_routine(routine, USER)
        assert held is not None and held["enabled"] is True
        pausing = threading.Thread(
            target=agent_db.update_routine, args=(routine, USER, {"enabled": False})
        )
        pausing.start()
        pausing.join(10)

        assert not allowance.take(1)

    def test_another_trader_s_allowance_never_reads_this_routine_as_theirs(
        self, store: None
    ) -> None:
        assert not routine_trading.Allowance(trading_routine(), OTHER).take(1)

    def test_what_a_deleted_routine_s_run_asks_for_is_settled_and_pings_nobody(
        self, store: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import inbox as inbox_service

        pinged: list[Any] = []
        monkeypatch.setattr(inbox_service, "bus", types.SimpleNamespace(publish=pinged.append))
        routine = trading_routine()
        chat = conversation()
        agent_db.mark_run_chat(chat, routine)
        agent_db.delete_routine(routine, USER)

        inbox_service.turn_ended(
            USER,
            chat,
            routines.ORIGIN,
            "Open",
            inbox_service.TurnLeft(confirm=paused_frame(requirement("call-a")), trading=True),
        )

        assert inbox() == []
        assert pinged == []
        (kept,) = agent_db.db_session.query(agent_db.AgInbox).all()
        assert (kept.state, kept.outcome) == (agent_db.INBOX_SETTLED, inbox_service.REMOVED)

    def test_the_trader_s_own_turn_in_a_deleted_routine_s_run_chat_opens_as_usual(
        self, store: None
    ) -> None:
        from services.agent import inbox as inbox_service

        routine = trading_routine()
        chat = conversation()
        agent_db.mark_run_chat(chat, routine)
        agent_db.delete_routine(routine, USER)

        inbox_service.turn_ended(
            USER,
            chat,
            inbox_service.CHAT_ORIGIN,
            "Open",
            inbox_service.TurnLeft(confirm=paused_frame(requirement("call-a")), trading=True),
        )

        (item,) = inbox()
        assert item["state"] == agent_db.INBOX_OPEN
        assert inbox_service.ROUTINE_ORIGIN == routines.ORIGIN

    @pytest.mark.parametrize(
        ("change", "resumed"),
        [
            (lambda _routine: None, True),
            (lambda routine: agent_db.update_routine(routine, USER, {"enabled": False}), False),
            (lambda routine: agent_db.delete_routine(routine, USER), False),
        ],
        ids=["unchanged", "paused", "deleted"],
    )
    def test_a_self_approved_order_resumes_only_while_the_routine_still_trades(
        self,
        store: None,
        monkeypatch: pytest.MonkeyPatch,
        change: Callable[[int], Any],
        resumed: bool,
    ) -> None:
        routine = trading_routine()
        calls: list[Any] = []
        monkeypatch.setattr(agent_routes, "_preconditions_for", lambda *_a, **_k: ("key", None))
        monkeypatch.setattr(
            agent_routes, "_resume_paused_run", lambda *args, **_k: calls.append(args)
        )
        unattended = agent_routes._Unattended(
            routines.ORIGIN, "Open", allowance=routine_trading.Allowance(routine, USER)
        )
        recorder = types.SimpleNamespace(confirm={"run_id": "run-1", "session_id": "s-1"})

        change(routine)
        agent_routes._resume_alone(USER, 7, recorder, unattended, (("call-a", "place_order"),))

        assert bool(calls) is resumed


class TestAllowanceLifetime:
    def test_a_turn_that_cannot_begin_leaves_no_allowance_behind(
        self, store: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("The turn could not begin.")

        monkeypatch.setattr(agent_routes.live_turns, "begin", refuse)
        allowance = routine_trading.Allowance(ROUTINE, USER)
        unattended = agent_routes._Unattended(routines.ORIGIN, "Open", allowance=allowance)

        with pytest.raises(RuntimeError):
            agent_routes._stream_response(
                iter(()),
                object(),
                7,
                USER,
                None,
                surface="chat",
                source="routine",
                unattended=unattended,
            )

        assert 7 not in routine_trading._answering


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
UPLOADED = "option-plan"
UPLOADED_CANARY = "canary-uploaded-skill-5d1"


def uploaded_on_for_the_built_in_bot() -> None:
    """Upload a skill whose description carries :data:`UPLOADED_CANARY`, and turn it on."""
    from services.agent import bots
    from services.agent.skills import switches

    switches.upload(
        "SKILL.md",
        (
            f"---\nname: {UPLOADED}\ndescription: Use when planning an options trade. "
            f"{UPLOADED_CANARY}\n---\n# Option plan\n\nSize from the stop first.\n"
        ).encode(),
    )
    bots.set_skills(None, USER, [UPLOADED])


def taught(context: ToolContext) -> str:
    """The skills sections a run with ``context`` is taught."""
    from services.agent import builder

    return "\n".join(section.render() for section in builder.skill_prompt_sections(context))


PLACED = [data({"type": "token", "delta": "Bought 1 SBIN."}), DONE]


@pytest.mark.usefixtures("routine_trades")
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

    def test_a_run_that_trades_alone_is_not_given_an_uploaded_skill(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        uploaded_on_for_the_built_in_bot()
        asked: list[ToolContext] = []

        def build_agent(context: ToolContext, **_kwargs: Any) -> object:
            asked.append(context)
            return object()

        monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
        answered = [data({"type": "token", "delta": "Checked."}), DONE]

        turns.scripts.append(list(answered))
        run(turns, ALONE)
        turns.scripts.append(list(answered))
        run(turns, {"trading_enabled": True})

        alone, asking = asked
        assert UPLOADED not in alone.skills
        assert UPLOADED not in dict(alone.skills_off)
        assert UPLOADED_CANARY not in taught(alone)
        assert UPLOADED in asking.skills
        assert f'<attachment name="{UPLOADED}"' in taught(asking)
        assert UPLOADED_CANARY in taught(asking)

    def test_a_run_that_trades_alone_is_offered_no_skill_and_no_code_runner(
        self, turns: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import bots

        bots.set_skills(None, USER, ["backtesting"])
        asked: list[ToolContext] = []

        def build_agent(context: ToolContext, **_kwargs: Any) -> object:
            asked.append(context)
            return object()

        monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
        answered = [data({"type": "token", "delta": "Checked."}), DONE]

        turns.scripts.append(list(answered))
        run(turns, ALONE)
        turns.scripts.append(list(answered))
        run(turns, {"trading_enabled": True})

        alone, asking = asked
        assert alone.skills == frozenset() and alone.skill_toolkits == frozenset()
        assert alone.skills_off == ()
        assert "backtesting" in asking.skills and "backtest" in asking.skill_toolkits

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

    def test_an_order_sent_with_a_question_waits_and_opens_only_the_question(
        self, turns: Any
    ) -> None:
        asked = {
            "type": "question",
            "id": "q1",
            "questions": [{"question": "Buy at the open or wait?", "options": []}],
        }
        turns.scripts.append([data(asked), *paused(requirement("call-a"))])

        run(turns, ALONE)

        assert turns.resumed == []
        assert turns.decided == []
        assert [line["kind"] for line in inbox()] == ["question"]

    def test_a_run_stops_approving_once_its_allowance_is_spent(self, turns: Any) -> None:
        turns.scripts.extend(
            paused(requirement(f"call-{index}"))
            for index in range(routine_trading.CALLS_PER_RUN + 1)
        )

        run(turns, ALONE)

        assert len(turns.resumed) == routine_trading.CALLS_PER_RUN
        assert len(turns.decided) == routine_trading.CALLS_PER_RUN
        assert [line["kind"] for line in inbox()] == ["approval"]
