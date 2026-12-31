"""The duplicate-order window of the agent's risk guard, in one chat and across chats.

No test reaches a broker or the settings store: every guard runs on a fixed
limit snapshot, and all but one on a clock the test moves.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from services.agent.safety import risk
from services.agent.safety.risk import AccountOrders, RiskCode, RiskGuard, Verdict
from services.agent.settings import RiskLimits, default_risk_limits

WINDOW = 10
SBIN: dict[str, Any] = {
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": 1,
    "product": "MIS",
}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 9, 30, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def limits(tmp_path: Path) -> RiskLimits:
    return replace(
        default_risk_limits(),
        trading_enabled=True,
        require_analyzer_mode=False,
        duplicate_order_window_seconds=WINDOW,
        kill_switch_file=str(tmp_path / "kill-switch"),
    )


@dataclass
class Chats:
    clock: Clock
    open: Callable[[str], RiskGuard]


@pytest.fixture
def chats(limits: RiskLimits) -> Chats:
    """Guards for chats of one account, sharing its registry and one clock."""
    clock = Clock()
    account = AccountOrders()
    guards: dict[str, RiskGuard] = {}

    def open_chat(session_id: str) -> RiskGuard:
        if session_id not in guards:
            guards[session_id] = RiskGuard(
                session_id=session_id, limits=limits, clock=clock, account=account
            )
        return guards[session_id]

    return Chats(clock=clock, open=open_chat)


def order(guard: RiskGuard, analyzer_mode: bool | None = False, **changes: Any) -> Verdict:
    return guard.check_order(**{**SBIN, **changes}, analyzer_mode=analyzer_mode)


class TestOneChat:
    def test_a_repeat_inside_the_window_is_refused(self, chats: Chats) -> None:
        assert order(chats.open("a")).allowed

        repeat = order(chats.open("a"))

        assert repeat.code == RiskCode.DUPLICATE_ORDER
        assert "other_chat" not in repeat.details


class TestAcrossChats:
    def test_the_same_order_from_another_chat_is_refused_inside_the_window(
        self, chats: Chats
    ) -> None:
        assert order(chats.open("a")).allowed
        chats.clock.advance(4)

        repeat = order(chats.open("b"))

        assert not repeat.allowed
        assert repeat.code == RiskCode.DUPLICATE_ORDER
        assert repeat.details["other_chat"] is True
        assert repeat.details["seconds_ago"] == 4.0
        assert "in another chat" in repeat.reason

    def test_once_the_window_has_passed_another_chat_may_send_it(self, chats: Chats) -> None:
        assert order(chats.open("a")).allowed
        chats.clock.advance(WINDOW)

        assert order(chats.open("b")).allowed

    def test_a_different_order_is_not_a_duplicate(self, chats: Chats) -> None:
        assert order(chats.open("a")).allowed

        assert order(chats.open("b"), quantity=2).allowed
        assert order(chats.open("c"), action="SELL").allowed

    def test_a_sandbox_order_never_blocks_the_same_order_on_the_broker(self, chats: Chats) -> None:
        assert order(chats.open("paper"), analyzer_mode=True).allowed

        assert order(chats.open("live"), analyzer_mode=False).allowed
        assert not order(chats.open("another paper"), analyzer_mode=True).allowed

    def test_a_released_claim_frees_the_order_for_other_chats(self, chats: Chats) -> None:
        first = order(chats.open("a"))
        assert chats.open("a").release(first)

        assert order(chats.open("b")).allowed

    def test_releasing_an_old_claim_keeps_the_newer_one_of_another_chat(self, chats: Chats) -> None:
        old = order(chats.open("a"))
        chats.clock.advance(WINDOW)
        assert order(chats.open("b")).allowed
        chats.clock.advance(1)

        assert chats.open("a").release(old)

        assert order(chats.open("c")).code == RiskCode.DUPLICATE_ORDER

    def test_a_dry_run_claims_nothing(self, chats: Chats) -> None:
        assert chats.open("a").check_order(**SBIN, analyzer_mode=False, claim=False).allowed

        assert order(chats.open("b")).allowed

    def test_a_basket_with_a_leg_another_chat_sent_is_refused(self, chats: Chats) -> None:
        assert order(chats.open("a")).allowed

        basket = chats.open("b").check_basket(
            [{**SBIN, "symbol": "INFY"}, SBIN], analyzer_mode=False
        )

        assert basket.code == RiskCode.DUPLICATE_ORDER
        assert basket.details["other_chat"] is True

    def test_with_the_window_off_another_chat_may_repeat_it(self, limits: RiskLimits) -> None:
        off = replace(limits, duplicate_order_window_seconds=0)
        account = AccountOrders()
        a = RiskGuard(session_id="a", limits=off, account=account)
        b = RiskGuard(session_id="b", limits=off, account=account)

        assert order(a).allowed
        assert order(b).allowed

    def test_racing_chats_send_it_once(self, chats: Chats) -> None:
        guards = [chats.open(f"chat-{index}") for index in range(16)]
        start = threading.Barrier(len(guards))
        verdicts: list[Verdict] = []

        def race(guard: RiskGuard) -> None:
            start.wait(timeout=5)
            verdicts.append(order(guard))

        threads = [threading.Thread(target=race, args=(guard,)) for guard in guards]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        assert len(verdicts) == len(guards)
        assert sum(verdict.allowed for verdict in verdicts) == 1


class TestTheSharedRegistry:
    @pytest.fixture(autouse=True)
    def fresh(self) -> Iterator[None]:
        risk.clear_guards()
        yield
        risk.clear_guards()

    def test_every_chat_s_guard_shares_one_registry(self, limits: RiskLimits) -> None:
        assert order(risk.get_guard("chat-1", limits=limits)).allowed

        assert order(risk.get_guard("chat-2", limits=limits)).details["other_chat"] is True

    def test_clearing_the_guards_forgets_the_orders(self, limits: RiskLimits) -> None:
        assert order(risk.get_guard("chat-1", limits=limits)).allowed

        risk.clear_guards()

        assert order(risk.get_guard("chat-2", limits=limits)).allowed

    def test_a_guard_made_on_its_own_keeps_its_own(self, limits: RiskLimits) -> None:
        assert order(RiskGuard(session_id="a", limits=limits)).allowed

        assert order(RiskGuard(session_id="b", limits=limits)).allowed
