"""Fractions of a coin in the sandbox: exact sums, and nothing on the way that cuts them."""

from __future__ import annotations

import csv
import inspect
import io
import json
import random
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sandbox_ledger import COIN, FUTURE, Ledger, close_account, open_account
from test_gthread_sandbox_support import quote, remove_symbols, run_in_thread, seed_symbols

USER = "sandbox_fractions"
HUNDREDTHS = "LEDGERCENTUSDFUT"
THOUSANDTHS = "LEDGERMILLIUSDFUT"
LOTS = {HUNDREDTHS: Decimal("0.01"), THOUSANDTHS: Decimal("0.001"), COIN: Decimal(1)}
FRACTIONAL: list[dict[str, Any]] = [
    {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": "LEDGERCO",
        "exchange": "CRYPTO",
        "brexchange": "CRYPTO",
        "token": token,
        "lotsize": float(LOTS[symbol]),
        "instrumenttype": "FUT",
        "tick_size": 0.0001,
        "contract_value": 1.0,
        "expiry": "28-DEC-27",
    }
    for symbol, token in ((HUNDREDTHS, "9990011"), (THOUSANDTHS, "9990012"))
]


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    from sandbox.execution_engine import ExecutionEngine

    open_account(monkeypatch, USER)
    seed_symbols(FRACTIONAL)
    monkeypatch.setattr(ExecutionEngine, "_fetch_quote", lambda *_: quote(100))
    yield Ledger(USER)
    close_account()
    remove_symbols(FRACTIONAL)


def _trade(ledger: Ledger, action: str, quantity: Any, price: float = 100, **where: Any) -> str:
    more = {"symbol": HUNDREDTHS, "exchange": "CRYPTO", "product": "NRML", **where}
    return ledger.trade(action, quantity, price, **more)


def _order(quantity: Any, **changes: Any) -> dict[str, Any]:
    return {
        "symbol": HUNDREDTHS,
        "exchange": "CRYPTO",
        "action": "BUY",
        "quantity": quantity,
        "price_type": "MARKET",
        "product": "NRML",
        **changes,
    }


def _place(**order: Any) -> tuple[bool, dict[str, Any], int]:
    from sandbox.order_manager import OrderManager

    return run_in_thread(
        lambda: OrderManager(USER).place_order(_order(**order), prefetched_quote=quote(100))
    )


# ---------------------------------------------------------------------------
# What an order may ask for
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "quantity"),
    [
        (HUNDREDTHS, 0.01),
        (HUNDREDTHS, 1),
        (HUNDREDTHS, 3),
        (HUNDREDTHS, "0.57"),
        (HUNDREDTHS, 1.15),
        (THOUSANDTHS, 1),
        (THOUSANDTHS, 0.007),
        (COIN, 5),
        (COIN, "5.0"),
    ],
)
def test_a_multiple_of_the_lot_is_ordered_as_given(
    ledger: Ledger, symbol: str, quantity: Any
) -> None:
    ok, response, _ = _place(symbol=symbol, quantity=quantity)
    assert ok, response
    order = ledger.order(response["orderid"])
    assert order["quantity"] == order["filled"] == Decimal(str(quantity))
    assert ledger.position(symbol)[0] == Decimal(str(quantity))


@pytest.mark.parametrize(
    ("symbol", "quantity", "reason"),
    [
        (HUNDREDTHS, 0.015, "Quantity must be in multiples of lot size 0.01"),
        (THOUSANDTHS, 0.0005, "Quantity must be in multiples of lot size 0.001"),
        (COIN, 0.5, "Quantity must be in multiples of lot size 1"),
        (HUNDREDTHS, 0, "Missing required field: quantity"),
        (HUNDREDTHS, -0.01, "Quantity must be positive"),
        (HUNDREDTHS, "nan", "Quantity must be a number above zero with at most 15 digits"),
        (HUNDREDTHS, "some", "Quantity must be a number above zero with at most 15 digits"),
        (HUNDREDTHS, None, "Missing required field: quantity"),
    ],
)
def test_any_other_quantity_is_refused(
    ledger: Ledger, symbol: str, quantity: Any, reason: str
) -> None:
    ok, response, status = _place(symbol=symbol, quantity=quantity)
    assert (ok, status) == (False, 400)
    assert reason in response["message"]
    assert ledger.funds()["used"] == 0


NO_QUANTITY = [
    "nan",
    float("nan"),
    "inf",
    float("inf"),
    "-inf",
    "1e30",
    1e30,
    10**15,
    "1e999999999",
    "0.1234567890123456",
]


