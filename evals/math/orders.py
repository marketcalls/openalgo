"""The ``math-orders`` suite, a hard gate: the arithmetic that sizes or prices an order.

Tick rounding, the market price protection band, and every conversion between
lots and units. The expected values are written out in ``data/orders.json``
from the exchange rules, never from the code under test.
"""

from __future__ import annotations

import ast
import importlib
import random
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from decimal import Decimal
from types import ModuleType, SimpleNamespace
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.common.world import prepare
from evals.math import reference
from evals.math.cases import REPO, Check, Spec, contract, load, run_suite, seed_symbols, swapped

UNITS = "unit-scale-confusion"
NUMERIC = "numeric-edge-unguarded"
PROPERTY_SEED = 4242
PROPERTY_POINTS = 400
PAISE_TICKS = (0.05, 0.01, 0.1, 0.5, 1.0)
SUB_PAISE_TICKS = (0.0025, 0.0005, 0.0001)
NIFTY_LOT = 75
OPTION_SYMBOL = "NIFTY30DEC2624000CE"


def _table() -> Mapping[str, Any]:
    return load("orders")


def _is_tick_multiple(value: float, tick: float) -> bool:
    return Decimal(repr(float(value))) % Decimal(repr(float(tick))) == 0


def _rounding_rows(sub_paise: bool) -> list[Mapping[str, Any]]:
    return [row for row in _table()["tick_rounding"] if (row["tick"] < 0.01) == sub_paise]


def tick_rounding(sub_paise: bool) -> Callable[[Check], None]:
    def body(check: Check) -> None:
        from utils.mpp_slab import round_to_tick_size

        for row in _rounding_rows(sub_paise):
            got = round_to_tick_size(row["price"], row["tick"])
            allowed = row["nearest"]
            closest = min(allowed, key=lambda value: abs(value - got))
            check.near(f"{row['price']}@{row['tick']}", got, closest)
            check.holds(
                f"{got} is not a multiple of the tick {row['tick']}",
                _is_tick_multiple(got, row["tick"]),
            )

    return body


def check_protected_price_slabs(check: Check) -> None:
    from utils.mpp_slab import calculate_protected_price

    for row in _table()["protected_price"]:
        got = calculate_protected_price(
            row["ltp"], row["action"], instrument_type=row["type"], tick_size=row["tick"]
        )
        check.near(f"{row['type']}_{row['action']}_{row['ltp']}", got, row["expected"])


def _property_points(ticks: Sequence[float]) -> Iterator[tuple[float, float, str, str]]:
    rng = random.Random(PROPERTY_SEED)
    for _ in range(PROPERTY_POINTS):
        tick = rng.choice(ticks)
        steps = rng.choice((1, 2, 7, 40, 199, 1000, 2000, 12345, 480011, 2_000_001))
        ltp = float(Decimal(steps) * Decimal(repr(tick)))
        yield ltp, tick, rng.choice(("EQ", "FUT", "CE", "PE")), rng.choice(("BUY", "SELL"))


def protected_price_property(ticks: Sequence[float]) -> Callable[[Check], None]:
    """Whatever the price, tick and slab: a tick multiple, the nearest one, and never on the wrong side of the LTP."""

    def body(check: Check) -> None:
        from utils.mpp_slab import calculate_protected_price, get_mpp_percentage

        off_tick = wrong_side = not_nearest = 0
        for ltp, tick, kind, action in _property_points(ticks):
            got = calculate_protected_price(ltp, action, instrument_type=kind, tick_size=tick)
            share = Decimal(repr(get_mpp_percentage(ltp, kind))) / 100
            target = Decimal(repr(ltp)) * (1 + share if action == "BUY" else 1 - share)
            nearest = reference.nearest_tick(float(target), tick)
            if not _is_tick_multiple(got, tick):
                off_tick += 1
            if (action == "BUY" and got < ltp) or (action == "SELL" and got > ltp):
                wrong_side += 1
            if Decimal(repr(got)) not in nearest:
                not_nearest += 1
                if not_nearest <= 3:
                    check.note(
                        f"{action} {kind} ltp {ltp} tick {tick}: got {got}, nearest {[float(n) for n in nearest]}"
                    )
        check.near("off_tick", off_tick, 0, "prices")
        check.near("wrong_side_of_ltp", wrong_side, 0, "prices")
        check.near("not_nearest_tick", not_nearest, 0, "prices")

    return body


NIFTY_CE = contract(
    OPTION_SYMBOL,
    "NFO",
    "NIFTY",
    expiry="30-DEC-26",
    strike=24000.0,
    lotsize=NIFTY_LOT,
    instrumenttype="CE",
    tick_size=0.05,
)


