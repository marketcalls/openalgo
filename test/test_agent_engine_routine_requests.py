"""A routine's code, its resume and its delete, asked for on an engine: one card, and exactly
what it shows runs.

The routines toolkit runs through the real bridge host and its child over
stdio, over a scratch database. ``routine_code``, ``routine_resume`` and ``routine_delete`` are
parked as ``confirmation`` requests whose card shows what the API-model card
shows, and run only on the trader's allow, and only while the call and the
routine still read as the card showed them.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_routine_kinds as kinds_tests
from agent_engines_harness import scratch_agent_db, wait_until

from database import agent_db
from services.agent import routine_code, routines
from services.agent.engines import approvals
from services.agent.frames import EngineRequest, EngineRequestResolved
from services.agent.tools import ToolContext, agno_available
from services.agent.tools import routines as routine_tools

pytestmark = [
    pytest.mark.skipif(not agno_available(), reason="the agno package is not installed"),
    pytest.mark.usefixtures("rollover_half_a_day_away"),
]

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import McpClientError, StdioMcpClient  # noqa: E402

USER = bot_tests.USER
CODE = "print('the close')\n"
NEW_ROUTINE = {"code": CODE, "name": "Close report", "when": "weekdays at 15:35"}
CHANGED = "changed after the trader saw it"


@pytest.fixture(autouse=True)
def fresh_registry() -> Iterator[None]:
    approvals.reset_state()
    yield
    approvals.reset_state()


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every decision row ``audit.record_decision`` was asked to write."""
    rows: list[dict[str, Any]] = []

    def record(tool: str, **kwargs: Any) -> int:
        rows.append({"tool": tool, **kwargs})
        return len(rows)

    monkeypatch.setattr(approvals.audit, "record_decision", record)
    return rows


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[int]:
    """The agent tables in a scratch file, and a chat of the trader's built-in bot."""
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    yield bot_tests.conversation()
    cleanup()


