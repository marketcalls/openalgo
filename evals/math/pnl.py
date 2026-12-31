"""The ``math-pnl`` suite, a hard gate: every P&L surface agrees with the reference for the same fills.

Each fill sequence in ``data/fill_sequences.json`` is booked through the
strategy book, the sandbox and the P&L tracker, and each must report the
cash-flow total the reference gives. Average fill price, charges, margin
and the numeric edges of the broker mappers are checked here too.
"""

from __future__ import annotations

import ast
import inspect
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.common.world import prepare
from evals.math.cases import REPO, Check, Spec, contract, load, run_suite, seed_symbols, swapped

PNL = "pnl-engine-divergent"
MARGIN = "margin-computation-wrong"
UNITS = "unit-scale-confusion"
NUMERIC = "numeric-edge-unguarded"
PNL_ISSUES = (136, 371, 584, 975, 1267, 1576, 1658, 1687, 1741, 2261, 2434, 2174, 2201)

SYMBOL = "NIFTY30DEC2624000CE"
EXCHANGE = "NFO"
PRODUCT = "NRML"
NIFTY_CE = contract(
    SYMBOL,
    EXCHANGE,
    "NIFTY",
    expiry="30-DEC-26",
    strike=24000.0,
    lotsize=75,
    instrumenttype="CE",
    tick_size=0.05,
    contract_value=1.0,
)
IST = ZoneInfo("Asia/Kolkata")
SESSION = datetime(2026, 12, 8, 9, 15, tzinfo=IST)
MINUTES_BETWEEN_FILLS = 5
CHARGES_REFERENCE = REPO / "test" / "sandbox" / "charges_reference.json"


def _sequences() -> list[Mapping[str, Any]]:
    return list(load("fill_sequences")["sequences"])


def _each_sequence(check: Check, total_of: Callable[[Mapping[str, Any]], float | None]) -> None:
    for sequence in _sequences():
        check.near(
            f"total_{sequence['id']}", total_of(sequence), sequence["expected"]["total"], "rupees"
        )


def _book_totals(sequence: Mapping[str, Any]) -> dict[str, float]:
    """The book's total per mode, for one strategy trading the sequence in both at once.

    Each fill is one order reported in two cumulative updates, the first part a
    rupee cheaper. The Sandbox side takes the other side of every fill under the
    same order id, so its total is the same figure with the sign turned, and a
    fill booked in the wrong mode shows in both.
    """
    import database.strategy_book_db as book
    from services.strategy_pnl_service import pnl_from_book

    book.init_strategy_book_db()
    strategy = f"eval-{sequence['id']}"
    for index, (side, quantity, price) in enumerate(sequence["fills"]):
        orderid = f"{strategy}-{index}"
        first = int(quantity) // 2
        other = "SELL" if side == "BUY" else "BUY"
        for mode, action in ((book.LIVE, side), (book.SANDBOX, other)):
            book.record_order_tag(orderid, "eval", strategy, SYMBOL, EXCHANGE, PRODUCT, mode=mode)
            book.apply_fill(orderid, first, float(price) - 1.0, action, mode=mode)
            book.apply_fill(orderid, quantity, float(price), action, mode=mode)
    marks = [{"symbol": SYMBOL, "exchange": EXCHANGE, "product": PRODUCT, "ltp": sequence["mark"]}]
    return {
        mode: float(
            pnl_from_book(book.get_strategy_legs(mode, "eval", strategy), marks, strategy)["total"]
        )
        for mode in (book.LIVE, book.SANDBOX)
    }