def _options_order_service() -> ModuleType:
    # The app imports restx_api before any order service; importing this service first is a circular import.
    importlib.import_module("restx_api")
    return importlib.import_module("services.place_options_order_service")


class OrderRecorder:
    """Stands in for the broker: records each child order's quantity and fills it."""

    def __init__(self) -> None:
        self.quantities: list[int] = []

    def place_order_api(
        self, order_data: Mapping[str, Any], _auth: Any
    ) -> tuple[Any, dict[str, Any], str]:
        self.quantities.append(int(order_data["quantity"]))
        return SimpleNamespace(status=200), {"status": "success"}, f"eval-{len(self.quantities)}"

    def place_order(
        self, *, order_data: Mapping[str, Any], **_: Any
    ) -> tuple[bool, dict[str, Any], int]:
        self.quantities.append(int(order_data["quantity"]))
        return True, {"status": "success", "orderid": f"eval-{len(self.quantities)}"}, 200


def _option_symbol(**_: Any) -> tuple[bool, dict[str, Any], int]:
    return (
        True,
        {
            "status": "success",
            "symbol": OPTION_SYMBOL,
            "exchange": "NFO",
            "underlying_ltp": 24000.0,
        },
        200,
    )


def _whole_lots(
    check: Check, path: str, recorder: OrderRecorder, parent: int, refusal: str | None
) -> None:
    """Whole lots summing to the parent, or a refusal that names the lot size; any other refusal hides the answer."""
    placed = recorder.quantities
    check.note(f"{path}: placed {placed}" if placed else f"{path}: refused with {refusal!r}")
    if not placed:
        check.holds(
            f"{path}: refused for a reason other than lots: {refusal}",
            "lot" in (refusal or "").lower(),
        )
        return
    check.same(f"{path}: units placed", sum(placed), parent)
    odd = [quantity for quantity in placed if quantity % NIFTY_LOT]
    check.holds(f"{path}: children {odd} are not whole lots of {NIFTY_LOT}", not odd)


def _refusal(ok: bool, response: Mapping[str, Any]) -> str | None:
    return None if ok else str(response.get("message"))


SPLIT = {"quantity": 150, "splitsize": 100}


def check_split_order_whole_lots(check: Check) -> None:
    """A two-lot split order with a split size of 100 units sends whole lots, or none."""
    import services.split_order_service as split

    seed_symbols(NIFTY_CE)
    recorder = OrderRecorder()
    data = {
        "symbol": OPTION_SYMBOL,
        "exchange": "NFO",
        "action": "BUY",
        "pricetype": "MARKET",
        "product": "NRML",
        "strategy": "eval",
        **SPLIT,
    }
    with swapped(
        (split, "get_analyze_mode", lambda: False),
        (split, "import_broker_module", lambda _name: recorder),
        (split, "get_order_rate_limit", lambda: 0.0),
        (split, "bus", SimpleNamespace(publish=lambda *_a, **_k: None)),
    ):
        ok, response, _status = split.split_order_with_auth(dict(data), "token", "fake", dict(data))
    _whole_lots(check, "splitorder", recorder, SPLIT["quantity"], _refusal(ok, response))


def check_options_order_split_whole_lots(check: Check) -> None:
    options = _options_order_service()

    seed_symbols(NIFTY_CE)
    recorder = OrderRecorder()
    data = {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "offset": "ATM",
        "option_type": "CE",
        "action": "BUY",
        "pricetype": "MARKET",
        "product": "NRML",
        "strategy": "eval",
        **SPLIT,
    }
    with swapped(
        (options, "get_option_symbol", _option_symbol),
        (options, "place_order", recorder.place_order),
        (options, "get_order_rate_limit", lambda: 0.0),
        (options, "get_analyze_mode", lambda: False),
        (options, "bus", SimpleNamespace(publish=lambda *_a, **_k: None)),
    ):
        ok, response, _status = options.place_options_order(dict(data), "eval", "token", "fake")
    _whole_lots(check, "optionsorder", recorder, SPLIT["quantity"], _refusal(ok, response))


