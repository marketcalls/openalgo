"""Sandbox margin: every reservation counts once, from the order to the position and back.

Available balance plus used margin equals the capital plus realized P&L after
every step of an order's life, and used margin equals what the resting orders,
the active GTTs and the open positions hold.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sandbox_ledger import (
    COIN,
    FUTURE,
    OPTION,
    Ledger,
    close_account,
    fill_order,
    open_account,
    rest_order,
)
from test_gthread_sandbox_support import CAPITAL, quote, release_sessions, run_in_thread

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


def test_reservations_of_the_same_amount_are_each_counted(ledger: Ledger) -> None:
    first = ledger.place("BUY", 50, 100, ltp=110)
    ledger.place("BUY", 50, 100, ltp=110)
    ledger.trade("BUY", 50, 100, symbol="ZEEL")
    ledger.assert_books(used="3000.00")

    ok, response, _ = ledger.cancel(first)
    assert ok, response
    ledger.assert_books(used="2000.00")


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


def test_a_delivery_sale_cannot_be_raised_past_the_shares_held(ledger: Ledger) -> None:
    ledger.trade("BUY", 100, 100, product="CNC")
    resting = ledger.place("SELL", 50, 110, ltp=100, product="CNC")

    ok, response, status = ledger.modify(resting, quantity=101)
    assert (ok, status) == (False, 400)
    assert "Only 100 shares available" in response["message"]
    assert ledger.order(resting)["quantity"] == 50

    ok, response, _ = ledger.modify(resting, quantity=100, price=112)
    assert ok, response
    assert ledger.order(resting)["quantity"] == 100


@pytest.mark.parametrize("quantity", [0.5, 1.5, 0, -50, "ten", None, float("nan"), float("inf")])
def test_a_modify_to_a_quantity_that_cannot_be_ordered_changes_nothing(
    ledger: Ledger, quantity: object
) -> None:
    resting = ledger.place("BUY", 50, 100, ltp=110)
    before = (ledger.order(resting), ledger.funds())

    ok, response, status = ledger.modify(resting, quantity=quantity, price=99)
    assert (ok, status) == (False, 400), response
    assert "whole number" in response["message"]
    assert (ledger.order(resting), ledger.funds()) == before


@pytest.mark.parametrize("quantity", [20, 20.0, "20"])
def test_a_modify_takes_a_whole_quantity_however_it_is_written(
    ledger: Ledger, quantity: object
) -> None:
    resting = ledger.place("BUY", 50, 100, ltp=110)
    ok, response, _ = ledger.modify(resting, quantity=quantity)
    assert ok, response
    assert ledger.order(resting)["quantity"] == 20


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


def _start_and_wait_briefly(target: Callable[[], Any]) -> threading.Thread:
    """Run a competing writer, giving it time to finish unless a lock holds it back."""

    def work() -> None:
        target()
        release_sessions()

    writer = threading.Thread(target=work, daemon=True)
    writer.start()
    writer.join(1.0)
    return writer


def test_a_fill_landing_inside_a_reconciliation_is_not_undone(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fill moves margin from order to position without moving the funds row."""
    from sandbox import fund_manager

    resting = ledger.place("BUY", 50, 100, ltp=110)
    real_read = fund_manager.read_funds_snapshot
    writers = []

    def fill_after_the_read(user_id: str) -> Any:
        snapshot = real_read(user_id)
        monkeypatch.setattr(fund_manager, "read_funds_snapshot", real_read)
        writers.append(_start_and_wait_briefly(lambda: ledger.tick(100, resting)))
        return snapshot

    monkeypatch.setattr(fund_manager, "read_funds_snapshot", fill_after_the_read)
    found, amount, message = run_in_thread(lambda: fund_manager.reconcile_margin(USER))
    writers[0].join(20)

    assert not found, f"{amount}: {message}"
    assert ledger.position() == (50, Decimal("1000.00"))
    ledger.assert_books(used="1000.00")


