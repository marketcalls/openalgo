"""Stop-loss orders resting in the sandbox: what the API reports, and that
they can be modified and cancelled.

An SL or SL-M order whose trigger has not been touched is held in the
Stop-Loss book as "trigger pending", and the order-update stream reports it
so. The order book and order status endpoints report it as "open", as they
did before 2.0.1.6 and as Zerodha's order book does: strategies built on the
API treat "open" as the working state, and test in analyzer mode first.

The single cancel and modify paths already accepted it, but Cancel All matched
the status spelt with an underscore, which the sandbox never stores, so it
reported success and left every stop-loss order working.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from test_gthread_sandbox_support import (
    CAPITAL,
    funds_of,
    prepare_databases,
    quote,
    release_sessions,
    reset_user,
    run_in_thread,
)

USER = "sandbox_stop_loss_cancel_modify"
LTP = 2600


@pytest.fixture(autouse=True)
def fresh_account(monkeypatch):
    prepare_databases()
    reset_user(USER)
    release_sessions()
    from sandbox.execution_engine import ExecutionEngine

    # The market sits at 2600: a BUY limit at 2500 rests in the regular book
    # and a BUY stop with its trigger above 2600 waits in the Stop-Loss book.
    monkeypatch.setattr(ExecutionEngine, "_fetch_quote", lambda self, symbol, exchange: quote(LTP))
    yield
    release_sessions()


def _place(price_type, price=0.0, trigger_price=0.0):
    from sandbox.order_manager import OrderManager

    order = {
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": 10,
        "price": price,
        "trigger_price": trigger_price,
        "price_type": price_type,
        "product": "CNC",
    }
    ok, response, _ = run_in_thread(lambda: OrderManager(USER).place_order(order))
    assert ok, response
    return response["orderid"]


def _order(orderid):
    from database.sandbox_db import SandboxOrders, db_session

    db_session.remove()
    order = SandboxOrders.query.filter_by(orderid=orderid).first()
    state = {
        "status": order.order_status,
        "quantity": order.quantity,
        "price": Decimal(str(order.price or 0)),
        "trigger_price": Decimal(str(order.trigger_price or 0)),
    }
    db_session.remove()
    return state


def test_an_untriggered_stop_rests_as_trigger_pending():
    sl_m = _place("SL-M", trigger_price=2700)
    sl = _place("SL", price=2710, trigger_price=2700)
    limit = _place("LIMIT", price=2500)

    assert _order(sl_m)["status"] == "trigger pending"
    assert _order(sl)["status"] == "trigger pending"
    assert _order(limit)["status"] == "open"


def test_the_api_reports_an_untriggered_stop_as_open():
    from sandbox.order_manager import OrderManager

    sl_m = _place("SL-M", trigger_price=2700)
    sl = _place("SL", price=2710, trigger_price=2700)
    limit = _place("LIMIT", price=2500)
    release_sessions()

    ok, book, _ = OrderManager(USER).get_orderbook()
    assert ok, book
    reported = {o["orderid"]: o["order_status"] for o in book["data"]["orders"]}
    assert reported == {sl_m: "open", sl: "open", limit: "open"}
    # The statistics count what the book shows, with no separate field.
    statistics = book["data"]["statistics"]
    assert statistics["total_open_orders"] == 3
    assert "total_trigger_pending_orders" not in statistics

    for orderid in (sl_m, sl):
        ok, status, _ = OrderManager(USER).get_order_status(orderid)
        assert ok and status["data"]["order_status"] == "open"
        # Held as trigger pending all the same: the engine fills it on its trigger.
        assert _order(orderid)["status"] == "trigger pending"


def test_the_order_update_stream_still_reports_trigger_pending(monkeypatch):
    from sandbox.order_manager import OrderManager

    published = []
    monkeypatch.setattr(
        OrderManager,
        "_publish_order_update_event",
        lambda self, order, order_status, rejection_reason="": published.append(order_status),
    )
    _place("SL-M", trigger_price=2700)
    assert published == ["trigger pending"]


def test_a_trigger_pending_sl_m_order_can_be_modified():
    from sandbox.order_manager import OrderManager

    target = _place("SL-M", trigger_price=2700)
    ok, response, _ = OrderManager(USER).modify_order(
        target, {"quantity": 20, "trigger_price": 2750}
    )
    assert ok, response
    release_sessions()

    state = _order(target)
    assert state["status"] == "trigger pending"
    assert state["quantity"] == 20
    assert state["trigger_price"] == Decimal("2750")


def test_a_trigger_pending_sl_order_can_be_modified():
    from sandbox.order_manager import OrderManager

    target = _place("SL", price=2710, trigger_price=2700)
    ok, response, _ = OrderManager(USER).modify_order(
        target, {"price": 2760, "trigger_price": 2750}
    )
    assert ok, response
    release_sessions()

    state = _order(target)
    assert state["status"] == "trigger pending"
    assert state["price"] == Decimal("2760")
    assert state["trigger_price"] == Decimal("2750")


def test_cancel_all_cancels_trigger_pending_orders_too(monkeypatch):
    import services.sandbox_service as sandbox_service

    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda api_key: USER)

    sl_m = _place("SL-M", trigger_price=2700)
    sl = _place("SL", price=2710, trigger_price=2700)
    limit = _place("LIMIT", price=2500)
    release_sessions()

    ok, response, status = run_in_thread(
        lambda: sandbox_service.sandbox_cancel_all_orders({}, "test-key", {})
    )
    assert ok and status == 200, response
    assert sorted(response["canceled_orders"]) == sorted([sl_m, sl, limit])
    assert response["failed_cancellations"] == []
    release_sessions()

    for orderid in (sl_m, sl, limit):
        assert _order(orderid)["status"] == "cancelled"
    # Every margin blocked at placement came back.
    funds = funds_of(USER)
    assert funds["used"] == 0
    assert funds["available"] == CAPITAL