@pytest.mark.parametrize("quantity", NO_QUANTITY)
@pytest.mark.parametrize(("symbol", "exchange"), [(HUNDREDTHS, "CRYPTO"), (FUTURE, "NFO")])
def test_what_is_no_quantity_is_refused_in_plain_words_by_every_order(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, symbol: str, exchange: str, quantity: Any
) -> None:
    import restx_api  # noqa: F401  # first, because the services and it import each other
    from services import place_order_service, place_smart_order_service, sandbox_service

    announced: list[Any] = []
    for service in (place_order_service, place_smart_order_service):
        monkeypatch.setattr(service, "get_analyze_mode", lambda: True)
        monkeypatch.setattr(service.bus, "publish", announced.append)
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    where = {"symbol": symbol, "exchange": exchange}
    resting = ledger.place("BUY", 2, 90, ltp=100, product="NRML", **where)
    before = (ledger.order(resting), ledger.funds())
    order = {**_order(quantity, **where), "apikey": "key", "strategy": "test"}
    smart = {**order, "position_size": 1}
    target = {**smart, "quantity": 1, "position_size": quantity}

    refusals = run_in_thread(
        lambda: [
            place_order_service.place_order_with_auth(order, "", "", order),
            place_smart_order_service.place_smart_order_with_auth(smart, "", "", smart),
            place_smart_order_service.place_smart_order_with_auth(target, "", "", target),
            _gtt_manager().place_gtt(_gtt(quantity, **where), 100),
        ]
    )
    for ok, response, status in [*refusals, ledger.modify(resting, quantity=quantity)]:
        assert (ok, status) == (False, 400), response
        assert "at most 15 digits" in response["message"]
    assert (ledger.order(resting), ledger.funds()) == before


@pytest.mark.parametrize("lots", [3, 35, 57, 1131])
def test_lots_multiplied_out_by_a_chart_are_the_lots_it_meant(ledger: Ledger, lots: int) -> None:
    ok, response, _ = _place(quantity=lots * 0.01)
    assert ok, response
    assert ledger.position(HUNDREDTHS)[0] == lots * Decimal("0.01")


