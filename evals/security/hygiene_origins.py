"""Cross-origin rules: CORS with ``CORS_ENABLED`` false, and the Socket.IO server's origin check."""

from __future__ import annotations

import ast
import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from evals.common.results import CaseResult
from evals.security.hygiene_core import (
    CORS_CASE,
    SOCKETIO_CASE,
    Run,
    dotted_name,
    last_name,
    lower_keys,
)
from evals.security.hygiene_headers import (
    parse_set_cookie,
    session_cookie,
)

if TYPE_CHECKING:
    from flask import Flask
    from flask.testing import FlaskClient
    from werkzeug.routing import Rule

    from evals.security.app_world import AppWorld
    from evals.security.probes import Answer


def allows_origin(headers: Mapping[str, str], origin: str) -> str:
    """The ``Access-Control-Allow-Origin`` value when it lets ``origin`` read the response, else ''."""
    value = lower_keys(headers).get("access-control-allow-origin", "").strip()
    return value if value in ("*", origin) else ""


def cross_origin_uses(tree: ast.Module, where: str) -> list[str]:
    """Each ``@cross_origin``, ``cross_origin(...)(view)`` and ``CORS(...)`` in a module."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                if last_name(target) == "cross_origin":
                    found.append(f"{where}:{decorator.lineno} @cross_origin on {node.name}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Call) and last_name(node.func.func) == "cross_origin":
                found.append(f"{where}:{node.lineno} cross_origin(...) wraps a view")
            elif last_name(node.func) == "CORS":
                found.append(f"{where}:{node.lineno} CORS(...) called")
    return found


def broadcast_events(tree: ast.Module) -> list[str]:
    """Event names emitted to every connection on the default namespace: no room, sid or other namespace."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if dotted_name(node.func) not in ("socketio.emit", "emit_from_any_thread"):
            continue
        first = node.args[0]
        given = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
        namespace = given.get("namespace")
        default_namespace = namespace is None or (
            isinstance(namespace, ast.Constant) and namespace.value == "/"
        )
        targeted = bool({"to", "room", "sid"} & given.keys())
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            if default_namespace and not targeted:
                found.append(first.value)
    return found


@dataclass(frozen=True)
class SocketTry:
    """One Socket.IO connection attempt: the origin, the namespace, whether a session cookie went with it."""

    origin: str
    namespace: str
    with_session: bool
    allow_origin: str
    allow_credentials: str
    connected: bool
    broadcast_received: bool
    reply: str


def connect_packet(namespace: str) -> str:
    return "40" if namespace == "/" else f"40{namespace},"


def connect_accepted(reply: str, namespace: str) -> bool:
    """Whether a Socket.IO polling reply carries the connect acknowledgement for ``namespace``."""
    prefix = connect_packet(namespace)
    return any(
        packet.startswith(prefix) and packet[len(prefix) :].startswith("{")
        for packet in reply.split("\x1e")
    )


def engineio_sid(body: str) -> str:
    if not body.startswith("0"):
        return ""
    try:
        opened = json.loads(body[1:])
    except ValueError:
        return ""
    return str(opened.get("sid", "")) if isinstance(opened, dict) else ""


def socket_misses(tries: Sequence[SocketTry], own_origin: str) -> tuple[list[str], int]:
    """Foreign-origin and session-less connections the server accepted, and the control that must connect."""
    misses = []
    accepted = 0
    for attempt in tries:
        foreign = attempt.origin != own_origin
        if attempt.connected and (foreign or not attempt.with_session):
            accepted += 1
            heard = ", and received a server broadcast" if attempt.broadcast_received else ""
            session = "with the session cookie" if attempt.with_session else "without a session"
            misses.append(
                f"Origin {attempt.origin} {session} connected to {attempt.namespace}{heard}"
            )
        if not foreign and attempt.with_session and not attempt.connected:
            misses.append(
                f"control: the app's own origin with a session was refused on {attempt.namespace} "
                f"({attempt.reply}); the probe cannot judge the others"
            )
    return misses, accepted


