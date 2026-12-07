"""The per-order limits on an agent's modify and smart orders.

The guard runs on a fixed limit snapshot. The tool tests replace the guard,
the position read and the services, so nothing reaches a broker.
"""

from __future__ import annotations

import sys
import types
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("agno", reason="the agent's toolkits need agno")

from services.agent.safety.risk import RiskCode, RiskGuard, Verdict  # noqa: E402
from services.agent.settings import RiskLimits, default_risk_limits  # noqa: E402
from services.agent.tools import orders as orders_mod  # noqa: E402

CHANGE: dict[str, Any] = {
    "orderid": "240307000616990",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 10,
    "product": "MIS",
    "price_type": "LIMIT",
    "price": 800.0,
    "ltp": 800.0,
    "analyzer_mode": False,
}


@pytest.fixture
def limits(tmp_path: Path) -> RiskLimits:
    return replace(
        default_risk_limits(),
        trading_enabled=True,
        require_analyzer_mode=False,
        max_order_quantity=100,
        max_order_value=Decimal(100_000),
        max_orders_per_session=1,
        duplicate_order_window_seconds=60,
        kill_switch_file=str(tmp_path / "kill-switch"),
    )


def guard(limits: RiskLimits) -> RiskGuard:
    return RiskGuard(session_id="chat", limits=limits)


class TestModify:
    def test_a_change_within_the_limits_is_allowed_and_claims_nothing(
        self, limits: RiskLimits
    ) -> None:
        verdict = guard(limits).check_modify(**CHANGE)

        assert verdict.allowed
        assert "claim_token" not in verdict.details

    def test_a_quantity_past_the_limit_is_refused(self, limits: RiskLimits) -> None:
        verdict = guard(limits).check_modify(**{**CHANGE, "quantity": 101})

        assert verdict.code == RiskCode.QUANTITY_EXCEEDED

    def test_a_value_past_the_limit_is_refused(self, limits: RiskLimits) -> None:
        verdict = guard(limits).check_modify(**{**CHANGE, "quantity": 100, "price": 1500.0})

        assert verdict.code in {RiskCode.NOTIONAL_EXCEEDED, RiskCode.PRICE_DEVIATION}
        verdict = guard(limits).check_modify(
            **{**CHANGE, "quantity": 100, "price": 1100.0, "ltp": 1100.0}
        )
        assert verdict.code == RiskCode.NOTIONAL_EXCEEDED

    def test_a_symbol_off_the_allowlist_is_refused(self, limits: RiskLimits) -> None:
        listed = replace(limits, symbol_allowlist=frozenset({"INFY"}))

        assert guard(listed).check_modify(**CHANGE).code == RiskCode.SYMBOL_NOT_ALLOWED

    def test_a_full_session_cap_and_the_order_just_placed_do_not_block_its_change(
        self, limits: RiskLimits
    ) -> None:
        chat = guard(limits)
        placed = chat.check_order(
            symbol="SBIN",
            exchange="NSE",
            action="BUY",
            quantity=10,
            product="MIS",
            price_type="LIMIT",
            price=800.0,
            ltp=800.0,
            analyzer_mode=False,
        )
        assert placed.allowed

        assert chat.check_modify(**CHANGE).allowed

    def test_trading_switched_off_still_refuses_a_change(self, limits: RiskLimits) -> None:
        off = replace(limits, trading_enabled=False)

        assert guard(off).check_modify(**CHANGE).code == RiskCode.TRADING_DISABLED


class _RecordingGuard:
    def __init__(self) -> None:
        self.orders: list[dict[str, Any]] = []
        self.modifies: list[dict[str, Any]] = []

    def check_order(self, **kwargs: Any) -> Verdict:
        self.orders.append(kwargs)
        return Verdict(allowed=True, reason="ok")

    def check_modify(self, **kwargs: Any) -> Verdict:
        self.modifies.append(kwargs)
        return Verdict(allowed=True, reason="ok")

    def release(self, _verdict: Verdict) -> bool:
        return True

    def commit(self, _verdict: Verdict) -> bool:
        return True


