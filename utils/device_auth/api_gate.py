"""The /api/v1 gate: device tokens next to the API key.

One ``before_request`` hook on ``api_v1_bp``. The ``restx_api`` endpoints are
not changed.

**Which path a request takes.** The hook returns at once, and the request runs
exactly as today, when there is no ``Authorization: Bearer`` header (one header
read: the quiet path), when the request carries an API key anywhere (an
``apikey`` key in the JSON body, an ``apikey`` query parameter, an ``X-API-KEY``
header; the Bearer header is then ignored, never verified), or for ``OPTIONS``.
So every request that works today takes today's path, including a Flow HTTP
node or a proxy that adds its own Bearer header next to an API key. Tokens are
read from the header only; an ``access_token`` in a query string or a body is
never read.

**The device path** (a Bearer header and no API key): the guard's check (the
switch, the token, the scope from ``api_scope_map``, the live grant), then the
account's own API key is substituted into the request server-side, so every
service, order mode, analyzer mode, the sandbox and the order logs behave for
a device exactly as for the API key, including after the daily 03:00 logout.
The key is read and decrypted once per request and never cached in the clear;
it goes into the parsed JSON (``request._cached_json``) or a copy of
``request.args``, never into the WSGI environ, so the traffic logger and the
security middleware never see it. Nothing on this path reads the web session
or checks the broker session: a logged-out broker is reported by the service,
exactly as for the API key.

The substitution relies on two Werkzeug 3.1 details (``_cached_json`` and the
``args`` cached property); ``test/test_device_auth_api_gate.py`` holds the
contract test that fails on an upgrade that changes either.

Design: docs/prd/device-auth.md, "REST API: Bearer next to the API key".
"""

from __future__ import annotations

import hashlib
import json
import time

from flask import after_this_request, current_app, g, request
from werkzeug.datastructures import ImmutableMultiDict

from utils.device_auth import audit
from utils.device_auth.api_scope_map import normalize_rule, required_scope
from utils.device_auth.guard import (
    DeviceAuthError,
    authenticate_device_request,
    bearer_token,
    device_auth_error_response,
    note_device_use,
    record_refusal,
)
from utils.device_auth.scopes import WRITE_ORDERS
from utils.logging import get_logger

logger = get_logger(__name__)

API_KEY_FIELD = "apikey"
API_KEY_HEADER = "X-API-KEY"

NO_API_KEY = "Create your API key on the API Key page; signed-in devices use it on the server."
NOT_AN_OBJECT = "The app sent a request this server cannot read. Update the app and try again."

_EMPTY = object()
_UNPARSEABLE = object()
_BODY_ATTR = "_device_gate_body"


class NotAnObject(ValueError):
    """The request body is not a JSON object, so there is nowhere to put the key."""


def install_api_v1_gate(bp, app=None) -> None:
    """Run the gate before every request to ``bp``'s routes.

    Args:
        bp: The /api/v1 blueprint (``restx_api.api_v1_bp``).
        app: The app ``bp`` is already registered on. Flask refuses
            ``bp.before_request`` once a blueprint has been registered, so at
            startup, after ``app.register_blueprint(api_v1_bp)``, pass the app
            and the gate is added to that app's hooks for the blueprint.
            Without it the blueprint must not have been registered yet.
    """
    if app is not None:
        hooks = app.before_request_funcs.setdefault(bp.name, [])
        if _gate not in hooks:
            hooks.append(_gate)
        return
    bp.before_request(_gate)


def _parsed_body():
    """The body parsed as JSON, without touching Werkzeug's JSON cache.

    Today's endpoints read ``request.json``, which refuses a body without a
    JSON Content-Type; parsing it here through that cache would change their
    answer, so the raw data (cached by Werkzeug, so nothing is consumed) is
    parsed on its own. Memoised for the request.
    """
    found = getattr(g, _BODY_ATTR, None)
    if found is not None:
        return found
    raw = request.get_data(cache=True)
    if not raw or not raw.strip():
        found = _EMPTY
    else:
        try:
            found = current_app.json.loads(raw)
        except ValueError:
            found = _UNPARSEABLE
    setattr(g, _BODY_ATTR, found)
    return found