def test_an_order_placed_and_cancelled_inside_a_reconciliation_leaves_nothing_blocked(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The funds row reads the same before and after, though the order was counted between."""
    from sandbox import fund_manager

    real_read = fund_manager.read_funds_snapshot
    real_total = fund_manager.total_reserved_margin
    placed: list[str] = []
    writers = []

    def place_after_the_read(user_id: str) -> Any:
        snapshot = real_read(user_id)
        monkeypatch.setattr(fund_manager, "read_funds_snapshot", real_read)
        writers.append(
            _start_and_wait_briefly(lambda: placed.append(ledger.place("BUY", 50, 100, ltp=110)))
        )
        return snapshot

    def cancel_after_the_read(*args: Any) -> Decimal:
        total = real_total(*args)
        monkeypatch.setattr(fund_manager, "total_reserved_margin", real_total)
        if placed:
            assert ledger.cancel(placed[0])[0]
        return total

    monkeypatch.setattr(fund_manager, "read_funds_snapshot", place_after_the_read)
    monkeypatch.setattr(fund_manager, "total_reserved_margin", cancel_after_the_read)
    run_in_thread(lambda: fund_manager.reconcile_margin(USER))
    writers[0].join(20)

    if ledger.order(placed[0])["status"] == "open":
        assert ledger.cancel(placed[0])[0]
    ledger.assert_books(used="0.00")


def test_a_margin_that_ends_in_half_a_paisa_is_counted_alike_everywhere(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2.505 reads back as 2.50 alone, and as 2.51 once added to 10.00."""
    from sandbox.fund_manager import FundManager

    monkeypatch.setattr(FundManager, "_get_leverage", lambda *_a, **_k: 4)
    ledger.place("BUY", 1, 40, ltp=50)
    half = ledger.place("BUY", 1, 10.02, ltp=50)

    assert ledger.order(half)["reserved"] == Decimal("2.51")
    ledger.assert_books(used="12.51")


def test_a_fill_keeps_the_margin_of_a_price_finer_than_a_paisa(ledger: Ledger) -> None:
    resting = ledger.place("BUY", 1000, 100.124, ltp=110)
    ledger.assert_books(used="20024.80")

    ledger.tick(100, resting)
    assert ledger.order(resting)["status"] == "complete"
    ledger.assert_books(used="20024.80")


def test_an_order_placed_just_before_the_write_lock_is_counted(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox import fund_manager

    real_lock = fund_manager._lock_funds
    placed: list[str] = []

    def lock_after_an_order(user_id: str) -> bool:
        placed.append(run_in_thread(lambda: ledger.place("BUY", 50, 100, ltp=110)))
        return real_lock(user_id)

    monkeypatch.setattr(fund_manager, "_lock_funds", lock_after_an_order)
    found, amount, _ = run_in_thread(lambda: fund_manager.reconcile_margin(USER))

    assert placed
    assert (found, amount) == (False, 0)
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


def _start_up() -> None:
    from sandbox.position_manager import catchup_missed_settlements

    catchup_missed_settlements()


def _login() -> None:
    from sandbox.catch_up_processor import run_catch_up_tasks

    run_catch_up_tasks()


@pytest.mark.parametrize("repair", [_start_up, _login])
def test_a_repair_pass_gives_a_resting_order_its_margin_back(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, repair: Callable[[], None]
) -> None:
    """An earlier release had already handed this order's margin to the balance."""
    from sandbox import fund_manager

    resting = ledger.place("BUY", 50, 100, ltp=110)
    ledger.move_funds(used=Decimal("0.00"), available=CAPITAL)
    assert ledger.cancel(resting)[2] == 409
    warnings: list[str] = []
    monkeypatch.setattr(fund_manager.logger, "warning", warnings.append)

    for _ in range(2):
        run_in_thread(repair)
        ledger.assert_books(used="1000.00")
    named = [line for line in warnings if resting in line]
    assert len(named) == 1 and "1000.00" in named[0]

    ok, response, _ = ledger.cancel(resting)
    assert ok, response
    ledger.assert_books(used="0.00")


def test_a_repair_pass_leaves_the_missed_daily_reset_to_do(ledger: Ledger) -> None:
    """The reset goes by the time of the last trade, and a repair is not one."""
    from database.sandbox_db import SandboxFunds, db_session

    ledger.place("BUY", 50, 100, ltp=110)
    ledger.move_funds(used=Decimal("0.00"), available=CAPITAL)
    SandboxFunds.query.filter_by(user_id=USER).update(
        {
            "today_realized_pnl": Decimal("500.00"),
            "today_charges": Decimal("40.00"),
            "updated_at": datetime(2026, 1, 5, 9, 0),
        }
    )
    db_session.commit()

    run_in_thread(_start_up)
    run_in_thread(_login)

    ledger.assert_books(used="1000.00")
    funds = SandboxFunds.query.filter_by(user_id=USER).one()
    assert (funds.today_realized_pnl, funds.today_charges) == (0, 0)


@pytest.mark.parametrize("action", ["BUY", "SELL"])
def test_a_zero_reservation_from_an_earlier_release_holds_nothing(
    ledger: Ledger, action: str
) -> None:
    """Its position closed since, so the order would open one; nothing was ever reserved."""
    limit = 100 if action == "BUY" else 120
    resting = ledger.place(action, 50, limit, ltp=110)
    kept = ledger.place(action, 50, limit, ltp=110)
    for orderid in (resting, kept):
        ledger.edit_order(orderid, margin_blocked=Decimal("0.00"))
    ledger.move_funds(used=Decimal("0.00"), available=CAPITAL)

    run_in_thread(_start_up)
    ledger.assert_books(used="0.00")
    assert ledger.cancel(resting)[0]
    ledger.assert_books(used="0.00")

    ledger.tick(limit, kept)
    ledger.assert_books(used=f"{limit * 10}.00")


def test_a_firing_gtt_still_holds_its_margin(ledger: Ledger) -> None:
    from database.sandbox_db import SandboxGTT, SandboxGTTLeg, db_session
    from sandbox.gtt_manager import GTTManager
    from sandbox.resting_orders import total_reserved_margin

    order = {
        "trigger_type": "SINGLE",
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "action": "BUY",
        "product": "CNC",
        "quantity": 10,
        "pricetype": "LIMIT",
        "price": 90.0,
        "triggerprice_sl": 90.0,
    }
    ok, response, _ = run_in_thread(lambda: GTTManager(USER).place_gtt(order, last_price=110))
    assert ok, response

    db_session.remove()
    gtt = SandboxGTT.query.filter_by(user_id=USER).one()
    gtt_id = gtt.gtt_id
    SandboxGTTLeg.query.filter_by(gtt_id=gtt_id).update({"leg_status": "triggering"})
    gtt.gtt_status = "triggered"
    db_session.commit()
    db_session.remove()
    ledger.assert_books(used="900.00")

    SandboxGTTLeg.query.filter_by(gtt_id=gtt_id).update({"leg_status": "triggered"})
    db_session.commit()
    db_session.remove()
    assert run_in_thread(lambda: total_reserved_margin(USER)) == 0


def test_a_fill_frees_no_more_than_the_account_holds(ledger: Ledger) -> None:
    """The rest is already in the available balance."""
    from sandbox.fund_manager import FundManager

    ledger.move_funds(used=Decimal("400.00"), available=CAPITAL - 400)

    def settle() -> None:
        from database.sandbox_db import db_session

        assert FundManager(USER).stage_fill_margin(Decimal(1000), Decimal(0), Decimal(0))[0]
        db_session.commit()

    run_in_thread(settle)
    ledger.assert_books(used="0.00")


def test_a_fill_reads_the_position_as_it_is_now(ledger: Ledger) -> None:
    from database.sandbox_db import SandboxPositions, db_session

    ledger.trade("BUY", 10, 100, product="CNC")
    resting = rest_order(USER, "BUY", 5, Decimal(100))

    def fill_after_another() -> None:
        held = SandboxPositions.query.filter_by(user_id=USER).one()
        run_in_thread(lambda: ledger.trade("BUY", 20, 100, product="CNC"))
        assert held in db_session and held.quantity == 10
        fill_order(resting, Decimal(100))

    run_in_thread(fill_after_another)
    assert ledger.position()[0] == 35


# ---------------------------------------------------------------------------
# Delivery buys becoming holdings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("leverage", [1, 5])
def test_a_delivery_buy_filled_away_from_its_quote_settles_at_its_cost(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, leverage: int
) -> None:
    from sandbox.fund_manager import FundManager

    monkeypatch.setattr(FundManager, "_get_leverage", lambda *_a, **_k: leverage)
    market = {**quote(100), "ask": 101.0}
    ledger.place("BUY", 100, 0, ltp=100, product="CNC", price_type="MARKET", market=market)
    ledger.settle_delivery()

    paid = CAPITAL - 10100
    for _ in range(2):
        funds = ledger.funds()
        assert (funds["used"], funds["available"]) == (Decimal("0.00"), paid)
        run_in_thread(_start_up)


def test_a_delivery_buy_whose_margin_is_missing_settles_once_it_is_repaired(
    ledger: Ledger,
) -> None:
    ledger.trade("BUY", 100, 100, product="CNC")
    ledger.move_funds(used=Decimal("0.00"), available=CAPITAL)

    ledger.settle_delivery()
    assert ledger.position()[0] == 100

    run_in_thread(_start_up)
    funds = ledger.funds()
    assert (funds["used"], funds["available"]) == (Decimal("0.00"), CAPITAL - 10000)


# ---------------------------------------------------------------------------
# The order book shows whatever still holds margin
# ---------------------------------------------------------------------------


def test_an_order_resting_from_an_earlier_day_is_listed_and_cancelled_with_the_rest(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox.order_manager import OrderManager
    from services import sandbox_service

    old = datetime.now() - timedelta(days=60)
    resting = ledger.place("BUY", 100, 100, ltp=110, product="CNC")
    stop = ledger.place("BUY", 10, 121, ltp=110, price_type="SL", trigger=120, product="CNC")
    finished = ledger.trade("BUY", 10, 100, symbol="ZEEL")
    for orderid in (resting, stop, finished):
        ledger.edit_order(orderid, order_timestamp=old)

    ok, response, _ = run_in_thread(lambda: OrderManager(USER).get_orderbook())
    assert ok, response
    listed = {order["orderid"]: order for order in response["data"]["orders"]}
    assert set(listed) == {resting, stop}
    assert listed[resting]["timestamp"] == old.strftime("%Y-%m-%d %H:%M:%S")
    assert response["data"]["statistics"]["total_open_orders"] == 2

    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    ok, response, _ = run_in_thread(
        lambda: sandbox_service.sandbox_cancel_all_orders({}, "key", {})
    )
    assert ok and set(response["canceled_orders"]) == {resting, stop}
    ledger.assert_books(used="200.00")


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