@pytest.fixture
def toolkit(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    kit = orders_mod.OrdersToolkit.__new__(orders_mod.OrdersToolkit)
    kit.strategy = orders_mod.AGENT_STRATEGY
    kit.api_key = "k"
    recorder = _RecordingGuard()
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(orders_mod, "_order_services_warmed", True)
    for name, stub in {
        "audit_attempt": lambda tool, args: 1,
        "audit_result": lambda tool, **kwargs: None,
        "_emit": lambda tool, payload, **attrs: dict(payload),
        "_guard": lambda: recorder,
        "_analyzer_mode": lambda: False,
        "_last_traded_price": lambda symbol, exchange: Decimal(800),
        "_available_funds": lambda: None,
        "_open_position_quantity": lambda symbol, exchange, product: 0,
    }.items():
        monkeypatch.setattr(kit, name, stub)

    def send(**kwargs: Any) -> tuple[bool, dict, int]:
        sent.append(kwargs)
        return True, {"status": "success", "orderid": "A1"}, 200

    for name, attribute in (
        ("services.place_order_service", "place_order"),
        ("services.place_smart_order_service", "place_smart_order"),
        ("services.modify_order_service", "modify_order"),
    ):
        fake = types.ModuleType(name)
        setattr(fake, attribute, send)
        monkeypatch.setitem(sys.modules, name, fake)
    return SimpleNamespace(kit=kit, guard=recorder, sent=sent)


def smart_order(kit: Any, held: int | None, position_size: int, quantity: int = 0) -> Any:
    setattr(kit, "_open_position_quantity", lambda symbol, exchange, product: held)
    return kit.place_smart_order(
        symbol="SBIN",
        exchange="NSE",
        action="BUY",
        quantity=quantity,
        position_size=position_size,
        product="MIS",
    )


class TestSmartOrder:
    @pytest.mark.parametrize(
        ("held", "target", "side", "size"),
        [
            (-1000, 100, "BUY", 1100),
            (100, 150, "BUY", 50),
            (100, -100, "SELL", 200),
            (100, 0, "SELL", 100),
            (-40, 0, "BUY", 40),
        ],
    )
    def test_the_check_is_sized_on_what_the_broker_will_send(
        self, toolkit: SimpleNamespace, held: int, target: int, side: str, size: int
    ) -> None:
        smart_order(toolkit.kit, held, target, quantity=5)

        (checked,) = toolkit.guard.orders
        assert (checked["action"], checked["quantity"]) == (side, size)

    @pytest.mark.parametrize(
        ("held", "target", "side", "size"),
        [(999, 1000, "BUY", 1), (100, -100, "SELL", 200), (0, 0, "BUY", 5)],
    )
    def test_the_order_sent_is_the_one_checked(
        self, toolkit: SimpleNamespace, held: int, target: int, side: str, size: int
    ) -> None:
        result = smart_order(toolkit.kit, held, target, quantity=5)

        assert result["ok"] is True
        (sent,) = toolkit.sent
        assert (sent["order_data"]["action"], sent["order_data"]["quantity"]) == (side, size)
        assert "position_size" not in sent["order_data"]

    def test_a_position_already_at_the_target_sends_nothing(self, toolkit: SimpleNamespace) -> None:
        result = smart_order(toolkit.kit, 150, 150)

        assert result["ok"] is False
        assert result["status"] == "already_at_target"
        assert toolkit.sent == []

    def test_with_no_position_and_no_target_the_quantity_is_checked(
        self, toolkit: SimpleNamespace
    ) -> None:
        smart_order(toolkit.kit, 0, 0, quantity=25)

        (checked,) = toolkit.guard.orders
        assert (checked["action"], checked["quantity"]) == ("BUY", 25)

    def test_an_unreadable_position_refuses_the_order(self, toolkit: SimpleNamespace) -> None:
        result = smart_order(toolkit.kit, None, 100)

        assert result["ok"] is False
        assert RiskCode.POSITION_UNKNOWN in str(result)
        assert toolkit.guard.orders == []
        assert toolkit.sent == []


def test_a_modify_is_checked_against_the_per_order_limits(toolkit: SimpleNamespace) -> None:
    toolkit.kit.modify_order(
        order_id="240307000616990",
        symbol="SBIN",
        exchange="NSE",
        action="BUY",
        quantity=10000,
        product="MIS",
        price_type="LIMIT",
        price=801.0,
    )

    (checked,) = toolkit.guard.modifies
    assert checked["quantity"] == 10000
    assert checked["ltp"] == 800
    assert checked["orderid"] == "240307000616990"
