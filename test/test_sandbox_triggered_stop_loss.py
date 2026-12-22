"""A stop loss limit order whose trigger was touched is a limit order from then on."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import Ledger, close_account, open_account
from test_gthread_sandbox_support import quote

USER = "sandbox_triggered_stop_loss"


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    open_account(monkeypatch, USER)
    yield Ledger(USER)
    close_account()


#: action, trigger, limit, market before the trigger, gap past the limit, price back
#: on the untriggered side of the trigger.
SIDES = [("BUY", 100, 101, 95, 102, 99), ("SELL", 100, 99, 105, 98, 101)]


@pytest.mark.parametrize(("action", "trigger", "limit", "before", "gap", "back"), SIDES)
def test_a_triggered_stop_fills_at_its_limit_after_the_price_comes_back(
    ledger: Ledger,
    action: str,
    trigger: float,
    limit: float,
    before: float,
    gap: float,
    back: float,
) -> None:
    stop = ledger.place(action, 10, limit, ltp=before, price_type="SL", trigger=trigger)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(gap, stop)
    assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == ("open", [])

    ledger.tick(back, stop)
    assert ledger.order(stop)["status"] == "complete"
    assert ledger.order(stop)["fills"] == [Decimal(limit)]


@pytest.mark.parametrize(("action", "trigger", "limit", "before", "gap", "back"), SIDES)
def test_a_stop_placed_past_its_trigger_fills_after_the_price_comes_back(
    ledger: Ledger,
    action: str,
    trigger: float,
    limit: float,
    before: float,
    gap: float,
    back: float,
) -> None:
    stop = ledger.place(action, 10, limit, ltp=gap, price_type="SL", trigger=trigger)
    assert ledger.order(stop)["status"] == "open"

    ledger.tick(back, stop)
    assert ledger.order(stop)["fills"] == [Decimal(limit)]


def _resting_past_trigger(ledger: Ledger) -> str:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.tick(102, stop)
    assert ledger.order(stop)["status"] == "open"
    return stop


def test_an_untouched_stop_does_not_fill_at_its_limit(ledger: Ledger) -> None:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.tick(96, stop)
    assert (ledger.order(stop)["status"], ledger.order(stop)["fills"]) == ("trigger pending", [])


def test_a_triggered_stop_takes_a_new_price_and_fills_there(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    ok, response, _ = ledger.modify(stop, price=98, trigger_price=100.0012, quantity=20)
    assert ok, response

    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(97, stop)
    assert ledger.order(stop)["fills"] == [Decimal("98")]


def test_a_triggered_stop_refuses_a_new_trigger(ledger: Ledger) -> None:
    stop = _resting_past_trigger(ledger)
    ok, response, status = ledger.modify(stop, trigger_price=105)
    assert (ok, status) == (False, 400)
    assert "already triggered" in response["message"]
    assert ledger.order(stop)["trigger"] == Decimal("100")


def test_a_trigger_moved_while_it_was_being_checked_is_not_recorded_as_touched(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox import execution_engine

    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    real_update = execution_engine.update

    def modify_first(*args: Any) -> Any:
        monkeypatch.setattr(execution_engine, "update", real_update)
        ok, response, _ = ledger.modify(stop, trigger_price=110, price=111)
        assert ok, response
        return real_update(*args)

    monkeypatch.setattr(execution_engine, "update", modify_first)
    ledger.tick(102, stop)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == []


def test_a_stale_quote_does_not_trigger_a_stop_at_placement(ledger: Ledger) -> None:
    stale = {**quote(102), "high": 97.0, "low": 94.0}
    stop = ledger.place("BUY", 10, 101, ltp=102, price_type="SL", trigger=100, market=stale)
    assert ledger.order(stop)["status"] == "trigger pending"

    ledger.tick(96, stop)
    assert ledger.order(stop)["fills"] == []


def test_a_stop_market_order_still_fills_at_the_market_when_touched(ledger: Ledger) -> None:
    stop = ledger.place("SELL", 10, 0, ltp=105, price_type="SL-M", trigger=100)
    ledger.tick(101, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(98, stop)
    assert ledger.order(stop)["fills"] == [Decimal("98")]


def test_an_open_stop_market_order_from_an_earlier_release_keeps_its_trigger(
    ledger: Ledger,
) -> None:
    stop = ledger.place("SELL", 10, 0, ltp=105, price_type="SL-M", trigger=100)
    ledger.edit_order(stop, order_status="open")
    ledger.tick(101, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("99")]


#: What the column's own default stores: UTC, five and a half hours before the
#: IST order_timestamp of an order placed at two in the afternoon.
BEFORE_TRIGGERS_WERE_RECORDED = datetime(2026, 10, 12, 8, 30)


@pytest.mark.parametrize("modified", [False, True])
def test_an_open_stop_from_an_earlier_release_still_waits_for_its_trigger(
    ledger: Ledger, modified: bool
) -> None:
    stop = ledger.place("BUY", 10, 101, ltp=95, price_type="SL", trigger=100)
    ledger.edit_order(stop, order_status="open", update_timestamp=BEFORE_TRIGGERS_WERE_RECORDED)
    if modified:
        assert ledger.modify(stop, quantity=20)[0]

    ledger.tick(96, stop)
    assert ledger.order(stop)["fills"] == []
    ledger.tick(102, stop)
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("101")]


def test_a_stop_triggered_under_an_earlier_release_fills_after_the_upgrade(ledger: Ledger) -> None:
    """2.0.4.4 stamped the trigger in IST, and then never filled the order."""
    stop = _resting_past_trigger(ledger)
    ledger.tick(99, stop)
    assert ledger.order(stop)["fills"] == [Decimal("101")]