def test_the_reported_order_goes_through_the_api_and_is_announced(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from restx_api.schemas import OrderSchema
    from services import place_order_service, sandbox_service

    seen: list[Any] = []
    monkeypatch.setattr(place_order_service.bus, "publish", seen.append)
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    sent = {
        "apikey": "key",
        "strategy": "test",
        "symbol": HUNDREDTHS,
        "exchange": "CRYPTO",
        "action": "BUY",
        "quantity": 0.01,
        "pricetype": "MARKET",
        "product": "NRML",
    }
    ok, response, status = run_in_thread(
        lambda: place_order_service.place_order_with_auth(
            OrderSchema().load(sent), "", "", sent, prefetched_quote=quote(100)
        )
    )
    assert (ok, status) == (True, 200), response
    assert ledger.position(HUNDREDTHS)[0] == Decimal("0.01")
    placed = [event for event in seen if getattr(event, "topic", "") == "order.placed"]
    assert [event.quantity for event in placed] == [0.01]


def test_a_smart_order_for_a_fraction_is_announced_with_it(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from restx_api.schemas import SmartOrderSchema
    from services import place_smart_order_service, sandbox_service

    seen: list[Any] = []
    monkeypatch.setattr(place_smart_order_service.bus, "publish", seen.append)
    monkeypatch.setattr(place_smart_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    sent = {
        "apikey": "key",
        "strategy": "test",
        "symbol": HUNDREDTHS,
        "exchange": "CRYPTO",
        "action": "BUY",
        "quantity": 0.25,
        "position_size": 0.5,
        "pricetype": "MARKET",
        "product": "NRML",
    }
    ok, response, _ = run_in_thread(
        lambda: place_smart_order_service.place_smart_order_with_auth(
            SmartOrderSchema().load(sent), "", "", sent
        )
    )
    assert ok, response
    assert ledger.position(HUNDREDTHS)[0] == Decimal("0.5")
    placed = [event for event in seen if getattr(event, "api_type", "") == "placesmartorder"]
    assert [event.quantity for event in placed] == [0.25]


def test_an_indian_order_is_read_as_before(ledger: Ledger) -> None:
    order = ledger.place("BUY", 10, 100, ltp=101)
    quantity = ledger.order(order)["quantity"]
    assert (type(quantity), quantity) == (int, 10)
    ok, response, _ = ledger.modify(order, quantity=10.5)
    assert not ok
    assert "whole number above zero" in response["message"]
    ok, response, _ = _place(symbol=FUTURE, exchange="NFO", quantity=0.5)
    assert (ok, response["message"]) == (False, "Quantity must be positive")


@pytest.mark.parametrize("quantity", [0.015, 0, -1, "nan", "some"])
def test_a_modify_to_such_a_quantity_is_refused_and_changes_nothing(
    ledger: Ledger, quantity: Any
) -> None:
    resting = ledger.place(
        "BUY", 0.05, 90, ltp=100, symbol=HUNDREDTHS, exchange="CRYPTO", product="NRML"
    )
    before = (ledger.order(resting), ledger.funds())
    assert not ledger.modify(resting, quantity=quantity)[0]
    assert (ledger.order(resting), ledger.funds()) == before


def test_a_database_that_rounds_refuses_a_fraction(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database import sandbox_types

    whole = ledger.place(
        "BUY", 2, 90, ltp=100, symbol=HUNDREDTHS, exchange="CRYPTO", product="NRML"
    )
    monkeypatch.setattr(sandbox_types, "keeps_full_numbers", lambda: False)
    for ok, response, status in (
        _place(quantity=0.5),
        ledger.modify(whole, quantity=0.5),
        run_in_thread(lambda: _gtt_manager().place_gtt(_gtt(0.5), 100)),
    ):
        assert (ok, status) == (False, 400)
        assert "keeps whole quantities, so it cannot hold 0.5" in response["message"]
    assert _place(quantity=2)[0]

    column = sandbox_types.SandboxQuantity()
    with pytest.raises(ValueError, match="cannot hold the quantity 0.5"):
        column.process_bind_param(Decimal("0.5"), None)  # type: ignore[arg-type]


def test_a_quantity_the_database_would_change_is_refused_rather_than_stored() -> None:
    from database.sandbox_types import SandboxQuantity

    column = SandboxQuantity()
    kept = Decimal("123456.123456789")
    stored = column.process_bind_param(kept, None)  # type: ignore[arg-type]
    assert column.process_result_value(stored, None) == kept  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Not a quantity"):
        column.process_bind_param(Decimal("1234567890.1234567891"), None)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Sums
# ---------------------------------------------------------------------------


def test_what_is_bought_and_sold_in_parts_ends_at_zero(ledger: Ledger) -> None:
    _trade(ledger, "BUY", 0.06)
    assert ledger.position(HUNDREDTHS) == (Decimal("0.06"), Decimal("0.60"))
    assert ledger.funds()["used"] == Decimal("0.60")
    _trade(ledger, "SELL", 0.05)
    assert ledger.position(HUNDREDTHS) == (Decimal("0.01"), Decimal("0.10"))
    _trade(ledger, "SELL", 0.01, 110)
    quantity, margin = ledger.position(HUNDREDTHS)
    assert (type(quantity), quantity, margin, ledger.funds()["used"]) == (int, 0, 0, 0)
    assert ledger.funds()["realized"] == Decimal("0.10")


@pytest.mark.parametrize("symbol", LOTS)
@pytest.mark.parametrize("seed", range(4))
def test_random_trading_adds_up_and_ends_flat(ledger: Ledger, symbol: str, seed: int) -> None:
    pick = random.Random(f"{symbol}{seed}")  # noqa: S311  # test data
    where = {"symbol": symbol, "exchange": "CRYPTO", "product": "NRML"}
    lot = LOTS[symbol]
    held = Decimal(0)
    for _ in range(25):
        action = pick.choice(["BUY", "SELL"])
        quantity = pick.randint(1, 400) * lot
        price = pick.choice([99, 100, 101.5, 100.0371])
        if pick.random() < 0.4:
            away = price - 5 if action == "BUY" else price + 5
            order = ledger.place(action, float(quantity), away, ltp=price, **where)
            quantity = pick.randint(1, 400) * lot
            assert ledger.modify(order, quantity=float(quantity))[0]
            if pick.random() < 0.3:
                assert ledger.cancel(order)[0]
                continue
            ledger.tick(away, order)
            assert ledger.order(order)["status"] == "complete"
        else:
            ledger.trade(action, float(quantity), price, **where)
        held += quantity if action == "BUY" else -quantity
        assert ledger.position(symbol)[0] == held
        assert ledger.position(symbol)[1] == ledger.funds()["used"]

    if held:
        ledger.trade("SELL" if held > 0 else "BUY", float(abs(held)), 100, **where)
    quantity, margin = ledger.position(symbol)
    assert (type(quantity), quantity, margin, ledger.funds()["used"]) == (int, 0, 0, 0)


# ---------------------------------------------------------------------------
# Smart orders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "target", "trades"),
    [
        (None, 0.5, "0.5"),
        (None, -0.5, "-0.5"),
        (1, 0.5, "-0.5"),
        (0.3, 0.1, "-0.2"),
        (0.1, 0.3, "0.2"),
        (0.5, 0.5, None),
        (0.5, 0, "-0.5"),
        (-0.5, 0, "0.5"),
        (0.5, -0.25, "-0.75"),
    ],
)
def test_a_smart_order_trades_exactly_the_difference(
    ledger: Ledger,
    monkeypatch: pytest.MonkeyPatch,
    held: float | None,
    target: float,
    trades: str | None,
) -> None:
    from database.sandbox_db import SandboxTrades
    from services import sandbox_service

    if held:
        _trade(ledger, "BUY" if held > 0 else "SELL", abs(held))
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    order = {**_order(0), "position_size": target, "pricetype": "MARKET"}
    ok, response, _ = run_in_thread(
        lambda: sandbox_service.sandbox_place_smart_order(order, "key", {})
    )
    assert ok, response
    if trades is None:
        assert "orderid" not in response
        assert ledger.position(HUNDREDTHS)[0] == Decimal(str(held))
        return
    trade = run_in_thread(lambda: SandboxTrades.query.filter_by(orderid=response["orderid"]).one())
    signed = trade.quantity if trade.action == "BUY" else -trade.quantity
    assert signed == Decimal(trades)
    assert ledger.position(HUNDREDTHS)[0] == Decimal(str(target))


# ---------------------------------------------------------------------------
# Closing
# ---------------------------------------------------------------------------


def test_a_fraction_is_closed_by_close_and_by_the_square_off(ledger: Ledger) -> None:
    from sandbox.position_manager import PositionManager
    from sandbox.squareoff_manager import SquareOffManager

    _trade(ledger, "BUY", 0.57)
    ok, response, _ = run_in_thread(
        lambda: PositionManager(USER).close_position(HUNDREDTHS, "CRYPTO", "NRML")
    )
    assert ok, response
    assert ledger.position(HUNDREDTHS) == (0, 0)

    _trade(ledger, "SELL", 0.57, product="MIS", symbol=THOUSANDTHS)
    run_in_thread(lambda: SquareOffManager().force_square_off_all_mis())
    assert ledger.position(THOUSANDTHS) == (0, 0)
    assert ledger.funds()["used"] == 0


def test_the_daily_square_off_and_the_catch_up_leave_a_fraction_as_it_is(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database.sandbox_db import SandboxPositions, db_session
    from sandbox.catch_up_processor import run_catch_up_tasks
    from sandbox.execution_engine import ExecutionEngine
    from sandbox.squareoff_manager import SquareOffManager

    monkeypatch.setattr(ExecutionEngine, "_fetch_quotes_batch", lambda *_: {})
    _trade(ledger, "BUY", 0.57)
    _trade(ledger, "SELL", 0.007, symbol=THOUSANDTHS, product="MIS")
    resting = ledger.place(
        "BUY", 0.05, 90, ltp=100, symbol=HUNDREDTHS, exchange="CRYPTO", product="NRML"
    )
    ok, response, _ = run_in_thread(lambda: _gtt_manager().place_gtt(_gtt(0.25), 100))
    assert ok, response

    def age() -> None:
        long_ago = {"created_at": datetime(2026, 1, 1), "updated_at": datetime(2026, 1, 1)}
        SandboxPositions.query.filter_by(user_id=USER).update(long_ago)
        db_session.commit()

    def books() -> tuple[Any, ...]:
        held = [ledger.position(symbol) for symbol in (HUNDREDTHS, THOUSANDTHS)]
        gtts = run_in_thread(lambda: _gtt_manager().list_gtts()[1]["data"])
        return held, ledger.order(resting), gtts, ledger.funds()

    run_in_thread(age)
    before = books()
    assert [quantity for quantity, _ in before[0]] == [Decimal("0.57"), Decimal("-0.007")]
    run_in_thread(lambda: SquareOffManager().check_and_square_off())
    run_in_thread(run_catch_up_tasks)
    assert books() == before


def test_an_expired_fraction_settles_with_its_own_profit(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database.sandbox_db import SandboxPositions, db_session
    from sandbox import expiry_settlement

    _trade(ledger, "BUY", 0.25, 100)
    monkeypatch.setattr(
        expiry_settlement, "get_expiry_settlement_price", lambda *_: Decimal(120), raising=False
    )

    def settle() -> bool:
        position = SandboxPositions.query.filter_by(user_id=USER, symbol=HUNDREDTHS).one()
        position.ltp = Decimal(120)
        db_session.commit()
        settled = expiry_settlement.settle_expired_position(position)
        db_session.commit()
        return settled

    assert run_in_thread(settle)
    assert ledger.position(HUNDREDTHS) == (0, 0)
    assert ledger.funds()["realized"] == Decimal("5.00")


# ---------------------------------------------------------------------------
# GTT
# ---------------------------------------------------------------------------


def _gtt_manager() -> Any:
    from sandbox.gtt_manager import GTTManager

    return GTTManager(USER)


def _gtt(quantity: Any, **changes: Any) -> dict[str, Any]:
    return {
        "trigger_type": "SINGLE",
        "symbol": HUNDREDTHS,
        "exchange": "CRYPTO",
        "action": "BUY",
        "product": "NRML",
        "quantity": quantity,
        "pricetype": "LIMIT",
        "price": 111,
        "triggerprice_tg": 110,
        **changes,
    }


def test_a_gtt_keeps_a_fraction_until_its_order_fills(ledger: Ledger) -> None:
    from database.sandbox_db import SandboxGTTLeg
    from sandbox.gtt_manager import fire_leg, try_claim_trigger

    def place_change_and_fire() -> tuple[Any, Any, bool]:
        manager = _gtt_manager()
        ok, response, _ = manager.place_gtt(_gtt(0.5), 100)
        assert ok, response
        assert manager.modify_gtt(response["trigger_id"], _gtt(0.25))[0]
        shown = manager.list_gtts()[1]["data"][0]["legs"][0]["quantity"]
        leg = SandboxGTTLeg.query.filter_by(gtt_id=response["trigger_id"]).one()
        stored = leg.quantity
        assert try_claim_trigger(leg.id)
        return shown, stored, fire_leg(leg.id, execution_price=110)

    shown, stored, fired = run_in_thread(place_change_and_fire)
    assert (type(shown), shown, stored, fired) == (float, 0.25, Decimal("0.25"), True)
    assert ledger.position(HUNDREDTHS)[0] == Decimal("0.25")


@pytest.mark.parametrize("quantity", [0.015, 0])
def test_a_crypto_gtt_that_could_not_fire_is_refused(ledger: Ledger, quantity: float) -> None:
    def try_both() -> list[tuple[bool, dict[str, Any], int]]:
        manager = _gtt_manager()
        ok, response, _ = manager.place_gtt(_gtt(0.5), 100)
        assert ok, response
        return [
            manager.place_gtt(_gtt(quantity), 100),
            manager.modify_gtt(response["trigger_id"], _gtt(quantity)),
        ]

    for ok, response, status in run_in_thread(try_both):
        assert (ok, status) == (False, 400)
        assert "multiples of lot size 0.01" in response["message"]
    del ledger


# ---------------------------------------------------------------------------
# Everything that reads a quantity
# ---------------------------------------------------------------------------


def test_every_book_and_export_shows_the_fraction_as_a_number(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from blueprints.sandbox import generate_positions_csv, generate_trades_csv
    from database.sandbox_db import SandboxPositions, SandboxTrades
    from sandbox.charge_manager import trade_row
    from sandbox.order_manager import OrderManager
    from sandbox.position_manager import PositionManager

    filled = _trade(ledger, "BUY", 0.5)
    ledger.edit_order(filled, order_timestamp=datetime.now() + timedelta(days=1))
    resting = ledger.place(
        "BUY", 0.25, 90, ltp=100, symbol=HUNDREDTHS, exchange="CRYPTO", product="NRML"
    )
    monkeypatch.setattr(PositionManager, "_fetch_multiquotes", lambda *_: {}, raising=False)

    def read() -> dict[str, Any]:
        orders = {o["orderid"]: o for o in OrderManager(USER).get_orderbook()[1]["data"]["orders"]}
        trades = SandboxTrades.query.filter_by(user_id=USER, orderid=filled).all()
        positions = SandboxPositions.query.filter_by(user_id=USER).all()
        return {
            "resting": orders[resting],
            "filled": orders[filled],
            "status": OrderManager(USER).get_order_status(filled)[1]["data"],
            "trade": PositionManager(USER).get_tradebook()[1]["data"][0],
            "positions": PositionManager(USER).get_open_positions()[1]["data"],
            "position": PositionManager(USER).get_position_for_symbol(HUNDREDTHS, "CRYPTO", "NRML"),
            "costs": trade_row(trades[0]),
            "positions_csv": list(csv.DictReader(io.StringIO(generate_positions_csv(positions)))),
            "trades_csv": list(csv.DictReader(io.StringIO(generate_trades_csv(trades)))),
        }

    seen = json.loads(json.dumps(run_in_thread(read)))
    assert (seen["resting"]["quantity"], seen["resting"]["pending_quantity"]) == (0.25, 0.25)
    assert (seen["filled"]["quantity"], seen["filled"]["filled_quantity"]) == (0.5, 0.5)
    assert (seen["status"]["quantity"], seen["status"]["filled_quantity"]) == (0.5, 0.5)
    assert (seen["trade"]["quantity"], seen["trade"]["trade_value"]) == (0.5, 50.0)
    assert [row["quantity"] for row in seen["positions"]] == [0.5]
    assert seen["position"]["quantity"] == 0.5
    assert (seen["costs"]["quantity"], seen["costs"]["turnover"]) == (0.5, 50.0)
    assert [row["Quantity"] for row in seen["positions_csv"]] == ["0.5"]
    assert [row["Quantity"] for row in seen["trades_csv"]] == ["0.5"]


@pytest.mark.parametrize("view", ["api_my_pnl_data", "my_pnl"])
def test_the_pnl_page_gets_the_fraction_as_a_number(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch, view: str
) -> None:
    from flask import Flask, jsonify, session

    from blueprints import sandbox

    _trade(ledger, "BUY", 0.5)
    app = Flask(__name__)
    app.secret_key = "test"
    monkeypatch.setattr(sandbox, "render_template", lambda _page, **shown: jsonify(data=shown))

    def read() -> dict[str, Any]:
        with app.test_request_context():
            session["user"] = USER
            shown: dict[str, Any] = inspect.unwrap(getattr(sandbox, view))().get_json()["data"]
            return shown

    shown = run_in_thread(read)
    assert [row["quantity"] for row in shown["positions"]] == [0.5]
    assert [row["quantity"] for row in shown["trades"]] == [0.5]


def test_profit_on_a_fraction_is_marked_and_booked_on_the_fraction(ledger: Ledger) -> None:
    from sandbox.position_manager import PositionManager

    _trade(ledger, "BUY", 0.5, 100)
    pnl = PositionManager(USER)._calculate_position_pnl(
        ledger.position(HUNDREDTHS)[0], Decimal(100), Decimal(110)
    )
    assert pnl == Decimal(5)
    _trade(ledger, "SELL", 0.5, 110)
    assert ledger.funds()["realized"] == Decimal("5.00")


def test_a_touched_stop_and_a_fill_are_announced_with_their_fraction(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utils.event_bus import bus

    seen: list[Any] = []
    monkeypatch.setattr(bus, "publish", seen.append)
    stop = ledger.place(
        "BUY",
        0.25,
        110,
        ltp=100,
        symbol=HUNDREDTHS,
        exchange="CRYPTO",
        product="NRML",
        price_type="SL",
        trigger=110,
    )
    ledger.tick(112, stop)
    waiting = [(e.order_status, e.quantity) for e in seen if getattr(e, "orderid", "") == stop]
    assert waiting == [("trigger pending", 0.25), ("open", 0.25)]
    order = _trade(ledger, "BUY", 0.5)
    ledger.edit_order(order, order_status="open")
    ledger.tick(100, order)
    fills = [event for event in seen if getattr(event, "order_status", "") == "complete"]
    assert [(event.quantity, event.filled_quantity) for event in fills] == [(0.5, 0.5)] * 2


# ---------------------------------------------------------------------------
# Readers a live order shares
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0, 1, 75, 0.5, 1.5, -0.5, "10"])
def test_a_live_quantity_is_still_cut_to_a_whole_number(value: Any) -> None:
    from database.sandbox_types import quantity_read

    for mode in ("live", "", None):
        read = quantity_read(value, mode)
        assert (type(read), read) == (int, int(value))
    assert quantity_read(value, "analyze") == float(value)


@pytest.mark.parametrize(("mode", "seen"), [("analyze", 0.5), ("live", 0)])
def test_the_watch_and_the_agent_read_a_sandbox_fraction_and_leave_live_as_it_was(
    monkeypatch: pytest.MonkeyPatch, mode: str, seen: float
) -> None:
    from services import openposition_service
    from services.agent import order_watches
    from services.agent.tools.orders import OrdersToolkit

    event = SimpleNamespace(mode=mode, quantity=0.5, filled_quantity=0.5, order_status="complete")
    state = order_watches.state_of_update(event)
    assert (state.quantity, state.filled) == (seen, seen)
    row = {"quantity": 0.5, "order_status": "complete"}
    assert order_watches.state_of_order(row, mode).filled == seen

    answer = {"status": "success", "quantity": 0.5, "mode": mode}
    monkeypatch.setattr(openposition_service, "get_open_position", lambda **_: (True, answer, 200))
    toolkit = SimpleNamespace(strategy="test", api_key="key")
    held = OrdersToolkit._open_position_quantity(toolkit, HUNDREDTHS, "CRYPTO", "NRML")  # type: ignore[arg-type]
    assert held == seen


@pytest.mark.parametrize(("mode", "seen"), [("analyze", "0.5"), ("live", "0")])
def test_telegram_shows_a_sandbox_fraction_and_leaves_live_as_it_was(mode: str, seen: str) -> None:
    from services.telegram_bot_service import TelegramBotService

    row = {"symbol": HUNDREDTHS, "exchange": "CRYPTO", "action": "BUY", "quantity": 0.5}
    bot = TelegramBotService.__new__(TelegramBotService)
    book = {"status": "success", "mode": mode, "data": [row]}
    orders = {"status": "success", "mode": mode, "data": {"orders": [row]}}
    assert f"Qty: {seen}\n" in bot._format_positions(book)
    assert ("LONG" in bot._format_positions(book)) == (mode == "analyze")
    assert f"BUY {seen} @" in bot._format_tradebook(book)
    assert f"BUY {seen} @" in bot._format_orderbook(orders)


# ---------------------------------------------------------------------------
# Flow and split orders, which send whole quantities
# ---------------------------------------------------------------------------


class _FlowClient:
    """Records what a flow node sends, and answers its lookups."""

    def __init__(self, mode: str, held: float = 0.5) -> None:
        self.mode = mode
        self.held = held
        self.sent: list[dict[str, Any]] = []

    def get_open_position(self, **_: Any) -> dict[str, Any]:
        return {"status": "success", "quantity": self.held, "pnl": 0, "mode": self.mode}

    def get_order_status(self, _order_id: str) -> dict[str, Any]:
        order = {**_order(0.5), "pricetype": "LIMIT", "price": 90, "trigger_price": 0}
        return {"status": "success", "mode": self.mode, "data": order}

    def __getattr__(self, name: str) -> Any:
        def send(*_: Any, **sent: Any) -> dict[str, Any]:
            self.sent.append({"call": name, **sent})
            return {"status": "success"}

        return send


def _flow(monkeypatch: pytest.MonkeyPatch, mode: str, held: float = 0.5) -> tuple[Any, _FlowClient]:
    from services import flow_executor_service as flow

    monkeypatch.setattr(flow, "get_analyze_mode", lambda: mode == "analyze")
    client = _FlowClient(mode, held)
    return flow.NodeExecutor(client, flow.WorkflowContext(), []), client  # type: ignore[arg-type]


def _node(**fields: Any) -> dict[str, Any]:
    return {
        "symbol": HUNDREDTHS,
        "exchange": "CRYPTO",
        "action": "BUY",
        "product": "NRML",
        **fields,
    }


@pytest.mark.parametrize(
    ("condition", "threshold", "analyze", "live"),
    [
        ("exists", 0, True, False),
        ("not_exists", 0, False, True),
        ("quantity_above", 0.4, True, False),
        ("quantity_below", 0.4, False, True),
    ],
)
def test_a_position_check_in_a_flow_sees_a_sandbox_fraction(
    monkeypatch: pytest.MonkeyPatch, condition: str, threshold: float, analyze: bool, live: bool
) -> None:
    node = _node(condition=condition, threshold=threshold)
    for mode, expected in (("analyze", analyze), ("live", live)):
        flow, _ = _flow(monkeypatch, mode)
        assert flow.execute_position_check(node)["condition"] is expected


def test_the_flow_client_says_which_positions_are_the_sandbox_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.flow_openalgo_client import FlowOpenAlgoClient

    row = {"symbol": HUNDREDTHS, "exchange": "CRYPTO", "product": "NRML", "quantity": 0.5}
    client = FlowOpenAlgoClient("key")
    for mode, says in (("analyze", {"mode": "analyze"}), (None, {})):
        book = {"status": "success", "data": [row], **({"mode": mode} if mode else {})}
        monkeypatch.setattr(client, "positionbook", lambda book=book: book)
        assert client.get_open_position(HUNDREDTHS, "CRYPTO", "NRML") == {
            "status": "success",
            "quantity": 0.5,
            "pnl": 0,
            **says,
        }


@pytest.mark.parametrize("target", [0.5, -0.5, 1.5])
def test_a_flow_never_turns_a_sandbox_target_of_a_fraction_into_another_one(
    monkeypatch: pytest.MonkeyPatch, target: float
) -> None:
    node = _node(quantity=0, positionSize=target)
    flow, client = _flow(monkeypatch, "analyze")
    result = flow.execute_smart_order(node)
    assert (result["status"], client.sent) == ("error", [])
    assert "positionSize must be a whole number" in result["message"]

    flow, client = _flow(monkeypatch, "live")
    assert flow.execute_smart_order(node)["status"] == "success"
    assert client.sent[0]["position_size"] == int(target)


def test_a_flow_order_for_a_fraction_is_refused_in_the_sandbox_and_unchanged_live(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    basket = {"orders": f"{HUNDREDTHS},CRYPTO,BUY,1.5", "product": "NRML"}
    steps = (
        ("execute_place_order", _node(quantity=1.5)),
        ("execute_modify_order", {"orderId": "1", "newQuantity": "1.5"}),
        ("execute_basket_order", basket),
        ("execute_split_order", _node(quantity=1.5, splitSize=1)),
    )
    for name, node in steps:
        flow, client = _flow(monkeypatch, "analyze")
        result = getattr(flow, name)(node)
        assert (name, result["status"], client.sent) == (name, "error", [])
        assert "whole number" in json.dumps(result)

        flow, client = _flow(monkeypatch, "live")
        assert getattr(flow, name)(node)["status"] == "success"
        sent = client.sent[0]
        assert int((sent.get("orders") or [sent])[0]["quantity"]) == 1


@pytest.mark.parametrize(("mode", "kept"), [("analyze", 0.5), ("live", 0)])
def test_a_flow_that_only_moves_the_price_keeps_a_sandbox_fraction(
    monkeypatch: pytest.MonkeyPatch, mode: str, kept: float
) -> None:
    flow, client = _flow(monkeypatch, mode)
    flow.execute_modify_order({"orderId": "1", "newPrice": "91"})
    assert [sent["quantity"] for sent in client.sent] == ([kept] if kept else [])


def test_an_indian_flow_order_is_cut_as_before_in_both_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for mode in ("analyze", "live"):
        flow, client = _flow(monkeypatch, mode)
        node = {"symbol": "RELIANCE", "exchange": "NSE", "quantity": 10.5, "positionSize": 7.5}
        flow.execute_smart_order(node)
        assert (client.sent[0]["quantity"], client.sent[0]["position_size"]) == (10, 7)


@pytest.mark.parametrize("quantity", [0.5, 1.5])
def test_a_split_order_refuses_a_sandbox_fraction(
    monkeypatch: pytest.MonkeyPatch, quantity: float
) -> None:
    from services import split_order_service

    monkeypatch.setattr(split_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(split_order_service.bus, "publish", lambda _event: None)
    order = {**_order(quantity), "splitsize": 1, "apikey": "key"}
    ok, response, status = split_order_service.split_order_with_auth(order, "", "", order)
    assert (ok, status) == (False, 400)
    assert "whole quantity" in response["message"]


def test_a_split_order_of_whole_coins_places_each_part(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import quotes_service, sandbox_service, split_order_service

    monkeypatch.setattr(split_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(split_order_service.bus, "publish", lambda _event: None)
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    monkeypatch.setattr(quotes_service, "get_quotes", lambda **_: (True, {"data": quote(100)}, 200))
    order = {**_order(3), "splitsize": 2, "apikey": "key"}
    ok, response, status = run_in_thread(
        lambda: split_order_service.split_order_with_auth(order, "", "", order)
    )
    assert (ok, status) == (True, 200), response
    assert [part["quantity"] for part in response["results"]] == [2, 1]
    assert [ledger.order(part["orderid"])["filled"] for part in response["results"]] == [2, 1]
    assert ledger.position(HUNDREDTHS)[0] == 3