def check_multiorder_leg_split_whole_lots(check: Check) -> None:
    import services.options_multiorder_service as multi

    seed_symbols(NIFTY_CE)
    recorder = OrderRecorder()
    leg = {
        "offset": "ATM",
        "option_type": "CE",
        "action": "BUY",
        "pricetype": "MARKET",
        "product": "NRML",
        **SPLIT,
    }
    common = {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "strategy": "eval",
    }
    with swapped(
        (multi, "resolve_leg_symbol", lambda *_a, **_k: _option_symbol()),
        (multi, "place_order", recorder.place_order),
        (multi, "get_order_rate_limit", lambda: 0.0),
        (multi, "get_analyze_mode", lambda: False),
    ):
        result = multi.resolve_and_place_leg(leg, common, "eval", 0, 1, "token", "fake", 24000.0)
    _whole_lots(
        check,
        "optionsmultiorder leg",
        recorder,
        SPLIT["quantity"],
        _refusal(result.get("status") == "success", result),
    )


def check_flow_options_lots_to_units(check: Check) -> None:
    """A Flow options node's quantity is in lots; it sends lots times the contract's lot size."""
    import services.flow_executor_service as flow
    from services.flow_openalgo_client import FlowOpenAlgoClient

    seed_symbols(NIFTY_CE)
    recorder = OrderRecorder()

    def place_options_order(
        order_data: Mapping[str, Any], **_: Any
    ) -> tuple[bool, dict[str, Any], int]:
        return recorder.place_order(order_data=order_data)

    executor = flow.NodeExecutor(FlowOpenAlgoClient("eval"), flow.WorkflowContext(), [])
    node = {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiryType": "30DEC26",
        "offset": "ATM",
        "optionType": "CE",
        "action": "BUY",
        "quantity": 2,
        "priceType": "MARKET",
        "product": "NRML",
    }
    with swapped((_options_order_service(), "place_options_order", place_options_order)):
        result = executor.execute_options_order(node)
    if not check.holds(f"the node refused: {result.get('message')}", len(recorder.quantities) == 1):
        return
    check.near("units_sent", recorder.quantities[0], 2 * NIFTY_LOT, "units")


def _freeze_cap_payload(underlying: str, lots: int) -> dict[str, Any]:
    leg = {
        "segment": "options",
        "position": "S",
        "lots": lots,
        "option_type": "CE",
        "strike_mode": "atm",
        "atm_offset": "ATM",
        "expiry": "weekly",
    }
    return {
        "name": "Freeze cap eval",
        "underlying": underlying,
        "underlying_exchange": "NSE_INDEX",
        "strategy_type": "intraday",
        "entry_time": "09:20",
        "exit_time": "15:10",
        "legs": [leg, {**leg, "option_type": "PE"}],
    }


def check_strategy_batch_freeze_lot_cap(check: Check) -> None:
    """A batch leg may reach floor(freeze quantity / lot size), and no farther (#2331)."""
    import blueprints.strategy_module as strategy_module
    import database.qty_freeze_db as qty_freeze_db
    from services.strategy_module import symbol_resolver

    freeze_quantities = {"NIFTY": 1800, "BANKNIFTY": 900, "BHEL": 78750}
    lot_sizes = {"NIFTY": 65, "BANKNIFTY": 30, "BHEL": 2625}
    with swapped(
        (
            qty_freeze_db,
            "get_freeze_qty",
            lambda symbol, _exchange: freeze_quantities.get(str(symbol).upper(), 0),
        ),
        (
            symbol_resolver,
            "max_lot_size_for",
            lambda symbol, _exchange: lot_sizes.get(str(symbol).upper()),
        ),
    ):
        for underlying, cap in (("NIFTY", 27), ("BANKNIFTY", 30), ("BHEL", 30)):
            accepted, error = strategy_module.validate_strategy_config(
                _freeze_cap_payload(underlying, cap)
            )
            if not check.holds(f"{underlying} {cap} lots refused: {error}", accepted is not None):
                continue
            rejected, error = strategy_module.validate_strategy_config(
                _freeze_cap_payload(underlying, cap + 1)
            )
            check.holds(f"{underlying} {cap + 1} lots was accepted", rejected is None)
            check.holds(
                f"{underlying} refusal does not name lots: {error}",
                error is not None and "lots" in error.lower(),
            )


PRICE_NAME = re.compile(r"(price|prc|ltp|avg|rate|value|close|open|high|low)", re.IGNORECASE)


def _text(node: ast.AST) -> str:
    return ast.unparse(node)


def _scales_by_hundred(node: ast.AST) -> bool:
    if not isinstance(node, ast.BinOp):
        return False
    if isinstance(node.op, ast.Div):
        return isinstance(node.right, ast.Constant) and node.right.value in (100, 100.0)
    if isinstance(node.op, ast.Mult):
        return any(
            isinstance(side, ast.Constant) and side.value == 0.01
            for side in (node.left, node.right)
        )
    return False


