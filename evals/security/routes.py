"""Every route the built app serves, as plain records: its rule, methods, view, rate limits and dispatch.

A route here is one URL rule with its endpoint. :func:`observe` reads them all
from the app's URL map, so the inventory is compared with what the app really
registers, not with what a source scan finds. Socket.IO namespaces are read
from the server's handler table the same way.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from flask import Flask
from werkzeug.exceptions import HTTPException
from werkzeug.routing import Rule

REPO = Path(__file__).resolve().parents[2]
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_IGNORED_METHODS = frozenset({"HEAD", "OPTIONS"})
SAMPLE_TEXT = "probe"


@dataclass(frozen=True)
class Route:
    """One URL rule of the app.

    ``served_by`` maps each method to the endpoint that answers it: another
    endpoint when an earlier rule with the same path shadows this one.
    ``limits`` maps each method to its rate limits, as ``limits`` writes them.
    """

    rule: str
    endpoint: str
    methods: tuple[str, ...]
    url: str
    source: str
    served_by: Mapping[str, str] = field(default_factory=dict)
    limits: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.endpoint} {self.rule}"

    @property
    def unsafe_methods(self) -> tuple[str, ...]:
        return tuple(method for method in self.methods if method in UNSAFE_METHODS)


@dataclass(frozen=True)
class SocketNamespace:
    """A Socket.IO namespace and the events it handles."""

    namespace: str
    events: tuple[str, ...]


def _sample_value(converter: Any) -> Any:
    kind = type(converter).__name__
    if "Integer" in kind:
        return 1
    if "Float" in kind:
        return 1.5
    if "UUID" in kind:
        return uuid.UUID(int=1)
    if "Any" in kind:
        return sorted(converter.items)[0]
    return SAMPLE_TEXT


def sample_url(app: Flask, rule: Rule) -> str:
    """A concrete URL for ``rule`` itself, each variable filled with a harmless sample.

    Built from the rule, not through its endpoint: an endpoint served by several
    rules (``/agent/automations/<any(builtin):bot>`` and ``.../<int:bot>``) would
    otherwise be built by whichever rule the map tries first, and Werkzeug 3's
    integer converter raises on another rule's sample instead of passing it on.
    """
    values = {name: _sample_value(conv) for name, conv in rule._converters.items()}
    built = rule.build(values, append_unknown=False)
    if built is None:
        raise ValueError(f"{rule.rule} cannot be built from its own samples")
    return "/" + built[1].lstrip("/")


def _served_by(app: Flask, url: str, method: str) -> str:
    adapter = app.url_map.bind("openalgo.test")
    try:
        endpoint, _values = adapter.match(url.split("?", 1)[0], method=method)
    except HTTPException as exc:
        return f"<{type(exc).__name__}>"
    return str(endpoint)


def handler_source(view: Any) -> str:
    target = inspect.unwrap(view)
    view_class = getattr(view, "view_class", None)
    if view_class is not None:
        target = view_class
    try:
        path = Path(inspect.getsourcefile(target) or "")
        line = inspect.getsourcelines(target)[1]
    except (OSError, TypeError):
        return "?"
    name = getattr(target, "__qualname__", "")
    try:
        return f"{path.resolve().relative_to(REPO).as_posix()}:{line} {name}".rstrip()
    except ValueError:
        return f"{path.name}:{line} {name}".rstrip()


def source_for(app: Flask, method: str, url: str) -> str:
    """The file, line and function of the view that answers ``method url``, or the URL when none does."""
    path = url.split("?", 1)[0]
    try:
        endpoint, _args = app.url_map.bind("localhost").match(path, method=method)
    except HTTPException:
        return path
    view = app.view_functions.get(str(endpoint))
    return handler_source(view) if view is not None else str(endpoint)


def error_handler_source(app: Flask, blueprint: str | None, error: type[Exception] | int) -> str:
    """The file, line and function of the handler registered for ``error``, or ``"?"``."""
    by_code = app.error_handler_spec.get(blueprint, {})
    for code, handlers in by_code.items():
        for registered, handler in handlers.items():
            if (isinstance(error, int) and code == error) or (
                isinstance(error, type) and issubclass(error, registered)
            ):
                return handler_source(handler)
    return "?"


def view_callables(view: Any) -> list[Any]:
    """The view and, for a class-based view, each of its method handlers."""
    found = [view]
    view_class = getattr(view, "view_class", None)
    for method in getattr(view_class, "methods", None) or ():
        handler = getattr(view_class, method.lower(), None)
        if handler is not None:
            found.append(handler)
    return found


def _limit_text(limit: Any) -> str:
    return str(limit.limit)


def route_limits(
    app: Flask, endpoint: str, methods: Iterable[str], url: str = "/"
) -> dict[str, tuple[str, ...]]:
    """Each method's rate limits as Flask-Limiter would apply them, read from the limiter.

    A limit computed per request is computed for a bare request to ``url``.
    """
    from flask_limiter.util import get_qualified_name

    from limiter import limiter

    manager = limiter.limit_manager
    view = app.view_functions.get(endpoint)
    names = [get_qualified_name(target) for target in view_callables(view)] if view else []
    blueprint = endpoint.rpartition(".")[0]
    per_method: dict[str, tuple[str, ...]] = {}
    for method in methods:
        with app.test_request_context(url, method=method):
            runtime: list[Any] = [
                limit for name in names for limit in manager.decorated_limits(name)
            ]
            if blueprint:
                runtime.extend(manager.blueprint_limits(app, blueprint))
            runtime.extend(manager.default_limits)
            applies = {
                _limit_text(limit)
                for limit in runtime
                if not limit.methods or method.lower() in limit.methods
            }
        per_method[method] = tuple(sorted(applies))
    return per_method


def observe(app: Flask) -> list[Route]:
    """Every rule the app registers, sorted by rule then endpoint."""
    found: list[Route] = []
    for rule in sorted(app.url_map.iter_rules(), key=lambda r: (r.rule, r.endpoint)):
        methods = tuple(sorted(set(rule.methods or ()) - _IGNORED_METHODS))
        url = sample_url(app, rule)
        view = app.view_functions.get(rule.endpoint)
        found.append(
            Route(
                rule=rule.rule,
                endpoint=rule.endpoint,
                methods=methods,
                url=url,
                source=handler_source(view) if view is not None else "?",
                served_by={method: _served_by(app, url, method) for method in methods},
                limits=route_limits(app, rule.endpoint, methods, url),
            )
        )
    return found


def socket_namespaces() -> list[SocketNamespace]:
    """Every Socket.IO namespace with its events, from the server's handler table."""
    from extensions import socketio

    handlers: dict[str, dict[str, Any]] = getattr(socketio.server, "handlers", {}) or {}
    return [
        SocketNamespace(namespace, tuple(sorted(events)))
        for namespace, events in sorted(handlers.items())
    ]
