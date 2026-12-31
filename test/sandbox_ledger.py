"""Shared steps for the sandbox margin and stop-loss tests. It holds no tests.

Each step runs on its own thread, so on its own database session, as a request
or an engine cycle does.
"""

from __future__ import annotations

from datetime import datetime as RealDatetime
from decimal import Decimal
from typing import Any

import pytest
from test_gthread_sandbox_support import (
    CAPITAL,
    funds_of,
    prepare_databases,
    quote,
    release_sessions,
    remove_symbols,
    reset_user,
    run_in_thread,
    seed_symbols,
)

FUTURE = "LEDGERCO28DEC27FUT"
OPTION = "LEDGERCO28DEC27100CE"
#: Order ids carry the clock, so every run issues the same ones.
NOW = RealDatetime(2026, 10, 12, 14, 0)
COIN = "LEDGERCOINUSDFUT"

DERIVATIVES: list[dict[str, Any]] = [
    {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": "LEDGERCO",
        "exchange": exchange,
        "brexchange": exchange,
        "token": token,
        "lotsize": 1,
        "instrumenttype": kind,
        "tick_size": 0.05,
        "contract_value": 1.0,
        "expiry": "28-DEC-27",
    }
    for symbol, exchange, token, kind in (
        (FUTURE, "NFO", "9990001", "FUT"),
        (OPTION, "NFO", "9990002", "CE"),
        (COIN, "CRYPTO", "9990003", "FUT"),
    )
]


def open_account(monkeypatch: pytest.MonkeyPatch, user: str) -> None:
    """A fresh account at two in the afternoon, when intraday orders are taken."""
    from database.sandbox_db import SandboxStopTrigger, SandboxTrades, db_session
    from sandbox import order_manager

    class MarketHoursDatetime(RealDatetime):
        @classmethod
        def now(cls, tz: Any = None) -> RealDatetime:  # type: ignore[override]  # fixed clock
            return tz.localize(NOW) if tz else NOW

    prepare_databases()
    seed_symbols(DERIVATIVES)
    for left_over in (SandboxTrades, SandboxStopTrigger):
        left_over.query.filter(left_over.orderid.startswith(f"{NOW:%y%m%d}")).delete()
    db_session.commit()
    reset_user(user)
    release_sessions()
    monkeypatch.setattr(order_manager, "datetime", MarketHoursDatetime)


def close_account() -> None:
    release_sessions()
    remove_symbols(DERIVATIVES)


def rest_order(user: str, action: str, quantity: int, price: Decimal, **columns: Any) -> str:
    """Write a resting order straight to the book and return its id."""
    from uuid import uuid4

    from database.sandbox_db import SandboxOrders, db_session

    orderid = f"REST-{uuid4().hex[:12]}"
    values = {
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "product": "CNC",
        "pending_quantity": quantity,
        "price": price,
        "price_type": "LIMIT",
        "order_status": "open",
        "margin_blocked": None,
        **columns,
    }
    db_session.add(
        SandboxOrders(orderid=orderid, user_id=user, action=action, quantity=quantity, **values)
    )
    db_session.commit()
    return orderid


def fill_order(orderid: str, price: Decimal) -> None:
    """Fill a resting order at ``price``, through the engine's one fill path."""
    from database.sandbox_db import SandboxOrders, db_session
    from sandbox.execution_engine import ExecutionEngine

    order = SandboxOrders.query.filter_by(orderid=orderid).one()
    ExecutionEngine()._execute_order(order, price)
    db_session.refresh(order)
    assert order.order_status == "complete", order.rejection_reason