def request_carries_api_key() -> bool:
    """Whether the request names an API key anywhere: JSON ``apikey``, query ``apikey``, ``X-API-KEY``."""
    if API_KEY_HEADER in request.headers:
        return True
    if API_KEY_FIELD in request.args:
        return True
    body = _parsed_body()
    return isinstance(body, dict) and API_KEY_FIELD in body


def _device_body() -> dict:
    """The device's own body as an object; an empty body is an empty object.

    Raises:
        NotAnObject: The body is a list, a string, a number or not JSON.
    """
    body = _parsed_body()
    if body is _EMPTY:
        return {}
    if not isinstance(body, dict):
        raise NotAnObject()
    return body


def substitute_api_key(api_key: str) -> None:
    """Put the account's key where the endpoint reads it, never in the environ.

    GET: ``request.args`` is replaced by a copy with ``apikey`` added. Any
    other method: the parsed JSON object gets ``apikey`` and replaces the
    request's cached JSON, so ``request.json``, ``request.get_json()`` and
    ``get_json(silent=True)`` all return it, whatever the Content-Type.

    Raises:
        NotAnObject: The body is not a JSON object.
    """
    if request.method == "GET":
        args = request.args.copy()
        args[API_KEY_FIELD] = api_key
        request.args = ImmutableMultiDict(args)
        return
    data = dict(_device_body())
    data[API_KEY_FIELD] = api_key
    request._cached_json = (data, data)


def _account_api_key(username: str) -> str | None:
    """The account's own API key, decrypted for this request only."""
    from database.auth_db import get_api_key_for_tradingview

    return get_api_key_for_tradingview(username)


def _params_hash(body: dict) -> str:
    """SHA-256 prefix of the device's body without ``apikey``: which order, not what it said."""
    clean = {k: v for k, v in body.items() if k != API_KEY_FIELD}
    canonical = json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _audit_write(identity, endpoint: str, params_hash: str, started: float) -> None:
    @after_this_request
    def _write_entry(response):
        audit.audit(
            "api.write",
            device_id=identity.grant_id,
            jti=identity.jti,
            endpoint=endpoint,
            status=response.status_code,
            params_hash=params_hash,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return response


def _gate():
    """The ``before_request`` hook. None lets the request run; a response refuses it."""
    if request.method == "OPTIONS":
        return None
    if bearer_token() is None:
        return None
    if request_carries_api_key():
        # Today's path: the Bearer header is ignored, never verified.
        return None

    started = time.monotonic()
    rule = request.url_rule.rule if request.url_rule is not None else None
    endpoint = normalize_rule(rule) if rule else request.path
    scope = required_scope(rule, request.method)
    try:
        identity = authenticate_device_request(scope)
    except DeviceAuthError as err:
        record_refusal(err, endpoint=endpoint)
        return device_auth_error_response(err)

    try:
        body = _device_body() if request.method != "GET" else {}
    except NotAnObject:
        return device_auth_error_response(
            DeviceAuthError(400, "invalid_request", NOT_AN_OBJECT, device_id=identity.grant_id)
        )

    api_key = _account_api_key(identity.username)
    if not api_key:
        err = DeviceAuthError(
            403,
            "insufficient_scope",
            NO_API_KEY,
            reason="no_api_key",
            device_id=identity.grant_id,
        )
        record_refusal(err, endpoint=endpoint)
        return device_auth_error_response(err)
    substitute_api_key(api_key)
    del api_key

    g.device = {
        "device_id": identity.grant_id,
        "client_id": identity.client_id,
        "scopes": sorted(identity.scopes),
        "jti": identity.jti,
    }
    note_device_use(identity, via="api")
    if scope == WRITE_ORDERS:
        _audit_write(identity, endpoint, _params_hash(body), started)
    return None


__all__ = [
    "NotAnObject",
    "install_api_v1_gate",
    "request_carries_api_key",
    "substitute_api_key",
]