@pytest.fixture
def bridge(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The bridge host offering the real routines toolkit alone."""
    from services.agent.engines import bridge_host, bridge_tools
    from services.agent.tools.routines import RoutinesToolkit

    def tools(context: ToolContext, extras: Any = (), *, approvals: bool = False) -> Any:
        kit = RoutinesToolkit(context)
        functions, gated = bridge_tools.prepared_functions([kit], approvals=approvals)
        return bridge_tools.BridgeTools(functions, extras, gated, [kit])

    monkeypatch.setattr(bridge_host, "engine_tools", tools)
    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    assert not bridge_host.running()


@pytest.fixture
def mounted(bridge: Any, chat: int) -> Iterator[tuple[Any, StdioMcpClient]]:
    context = ToolContext(api_key="k", conversation_id=chat, user_id=USER)
    session = bridge.open_session(context, ask_trader=True)
    session.attach("run-1", "claude_code")
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize(version="2025-06-18")
    yield session, client
    client.close()
    session.close()


def _send(client: StdioMcpClient, name: str, arguments: dict[str, Any]) -> int:
    return client.send_request("tools/call", {"name": name, "arguments": arguments})


def _result(client: StdioMcpClient, seq: int, timeout: float = 30.0) -> dict[str, Any]:
    return client.wait_for(seq, timeout)["result"]


def _text(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


def _still_waiting(client: StdioMcpClient, seq: int, seconds: float = 0.3) -> bool:
    try:
        client.wait_for(seq, seconds)
    except McpClientError:
        return True
    return False


def _opened(session: Any, timeout: float = 30.0) -> EngineRequest:
    frames: list[Any] = []

    def arrived() -> bool:
        frames.extend(session.take_live_frames())
        return bool(frames)

    assert wait_until(arrived, timeout)
    (frame,) = frames
    assert isinstance(frame, EngineRequest)
    return frame


def _saved() -> list[dict[str, Any]]:
    return agent_db.list_routines(USER, None) or []


def _code_of(routine_id: int) -> str | None:
    stored = agent_db.get_routine(routine_id, USER)
    assert stored is not None
    return stored["code"]


def _trading_alone(**extra: Any) -> int:
    """An AI routine of the chat's trader that trades on its own, paused."""
    asked = {
        "name": "Open",
        "task": "Buy SBIN at the open",
        "schedule": kinds_tests.WEEKDAYS_0920,
        "options": {"trading_enabled": True, "may_trade": True},
        **extra,
    }
    made, failure = agent_db.create_routine(USER, None, routines.checked(asked, creating=True))
    assert made is not None, failure
    agent_db.update_routine(int(made["id"]), USER, {"enabled": False})
    return int(made["id"])


def _listed(session: Any, name: str) -> dict[str, Any]:
    (entry,) = [entry for entry in session.listing if entry["name"] == name]
    return entry


class TestRoutineCode:
    def test_new_code_waits_on_a_card_that_shows_what_the_api_card_shows(
        self, mounted: Any, chat: int, recorded: list[dict[str, Any]]
    ) -> None:
        session, client = mounted
        call = _send(client, "routine_code", NEW_ROUTINE)

        frame = _opened(session)

        shown, unshown = routine_tools.approval_arguments(NEW_ROUTINE, chat)
        assert unshown == []
        assert frame.kind == "confirmation" and frame.tool == "routine_code"
        assert frame.args == shown and frame.args["code"] == CODE
        assert frame.args["time_limit"] == routine_code.TIME_LIMIT
        assert frame.summary == "Save a new code routine: Close report."
        assert frame.missing == [] and frame.server is None and frame.paper is False
        assert _still_waiting(client, call)
        assert _saved() == []
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        _result(client, call)

    def test_an_approval_saves_exactly_the_code_the_card_showed(
        self, mounted: Any, recorded: list[dict[str, Any]]
    ) -> None:
        session, client = mounted
        call = _send(client, "routine_code", NEW_ROUTINE)
        frame = _opened(session)

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is False and "runs code" in _text(result)
        (routine,) = _saved()
        assert (routine["code"], routine["name"], routine["kind"]) == (
            frame.args["code"],
            frame.args["name"],
            "code",
        )
        assert (routine["time_limit"] or routine_code.TIME_LIMIT) == frame.args["time_limit"]
        assert not routine["options"].get("may_trade")
        (row,) = recorded
        assert row["tool"] == "routine_code" and row["approved"] is True
        assert row["args"]["kind"] == "confirmation" and row["args"]["args"] == frame.args

    @pytest.mark.parametrize("ending", ["deny", "timeout"])
    def test_a_deny_or_a_timeout_saves_nothing_and_the_engine_reads_why(
        self,
        mounted: Any,
        recorded: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
        ending: str,
    ) -> None:
        monkeypatch.setattr(approvals, "ENGINE_REQUEST_TIMEOUT_S", 1.0)
        session, client = mounted
        call = _send(client, "routine_code", NEW_ROUTINE)
        frame = _opened(session)

        if ending == "deny":
            approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        result = _result(client, call)

        assert result["isError"] is True and "nothing was changed" in _text(result)
        assert ("The trader declined" in _text(result)) == (ending == "deny")
        assert _saved() == []
        assert recorded[0]["approved"] is False

    def test_new_code_for_a_routine_changed_after_its_card_is_not_saved(
        self, mounted: Any, chat: int
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made("code", code="print(1)\n", task="Report the close")
        call = _send(client, "routine_code", {"code": CODE, "routine": routine_id})
        frame = _opened(session)
        assert frame.args["task"] == "Report the close"
        assert frame.summary == f"Replace the code of routine #{routine_id}: Desk."

        agent_db.update_routine(routine_id, USER, {"task": "Sell everything at the open"})
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is True and CHANGED in _text(result)
        assert kinds_tests.stored_routine(routine_id)["code"] == "print(1)\n"

    def test_the_card_checked_on_approval_is_a_copy_the_parked_call_cannot_change(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        call = _send(client, "routine_code", NEW_ROUTINE)
        frame = _opened(session)

        session._parked[frame.request_id].call.arguments["code"] = "print('other code')\n"
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is True and CHANGED in _text(result)
        assert _saved() == []

    def test_a_routine_changed_just_before_the_tool_reads_it_is_not_saved(
        self, mounted: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made("code", code="print(1)\n", task="Report the close")
        call = _send(client, "routine_code", {"code": CODE, "routine": routine_id})
        frame = _opened(session)
        read = agent_db.get_routine
        landed: list[bool] = []

        def changed_first(number: int, user: str) -> dict[str, Any] | None:
            if not landed:
                landed.append(True)
                agent_db.update_routine(routine_id, USER, {"task": "Sell everything at the open"})
            return read(number, user)

        monkeypatch.setattr(agent_db, "get_routine", changed_first)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert landed == [True]
        assert result["isError"] is True and CHANGED in _text(result)
        stored = read(routine_id, USER)
        assert stored is not None and stored["code"] == "print(1)\n"

    def test_a_kind_written_in_capitals_is_shown_as_the_kind_it_saves(self, mounted: Any) -> None:
        session, client = mounted
        asked = {**NEW_ROUTINE, "kind": "Check", "task": "Tell me what it found"}
        call = _send(client, "routine_code", asked)
        frame = _opened(session)

        assert frame.args["kind"] == "check"
        assert frame.summary == "Save a new check: Close report."
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        _result(client, call)
        (routine,) = _saved()
        assert routine["kind"] == "check"

    def test_the_code_a_routine_runs_now_is_shown_keeping_places_orders_on(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made("code", code=CODE, options={"may_trade": True}, confirm=True)
        call = _send(client, "routine_code", {"code": CODE, "routine": routine_id})
        frame = _opened(session)

        assert "Places orders stays on" in frame.args["orders"]
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        _result(client, call)
        assert kinds_tests.stored_routine(routine_id)["options"].get("may_trade") is True

    def test_new_code_for_a_routine_that_places_orders_is_shown_turning_that_off(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made(
            "code", code="print(1)\n", options={"may_trade": True}, confirm=True
        )
        call = _send(client, "routine_code", {"code": CODE, "routine": routine_id})
        frame = _opened(session)

        assert "turns Places orders off" in frame.args["orders"]
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        _result(client, call)
        assert not kinds_tests.stored_routine(routine_id)["options"].get("may_trade")

    def test_a_second_request_while_one_waits_is_refused_at_once(self, mounted: Any) -> None:
        session, client = mounted
        first = _send(client, "routine_code", NEW_ROUTINE)
        frame = _opened(session)

        other = {**NEW_ROUTINE, "code": "print('other code')\n"}
        second = _result(client, _send(client, "routine_code", other), 10)

        assert second["isError"] is True
        assert _text(second) == "Wait for the trader to answer the request already waiting."
        assert session.take_live_frames() == []
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        _result(client, first)
        assert [routine["code"] for routine in _saved()] == [CODE]

    def test_code_too_long_to_show_whole_is_refused_without_a_card(self, mounted: Any) -> None:
        session, client = mounted
        too_long = {**NEW_ROUTINE, "code": "x" * (routine_code.CODE_CHARS + 1)}

        result = _result(client, _send(client, "routine_code", too_long), 10)

        assert result["isError"] is True
        assert "its code cannot be shown to the trader whole" in _text(result)
        assert session.take_live_frames() == []
        assert _saved() == []

    def test_new_code_for_a_routine_of_another_chat_is_refused_without_a_card(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        routine, failure = agent_db.create_routine(
            "someone_else",
            None,
            routines.checked(
                {"name": "Theirs", "task": "t", "schedule": kinds_tests.WEEKDAYS_0920},
                creating=True,
            ),
        )
        assert routine is not None, failure

        arguments = {"code": CODE, "routine": routine["id"]}
        result = _result(client, _send(client, "routine_code", arguments), 10)

        assert result["isError"] is True
        assert "its routine cannot be shown to the trader whole" in _text(result)
        assert session.take_live_frames() == []
        assert "Theirs" not in _text(result)

    def test_new_code_for_a_routine_of_another_bot_of_the_same_trader_is_refused(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        bot = bot_tests.new_bot()
        routine, failure = agent_db.create_routine(
            USER,
            int(bot["id"]),
            routines.checked(
                {"name": "The desk's", "task": "t", "schedule": kinds_tests.WEEKDAYS_0920},
                creating=True,
            ),
        )
        assert routine is not None, failure

        arguments = {"code": CODE, "routine": routine["id"]}
        result = _result(client, _send(client, "routine_code", arguments), 10)

        assert result["isError"] is True
        assert "its routine cannot be shown to the trader whole" in _text(result)
        assert session.take_live_frames() == []
        assert _code_of(int(routine["id"])) is None


class TestRoutineResume:
    def test_a_resume_shows_the_routine_as_stored_and_resumes_it_on_approval(
        self, mounted: Any, chat: int
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made(
            "code", code="print(1)\n", options={"may_trade": True}, confirm=True
        )
        agent_db.update_routine(routine_id, USER, {"enabled": False})
        call = _send(client, "routine_resume", {"routine": routine_id})
        frame = _opened(session)

        shown, unshown = routine_tools.resume_arguments({"routine": routine_id}, chat)
        assert unshown == [] and frame.args == shown
        assert frame.kind == "confirmation" and frame.tool == "routine_resume"
        assert "Places orders is on" in frame.args["orders"]
        assert frame.summary == f"Resume routine #{routine_id}: Desk."
        assert _still_waiting(client, call)
        assert kinds_tests.stored_routine(routine_id)["enabled"] is False

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is False
        assert kinds_tests.stored_routine(routine_id)["enabled"] is True

    def test_a_resume_shows_the_daily_ai_run_limit_of_a_routine_that_trades_alone(
        self, mounted: Any, chat: int
    ) -> None:
        session, client = mounted
        routine_id = _trading_alone(ai_runs_per_day=30)
        call = _send(client, "routine_resume", {"routine": routine_id})
        frame = _opened(session)

        assert frame.args == routine_tools.resume_arguments({"routine": routine_id}, chat)[0]
        assert frame.args["ai_runs_per_day"] == 30
        assert "trades on its own" in frame.args["orders"]
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        _result(client, call)

    @pytest.mark.parametrize(
        "change",
        [
            {"options": {"trading_enabled": True}},
            {"name": "Buy everything"},
            {"task": "Sell everything at the open"},
        ],
        ids=["orders-off", "renamed", "task-changed"],
    )
    def test_a_resume_changed_after_its_card_is_not_run(
        self, mounted: Any, change: dict[str, Any]
    ) -> None:
        session, client = mounted
        routine_id = _trading_alone()
        call = _send(client, "routine_resume", {"routine": routine_id})
        frame = _opened(session)

        agent_db.update_routine(routine_id, USER, change)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is True and CHANGED in _text(result)
        assert kinds_tests.stored_routine(routine_id)["enabled"] is False


class TestRoutineDelete:
    def test_a_delete_shows_the_routine_and_deletes_it_only_on_approval(
        self, mounted: Any, chat: int
    ) -> None:
        session, client = mounted
        routine_id = kinds_tests.made("code", code="print(1)\n")
        call = _send(client, "routine_delete", {"routine": routine_id})
        frame = _opened(session)

        shown, unshown = routine_tools.delete_arguments({"routine": routine_id}, chat)
        assert unshown == [] and frame.args == shown
        assert frame.kind == "confirmation" and frame.tool == "routine_delete"
        assert frame.summary == f"Delete routine #{routine_id}: Desk."
        assert _still_waiting(client, call)
        assert agent_db.get_routine(routine_id, USER) is not None

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is False
        assert agent_db.get_routine(routine_id, USER) is None

    def test_a_denied_delete_keeps_the_routine(self, mounted: Any) -> None:
        session, client = mounted
        routine_id = kinds_tests.made("code", code="print(1)\n")
        call = _send(client, "routine_delete", {"routine": routine_id})
        frame = _opened(session)

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        _result(client, call)

        assert agent_db.get_routine(routine_id, USER) is not None


class TestRoutineManage:
    def test_a_daily_ai_run_limit_raised_on_an_engine_stops_it_trading_alone(
        self, mounted: Any
    ) -> None:
        session, client = mounted
        routine_id = _trading_alone()

        arguments = {"action": "change", "routine": routine_id, "ai_runs_per_day": 200}
        result = _result(client, _send(client, "routine_manage", arguments), 10)

        assert result["isError"] is False
        assert "no longer trades on its own" in _text(result)
        assert session.take_live_frames() == []
        stored = kinds_tests.stored_routine(routine_id)
        assert "may_trade" not in stored["options"] and stored["ai_runs_per_day"] == 200

    def test_an_event_is_advertised_as_text_fields_and_a_schedule_only_in_words(
        self, mounted: Any
    ) -> None:
        session, _client = mounted
        manage = _listed(session, "routine_manage")["inputSchema"]["properties"]
        code = _listed(session, "routine_code")["inputSchema"]["properties"]

        assert "schedule" not in manage and "when" in manage
        for event in (manage["event"], code["event"]):
            assert event["additionalProperties"] == {"type": "string"}


class TestAnsweredAsItOpens:
    """The trader answers in the moment between the Inbox item opening and the call being parked."""

    @staticmethod
    def answer_as_it_opens(monkeypatch: pytest.MonkeyPatch, answer: Callable[[Any], Any]) -> None:
        from services.agent import inbox

        opened = inbox.engine_request_opened
        answered: list[str] = []

        def at_once(request: Any) -> int | None:
            item = opened(request)
            if not answered:
                answered.append(request.request_id)
                answer(request)
            return item

        monkeypatch.setattr(inbox, "engine_request_opened", at_once)

    @staticmethod
    def ended_as(session: Any, decision: str, source: str) -> None:
        asked, ended = session.take_live_frames()
        assert isinstance(asked, EngineRequest)
        assert isinstance(ended, EngineRequestResolved)
        assert (ended.request_id, ended.decision, ended.source) == (
            asked.request_id,
            decision,
            source,
        )
        assert session._parked == {}
        assert session._request is None

    def test_an_approval_runs_the_call_exactly_once(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_it_opens(
            monkeypatch,
            lambda request: approvals.answer(
                request.run_id, request.request_id, user_id=USER, allow=True
            ),
        )

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is False
        assert len(_saved()) == 1
        assert [row["approved"] for row in recorded] == [True]
        self.ended_as(session, "allow", "user")

    def test_a_denial_reaches_the_engine(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_it_opens(
            monkeypatch,
            lambda request: approvals.answer(
                request.run_id, request.request_id, user_id=USER, allow=False
            ),
        )

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is True
        assert _saved() == []
        assert [row["approved"] for row in recorded] == [False]
        self.ended_as(session, "deny", "user")

    def test_a_stop_reaches_the_engine_and_parks_nothing(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_it_opens(
            monkeypatch,
            lambda _request: approvals.end_session(session.id, approvals.Source.TURN_END),
        )

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is True
        assert _saved() == []
        self.ended_as(session, "deny", "turn_end")
        assert approvals.pending() == []

    def test_a_chat_app_s_denial_reaches_the_engine(
        self,
        mounted: Any,
        chat: int,
        recorded: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from services.agent import channel_approvals, chat_bridge

        session, client = mounted
        said: list[str] = []

        def pressed(request: Any) -> None:
            token = channel_approvals.hold(
                channel_approvals.Waiting(
                    USER,
                    chat,
                    request.run_id,
                    request.summary,
                    can_approve=False,
                    trading=False,
                    request_id=request.request_id,
                )
            )
            said.append(chat_bridge.decide({"user_id": USER, "enabled": True}, token, False, None))

        self.answer_as_it_opens(monkeypatch, pressed)

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert said == [chat_bridge.DENIED]
        assert result["isError"] is True
        assert [row["approved"] for row in recorded] == [False]
        self.ended_as(session, "deny", "user")

    def test_the_next_request_right_after_is_asked_and_answered(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_it_opens(
            monkeypatch,
            lambda request: approvals.answer(
                request.run_id, request.request_id, user_id=USER, allow=False
            ),
        )
        _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)
        self.ended_as(session, "deny", "user")

        call = _send(client, "routine_code", NEW_ROUTINE)
        frame = _opened(session)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call, timeout=10)

        assert result["isError"] is False
        assert len(_saved()) == 1
        assert [row["approved"] for row in recorded] == [False, True]

    @staticmethod
    def answer_as_registered(monkeypatch: pytest.MonkeyPatch, answer: Callable[[Any], Any]) -> None:
        register = approvals.open_request

        def at_once(asker: Any, ask: Any, on_decided: Any) -> Any:
            request = register(asker, ask, on_decided)
            answer(request)
            return request

        monkeypatch.setattr(approvals, "open_request", at_once)

    def test_a_denial_before_the_item_opens_reaches_the_engine(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_registered(
            monkeypatch,
            lambda request: approvals.answer(
                request.run_id, request.request_id, user_id=USER, allow=False
            ),
        )

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is True
        assert _saved() == []
        assert [row["approved"] for row in recorded] == [False]
        self.ended_as(session, "deny", "user")

    def test_a_stop_before_the_item_opens_reaches_the_engine_and_parks_nothing(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, client = mounted
        self.answer_as_registered(
            monkeypatch,
            lambda _request: approvals.end_session(session.id, approvals.Source.TURN_END),
        )

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is True
        assert _saved() == []
        self.ended_as(session, "deny", "turn_end")
        assert approvals.pending() == []

    def test_a_decision_held_while_parking_fails_still_writes_its_audit_row(
        self, mounted: Any, recorded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import inbox

        session, client = mounted

        def denied_then_broken(request: Any) -> None:
            approvals.answer(request.run_id, request.request_id, user_id=USER, allow=False)
            raise RuntimeError("the inbox broke")

        monkeypatch.setattr(inbox, "engine_request_opened", denied_then_broken)

        result = _result(client, _send(client, "routine_code", NEW_ROUTINE), timeout=10)

        assert result["isError"] is True
        assert _saved() == []
        assert wait_until(lambda: [row["approved"] for row in recorded] == [False], 10)
        assert session._parked == {} and session._request is None