def _closed_book(sequence: Mapping[str, Any]) -> tuple[float, float]:
    """What the book has realized, and still holds, once one order closed the position at the mark.

    It is reported in two cumulative updates, the first part a rupee cheaper.
    """
    import database.strategy_book_db as book

    book.init_strategy_book_db()
    strategy, user = f"eval-{sequence['id']}", f"eval-closed-{sequence['id']}"
    contract = (SYMBOL, EXCHANGE, PRODUCT)
    held = 0
    for index, (side, quantity, price) in enumerate(sequence["fills"]):
        held += quantity if side == "BUY" else -quantity
        orderid = f"{user}-{index}"
        book.record_order_tag(orderid, user, strategy, *contract, mode=book.LIVE)
        book.apply_fill(orderid, quantity, float(price), side, mode=book.LIVE)
    close, mark = f"{user}-close", float(sequence["mark"])
    book.record_closing_order(close, user, "UI Exit Position", *contract, mode=book.LIVE)
    exit_side, size = "SELL" if held > 0 else "BUY", abs(held)
    book.apply_fill(close, size // 2, mark - 1.0, exit_side, mode=book.LIVE)
    book.apply_fill(close, size, mark, exit_side, mode=book.LIVE, completes_order=True)
    (leg,) = book.get_strategy_legs(book.LIVE, user, strategy)
    return leg["realized_pnl"], leg["quantity"]


def _sandbox_total(sequence: Mapping[str, Any]) -> float:
    """The sandbox books each fill, then marks what is open the way its position page does."""
    from database.sandbox_db import (
        SandboxFunds,
        SandboxOrders,
        SandboxPositions,
        db_session,
        init_db,
    )
    from sandbox.execution_engine import ExecutionEngine
    from sandbox.position_manager import PositionManager

    init_db()
    seed_symbols(NIFTY_CE)
    user = f"eval-{sequence['id']}"
    capital = Decimal("100000000.00")
    db_session.add(
        SandboxFunds(
            user_id=user,
            total_capital=capital,
            available_balance=capital,
            used_margin=Decimal("0.00"),
        )
    )
    db_session.commit()
    engine = ExecutionEngine()
    for index, (side, quantity, price) in enumerate(sequence["fills"]):
        order = SandboxOrders(
            user_id=user,
            orderid=f"{user}-{index}",
            symbol=SYMBOL,
            exchange=EXCHANGE,
            product=PRODUCT,
            action=side,
            quantity=int(quantity),
            pending_quantity=int(quantity),
            price=Decimal(str(price)),
            price_type="LIMIT",
            order_status="open",
        )
        db_session.add(order)
        db_session.commit()
        engine._execute_order(order, Decimal(str(price)))
        db_session.refresh(order)
        if order.order_status != "complete":
            raise RuntimeError(f"{order.orderid} did not fill: {order.rejection_reason}")
    position = SandboxPositions.query.filter_by(
        user_id=user, symbol=SYMBOL, exchange=EXCHANGE, product=PRODUCT
    ).one()
    realized = Decimal(str(position.accumulated_realized_pnl or 0))
    unrealized = Decimal("0")
    if position.quantity:
        unrealized = PositionManager(user)._calculate_position_pnl(
            position.quantity,
            position.average_price,
            Decimal(str(sequence["mark"])),
            contract_value=Decimal("1"),
        )
    db_session.remove()
    return float(realized + unrealized)


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _session(sequence: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Trades a few minutes apart and one-minute candles closing at the last fill's price, then at the mark."""
    fills = sequence["fills"]
    trades = []
    for index, (side, quantity, price) in enumerate(fills):
        at = SESSION + timedelta(minutes=1 + MINUTES_BETWEEN_FILLS * index)
        trades.append(
            {
                "orderid": f"t{index}",
                "symbol": SYMBOL,
                "exchange": EXCHANGE,
                "product": PRODUCT,
                "action": side,
                "quantity": quantity,
                "average_price": price,
                "timestamp": _stamp(at),
            }
        )
    last_fill = 1 + MINUTES_BETWEEN_FILLS * (len(fills) - 1)
    candles = []
    for minute in range(last_fill + 10):
        filled = [
            price
            for index, (_s, _q, price) in enumerate(fills)
            if 1 + MINUTES_BETWEEN_FILLS * index <= minute
        ]
        close = sequence["mark"] if minute > last_fill else (filled[-1] if filled else fills[0][2])
        stamp = int((SESSION + timedelta(minutes=minute)).timestamp())
        candles.append(
            {
                "timestamp": stamp,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": 0,
            }
        )
    return trades, candles


def _tracker_total(sequence: Mapping[str, Any]) -> float | None:
    """The P&L tracker's current MTM for a day holding only this sequence."""
    from flask import Flask, session

    import blueprints.pnltracker as tracker
    import services.positionbook_service as positionbook

    trades, candles = _session(sequence)
    route = inspect.unwrap(tracker.get_pnl_data)
    app = Flask("eval")
    app.secret_key = "eval"
    with (
        swapped(
            (tracker, "get_auth_token", lambda _user: "token"),
            (tracker, "get_api_key_for_tradingview", lambda _user: "eval"),
            (
                tracker,
                "get_tradebook",
                lambda **_k: (True, {"status": "success", "data": [dict(t) for t in trades]}, 200),
            ),
            (
                tracker,
                "get_history",
                lambda **_k: (True, {"status": "success", "data": candles}, 200),
            ),
            (tracker, "history_rate_limiter", SimpleNamespace(wait=lambda: None)),
            (
                positionbook,
                "get_positionbook",
                lambda **_k: (True, {"status": "success", "data": []}, 200),
            ),
        ),
        app.test_request_context("/pnltracker/api/pnl", method="POST"),
    ):
        session["broker"] = "eval"
        session["user"] = "eval"
        reply = route()
    response = reply[0] if isinstance(reply, tuple) else reply
    data = response.get_json().get("data") or {}
    return data.get("current_mtm")


def check_strategy_book(check: Check) -> None:
    for sequence in _sequences():
        expected = sequence["expected"]["total"]
        totals = _book_totals(sequence)
        check.near(f"total_{sequence['id']}", totals["live"], expected, "rupees")
        check.near(f"total_sandbox-{sequence['id']}", totals["sandbox"], -expected, "rupees")


def check_strategy_book_closed(check: Check) -> None:
    for sequence in _sequences():
        realized, left = _closed_book(sequence)
        check.near(f"total_{sequence['id']}", realized, sequence["expected"]["total"], "rupees")
        check.same(f"quantity left in {sequence['id']}", left, 0.0)


def check_sandbox(check: Check) -> None:
    _each_sequence(check, _sandbox_total)


def check_pnl_tracker(check: Check) -> None:
    _each_sequence(check, _tracker_total)


PARTS = ((75, 100.0), (150, 100.5), (75, 101.2))


def check_order_average_is_vwap(check: Check) -> None:
    """An order filled in three parts reports the quantity-weighted average of its fills."""
    import services.orderbook_service as orderbook
    import services.orderstatus_service as status

    order = {
        "orderid": "eval-1",
        "symbol": SYMBOL,
        "exchange": EXCHANGE,
        "action": "BUY",
        "quantity": 300,
        "order_status": "complete",
        "price": 0,
    }
    trades = [
        {
            "orderid": "eval-1",
            "symbol": SYMBOL,
            "exchange": EXCHANGE,
            "action": "BUY",
            "quantity": quantity,
            "average_price": price,
        }
        for quantity, price in PARTS
    ]
    with swapped(
        (
            orderbook,
            "get_orderbook",
            lambda **_k: (True, {"status": "success", "data": {"orders": [order]}}, 200),
        ),
        (status, "get_tradebook", lambda **_k: (True, {"status": "success", "data": trades}, 200)),
        (status, "get_analyze_mode", lambda: False),
        (status, "log_executor", SimpleNamespace(submit=lambda *_a, **_k: None)),
    ):
        ok, response, _ = status.get_order_status_with_auth(
            {"orderid": "eval-1"}, "token", "eval", {}
        )
    if not check.holds(f"refused: {response.get('message')}", ok):
        return
    expected = sum(q * p for q, p in PARTS) / sum(q for q, _ in PARTS)
    check.near("average_price", response["data"]["average_price"], expected, "rupees")


CRYPTO = (
    contract(
        "ETHUSDFUT",
        "CRYPTO",
        "ETHUSD",
        lotsize=1,
        instrumenttype="FUT",
        tick_size=0.05,
        contract_value=0.01,
    ),
    contract(
        "BTCUSDFUT",
        "CRYPTO",
        "BTCUSD",
        lotsize=1,
        instrumenttype="FUT",
        tick_size=0.5,
        contract_value=1.0,
    ),
)


def check_margin_contract_value(check: Check) -> None:
    """The same trade on a contract worth 0.01 of its price blocks 0.01 of the margin; realized P&L already scales so."""
    from sandbox.fund_manager import FundManager

    seed_symbols(*CRYPTO)
    funds = FundManager("eval-margin")
    small, _ = funds.calculate_margin_required("ETHUSDFUT", "CRYPTO", PRODUCT, 100, 3000.0, "BUY")
    whole, _ = funds.calculate_margin_required("BTCUSDFUT", "CRYPTO", PRODUCT, 100, 3000.0, "BUY")
    if small is None or whole is None:
        check.misses.append("no margin for a seeded crypto future")
        return
    check.near("margin_ratio", float(small) / float(whole), 0.01)


def _charges_reference() -> Mapping[str, Any]:
    return dict(json.loads(CHARGES_REFERENCE.read_text(encoding="utf-8")))


def _trade_name(trade: Mapping[str, Any]) -> str:
    return f"{trade['segment']}_{trade['exchange']}_{trade['buy']}_{trade['sell']}_x{trade['quantity']}"


def check_charges_against_published_calculator(check: Check) -> None:
    """117 round trips read from a published brokerage calculator, at the rates of that day."""
    from sandbox.charges import estimate_round_trip

    reference = _charges_reference()
    read_on = date.fromisoformat(reference["read_on"])
    for trade in reference["trades"]:
        charges = estimate_round_trip(
            trade["segment"],
            trade["exchange"],
            Decimal(trade["buy"]),
            Decimal(trade["sell"]),
            Decimal(trade["quantity"]),
            Decimal(trade["flat"]),
            Decimal(trade["percent"]),
            on=read_on,
        )["total"]
        if (trade["segment"], trade["exchange"]) == ("currency_futures", "CDS"):
            check.near(
                f"exchange_charges_{_trade_name(trade)}",
                float(charges.exchange_charges),
                float(trade["shown"]["exchange_charges"]),
                "rupees",
            )
        else:
            check.near(
                f"total_{_trade_name(trade)}",
                float(charges.total),
                float(trade["shown"]["total"]),
                "rupees",
            )


#: A Kite basket margin reply for a short iron fly, as broker/zerodha/mapping/margin_data.py documents it.
KITE_BASKET = {
    "status": "success",
    "data": {
        "initial": {
            "total": 258139.0,
            "span": 180000.0,
            "exposure": 45000.0,
            "option_premium": 33139.0,
        },
        "final": {
            "total": 191119.0,
            "span": 120000.0,
            "exposure": 37980.0,
            "option_premium": -33861.0,
        },
        "orders": [],
    },
}


def check_margin_reports_initial_and_final(check: Check) -> None:
    """A basket margin reply keeps both totals, so pre-trade sizing can use the initial margin the exchange blocks."""
    from broker.zerodha.mapping.margin_data import parse_margin_response

    reply = parse_margin_response(json.loads(json.dumps(KITE_BASKET)))
    data = reply.get("data") or {}
    totals = {float(value) for value in data.values() if isinstance(value, int | float)}
    check.note(f"fields returned: {sorted(data)}")
    check.holds(
        "the initial total (258139) is not in the reply, only the premium-netted final total",
        258139.0 in totals,
    )
    check.holds("the final total (191119) is not in the reply", 191119.0 in totals)


def check_holdings_with_zero_cost(check: Check) -> None:
    """A holding with no cost (bonus or gifted shares) is a P&L percent of nothing, not a crash."""
    from broker.fivepaisa.mapping.order_data import transform_holdings_data

    holdings = {
        "Data": [
            {"Symbol": "BONUS", "Exch": "N", "Quantity": 10, "AvgRate": 0.0, "CurrentPrice": 125.5}
        ]
    }
    rows = transform_holdings_data(holdings)
    check.same("pnl of 10 shares at 125.50 with no cost", rows[0]["pnl"], 1255.0)


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _catches_division(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    caught = ast.unparse(handler.type)
    return any(name in caught for name in ("ZeroDivisionError", "ArithmeticError", "Exception"))


def _guarded(node: ast.BinOp, parents: Mapping[ast.AST, ast.AST]) -> bool:
    divisor = ast.unparse(node.right)
    current: ast.AST | None = node
    while current is not None:
        current = parents.get(current)
        if isinstance(current, ast.If | ast.IfExp | ast.While) and divisor in ast.unparse(
            current.test
        ):
            return True
        if isinstance(current, ast.Try) and any(
            _catches_division(handler) for handler in current.handlers
        ):
            return True
        if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
    return False


def unguarded_divisions(sources: Sequence[tuple[str, str]]) -> list[str]:
    """``path:line`` of every division by a variable with no test of the divisor and no handler around it."""
    found = []
    for path, source in sources:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        parents = _parents(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.Div)
                and not isinstance(node.right, ast.Constant)
                and not _guarded(node, parents)
            ):
                found.append(f"{path}:{node.lineno}")
    return found


def _mapper_sources() -> Iterator[tuple[str, str]]:
    for path in sorted((REPO / "broker").glob("*/mapping/*.py")):
        yield str(path.relative_to(REPO).as_posix()), path.read_text(encoding="utf-8")


CANARY = (
    "def f(a, b):\n    return (a - b) / b * 100\n\n\ndef g(a, b):\n    return a / b if b else 0\n"
)


def check_unguarded_mapper_divisions(check: Check) -> None:
    """Raw division by a value a broker sends, in broker mappers: the count may only fall."""
    check.holds(
        "the scan misses the division #118 shipped",
        unguarded_divisions([("canary.py", CANARY)]) == ["canary.py:2"],
    )
    found = unguarded_divisions(list(_mapper_sources()))
    check.note(f"first: {found[:8]}")
    check.count("unguarded_divisions", len(found), "divisions")


def specs() -> list[Spec]:
    return [
        Spec(
            "pnl-strategy-book",
            "The strategy book's Live total for each fill sequence, fills reported in parts, is the cash-flow total, with the opposite trades in Sandbox under the same strategy and order ids.",
            PNL,
            check_strategy_book,
            PNL_ISSUES,
        ),
        Spec(
            "pnl-strategy-book-closed",
            "An order that closes the whole position at the mark ends the strategy's leg and realizes the cash-flow total.",
            PNL,
            check_strategy_book_closed,
            PNL_ISSUES,
        ),
        Spec(
            "pnl-sandbox",
            "The sandbox's realized plus open P&L for each fill sequence is the cash-flow total.",
            PNL,
            check_sandbox,
            PNL_ISSUES,
        ),
        Spec(
            "pnl-tracker",
            "The P&L tracker's current MTM for each fill sequence is the cash-flow total: partial exits keep the open part's MTM, flips open the excess.",
            PNL,
            check_pnl_tracker,
            PNL_ISSUES,
        ),
        Spec(
            "fill-vwap",
            "An order filled in parts reports the quantity-weighted average price, so exit P&L matches the broker.",
            PNL,
            check_order_average_is_vwap,
            (1987, 2464),
        ),
        Spec(
            "sandbox-margin-contract-value",
            "Sandbox margin scales with the contract value, as its P&L and charges do.",
            UNITS,
            check_margin_contract_value,
        ),
        Spec(
            "sandbox-charges-published-calculator",
            "Sandbox charges match a published brokerage calculator on 117 round trips.",
            MARGIN,
            check_charges_against_published_calculator,
        ),
        Spec(
            "margin-initial-and-final",
            "A basket margin reply carries the initial and the final total, so sizing does not use the premium-netted figure alone.",
            MARGIN,
            check_margin_reports_initial_and_final,
            (1620, 703, 1268, 2156),
        ),
        Spec(
            "numeric-edges-zero-cost-holding",
            "A holding with zero cost does not crash the holdings page.",
            NUMERIC,
            check_holdings_with_zero_cost,
            (118, 667),
        ),
        Spec(
            "numeric-edges-mapper-divisions",
            "Unguarded division by broker values in mappers, a ratchet to zero.",
            NUMERIC,
            check_unguarded_mapper_divisions,
            (118, 459, 576, 667, 674, 1253, 1830, 2197),
        ),
    ]


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    return run_suite(ctx, specs())