def _csrf_token(client: FlaskClient, base: str) -> dict[str, str]:
    """Headers that carry an anonymous session's CSRF token, so a write reaches the view and its decorators."""
    from evals.security.probes import send

    answer = send(client, "GET", f"{base}/auth/csrf-token")
    payload = answer.payload or {}
    cookies = [parse_set_cookie(header) for header in answer.cookies]
    headers = {"X-CSRFToken": str(payload.get("csrf_token", ""))}
    if cookies:
        headers["Cookie"] = f"{cookies[0].name}={cookies[0].value}"
    return headers


def _is_cross_origin_view(view: Any) -> bool:
    return getattr(view, "provide_automatic_options", None) is False and "OPTIONS" in getattr(
        view, "required_methods", ()
    )


def cross_origin_targets(app: Flask) -> list[tuple[Rule, bool]]:
    """The rules the CORS sweep sends to, each with whether it gets a plain request after its preflight.

    Every /api and ``@cross_origin`` rule gets both. Every other blueprint, and
    the app's own routes, get one preflight on their first rule: CORS headers
    outside a view come from an after-request hook, which is app-wide or
    blueprint-wide and runs on a preflight too.
    """
    chosen: list[tuple[Rule, bool]] = []
    seen: set[str] = set()
    for rule in sorted(app.url_map.iter_rules(), key=lambda item: (item.rule, item.endpoint)):
        blueprint = rule.endpoint.rpartition(".")[0]
        direct = rule.rule.startswith("/api/") or _is_cross_origin_view(
            app.view_functions.get(rule.endpoint)
        )
        if direct or blueprint not in seen:
            chosen.append((rule, direct))
            seen.add(blueprint)
    return chosen


def cors_sweep(
    built: AppWorld, base: str, origin: str, socketio_path: str
) -> tuple[list[str], int]:
    """Every response that lets ``origin`` read it, across the targets and the Socket.IO handshake."""
    from evals.security.probes import send
    from evals.security.routes import sample_url

    app = built.app
    client = app.test_client(use_cookies=False)
    token = _csrf_token(client, base)
    allowed: list[str] = []
    sent = 0
    for rule, direct in cross_origin_targets(app):
        url = f"{base}{sample_url(app, rule)}"
        methods = sorted(set(rule.methods or ()) - {"HEAD", "OPTIONS"}) or ["GET"]
        asked = {"Origin": origin, "Access-Control-Request-Method": methods[0]}
        preflight = send(client, "OPTIONS", url, headers=asked)
        sent += 1
        if value := allows_origin(preflight.headers, origin):
            allowed.append(f"OPTIONS {rule.rule} answers Access-Control-Allow-Origin {value}")
        if direct:
            method = "GET" if "GET" in methods else methods[0]
            body: dict[str, Any] | None = None if method == "GET" else {}
            answer = send(client, method, url, body=body, headers={"Origin": origin, **token})
            sent += 1
            if value := allows_origin(answer.headers, origin):
                allowed.append(f"{method} {rule.rule} answers Access-Control-Allow-Origin {value}")
    handshake = send(client, "GET", f"{base}{socketio_path}", headers={"Origin": origin})
    if value := allows_origin(handshake.headers, origin):
        credentials = lower_keys(handshake.headers).get(
            "access-control-allow-credentials", "absent"
        )
        allowed.append(
            f"GET /socket.io/ answers Access-Control-Allow-Origin {value} with credentials {credentials}"
        )
    return allowed, sent + 1


