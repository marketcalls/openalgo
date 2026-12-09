"""Every broker plugin refuses an order field it cannot map, never defaults it (#2389, #689).

A plugin used to look its order type up with ``.get(pricetype, "MARKET")``, so a
stop-loss whose type it did not recognise went to the exchange as a market
order with its trigger dropped. The maps are found by reading each plugin's
source, so a plugin added later is held to the same rule without a change here.
"""

import ast
import importlib
import inspect
from dataclasses import dataclass
from pathlib import Path

import pytest

from utils.constants import (
    VALID_ACTIONS,
    VALID_EXCHANGES,
    VALID_PRICE_TYPES,
    VALID_PRODUCT_TYPES,
)
from utils.order_fields import OrderField, UnsupportedOrderField

ROOT = Path(__file__).resolve().parent.parent
BROKER_DIR = ROOT / "broker"
PLUGINS = sorted(p.parent.name for p in BROKER_DIR.glob("*/plugin.json"))

VALID = {
    OrderField.PRICE_TYPE: VALID_PRICE_TYPES,
    OrderField.PRODUCT: VALID_PRODUCT_TYPES,
    OrderField.ACTION: VALID_ACTIONS,
}
INVALID = {
    OrderField.PRICE_TYPE: [None, "", "UNKNOWN", "STOPLOSS", "SLM"],
    OrderField.PRODUCT: [None, "", "UNKNOWN", "DELIVERY"],
    OrderField.ACTION: [None, "", "UNKNOWN", "HOLD"],
    OrderField.EXCHANGE: [None, "", "UNKNOWN", "EXCHANGE"],
    OrderField.VALIDITY: [None, "", "UNKNOWN", "FOREVER"],
}
SAMPLE_EXCHANGES = ("NSE", "BSE", "NFO", "BFO", "CDS", "MCX")

# Valid OpenAlgo values a broker cannot take. Each is refused with the
# broker's own reason, never sent as something else.
REFUSED_ON_PURPOSE = {
    ("paytm", "map_order_product", "NRML"),
}

# Plugins without a refusing map for a field, and why that is safe.
NO_MAP_FOR = {
    ("deltaexchange", OrderField.PRODUCT): "Delta Exchange orders carry no product field.",
}


@dataclass(frozen=True)
class OrderMap:
    plugin: str
    module: str
    function: str
    field: OrderField

    def __str__(self) -> str:
        return f"{self.plugin}.{self.function}"


def _refused_fields(function: ast.FunctionDef) -> set[OrderField]:
    fields = set()
    for call in ast.walk(function):
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "map_or_refuse"
        ):
            continue
        field = call.args[2] if len(call.args) > 2 else None
        field = field or next((k.value for k in call.keywords if k.arg == "field"), None)
        assert isinstance(field, ast.Attribute), ast.unparse(call)
        fields.add(OrderField[field.attr])
    return fields


def _discover() -> list[OrderMap]:
    found = []
    for path in sorted(BROKER_DIR.glob("*/mapping/*.py")):
        module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                for field in _refused_fields(node):
                    found.append(OrderMap(path.parent.parent.name, module, node.name, field))
    return found


ORDER_MAPS = _discover()


def _results(order_map: OrderMap, value: object) -> list[object]:
    function = getattr(importlib.import_module(order_map.module), order_map.function)
    if "exchange" in list(inspect.signature(function).parameters)[1:]:
        return [function(value, exchange=exchange) for exchange in SAMPLE_EXCHANGES]
    return [function(value)]


def _cases(values_by_field):
    return [
        pytest.param(order_map, value, id=f"{order_map}-{value}")
        for order_map in ORDER_MAPS
        for value in values_by_field.get(order_map.field, ())
    ]


def test_every_plugin_is_found():
    assert len(PLUGINS) >= 39
    assert {m.plugin for m in ORDER_MAPS} <= set(PLUGINS)


@pytest.mark.parametrize("plugin", PLUGINS)
@pytest.mark.parametrize("field", [OrderField.PRICE_TYPE, OrderField.PRODUCT])
def test_every_plugin_refuses_an_order_type_or_product_it_cannot_map(plugin, field):
    refused = {m.field for m in ORDER_MAPS if m.plugin == plugin}
    if (plugin, field) in NO_MAP_FOR:
        assert field not in refused, f"{plugin} maps {field} now: drop it from NO_MAP_FOR"
        return
    assert field in refused, f"{plugin} has no {field} map that refuses what it cannot map"


@pytest.mark.parametrize(("order_map", "value"), _cases(VALID))
def test_a_valid_value_maps_or_is_refused_with_the_broker_reason(order_map, value):
    try:
        results = _results(order_map, value)
    except UnsupportedOrderField as refusal:
        assert (order_map.plugin, order_map.function, value) in REFUSED_ON_PURPOSE, refusal
        assert refusal.declared, f"{order_map} refuses {value} without saying why"
        return
    assert (order_map.plugin, order_map.function, value) not in REFUSED_ON_PURPOSE
    assert all(result not in (None, "") for result in results), results


@pytest.mark.parametrize(("order_map", "value"), _cases(INVALID))
def test_an_unknown_value_is_refused_never_defaulted(order_map, value):
    with pytest.raises(UnsupportedOrderField) as refused:
        _results(order_map, value)
    assert not refused.value.declared