class Ledger:
    """One sandbox account, driven through the order manager and the engine."""

    def __init__(self, user: str) -> None:
        self.user = user

    def place(
        self,
        action: str,
        quantity: int,
        price: float,
        *,
        ltp: float,
        symbol: str = "RELIANCE",
        exchange: str = "NSE",
        product: str = "MIS",
        price_type: str = "LIMIT",
        trigger: float = 0,
        market: dict[str, float] | None = None,
    ) -> str:
        """Place an order with the market at ``ltp`` and return its id."""
        from sandbox.order_manager import OrderManager

        order = {
            "symbol": symbol,
            "exchange": exchange,
            "action": action,
            "quantity": quantity,
            "price": price,
            "trigger_price": trigger,
            "price_type": price_type,
            "product": product,
        }
        ok, response, _ = run_in_thread(
            lambda: OrderManager(self.user).place_order(
                order, prefetched_quote=market or quote(ltp)
            )
        )
        assert ok, response
        return str(response["orderid"])

    def trade(self, action: str, quantity: int, price: float, **where: Any) -> str:
        """Place a limit order the market already meets, so it fills at ``price``."""
        orderid = self.place(action, quantity, price, ltp=price, **where)
        assert self.order(orderid)["status"] == "complete"
        return orderid

    def tick(self, ltp: float, *orderids: str) -> None:
        """Show the engine a price for each of these orders."""
        from database.sandbox_db import SandboxOrders
        from sandbox.execution_engine import ExecutionEngine

        def process() -> None:
            for orderid in orderids:
                order = SandboxOrders.query.filter_by(orderid=orderid).one()
                ExecutionEngine()._process_order(order, quote(ltp))

        run_in_thread(process)

    def cancel(self, orderid: str) -> tuple[bool, dict[str, Any], int]:
        from sandbox.order_manager import OrderManager

        return run_in_thread(lambda: OrderManager(self.user).cancel_order(orderid))

    def modify(self, orderid: str, **changes: Any) -> tuple[bool, dict[str, Any], int]:
        from sandbox.order_manager import OrderManager

        return run_in_thread(lambda: OrderManager(self.user).modify_order(orderid, changes))

    def order(self, orderid: str) -> dict[str, Any]:
        from database.sandbox_db import SandboxOrders, SandboxTrades, db_session

        db_session.remove()
        row = SandboxOrders.query.filter_by(orderid=orderid).one()
        trades = SandboxTrades.query.filter_by(orderid=orderid).all()
        state = {
            "status": row.order_status,
            "quantity": row.quantity,
            "filled": row.filled_quantity,
            "price": row.price,
            "trigger": row.trigger_price,
            "reserved": row.margin_blocked or Decimal("0"),
            "fills": [trade.price for trade in trades],
        }
        db_session.remove()
        return state

    def edit_order(self, orderid: str, **columns: Any) -> None:
        """Write a row as an earlier release would have left it."""
        from database.sandbox_db import SandboxOrders, db_session

        db_session.remove()
        values = {"update_timestamp": SandboxOrders.update_timestamp, **columns}
        SandboxOrders.query.filter_by(orderid=orderid).update(values, synchronize_session=False)
        db_session.commit()
        db_session.remove()

    def exit(self, price: float, *, product: str = "MIS") -> None:
        """Close the RELIANCE position at the market, as a square-off does."""
        from sandbox.execution_engine import ExecutionEngine
        from sandbox.position_manager import PositionManager

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ExecutionEngine, "_fetch_quote", lambda *_: quote(price))
            ok, response, _ = run_in_thread(
                lambda: PositionManager(self.user).close_position("RELIANCE", "NSE", product)
            )
        assert ok, response

    def settle_delivery(self) -> None:
        """Move yesterday's delivery position into holdings."""
        from database.sandbox_db import SandboxPositions, db_session
        from sandbox.holdings_manager import HoldingsManager

        db_session.remove()
        SandboxPositions.query.filter_by(user_id=self.user, product="CNC").update(
            {"created_at": RealDatetime(2026, 1, 1)}
        )
        db_session.commit()
        db_session.remove()
        run_in_thread(lambda: HoldingsManager(self.user).process_t1_settlement())

    def position(self, symbol: str = "RELIANCE") -> tuple[int, Decimal]:
        """Signed quantity and the margin the position holds."""
        from database.sandbox_db import SandboxPositions, db_session

        db_session.remove()
        row = SandboxPositions.query.filter_by(user_id=self.user, symbol=symbol).one()
        held = (row.quantity, row.margin_blocked)
        db_session.remove()
        return held

    def funds(self) -> dict[str, Decimal]:
        return funds_of(self.user)

    def move_funds(self, *, used: Decimal, available: Decimal) -> None:
        """Set the split of the balance, as an earlier release would have left it."""
        from database.sandbox_db import SandboxFunds, db_session

        db_session.remove()
        SandboxFunds.query.filter_by(user_id=self.user).update(
            {"used_margin": used, "available_balance": available}
        )
        db_session.commit()
        db_session.remove()

    def assert_books(self, *, used: str, realized: str = "0") -> None:
        """Used margin is exactly this, and no money appeared or went missing."""
        from sandbox.fund_manager import reconcile_margin

        funds = self.funds()
        assert funds["used"] == Decimal(used)
        assert funds["realized"] == Decimal(realized)
        assert funds["available"] + funds["used"] == CAPITAL + Decimal(realized)
        found, amount, message = run_in_thread(lambda: reconcile_margin(self.user, auto_fix=False))
        assert not found, f"{amount}: {message}"