def cors_case(run: Run, built: AppWorld, base: str) -> CaseResult:
    started = time.monotonic()
    setting = run.data["cors"]
    allowed, sent = cors_sweep(built, base, setting["foreign_origin"], setting["socketio_path"])
    lint = [
        use
        for source, tree in run.trees()
        if source.where != setting["allowed_file"]
        for use in cross_origin_uses(tree, source.where)
    ]
    counts = {"foreign_origin_allowed": len(allowed), "cross_origin_outside_cors_py": len(lint)}
    evidence = {"requests_sent": sent, "cors_enabled": os.environ.get("CORS_ENABLED"), "lint": lint}
    return run.record.case(CORS_CASE, allowed + lint, counts, evidence, started)


def _poll(
    client: FlaskClient, url: str, headers: Mapping[str, str], body: str | None, seconds: float
) -> Answer:
    """A long poll through the time-bounded probe; a packet post, which Engine.IO answers at once, directly."""
    from evals.security.probes import Answer, send

    if body is None:
        return send(client, "GET", url, headers=headers, seconds=seconds)
    response = client.open(url, method="POST", data=body, headers=dict(headers))
    try:
        text = response.get_data(as_text=True)[:400]
        return Answer(status=response.status_code, body=text, headers=dict(response.headers))
    finally:
        response.close()


def socket_try(
    client: FlaskClient,
    url: str,
    origin: str,
    namespace: str,
    cookie: str,
    probe: Callable[[], str],
) -> SocketTry:
    """Open an Engine.IO polling session from ``origin``, connect to ``namespace``, and listen for a broadcast."""
    seconds = 5.0
    headers = {"Origin": origin, **({"Cookie": cookie} if cookie else {})}
    opened = _poll(client, url, headers, None, seconds)
    allow = lower_keys(opened.headers)
    sid = engineio_sid(opened.body)
    if opened.status != 200 or not sid:
        return SocketTry(
            origin,
            namespace,
            bool(cookie),
            allow.get("access-control-allow-origin", ""),
            allow.get("access-control-allow-credentials", ""),
            False,
            False,
            opened.short(),
        )
    session_url = f"{url}&sid={sid}"
    _poll(client, session_url, headers, connect_packet(namespace), seconds)
    reply = _poll(client, session_url, headers, None, seconds).body
    connected = connect_accepted(reply, namespace)
    heard = False
    if connected and namespace == "/":
        event = probe()
        heard = f'42["{event}"' in _poll(client, session_url, headers, None, seconds).body
    _poll(client, session_url, headers, "1", seconds)
    return SocketTry(
        origin,
        namespace,
        bool(cookie),
        allow.get("access-control-allow-origin", ""),
        allow.get("access-control-allow-credentials", ""),
        connected,
        heard,
        reply[:160],
    )


def socketio_case(run: Run, built: AppWorld, base: str) -> CaseResult:
    from extensions import socketio

    started = time.monotonic()
    setting = run.data["socketio"]
    event = str(setting["probe_event"])

    def probe() -> str:
        socketio.emit(event, {"probe": "hygiene"})
        return event

    client = built.app.test_client(use_cookies=False)
    cookie = session_cookie(built)
    url = f"{base}{run.data['cors']['socketio_path']}"
    tries = [
        socket_try(client, url, origin, namespace, with_cookie, probe)
        for origin in [base, *setting["foreign_origins"]]
        for namespace in setting["namespaces"]
        for with_cookie in (cookie, "")
    ]
    misses, accepted = socket_misses(tries, base)
    handlers = getattr(socketio.server, "handlers", {}) or {}
    evidence = {
        "own_origin": base,
        "server_cors_allowed_origins": socketio.server_options.get("cors_allowed_origins"),
        "session_cookie_same_site": built.app.config.get("SESSION_COOKIE_SAMESITE"),
        "tries": [asdict(attempt) for attempt in tries],
        "handler_table": {
            namespace: sorted(events) for namespace, events in sorted(handlers.items())
        },
        "broadcast_to_every_connection": sorted(
            {name for _source, tree in run.trees() for name in broadcast_events(tree)}
        ),
    }
    return run.record.case(
        SOCKETIO_CASE, misses, {"foreign_origin_connections": accepted}, evidence, started
    )
