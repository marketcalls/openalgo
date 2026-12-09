"""An agent order whose broker reply was lost is never sent a second time.

When an order leaves for the broker and the reply never comes back, the order
may be live. The agent must say so (``status`` of ``unknown``, no retry) and
keep its claim on the risk guard, so the same order asked for again at once is
refused as a duplicate instead of reaching the broker twice. A clean refusal is
different: nothing was placed, so the claim goes back.

Every tool in ``MUTATING_TOOLS`` is driven with its service's own lost-reply
result. The place and smart order services watch for the lost reply and say so
on their result; the modify, cancel and close-all services do not, so there
the write itself is lost under the shared transport and the service answers
its generic failure. The risk guard is real; the services are fakes whose one
write goes through the real transport to a network that never answers.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

pytest.importorskip("agno", reason="the agent's toolkits need agno")

from services.agent.safety.risk import RiskCode, RiskGuard, Verdict  # noqa: E402
from services.agent.settings import default_risk_limits  # noqa: E402
from services.agent.tools import orders as orders_mod  # noqa: E402
from utils.httpx_client import (  # noqa: E402
    UNANSWERED_ORDER_MESSAGE,
    _BrokerTransport,
    watch_for_unanswered_writes,
)

BROKER_URL = "https://broker.example/orders"

ServiceResult = tuple[bool, dict[str, Any], int]


class Network(httpx.HTTPTransport):
    """The connection under the broker transport: it counts each request and answers none."""

    def __init__(self) -> None:
        super().__init__()
        self.writes = 0
        self.answer: Callable[[httpx.Request], httpx.Response] | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.writes += 1
        if self.answer is None:
            raise httpx.ReadError("[WinError 10035]", request=request)
        return self.answer(request)


class BrokerOverNetwork(_BrokerTransport, Network):
    """The real broker transport, whose ``super().handle_request`` reaches Network, not a socket.

    Only requests sent on this transport reach Network. Every other HTTP client
    in the test process keeps the real connection, such as the telemetry POST
    agno 3.0.5 sends from its own thread some time after another test's run.
    """


@dataclass
class Desk:
    kit: orders_mod.OrdersToolkit
    guard: RiskGuard
    network: Network
    client: httpx.Client
    calls: list[dict[str, Any]] = field(default_factory=list)
    audits: list[dict[str, Any]] = field(default_factory=list)
    claims: list[str] = field(default_factory=list)
    released: list[Verdict] = field(default_factory=list)

    def serve(self, module: str, attribute: str, service: Callable[[], Any]) -> None:
        def recorded(**kwargs: Any) -> Any:
            self.calls.append(kwargs)
            return service()

        fake = types.ModuleType(module)
        setattr(fake, attribute, recorded)
        sys.modules[module] = fake

    def lost_and_said(self) -> ServiceResult:
        """What place_order_service and place_smart_order_service answer to a lost reply."""
        with watch_for_unanswered_writes() as unanswered:
            with pytest.raises(httpx.ReadError):
                self.client.post(BROKER_URL)
        assert unanswered, "the transport did not see the write go unanswered"
        return False, {"status": "error", "message": UNANSWERED_ORDER_MESSAGE}, 502

    def lost_and_unsaid(self, failure: str) -> Callable[[], ServiceResult]:
        """What a service that does not watch answers: its generic failure."""

        def service() -> ServiceResult:
            try:
                self.client.post(BROKER_URL)
            except httpx.ReadError:
                return False, {"status": "error", "message": failure}, 500
            raise AssertionError("the reply was not lost")

        return service


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    limits = replace(
        default_risk_limits(),
        trading_enabled=True,
        require_analyzer_mode=False,
        allow_bulk_destructive=True,
        max_orders_per_session=10,
        max_order_quantity=1000,
        max_order_value=Decimal(10_000_000),
        duplicate_order_window_seconds=60,
        kill_switch_file=str(tmp_path / "kill-switch"),
    )
    guard = RiskGuard(session_id="chat", limits=limits)
    network = BrokerOverNetwork()
    client = httpx.Client(transport=network)
    kit = orders_mod.OrdersToolkit.__new__(orders_mod.OrdersToolkit)
    kit.strategy = orders_mod.AGENT_STRATEGY
    kit.api_key = "k"
    table = Desk(kit=kit, guard=guard, network=network, client=client)

    check_order = guard.check_order
    release = guard.release

    def checking(**kwargs: Any) -> Verdict:
        verdict = check_order(**kwargs)
        if verdict.details.get("claim_token"):
            table.claims.append(verdict.details["claim_token"])
        return verdict

    def releasing(verdict: Verdict) -> bool:
        table.released.append(verdict)
        return release(verdict)

    monkeypatch.setattr(guard, "check_order", checking)
    monkeypatch.setattr(guard, "release", releasing)
    monkeypatch.setattr(orders_mod, "_order_services_warmed", True)
    for name, stub in {
        "audit_attempt": lambda tool, args: 1,
        "audit_result": lambda tool, **kwargs: table.audits.append(kwargs),
        "_emit": lambda tool, payload, **attrs: dict(payload),
        "_guard": lambda: guard,
        "_analyzer_mode": lambda: False,
        "_last_traded_price": lambda symbol, exchange: Decimal(800),
        "_available_funds": lambda: None,
        "_open_position_quantity": lambda symbol, exchange, product: 50,
    }.items():
        monkeypatch.setattr(kit, name, stub)
    for module in (
        "services.place_order_service",
        "services.place_smart_order_service",
        "services.modify_order_service",
        "services.cancel_order_service",
        "services.cancel_all_order_service",
        "services.close_position_service",
    ):
        monkeypatch.delitem(sys.modules, module, raising=False)
    yield table
    client.close()


@dataclass(frozen=True)
class Tool:
    call: Callable[[orders_mod.OrdersToolkit], Any]
    module: str
    attribute: str
    #: The generic failure of a service that does not watch for a lost reply,
    #: or None for one that says so on its result.
    failure: str | None


SBIN: dict[str, Any] = {"symbol": "SBIN", "exchange": "NSE", "product": "MIS"}

TOOLS: dict[str, Tool] = {
    "place_order": Tool(
        lambda kit: kit.place_order(**SBIN, action="BUY", quantity=10),
        "services.place_order_service",
        "place_order",
        None,
    ),
    "place_smart_order": Tool(
        lambda kit: kit.place_smart_order(**SBIN, action="BUY", quantity=0, position_size=70),
        "services.place_order_service",
        "place_order",
        None,
    ),
    "modify_order": Tool(
        lambda kit: kit.modify_order(
            order_id="240307000616990",
            **SBIN,
            action="BUY",
            quantity=10,
            price_type="LIMIT",
            price=801.0,
        ),
        "services.modify_order_service",
        "modify_order",
        "Failed to modify order due to internal error",
    ),
    "cancel_order": Tool(
        lambda kit: kit.cancel_order(order_id="240307000616990"),
        "services.cancel_order_service",
        "cancel_order",
        "Failed to cancel order due to internal error",
    ),
    "cancel_all_orders": Tool(
        lambda kit: kit.cancel_all_orders(),
        "services.cancel_all_order_service",
        "cancel_all_orders",
        "Failed to cancel all orders due to internal error",
    ),
    "close_position": Tool(
        lambda kit: kit.close_position(**SBIN),
        "services.place_smart_order_service",
        "place_smart_order",
        None,
    ),
    "close_all_positions": Tool(
        lambda kit: kit.close_all_positions(),
        "services.close_position_service",
        "close_position",
        "Failed to close positions due to internal error",
    ),
}


def serve_lost_reply(desk: Desk, tool: Tool) -> None:
    service = desk.lost_and_said if tool.failure is None else desk.lost_and_unsaid(tool.failure)
    desk.serve(tool.module, tool.attribute, service)


def place_sbin(desk: Desk) -> Any:
    return TOOLS["place_order"].call(desk.kit)


def test_the_guard_below_covers_every_order_tool() -> None:
    assert set(TOOLS) == set(orders_mod.MUTATING_TOOLS)


@pytest.mark.parametrize("name", orders_mod.MUTATING_TOOLS)
def test_every_order_tool_reports_a_lost_reply_as_unknown_and_keeps_its_claim(
    desk: Desk, name: str
) -> None:
    tool = TOOLS[name]
    serve_lost_reply(desk, tool)

    result = tool.call(desk.kit)

    assert (result["ok"], result["status"], result["retry"]) == (False, "unknown", False)
    assert "may have been placed" in result["message"]
    assert "do NOT send it again" in result["message"]
    assert desk.audits[-1]["response"]["status"] == "unknown"
    assert desk.network.writes == 1
    assert desk.released == []
    assert desk.guard.orders_claimed == len(desk.claims)
    if desk.claims:
        again = tool.call(desk.kit)

        assert again["status"] == "blocked"
        assert again["code"] == RiskCode.DUPLICATE_ORDER
        assert len(desk.calls) == 1
        assert desk.network.writes == 1


def test_only_the_order_placing_tools_take_a_claim(desk: Desk) -> None:
    claimed = []
    for name in orders_mod.MUTATING_TOOLS:
        before = len(desk.claims)
        serve_lost_reply(desk, TOOLS[name])
        TOOLS[name].call(desk.kit)
        if len(desk.claims) > before:
            claimed.append(name)

    assert claimed == ["place_order", "place_smart_order"]


class TestPlaceOrder:
    def test_a_lost_reply_keeps_the_claim_so_the_same_order_at_once_is_refused(
        self, desk: Desk
    ) -> None:
        serve_lost_reply(desk, TOOLS["place_order"])

        first = place_sbin(desk)
        second = place_sbin(desk)

        assert first["status"] == "unknown"
        assert desk.guard.orders_claimed == 1
        assert second["status"] == "blocked"
        assert second["code"] == RiskCode.DUPLICATE_ORDER
        assert len(desk.calls) == 1
        assert desk.network.writes == 1

    def test_the_audit_row_keeps_the_service_answer(self, desk: Desk) -> None:
        serve_lost_reply(desk, TOOLS["place_order"])

        place_sbin(desk)

        row = desk.audits[-1]
        assert row["ok"] is False
        assert row["response"]["status"] == "unknown"
        assert row["response"]["response"]["message"] == UNANSWERED_ORDER_MESSAGE

    def test_a_clean_refusal_gives_the_claim_back(self, desk: Desk) -> None:
        desk.serve(
            "services.place_order_service",
            "place_order",
            lambda: (False, {"status": "error", "message": "Insufficient margin"}, 400),
        )

        first = place_sbin(desk)

        assert first["status"] == "error"
        assert "nothing was placed" in first["message"]
        assert "Insufficient margin" in first["message"]
        assert len(desk.released) == 1
        assert desk.guard.orders_claimed == 0

        second = place_sbin(desk)

        assert second["status"] == "error"
        assert len(desk.calls) == 2

    def test_a_502_for_another_reason_is_a_clean_refusal(self, desk: Desk) -> None:
        desk.serve(
            "services.place_order_service",
            "place_order",
            lambda: (False, {"status": "error", "message": "The broker is not responding"}, 502),
        )

        result = place_sbin(desk)

        assert result["status"] == "error"
        assert len(desk.released) == 1
        assert desk.guard.orders_claimed == 0


class TestToolsWhoseServiceDoesNotWatch:
    def test_an_answered_refusal_is_still_a_refusal(self, desk: Desk) -> None:
        desk.network.answer = lambda request: httpx.Response(400, json={"message": "closed"})

        def refused() -> ServiceResult:
            desk.client.post(BROKER_URL)
            return False, {"status": "error", "message": "Order is already cancelled"}, 400

        desk.serve("services.cancel_order_service", "cancel_order", refused)

        result = TOOLS["cancel_order"].call(desk.kit)

        assert result["status"] == "error"
        assert "Order is already cancelled" in result["message"]

    def test_a_success_after_a_lost_write_is_a_success(self, desk: Desk) -> None:
        def recovered() -> ServiceResult:
            with pytest.raises(httpx.ReadError):
                desk.client.post(BROKER_URL)
            return True, {"status": "success", "orderid": "240307000616990"}, 200

        desk.serve("services.modify_order_service", "modify_order", recovered)

        result = TOOLS["modify_order"].call(desk.kit)

        assert (result["ok"], result["status"]) == (True, "success")
        assert result["order_ids"] == ["240307000616990"]


def test_close_position_says_the_square_off_may_have_been_placed(desk: Desk) -> None:
    serve_lost_reply(desk, TOOLS["close_position"])

    result = TOOLS["close_position"].call(desk.kit)

    assert result["status"] == "unknown"
    assert "may have been placed" in result["message"]
    assert "nothing was placed" not in result["message"]