@pytest.mark.parametrize(
    "order_map", [m for m in ORDER_MAPS if m.field is OrderField.ACTION], ids=str
)
def test_buy_and_sell_never_map_to_the_same_side(order_map):
    assert _results(order_map, "BUY")[0] != _results(order_map, "SELL")[0]


# --- static scan ------------------------------------------------------------------

ORDER_VOCABULARY = [
    set(VALID_PRICE_TYPES),
    set(VALID_PRODUCT_TYPES),
    set(VALID_ACTIONS),
    set(VALID_EXCHANGES),
    {"DAY", "IOC", "GTC"},
]
INBOUND = "Reads the broker's reply back into OpenAlgo's words; nothing is sent."
MARGIN = "Estimates margin for the margin calculator; no order is sent."
MARKET_DATA = "Builds a quote or history request; no order is sent."
LOOKUP = "Finds reference data for a contract; an exchange with no entry finds nothing."

# ``.get(key, default)`` on an order map in broker/*/mapping/, by file and function.
DEFAULT_ALLOWED = {
    ("aliceblue/mapping/transform_data.py", "reverse_map_product_type"): INBOUND,
    ("aliceblue/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("angel/mapping/margin_data.py", "map_product_type"): MARGIN,
    ("angel/mapping/margin_data.py", "map_order_type"): MARGIN,
    ("arrow/mapping/exchange.py", "to_arrow_history_exchange"): MARKET_DATA,
    ("arrow/mapping/margin_data.py", "_map_margin_product"): MARGIN,
    ("definedge/mapping/transform_data.py", "reverse_map_price_type"): INBOUND,
    ("dhan/mapping/margin_data.py", "map_product_type_for_margin"): MARGIN,
    ("dhan_sandbox/mapping/margin_data.py", "map_product_type_for_margin"): MARGIN,
    ("hdfcsecurities/mapping/transform_data.py", "_underlying_row"): LOOKUP,
    ("hdfcsecurities/mapping/transform_data.py", "_is_index_underlying"): LOOKUP,
    ("hdfcsecurities/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("hdfcsky/mapping/margin_data.py", "to_segment"): MARGIN,
    ("hdfcsky/mapping/transform_data.py", "to_oa_exchange"): INBOUND,
    ("hdfcsky/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("iiflcapital/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("indmoney/mapping/margin_data.py", "map_exchange_type"): MARGIN,
    ("indmoney/mapping/margin_data.py", "map_product_type"): MARGIN,
    ("indmoney/mapping/margin_data.py", "map_segment"): MARGIN,
    ("indmoney/mapping/transform_data.py", "map_exchange"): INBOUND,
    ("mstock/mapping/margin_data.py", "map_product_type"): MARGIN,
    ("nuvama/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("nuvama/mapping/transform_data.py", "reverse_map_product_type"): INBOUND,
    ("pocketful/mapping/transform_data.py", "reverse_map_order_type"): INBOUND,
    ("rupeezy/mapping/exchange.py", "to_oa_index_symbol"): INBOUND,
    ("samco/mapping/margin_data.py", "transform_margin_position"): MARGIN,
    ("samco/mapping/transform_data.py", "reverse_map_product_type"): INBOUND,
    ("zerodha/mapping/margin_data.py", "map_product_type"): MARGIN,
    ("zerodha/mapping/margin_data.py", "map_order_type"): MARGIN,
}


def _string_keys(node: ast.Dict) -> set[str]:
    return {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}


def _is_order_map(keys: set[str] | None) -> bool:
    return keys is not None and any(len(keys & words) >= 2 for words in ORDER_VOCABULARY)


def _dicts_assigned(tree: ast.AST) -> dict[str, set[str]]:
    return {
        target.id: _string_keys(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _defaulted_lookups(function: ast.FunctionDef, module_dicts: dict[str, set[str]]):
    local_dicts = {**module_dicts, **_dicts_assigned(function)}
    for call in ast.walk(function):
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "get"
            and len(call.args) == 2
        ):
            continue
        receiver = call.func.value
        keys: set[str] | None
        if isinstance(receiver, ast.Dict):
            keys = _string_keys(receiver)
        elif isinstance(receiver, ast.Name):
            keys = local_dicts.get(receiver.id)
        else:
            keys = None
        key, default = call.args
        if not _is_order_map(keys):
            continue
        if isinstance(default, ast.Constant) and default.value is None:
            continue
        if ast.dump(default) == ast.dump(key):
            continue
        yield call


def _scan() -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for path in sorted(BROKER_DIR.glob("*/mapping/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        module_dicts = {
            target.id: _string_keys(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        where = path.relative_to(BROKER_DIR).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for call in _defaulted_lookups(node, module_dicts):
                    found.setdefault((where, node.name), []).append(
                        f"line {call.lineno}: {ast.unparse(call)}"
                    )
    return found


def test_no_order_map_falls_back_to_a_default():
    found = _scan()
    unexplained = {where: calls for where, calls in found.items() if where not in DEFAULT_ALLOWED}
    assert not unexplained, (
        "An order map falls back to a default, which sends an order the trader did not "
        f"place. Use utils.order_fields.map_or_refuse instead: {unexplained}"
    )


def test_every_allowed_default_still_exists():
    assert set(DEFAULT_ALLOWED) <= set(_scan())
