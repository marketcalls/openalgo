"""Sandbox margin: every reservation counts once, from the order to the position and back.

Available balance plus used margin equals the capital plus realized P&L after
every step of an order's life, and used margin equals what the resting orders,
the active GTTs and the open positions hold.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import COIN, FUTURE, OPTION, Ledger, close_account, open_account
from test_gthread_sandbox_support import CAPITAL, run_in_thread

USER = "sandbox_margin_ledger"


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    open_account(monkeypatch, USER)
    yield Ledger(USER)
    close_account()


# ---------------------------------------------------------------------------
# Reconciliation counts every reservation once
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price_type", "trigger", "reserved"), [("LIMIT", 0, "1000.00"), ("SL", 101, "1010.00")]
)
def test_a_fill_elsewhere_leaves_a_resting_order_its_margin(
    ledger: Ledger, price_type: str, trigger: float, reserved: str
) -> None:
    ltp = 100 if price_type == "SL" else 110
    price = 102 if price_type == "SL" else 100
    resting = ledger.place("BUY", 50, price, ltp=ltp, price_type=price_type, trigger=trigger)
    ledger.assert_books(used=reserved)

    ledger.trade("BUY", 10, 100, symbol="ZEEL")
    ledger.assert_books(used=str(Decimal(reserved) + 200))

    ok, response, status = ledger.cancel(resting)
    assert (ok, status) == (True, 200), response
    ledger.assert_books(used="200.00")


def test_orders_gtts_and_positions_are_counted_together(ledger: Ledger) -> None:
    from sandbox.gtt_manager import GTTManager

    ledger.place("BUY", 50, 100, ltp=110)
    ok, response, _ = run_in_thread(
        lambda: GTTManager(USER).place_gtt(
            {
                "trigger_type": "SINGLE",
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "action": "BUY",
                "product": "CNC",
                "quantity": 10,
                "pricetype": "LIMIT",
                "price": 90.0,
                "triggerprice_sl": 90.0,
            },
            last_price=110,
        )
    )
    assert ok, response
    ledger.trade("BUY", 10, 100, symbol="ZEEL")
    ledger.assert_books(used="2100.00")


def test_a_real_leak_is_still_released_beside_a_resting_order(ledger: Ledger) -> None:
    from sandbox.fund_manager import FundManager, reconcile_margin

    ledger.place("BUY", 50, 100, ltp=110)
    run_in_thread(lambda: FundManager(USER).block_margin(Decimal("777.00"), "leaked"))

    found, amount, _ = run_in_thread(lambda: reconcile_margin(USER))
    assert found and amount == Decimal("777.00")
    ledger.assert_books(used="1000.00")


# ---------------------------------------------------------------------------
# Reversals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("opening", "closing"), [("BUY", "SELL"), ("SELL", "BUY")])
@pytest.mark.parametrize(
    ("symbol", "exchange", "product", "margin"),
    [
        ("RELIANCE", "NSE", "MIS", "1000.00"),
        (FUTURE, "NFO", "NRML", "500.00"),
        (FUTURE, "NFO", "MIS", "500.00"),
        (OPTION, "NFO", "NRML", "5000.00"),
        (OPTION, "NFO", "MIS", "5000.00"),
    ],
)
def test_a_reversal_holds_the_margin_of_the_quantity_it_opens(
    ledger: Ledger,
    opening: str,
    closing: str,
    symbol: str,
    exchange: str,
    product: str,
    margin: str,
) -> None:
    where = {"symbol": symbol, "exchange": exchange, "product": product}
    ledger.trade(opening, 100, 100, **where)
    ledger.trade(closing, 150, 100, **where)

    assert ledger.position(symbol) == (50 if closing == "BUY" else -50, Decimal(margin))
    ledger.assert_books(used=margin)


def test_a_partial_close_frees_the_closed_share(ledger: Ledger) -> None:
    ledger.trade("BUY", 100, 100)
    ledger.trade("SELL", 40, 110)
    assert ledger.position() == (60, Decimal("1200.00"))
    ledger.assert_books(used="1200.00", realized="400.00")


# ---------------------------------------------------------------------------
# The position changes while an order rests
# ---------------------------------------------------------------------------


def test_an_exit_whose_position_went_away_takes_the_margin_it_now_needs(ledger: Ledger) -> None:
    ledger.trade("BUY", 100, 100)
    resting = ledger.place("SELL", 150, 110, ltp=100)
    ledger.assert_books(used="3100.00")

    ledger.trade("SELL", 100, 100)
    ledger.assert_books(used="1100.00")
    ledger.tick(110, resting)

    assert ledger.position() == (-150, Decimal("3300.00"))
    ledger.assert_books(used="3300.00")


def test_an_exit_whose_position_grew_gives_its_margin_back(ledger: Ledger) -> None:
    ledger.trade("BUY", 100, 100)
    resting = ledger.place("SELL", 150, 110, ltp=100)
    ledger.trade("BUY", 50, 100)
    ledger.tick(110, resting)

    assert ledger.position() == (0, Decimal("0.00"))
    ledger.assert_books(used="0.00", realized="1500.00")


def test_two_exits_resting_against_one_position_open_only_the_second(ledger: Ledger) -> None:
    ledger.trade("BUY", 100, 100)
    first = ledger.place("SELL", 100, 110, ltp=100)
    second = ledger.place("SELL", 100, 110, ltp=100)
    ledger.assert_books(used="2000.00")

    ledger.tick(110, first)
    ledger.assert_books(used="0.00", realized="1000.00")
    ledger.tick(110, second)

    assert ledger.position() == (-100, Decimal("2200.00"))
    ledger.assert_books(used="2200.00", realized="1000.00")


# ---------------------------------------------------------------------------
# Modify, cancel and reject
# ---------------------------------------------------------------------------


def test_a_modified_order_reserves_what_it_now_needs(ledger: Ledger) -> None:
    resting = ledger.place("BUY", 50, 100, ltp=110)
    for changes, used in (
        ({"quantity": 100}, "2000.00"),
        ({"price": 90}, "1800.00"),
        ({"quantity": 10, "price": 100}, "200.00"),
    ):
        ok, response, _ = ledger.modify(resting, **changes)
        assert ok, response
        ledger.assert_books(used=used)

    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_a_change_the_balance_cannot_cover_is_refused_whole(ledger: Ledger) -> None:
    resting = ledger.place("BUY", 50, 100, ltp=110)
    ok, response, status = ledger.modify(resting, quantity=10_000_000)

    assert (ok, status) == (False, 400)
    assert "Insufficient funds" in response["message"]
    assert response["message"].endswith("The order is unchanged.")
    assert ledger.order(resting)["quantity"] == 50
    ledger.assert_books(used="1000.00")


def test_a_cancel_releases_what_a_modify_just_before_it_reserved(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The modify lands after the cancel read the order and before it claims it."""
    from sandbox import order_manager

    resting = ledger.place("BUY", 50, 100, ltp=110)
    real_update = order_manager.update

    def modify_first(*args: Any) -> Any:
        monkeypatch.setattr(order_manager, "update", real_update)
        ok, response, _ = ledger.modify(resting, quantity=100)
        assert ok, response
        return real_update(*args)

    monkeypatch.setattr(order_manager, "update", modify_first)
    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_a_reservation_below_one_paisa_can_be_cancelled(ledger: Ledger) -> None:
    resting = ledger.place("BUY", 1, 0.03, ltp=1, symbol=COIN, exchange="CRYPTO", product="NRML")
    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_a_reservation_is_a_whole_number_of_paisa(ledger: Ledger) -> None:
    resting = ledger.place("BUY", 1, 100.07, ltp=110)
    ledger.assert_books(used="20.01")
    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_a_rejected_fill_gives_its_margin_back(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox.execution_engine import ExecutionEngine

    def fail(*_: Any) -> None:
        raise RuntimeError("no position for you")

    resting = ledger.place("BUY", 50, 100, ltp=110)
    monkeypatch.setattr(ExecutionEngine, "_stage_position", fail)
    ledger.tick(100, resting)

    assert (ledger.order(resting)["status"], ledger.order(resting)["fills"]) == ("rejected", [])
    ledger.assert_books(used="0.00")


def test_a_rejection_releases_what_a_modify_just_before_it_reserved(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The modify lands after the fill rolled back and before the rejection claims the order."""
    from sandbox import execution_engine
    from sandbox.execution_engine import ExecutionEngine

    rejected = ledger.place("BUY", 50, 100, ltp=110)
    other = ledger.place("BUY", 25, 100, ltp=110)
    real_update = execution_engine.update

    def modify_first(*args: Any) -> Any:
        monkeypatch.setattr(execution_engine, "update", real_update)
        ok, response, _ = ledger.modify(rejected, quantity=25)
        assert ok, response
        return real_update(*args)

    def fail(*_: Any) -> None:
        monkeypatch.setattr(execution_engine, "update", modify_first)
        raise RuntimeError("no position for you")

    monkeypatch.setattr(ExecutionEngine, "_stage_position", fail)
    ledger.tick(100, rejected)

    assert ledger.order(rejected)["status"] == "rejected"
    ledger.assert_books(used="500.00")
    ok, response, _ = ledger.cancel(other)
    assert ok, response


# ---------------------------------------------------------------------------
# Reconciliation against other writers, resets and upgrades
# ---------------------------------------------------------------------------


def test_a_fill_landing_inside_a_reconciliation_is_not_undone(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fill moves margin from order to position without moving the funds row."""
    from sandbox import fund_manager

    resting = ledger.place("BUY", 50, 100, ltp=110)
    real_read = fund_manager.read_funds_snapshot

    def fill_after_the_read(user_id: str) -> Any:
        snapshot = real_read(user_id)
        monkeypatch.setattr(fund_manager, "read_funds_snapshot", real_read)
        ledger.tick(100, resting)
        return snapshot

    monkeypatch.setattr(fund_manager, "read_funds_snapshot", fill_after_the_read)
    found, amount, message = run_in_thread(lambda: fund_manager.reconcile_margin(USER))

    assert not found, f"{amount}: {message}"
    assert ledger.position() == (50, Decimal("1000.00"))
    ledger.assert_books(used="1000.00")


def test_a_fill_is_never_visible_with_its_margin_on_neither_side(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database.sandbox_db import db_session
    from sandbox import execution_engine

    resting = ledger.place("BUY", 50, 100, ltp=110)
    seen = []
    real_commit = db_session.commit

    def commit_and_look() -> None:
        real_commit()
        seen.append(run_in_thread(lambda: execution_engine.validate_margin_consistency(USER)))

    monkeypatch.setattr(execution_engine.db_session, "commit", commit_and_look, raising=False)
    ledger.tick(100, resting)

    assert seen and all(consistent for consistent, _ in seen), seen


def test_the_start_up_pass_gives_a_resting_order_its_margin_back(ledger: Ledger) -> None:
    """An earlier release had already handed this order's margin to the balance."""
    from sandbox.position_manager import catchup_missed_settlements

    resting = ledger.place("BUY", 50, 100, ltp=110)
    ledger.move_funds(used=Decimal("0.00"), available=CAPITAL)
    assert ledger.cancel(resting)[2] == 409

    for _ in range(2):
        run_in_thread(catchup_missed_settlements)
        ledger.assert_books(used="1000.00")

    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_an_order_still_resting_after_a_reset_keeps_its_margin(ledger: Ledger) -> None:
    from sandbox.fund_manager import FundManager

    resting = ledger.place("BUY", 50, 100, ltp=110)
    ledger.trade("BUY", 10, 100, symbol="ZEEL")

    def reset() -> None:
        from database.sandbox_db import SandboxFunds

        funds = SandboxFunds.query.filter_by(user_id=USER).one()
        FundManager(USER)._reset_funds(funds)

    run_in_thread(reset)
    ledger.assert_books(used="1000.00")
    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


# ---------------------------------------------------------------------------
# One account through everything
# ---------------------------------------------------------------------------


def test_the_books_balance_through_a_whole_day(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger.assert_books(used="0.00")

    entry = ledger.place("BUY", 100, 100, ltp=110)
    ledger.assert_books(used="2000.00")
    stop = ledger.place("BUY", 50, 131, ltp=110, price_type="SL", trigger=130)
    ledger.assert_books(used="3300.00")

    ledger.tick(100, entry)
    ledger.assert_books(used="3300.00")
    assert ledger.modify(stop, trigger_price=120, price=121)[0]
    ledger.assert_books(used="3200.00")

    ledger.trade("SELL", 150, 110)
    ledger.assert_books(used="2300.00", realized="1000.00")

    ledger.tick(125, stop)
    assert ledger.order(stop)["status"] == "open"
    ledger.assert_books(used="2300.00", realized="1000.00")
    ledger.tick(118, stop)
    assert ledger.order(stop)["fills"] == [Decimal("121")]
    assert ledger.position() == (0, Decimal("0.00"))
    ledger.assert_books(used="0.00", realized="450.00")

    unwanted = ledger.place("SELL", 10, 200, ltp=110)
    ledger.assert_books(used="400.00", realized="450.00")
    assert ledger.cancel(unwanted)[0]
    ledger.assert_books(used="0.00", realized="450.00")

    ledger.trade("BUY", 100, 100)
    ledger.exit(99)
    ledger.assert_books(used="0.00", realized="350.00")

    ledger.trade("BUY", 10, 100, product="CNC")
    ledger.assert_books(used="1000.00", realized="350.00")
    ledger.settle_delivery()
    funds = ledger.funds()
    assert funds["used"] == 0
    assert funds["available"] == CAPITAL + Decimal("350.00") - Decimal("1000.00")
