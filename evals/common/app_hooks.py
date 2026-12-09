"""``create_app``'s own configuration and request hooks, applied to a suite's blueprint app.

A suite that tests sign-in needs what ``app.py`` wraps around every request:
the session cookie settings derived from ``HOST_SERVER``, the hook that clears
a session a logout ended, the daily rollover check. Building the whole app
imports every blueprint, and some of those start schedulers and read the
strategy folders at import. Copying the hooks would test a copy. So they are
read from ``app.py`` itself and run as written:

- the configuration: each statement of ``create_app`` that reads nothing but
  ``os``, the app and the values earlier such statements set (the secret key,
  the cookie and CSRF settings);
- the hooks a suite names: functions ``create_app`` registers with
  ``@app.before_request`` or ``@app.errorhandler(code)``, registered the same
  way, in ``app.py``'s order.

A hook that starts reading a name this module does not provide fails loudly
with a NameError on its first request, rather than passing untested.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from flask import Flask

APP_PY = Path(__file__).resolve().parents[2] / "app.py"

#: What a configuration statement may read besides the names earlier ones set.
_CONFIG_READS = frozenset({"os", "app", "int", "len", "str", "ValueError", "RuntimeError"})


class LiftError(LookupError):
    """``app.py`` no longer has a part a suite asked for."""


def _create_app(source: str) -> ast.FunctionDef:
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name == "create_app":
            return node
    raise LiftError("app.py has no create_app")


def _names(node: ast.AST, context: type[ast.expr_context]) -> set[str]:
    return {
        child.id
        for child in ast.walk(node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, context)
    }


def configuration(function: ast.FunctionDef) -> list[ast.stmt]:
    """The statements of ``create_app`` that only read the environment and configure the app."""
    kept: list[ast.stmt] = []
    known = set(_CONFIG_READS)
    for statement in function.body:
        if isinstance(statement, ast.FunctionDef | ast.Return):
            continue
        if _names(statement, ast.Load) <= known:
            kept.append(statement)
            known |= _names(statement, ast.Store)
    return kept


def _registration(decorator: ast.expr) -> tuple[str, Any] | None:
    """``("before_request", None)`` or ``("errorhandler", code)`` for an ``@app.`` decorator."""
    if isinstance(decorator, ast.Attribute) and decorator.attr == "before_request":
        return ("before_request", None)
    if (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr == "errorhandler"
        and decorator.args
        and isinstance(decorator.args[0], ast.Constant)
    ):
        return ("errorhandler", decorator.args[0].value)
    return None


def hooks(function: ast.FunctionDef) -> list[tuple[ast.FunctionDef, str, Any]]:
    """Every hook ``create_app`` registers, with how it registers it, in its order."""
    found = []
    for statement in function.body:
        if not isinstance(statement, ast.FunctionDef):
            continue
        for decorator in statement.decorator_list:
            registration = _registration(decorator)
            if registration is not None:
                found.append((statement, *registration))
    return found


def _compiled(node: ast.FunctionDef, namespace: dict[str, Any]) -> Any:
    bare = ast.FunctionDef(
        name=node.name,
        args=node.args,
        body=node.body,
        decorator_list=[],
        returns=node.returns,
        type_params=[],
    )
    module = ast.fix_missing_locations(ast.Module(body=[bare], type_ignores=[]))
    exec(compile(module, str(APP_PY), "exec"), namespace)  # noqa: S102  # app.py's own hook, run as written
    return namespace[node.name]


def lift_create_app(app: Flask, *, hook_names: Sequence[str] = ()) -> list[str]:
    """Apply ``create_app``'s configuration to ``app`` and register the hooks named.

    Returns the names registered, in the order they run.

    Raises:
        LiftError: When ``app.py`` has no hook of a name asked for.
    """
    from flask import session

    from utils.logging import get_logger

    function = _create_app(APP_PY.read_text(encoding="utf-8"))
    settings = ast.fix_missing_locations(ast.Module(body=configuration(function), type_ignores=[]))
    exec(compile(settings, str(APP_PY), "exec"), {"os": os, "app": app})  # noqa: S102  # create_app's own settings
    namespace: dict[str, Any] = {
        "app": app,
        "os": os,
        "session": session,
        "logger": get_logger("app"),
    }
    wanted = set(hook_names)
    registered = []
    for node, kind, code in hooks(function):
        if node.name not in wanted:
            continue
        hook = _compiled(node, namespace)
        if kind == "before_request":
            app.before_request(hook)
        else:
            app.register_error_handler(code, hook)
        registered.append(node.name)
    missing = wanted - set(registered)
    if missing:
        raise LiftError(f"create_app in app.py registers no hook named {sorted(missing)}")
    return registered
