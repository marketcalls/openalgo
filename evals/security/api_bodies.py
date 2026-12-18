"""A well-formed request body for an ``/api/v1`` endpoint, built from the schema it loads.

An invalid key proves the key check only when everything else in the request
would pass, because most endpoints validate the body before they look at the
key. So each resource method's source is read for the marshmallow schema it
calls ``load`` on, and a body is built that the schema accepts. A field the
generic rules cannot satisfy is given in ``api_bodies.json``.
"""

from __future__ import annotations

import ast
import inspect
import json
import textwrap
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from marshmallow import Schema, fields, validate

HERE = Path(__file__).resolve().parent
OVERRIDES = HERE / "api_bodies.json"

#: Values for string fields that carry a meaning, by field name.
NAMED: Mapping[str, Any] = {
    "symbol": "SBIN",
    "underlying": "NIFTY",
    "exchange": "NSE",
    "underlying_exchange": "NSE_INDEX",
    "action": "BUY",
    "product": "MIS",
    "pricetype": "MARKET",
    "price_type": "MARKET",
    "strategy": "evals",
    "interval": "D",
    "date": "2026-12-01",
    "start_date": "2026-11-01",
    "end_date": "2026-12-01",
    "expiry_date": "30DEC26",
    "quantity": "1",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
    "orderid": "1",
    "order_id": "1",
    "query": "SBIN",
    "instrumenttype": "options",
    "offset": "ATM",
    "option_type": "CE",
    "mode": "analyze",
    "message": "evals",
    "username": "evals",
}


def overrides() -> dict[str, dict[str, Any]]:
    """Bodies written by hand, by endpoint and method, for schemas the rules cannot fill."""
    raw = json.loads(OVERRIDES.read_text(encoding="utf-8"))
    return {key: value for key, value in raw.items() if not key.startswith("_")}


def _choice(validators: list[Any]) -> Any:
    for check in validators:
        if isinstance(check, validate.OneOf):
            return sorted(check.choices, key=str)[0]
        if isinstance(check, validate.Equal):
            return check.comparable
    return None


def _range_value(validators: list[Any], default: float) -> float:
    for check in validators:
        if isinstance(check, validate.Range):
            if check.min is not None:
                return check.min if check.min_inclusive else check.min + 1
            if check.max is not None:
                return min(default, check.max)
    return default


def _string_value(name: str, validators: list[Any]) -> str:
    value = str(NAMED.get(name, "evals"))
    for check in validators:
        if isinstance(check, validate.Length) and check.min and len(value) < check.min:
            value = value.ljust(check.min, "x")
    return value


def field_value(name: str, field: fields.Field, api_key: str) -> Any:
    """A value ``field`` accepts, chosen by its validators, its type and its name."""
    if name == "apikey":
        return api_key
    validators = list(getattr(field, "validators", []) or [])
    chosen = _choice(validators)
    if chosen is not None:
        return chosen
    if isinstance(field, fields.Nested):
        nested = field.schema
        return [body_for(nested, api_key)] if field.many else body_for(nested, api_key)
    if isinstance(field, fields.List):
        return [field_value(name, field.inner, api_key)]
    if isinstance(field, fields.Boolean):
        return False
    if isinstance(field, fields.Integer):
        return int(_range_value(validators, 1))
    if isinstance(field, fields.Number):
        return float(_range_value(validators, 1.0))
    if isinstance(field, fields.Date | fields.DateTime):
        return str(NAMED.get(name, "2026-12-01"))
    if isinstance(field, fields.Dict):
        return {}
    return _string_value(name, validators)


def body_for(schema: Schema, api_key: str) -> dict[str, Any]:
    """Every required field of ``schema``, filled; optional ones are left out."""
    body: dict[str, Any] = {}
    for name, field in schema.fields.items():
        key = field.data_key or name
        if field.required or name == "apikey":
            body[key] = field_value(name, field, api_key)
    return body


def _loaded_names(method: Any) -> list[str]:
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(method)))
    except (OSError, TypeError, SyntaxError):
        return []
    found: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "load"
            and isinstance(node.func.value, ast.Name)
        ):
            found.append(node.func.value.id)
    return found


def _local_schemas(method: Any) -> dict[str, str]:
    """``name = SomeSchema()`` assignments inside the method, name to class name."""
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(method)))
    except (OSError, TypeError, SyntaxError):
        return {}
    local: dict[str, str] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            local[node.targets[0].id] = node.value.func.id
    return local


def schemas_loaded(method: Any) -> list[Schema]:
    """The schemas a resource method validates its request with, in the order it loads them."""
    module = inspect.getmodule(method)
    names = vars(module) if module is not None else {}
    local = _local_schemas(method)
    found: list[Schema] = []
    for name in _loaded_names(method):
        candidate = names.get(name)
        if candidate is None and name in local:
            schema_class = names.get(local[name])
            candidate = schema_class() if isinstance(schema_class, type) else None
        if isinstance(candidate, Schema):
            found.append(candidate)
    return found


def bodies(view: Any, method: str, api_key: str, endpoint: str) -> list[dict[str, Any]]:
    """Candidate bodies for one endpoint and method: a hand-written one, else one per schema."""
    written = overrides().get(f"{method} {endpoint}")
    if written is not None:
        return [{**written, "apikey": api_key}]
    view_class = getattr(view, "view_class", None)
    handler = getattr(view_class, method.lower(), None) if view_class is not None else None
    schemas = schemas_loaded(handler) if handler is not None else []
    return [body_for(schema, api_key) for schema in schemas] or [{"apikey": api_key}]
