"""Engine requests: the registry, the bridge parking a gated call, and the answer.

The registry is checked on its own: one outcome per request whichever of the
answer, the expiry and the turn's end lands first. Then gated calls run
through the real bridge host and its child over stdio, against a stand-in
order toolkit, so no order service is touched.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any

import pytest
from agent_engines_harness import wait_until

from services.agent.engines import approvals
from services.agent.engines.approvals import (
    ALREADY_ANSWERED,
    AlreadyAnswered,
    Decision,
    RequestKind,
    Source,
    UnknownRequest,
)
from services.agent.frames import EngineRequest, EngineRequestResolved
from services.agent.tools import ToolContext, agno_available

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import McpClientError, StdioMcpClient  # noqa: E402

USER = "approvals-tests"
ORDER = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 1,
    "product": "MIS",
    "price_type": "MARKET",
}


@pytest.fixture(autouse=True)
def fresh_registry():
    approvals.reset_state()
    yield
    approvals.reset_state()


@pytest.fixture
def recorded(monkeypatch) -> list[dict[str, Any]]:
    """Every decision row ``audit.record_decision`` was asked to write."""
    rows: list[dict[str, Any]] = []

    def record(tool, **kwargs):
        rows.append({"tool": tool, **kwargs})
        return len(rows)

    monkeypatch.setattr(approvals.audit, "record_decision", record)
    return rows


def test_a_request_id_is_kept_whole_in_the_audit_row():
    from services.agent.safety.audit import redact

    request = _open([])

    assert redact({"request_id": request.request_id}) == {"request_id": request.request_id}


def _open(
    decided: list[Decision], session_id: str = "session-1", run_id: str = "run-1"
) -> approvals.PendingRequest:
    asker = approvals.Asker(
        session_id=session_id,
        run_id=run_id,
        user_id=USER,
        conversation_id=7,
        engine_kind="claude_code",
    )
    ask = approvals.Ask(
        kind=RequestKind.ORDER,
        tool="place_order",
        server=None,
        args=ORDER,
        summary=approvals.order_summary("place_order", ORDER),
        missing=(),
    )
    return approvals.open_request(asker, ask, decided.append)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


def test_an_answer_decides_once_and_a_second_answer_is_already_answered():
    decided: list[Decision] = []
    request = _open(decided)

    decision = approvals.answer("run-1", request.request_id, user_id=USER, allow=True, note=" ok ")

    assert decided == [decision]
    assert decision.allow and decision.source is Source.USER
    assert decision.actor == USER and decision.note == "ok"
    with pytest.raises(AlreadyAnswered, match=ALREADY_ANSWERED):
        approvals.answer("run-1", request.request_id, user_id=USER, allow=False)
    assert len(decided) == 1
    assert approvals.pending() == []


@pytest.mark.parametrize(
    ("run_id", "user_id"), [("run-2", USER), ("run-1", "someone-else"), ("run-2", "someone-else")]
)
def test_another_trader_or_run_cannot_see_or_answer_a_request(run_id, user_id):
    decided: list[Decision] = []
    request = _open(decided)

    with pytest.raises(UnknownRequest):
        approvals.answer(run_id, request.request_id, user_id=user_id, allow=True)
    assert decided == []

    approvals.answer("run-1", request.request_id, user_id=USER, allow=False)
    with pytest.raises(UnknownRequest):
        approvals.answer(run_id, request.request_id, user_id=user_id, allow=True)


def test_an_unknown_request_is_unknown():
    with pytest.raises(UnknownRequest):
        approvals.answer("run-1", "nope", user_id=USER, allow=True)


def test_a_request_past_its_deadline_is_denied_as_timed_out(monkeypatch):
    monkeypatch.setattr(approvals, "ENGINE_REQUEST_TIMEOUT_S", 30.0)
    decided: list[Decision] = []
    request = _open(decided)
    assert 29 < request.expires_at - time.time() <= 30

    assert approvals.expire_due(request.deadline - 0.01) == []
    (decision,) = approvals.expire_due(request.deadline)

    assert decided == [decision]
    assert not decision.allow and decision.source is Source.TIMEOUT
    with pytest.raises(AlreadyAnswered):
        approvals.answer("run-1", request.request_id, user_id=USER, allow=True)


@pytest.mark.parametrize("source", [Source.TURN_END, Source.DISCONNECT])
def test_a_closing_session_denies_only_its_own_requests(source):
    decided: list[Decision] = []
    mine = _open(decided)
    other = _open(decided, session_id="session-2", run_id="run-2")

    (decision,) = approvals.end_session("session-1", source)

    assert decision.request == mine and decision.source is source and not decision.allow
    assert [request.request_id for request in approvals.pending()] == [other.request_id]


def _race_answer_and_expiry() -> tuple[list[Decision], list[Exception]]:
    decided: list[Decision] = []
    request = _open(decided)
    start = threading.Barrier(2)
    refused: list[Exception] = []

    def answer() -> None:
        start.wait()
        try:
            approvals.answer("run-1", request.request_id, user_id=USER, allow=True)
        except AlreadyAnswered as exc:
            refused.append(exc)

    def expire() -> None:
        start.wait()
        approvals.expire_due(request.deadline)

    threads = [threading.Thread(target=answer), threading.Thread(target=expire)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return decided, refused


def test_an_answer_and_an_expiry_landing_together_give_one_outcome():
    for _ in range(50):
        decided, refused = _race_answer_and_expiry()
        assert len(decided) == 1
        assert decided[0].allow == (not refused)


def test_a_decision_row_names_the_engine_and_the_source(recorded):
    decided: list[Decision] = []
    request = _open(decided)
    approvals.answer("run-1", request.request_id, user_id=USER, allow=False, note="not now")

    decided[0].record()

    (row,) = recorded
    assert row["tool"] == "place_order" and row["approved"] is False
    assert row["args"]["engine"] == "claude_code" and row["args"]["source"] == "user"
    assert row["args"]["request_id"] == request.request_id
    assert row["args"]["args"] == ORDER
    assert row["run_id"] == "run-1" and row["conversation_id"] == 7
    assert row["actor"] == USER and row["note"] == "not now"


def test_the_frames_carry_every_field():
    decided: list[Decision] = []
    request = _open(decided)
    frame = request.frame().to_dict()
    assert set(frame) == {
        "type",
        "run_id",
        "request_id",
        "kind",
        "tool",
        "server",
        "args",
        "summary",
        "missing",
        "expires_at",
        "paper",
        "answered_by",
        "level",
    }
    assert frame["type"] == "engine_request" and frame["kind"] == "order"
    assert frame["answered_by"] is None
    assert frame["summary"] == "Buy 1 SBIN on NSE at market (MIS)."
    approvals.end_session("session-1", Source.TURN_END)
    assert decided[0].frame().to_dict() == {
        "type": "engine_request_resolved",
        "run_id": "run-1",
        "request_id": request.request_id,
        "decision": "deny",
        "source": "turn_end",
    }


@pytest.mark.parametrize(
    ("tool", "args", "sentence"),
    [
        ("place_order", ORDER, "Buy 1 SBIN on NSE at market (MIS)."),
        (
            "place_order",
            {**ORDER, "action": "SELL", "quantity": 5, "price_type": "LIMIT", "price": 801.5},
            "Sell 5 SBIN on NSE at limit 801.5 (MIS).",
        ),
        (
            "place_order",
            {**ORDER, "price_type": "SL-M", "trigger_price": 790},
            "Buy 1 SBIN on NSE as a stop market order triggered at 790 (MIS).",
        ),
        (
            "place_smart_order",
            {**ORDER, "position_size": 10},
            "Bring the SBIN position on NSE (MIS) to 10, trading at market.",
        ),
        (
            "modify_order",
            {**ORDER, "order_id": "A1", "price_type": "LIMIT", "price": 800},
            "Change order A1 to: Buy 1 SBIN on NSE at limit 800 (MIS).",
        ),
        ("cancel_order", {"order_id": "A1"}, "Cancel order A1."),
        ("cancel_all_orders", {}, "Cancel every open order."),
        (
            "close_position",
            {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"},
            "Close the SBIN position on NSE (MIS) at market.",
        ),
        ("close_all_positions", {}, "Close every open position at market."),
    ],
)
def test_each_order_tool_gets_one_plain_sentence(tool, args, sentence):
    assert approvals.order_summary(tool, args) == sentence


@pytest.mark.parametrize(
    ("source", "words"),
    [
        (Source.USER, "The trader declined"),
        (Source.TIMEOUT, "did not answer within 5 minutes"),
        (Source.TURN_END, "ended before the trader answered"),
        (Source.DISCONNECT, "ended before the trader answered"),
    ],
)
def test_a_denial_tells_the_engine_why_and_that_nothing_was_sent(source, words):
    decided: list[Decision] = []
    request = _open(decided)
    text = approvals.denial_text(Decision(request, False, source, note="too big"))
    assert words in text and "nothing was sent to the broker" in text
    assert ('"too big"' in text) == (source is Source.USER)


# ---------------------------------------------------------------------------
# Gated calls through the bridge
# ---------------------------------------------------------------------------


@pytest.fixture
def switches(monkeypatch):
    from services.agent import builder

    state = {"trading": True, "mcp": False}
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: state["trading"])
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: state["mcp"])
    monkeypatch.setattr("services.agent.mcp.registry.servers_for_surface", lambda surface: ())
    return state


@pytest.fixture
def placed(monkeypatch) -> list[dict[str, Any]]:
    """A stand-in order toolkit in place of the real one; what it was asked to place."""
    from services.agent.engines import bridge_host
    from services.agent.engines.bridge_tools import BridgeTools, prepared_functions
    from services.agent.tools.base import OpenAlgoToolkit

    seen: list[dict[str, Any]] = []

    class StubOrders(OpenAlgoToolkit):
        def __init__(self, context):
            super().__init__(context, name="orders", tools=[self.place_order, self.get_quote])

        def place_order(
            self,
            symbol: str,
            exchange: str,
            action: str,
            quantity: int,
            product: str,
            price_type: str = "MARKET",
        ) -> str:
            """Place an order.

            Args:
                symbol: The symbol.
                exchange: The exchange.
                action: BUY or SELL.
                quantity: How many.
                product: The product.
                price_type: The price type.
            """
            seen.append(
                {"symbol": symbol, "quantity": quantity, "thread": threading.current_thread().name}
            )
            return json.dumps({"status": "success", "orderid": "SB-1"})

        def get_quote(self, symbol: str) -> str:
            """Quote a symbol.

            Args:
                symbol: The symbol.
            """
            return json.dumps({"ltp": 101.5})

    def tools(context, extras=(), *, approvals=False):
        from services.agent.tools.ask import AskToolkit

        toolkits = [StubOrders(context), AskToolkit(context)]
        functions, gated = prepared_functions(toolkits, approvals=approvals)
        return BridgeTools(functions, extras, gated)

    monkeypatch.setattr(bridge_host, "engine_tools", tools)
    return seen


@pytest.fixture
def bridge(switches, placed):
    from services.agent.engines import bridge_host

    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    assert not bridge_host.running()


def _context(**overrides: Any) -> ToolContext:
    values: dict[str, Any] = {
        "api_key": "k",
        "conversation_id": 7,
        "user_id": USER,
        "trading_enabled": True,
        "web_search_enabled": False,
    }
    values.update(overrides)
    return ToolContext(**values)


def _send(client: StdioMcpClient, name: str, arguments: dict[str, Any]) -> int:
    return client.send_request("tools/call", {"name": name, "arguments": arguments})


def _result(client: StdioMcpClient, seq: int, timeout: float = 30.0) -> dict[str, Any]:
    return client.wait_for(seq, timeout)["result"]


def _still_waiting(client: StdioMcpClient, seq: int, seconds: float = 0.3) -> bool:
    try:
        client.wait_for(seq, seconds)
    except McpClientError:
        return True
    return False


def _text(result: dict[str, Any]) -> str:
    return result["content"][0]["text"]


def _opened(session, timeout: float = 30.0) -> EngineRequest:
    frames: list[Any] = []

    def arrived() -> bool:
        frames.extend(session.take_live_frames())
        return bool(frames)

    assert wait_until(arrived, timeout)
    (frame,) = frames
    assert isinstance(frame, EngineRequest)
    return frame


@pytest.fixture
def mounted(bridge):
    session = bridge.open_session(_context(), ask_trader=True)
    session.attach("run-1", "claude_code")
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize(version="2025-06-18")
    yield session, client
    client.close()
    session.close()


@requires_agno
class TestGatedCalls:
    def test_an_allowed_order_runs_once_after_the_answer_and_its_row_comes_first(
        self, mounted, placed, recorded
    ):
        session, client = mounted
        call = _send(client, "place_order", ORDER)

        frame = _opened(session)
        assert frame.tool == "place_order" and frame.kind == "order" and frame.server is None
        assert frame.summary == "Buy 1 SBIN on NSE at market (MIS)." and frame.missing == []
        assert _still_waiting(client, call) and placed == []

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is False and "SB-1" in _text(result)
        assert len(placed) == 1 and placed[0]["thread"].startswith("engine-bridge-call-")
        (resolved,) = session.take_live_frames()
        assert resolved == EngineRequestResolved(
            run_id="run-1", request_id=frame.request_id, decision="allow", source="user"
        )
        (row,) = recorded
        assert row["approved"] is True and row["args"]["source"] == "user"

    def test_a_rejected_order_is_never_run_and_the_engine_reads_why(
        self, mounted, placed, recorded
    ):
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False, note="later")
        result = _result(client, call)

        assert result["isError"] is True
        assert "The trader declined" in _text(result) and '"later"' in _text(result)
        assert placed == []
        assert recorded[0]["approved"] is False

    def test_a_declined_order_is_told_to_the_stream_as_declined_once(
        self, mounted, placed, recorded
    ):
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        _result(client, call)

        assert session.take_declined("place_order", ORDER) is True
        assert session.take_declined("place_order", ORDER) is False

    def test_a_declined_order_reported_with_a_key_the_tool_does_not_take_is_declined(
        self, mounted, placed, recorded
    ):
        session, client = mounted
        for _ in range(2):
            call = _send(client, "place_order", ORDER)
            approvals.answer("run-1", _opened(session).request_id, user_id=USER, allow=False)
            _result(client, call)
            session.take_live_frames()
        reported = {**ORDER, "toolSummary": "Buy SBIN"}

        assert session.take_declined("place_order", {**reported, "quantity": 2}) is False
        assert session.take_declined("place_order", reported) is True
        assert session.take_declined("place_order", {**reported, "toolSummary": "Again"}) is True
        assert session.take_declined("place_order", reported) is False

    def test_an_expired_order_is_declined_and_an_allowed_or_refused_one_is_not(
        self, mounted, placed, recorded, monkeypatch
    ):
        monkeypatch.setattr(approvals, "ENGINE_REQUEST_TIMEOUT_S", 1.0)
        session, client = mounted
        _result(client, _send(client, "place_order", ORDER))
        assert session.take_declined("place_order", ORDER) is True
        session.take_live_frames()

        monkeypatch.setattr(approvals, "ENGINE_REQUEST_TIMEOUT_S", 30.0)
        allowed = _send(client, "place_order", ORDER)
        approvals.answer("run-1", _opened(session).request_id, user_id=USER, allow=True)
        _result(client, allowed)
        missing = {key: value for key, value in ORDER.items() if key != "quantity"}
        _result(client, _send(client, "place_order", missing), 10)

        assert session.take_declined("place_order", ORDER) is False
        assert session.take_declined("place_order", missing) is False

    def test_an_unanswered_order_expires_as_denied(self, mounted, placed, recorded, monkeypatch):
        monkeypatch.setattr(approvals, "ENGINE_REQUEST_TIMEOUT_S", 1.0)
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        result = _result(client, call)

        assert result["isError"] is True and "did not answer" in _text(result)
        assert placed == []
        (resolved,) = session.take_live_frames()
        assert resolved.decision == "deny" and resolved.source == "timeout"
        assert recorded[0]["args"]["source"] == "timeout"
        with pytest.raises(AlreadyAnswered):
            approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)

    def test_a_second_order_while_one_waits_is_refused_at_once(self, mounted, placed):
        session, client = mounted
        first = _send(client, "place_order", ORDER)
        frame = _opened(session)

        second = _result(client, _send(client, "place_order", {**ORDER, "symbol": "INFY"}), 10)

        assert second["isError"] is True
        assert _text(second) == "Wait for the trader to answer the order already waiting."
        assert session.take_live_frames() == []
        assert _still_waiting(client, first)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        _result(client, first)
        assert [order["symbol"] for order in placed] == ["SBIN"]

    def test_a_read_runs_while_an_order_waits(self, mounted, placed):
        session, client = mounted
        order = _send(client, "place_order", ORDER)
        frame = _opened(session)

        quote = _result(client, _send(client, "get_quote", {"symbol": "INFY"}), 10)

        assert quote["isError"] is False and "101.5" in _text(quote)
        assert _still_waiting(client, order)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=False)
        _result(client, order)

    def test_an_order_missing_an_argument_is_corrected_without_asking(self, mounted, placed):
        session, client = mounted
        arguments = {key: value for key, value in ORDER.items() if key != "quantity"}

        result = _result(client, _send(client, "place_order", arguments), 10)

        assert result["isError"] is True
        assert "missing quantity" in _text(result) and "trader was not asked" in _text(result)
        assert session.take_live_frames() == [] and approvals.pending() == []

    def test_an_order_waiting_when_the_engine_asks_the_trader_is_declined_and_says_why(
        self, mounted, placed, recorded
    ):
        session, client = mounted
        order = _send(client, "place_order", ORDER)
        frame = _opened(session)
        questions = {"questions": [{"question": "Buy at the open?", "options": []}]}

        asked = _result(client, _send(client, "ask_trader", questions), 10)

        assert asked["isError"] is False
        result = _result(client, order)
        assert result["isError"] is True
        assert _text(result).startswith("You asked the trader a question while this waited")
        assert placed == [] and approvals.pending() == []
        resolved = [
            item for item in session.take_live_frames() if isinstance(item, EngineRequestResolved)
        ]
        assert [(item.request_id, item.source) for item in resolved] == [
            (frame.request_id, "asked")
        ]

    @pytest.mark.parametrize("source", ["turn_end", "disconnect"])
    def test_a_turn_ending_while_an_order_waits_denies_it(self, mounted, placed, recorded, source):
        session, client = mounted
        _send(client, "place_order", ORDER)
        frame = _opened(session)

        session.close(source)

        (resolved,) = session.take_live_frames()
        assert resolved.request_id == frame.request_id
        assert resolved.decision == "deny" and resolved.source == source
        assert wait_until(lambda: len(recorded) == 1, 10)
        assert recorded[0]["args"]["source"] == source
        assert placed == [] and approvals.pending() == []

    def test_trading_switched_off_after_the_approval_sends_nothing(self, mounted, placed, switches):
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        switches["trading"] = False
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        result = _result(client, call)

        assert result["isError"] is True and "Trading was switched off" in _text(result)
        assert placed == []

    def test_a_request_that_could_not_open_does_not_hold_the_turn(
        self, mounted, placed, monkeypatch
    ):
        session, client = mounted
        real = approvals.open_request

        def broken(*_args):
            raise RuntimeError("registry down")

        monkeypatch.setattr(approvals, "open_request", broken)
        failed = _result(client, _send(client, "place_order", ORDER), 10)
        assert failed["isError"] is True and approvals.pending() == []

        monkeypatch.setattr(approvals, "open_request", real)
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        assert _result(client, call)["isError"] is False
        assert len(placed) == 1

    def test_an_order_the_engine_gives_up_on_is_withdrawn(self, mounted, placed, recorded):
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        client.notify("notifications/cancelled", {"requestId": call, "reason": "timed out"})

        assert wait_until(lambda: approvals.pending() == [], 10)
        resolved: list[Any] = []
        assert wait_until(lambda: resolved.extend(session.take_live_frames()) or bool(resolved), 10)
        assert resolved == [
            EngineRequestResolved(
                run_id="run-1", request_id=frame.request_id, decision="deny", source="disconnect"
            )
        ]
        assert wait_until(lambda: len(recorded) == 1, 10)
        assert recorded[0]["approved"] is False and placed == []
        assert _still_waiting(client, call)
        with pytest.raises(AlreadyAnswered):
            approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)

    def test_an_order_given_up_on_while_it_is_being_parked_is_withdrawn_as_it_parks(
        self, mounted, placed, recorded, monkeypatch
    ):
        from services.agent import inbox

        session, client = mounted
        opened = inbox.engine_request_opened
        sent: list[int] = []

        def cancel_meanwhile(request):
            client.notify("notifications/cancelled", {"requestId": sent[0]})
            assert wait_until(lambda: len(session._cancelled) == 1, 10)
            opened(request)

        monkeypatch.setattr(inbox, "engine_request_opened", cancel_meanwhile)
        sent.append(_send(client, "place_order", ORDER))

        assert wait_until(lambda: len(recorded) == 1, 10)
        assert approvals.pending() == [] and placed == []
        assert [frame.FRAME_TYPE for frame in session.take_live_frames()] == [
            "engine_request",
            "engine_request_resolved",
        ]
        assert session._cancelled == set()

    def test_a_cancel_of_a_call_that_is_not_waiting_withdraws_nothing(self, mounted, placed):
        session, client = mounted
        call = _send(client, "place_order", ORDER)
        frame = _opened(session)

        client.notify("notifications/cancelled", {"requestId": call + 100})
        client.notify("notifications/cancelled", {"requestId": None})

        assert _still_waiting(client, call)
        approvals.answer("run-1", frame.request_id, user_id=USER, allow=True)
        assert _result(client, call)["isError"] is False and len(placed) == 1

    def test_an_engine_that_waits_only_on_progress_is_asked_only_with_a_token(self, bridge, placed):
        session = bridge.open_session(_context(), ask_trader=True, needs_progress=True)
        session.attach("run-1", "opencode")
        client = StdioMcpClient.from_entry(session.mcp_server)
        try:
            client.initialize(version="2025-06-18")
            refused = _result(client, _send(client, "place_order", ORDER), 10)
            assert refused["isError"] is True
            assert _text(refused) == bridge.NO_PROGRESS_TEXT.format(name="place_order")
            assert approvals.pending() == [] and session.take_live_frames() == []

            call = client.send_request(
                "tools/call",
                {"name": "place_order", "arguments": ORDER, "_meta": {"progressToken": 5}},
            )
            approvals.answer("run-1", _opened(session).request_id, user_id=USER, allow=True)
            assert _result(client, call)["isError"] is False and len(placed) == 1
        finally:
            client.close()
            session.close()

    def test_a_session_with_no_turn_cannot_ask(self, bridge, placed):
        session = bridge.open_session(_context(), ask_trader=True)
        client = StdioMcpClient.from_entry(session.mcp_server)
        try:
            client.initialize(version="2025-06-18")
            result = _result(client, _send(client, "place_order", ORDER), 10)
            assert result["isError"] is True and "cannot ask the trader" in _text(result)
            assert placed == []
        finally:
            client.close()
            session.close()

    def test_a_session_that_cannot_ask_lists_no_gated_tool(self, bridge, placed):
        with bridge.open_session(_context()) as session:
            assert "place_order" not in session.tool_names
            assert "get_quote" in session.tool_names