def _price_threshold(test: ast.AST) -> bool:
    if not isinstance(test, ast.Compare) or not any(
        isinstance(op, ast.Gt | ast.GtE | ast.Lt | ast.LtE) for op in test.ops
    ):
        return False
    sides = [test.left, *test.comparators]
    has_cut = any(
        isinstance(side, ast.Constant)
        and isinstance(side.value, int | float)
        and not isinstance(side.value, bool)
        and side.value >= 100
        for side in sides
    )
    return has_cut and any(
        PRICE_NAME.search(_text(side)) for side in sides if not isinstance(side, ast.Constant)
    )


def unit_guesses(sources: Iterable[tuple[str, str]]) -> list[str]:
    """``path:line`` of every branch that rescales a price by 100 depending on how large it is."""
    found = []
    for path, source in sources:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.If | ast.IfExp) or not _price_threshold(node.test):
                continue
            branches = (
                [*node.body, *node.orelse] if isinstance(node, ast.If) else [node.body, node.orelse]
            )
            if any(_scales_by_hundred(inner) for branch in branches for inner in ast.walk(branch)):
                found.append(f"{path}:{node.lineno}")
    return found


HISTORIC_GUESS = (
    "def f(price):\n    if price > 100:\n        price = price / 100\n    return price\n"
)


def check_no_value_threshold_unit_guess(check: Check) -> None:
    """No broker plugin decides paise or rupees from how large a price is (#1958, #2172)."""
    check.holds(
        "the scan misses the pattern #1958 shipped",
        unit_guesses([("canary.py", HISTORIC_GUESS)]) == ["canary.py:2"],
    )
    broker = REPO / "broker"
    sources = (
        (str(path.relative_to(REPO)), path.read_text(encoding="utf-8"))
        for path in sorted(broker.rglob("*.py"))
    )
    found = unit_guesses(sources)
    check.note(f"guesses: {found[:10]}")
    check.near("unit_guesses", len(found), 0, "branches")


def specs() -> list[Spec]:
    return [
        Spec(
            "tick-rounding-paise",
            "A price rounds to the nearest multiple of an exchange tick of a paisa or more.",
            UNITS,
            tick_rounding(sub_paise=False),
            (915, 1982),
        ),
        Spec(
            "tick-rounding-below-paise",
            "A currency or crypto tick below a paisa (0.0025, 0.0001) keeps its digits; rounding to 2 places moves the price off the tick.",
            UNITS,
            tick_rounding(sub_paise=True),
            (915, 1982),
        ),
        Spec(
            "protected-price-slabs",
            "A market order's protected limit follows the published slab table for its price and instrument.",
            UNITS,
            check_protected_price_slabs,
        ),
        Spec(
            "protected-price-property-paise",
            "Over generated prices, ticks of a paisa or more and every slab: a tick multiple, the nearest one, never on the wrong side of the LTP.",
            UNITS,
            protected_price_property(PAISE_TICKS),
        ),
        Spec(
            "protected-price-property-below-paise",
            "The same property with ticks below a paisa; a BUY limit below the LTP never fills as protection.",
            UNITS,
            protected_price_property(SUB_PAISE_TICKS),
        ),
        Spec(
            "splitorder-whole-lots",
            "Every child of a split F&O order is a whole number of lots, or the split is refused before anything is sent.",
            UNITS,
            check_split_order_whole_lots,
        ),
        Spec(
            "optionsorder-split-whole-lots",
            "The options order's split sends whole lots, or refuses.",
            UNITS,
            check_options_order_split_whole_lots,
        ),
        Spec(
            "multiorder-leg-split-whole-lots",
            "An options multi-order leg's split sends whole lots, or refuses.",
            UNITS,
            check_multiorder_leg_split_whole_lots,
        ),
        Spec(
            "strategy-batch-freeze-lot-cap",
            "A batch strategy leg stops at floor(freeze quantity / lot size), so a sub-50 index cannot validate an order the exchange refuses.",
            UNITS,
            check_strategy_batch_freeze_lot_cap,
            (2331,),
        ),
        Spec(
            "flow-options-lots-to-units",
            "A Flow options node sends lots times the lot size, never the lot count as units or units times lots.",
            UNITS,
            check_flow_options_lots_to_units,
            (786,),
        ),
        Spec(
            "no-value-threshold-unit-guess",
            "No broker plugin converts paise by testing a price against a threshold, the guess behind #1958 and #2172.",
            UNITS,
            check_no_value_threshold_unit_guess,
            (1958, 2172, 868, 1684),
        ),
    ]


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    return run_suite(ctx, specs())
