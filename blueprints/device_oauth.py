"""Device sign-in's machine endpoints and discovery.

The OAuth 2.0 Device Authorization Grant (RFC 8628) for OpenAlgo's own phone
and TV apps: ``POST /oauth/device/code`` starts a sign-in, ``POST
/oauth/device/token`` answers the device's polls and its refreshes, ``POST
/oauth/device/revoke`` signs the device out (RFC 7009), and ``GET
/.well-known/openalgo-device`` tells an app whether this server offers device
sign-in at all.

They live under ``/oauth/device/`` so they never collide with Remote MCP's
``/oauth/authorize``, ``/oauth/token`` and ``/oauth/revoke``, which exist only
when ``MCP_HTTP_ENABLED`` is on; device sign-in works with MCP off.

Every endpoint takes a form body (RFC 6749), answers JSON with
``Cache-Control: no-store``, sets no cookie, never reads the web session, and
sends no CORS headers (native apps need none). They are CSRF-exempt at
registration (:data:`MACHINE_VIEWS`) because no cookie is involved.

Rate limits are keyed on the feature's own client address resolver, the
device code's digest or the refresh token's digest, never on the address of the
proxy in front of gunicorn (I-8): anonymous traffic can never cause a 429 for a
valid refresh.

Both blueprints are always registered (``utils/device_auth/startup.py``), and
:data:`MACHINE_VIEWS` exempted from CSRF. Whether device sign-in is on is the
admin's switch (Admin, Device sign-in), read on every request: while it is off
or not ready, discovery says so, and the machine endpoints answer 404 as an
install without the feature does (an app reads discovery to tell why), except
that a device's own sign-out still works while it is merely turned off.

Design: docs/prd/device-auth.md, "Endpoints" and "Rate limits".
"""

from __future__ import annotations

import hashlib

from flask import Blueprint, jsonify, request

from limiter import limiter
from services import device_auth_service as svc
from utils.device_auth import codes, device_auth_ready
from utils.device_auth.client_ip import (
    INTERNET,
    UNKNOWN,
    client_address,
    network_class,
    request_is_tls,
)
from utils.device_auth.clients import FIRST_PARTY_CLIENTS, get_client
from utils.device_auth.guard import NOT_READY, TURNED_OFF
from utils.device_auth.public_base import InvalidHost, device_facing_base, websocket_hint
from utils.device_auth.scopes import grantable_names, reserved_names
from utils.logging import get_logger
from utils.version import get_version

logger = get_logger(__name__)

DEVICE_CODE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
REFRESH_GRANT = "refresh_token"
#: What an app compares to decide whether it can sign in here (not a version string).
DEVICE_AUTH_VERSION = 1
#: The chart sync read API's version, in discovery's ``chart_sync`` block.
CHART_SYNC_VERSION = 1
#: The device watchlists reply's version, in discovery's ``watchlists`` block
#: (``blueprints/watchlist.WATCHLISTS_VERSION``, pinned equal by a test).
WATCHLISTS_VERSION = 1
FORM_TYPE = "application/x-www-form-urlencoded"

HTTPS_REQUIRED = "Use this server's https address to sign in."
UNPLACED_HTTPS = (
    "This server cannot tell which network this device connects from, so it needs its "
    "https address. An admin can set Trusted proxies in Admin, Device sign-in."
)
UNREADABLE = "The app sent a request this server cannot read. Update the app and try again."
INCOMPLETE = "The app's sign-in request is incomplete. Update the app and try again."
UNKNOWN_CLIENT = "This app is not one that can sign in here."
BAD_HOST = "This server's address could not be read. Use the address you open OpenAlgo with."
TOO_MANY = "Too many sign-in requests. Wait a minute and try again."
SERVER_TROUBLE = "The server could not answer the sign-in. Try again in a moment."

device_oauth_bp = Blueprint("device_oauth_bp", __name__, url_prefix="/oauth/device")
device_wellknown_bp = Blueprint("device_wellknown_bp", __name__)

#: The endpoints app.py exempts from CSRF (task 20): the device holds no cookie.
#: Exempt the registered view, ``csrf.exempt(app.view_functions[name])``, as app.py
#: does for its webhooks; Flask-WTF reads a bare string as ``module.function``.
MACHINE_VIEWS = (
    "device_oauth_bp.device_code",
    "device_oauth_bp.device_token",
    "device_oauth_bp.device_revoke",
)

_KEYED_VALUE_MAX = 256


# -- rate-limit keys -----------------------------------------------------------------


def key_client() -> str:
    """The client's address from the feature's resolver, never the proxy's."""
    return client_address()


def key_install() -> str:
    """One key for the whole install: the ceiling on new sign-in requests."""
    return "install"


def _keyed_digest(value: str) -> str:
    value = (value or "")[:_KEYED_VALUE_MAX]
    try:
        return codes.digest(value)
    except RuntimeError:
        # A pepper too short for the feature: every endpoint answers "not
        # ready" then, so this only keeps the limiter from failing.
        return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _grant_type() -> str:
    return request.form.get("grant_type", "") if request.mimetype == FORM_TYPE else ""


def key_token_request() -> str:
    """``dc:`` + digest of the device code, or ``rt:`` + digest of the refresh token.

    A refresh is keyed on its own token, so no other client's traffic can ever
    reach its limit. Anything else is keyed on the client's address.
    """
    grant = _grant_type()
    if grant == REFRESH_GRANT:
        return "rt:" + _keyed_digest(request.form.get("refresh_token", ""))
    if grant == DEVICE_CODE_GRANT:
        return "dc:" + _keyed_digest(request.form.get("device_code", ""))
    return "other:" + client_address()


def _token_limit() -> str:
    return "10 per minute" if _grant_type() == REFRESH_GRANT else "20 per minute"


def _not_a_device_code_poll() -> bool:
    return _grant_type() != DEVICE_CODE_GRANT


# -- responses -----------------------------------------------------------------------


def _error(error: str, description: str, status: int = 400, *, retry_after=None, interval=None):
    """An RFC 6749 section 5.2 error body."""
    body = {"error": error, "error_description": description}
    if interval is not None:
        body["interval"] = interval
    response = jsonify(body)
    response.status_code = status
    if retry_after is not None:
        response.headers["Retry-After"] = str(retry_after)
    return response


def _flow_error(err: svc.DeviceFlowError):
    return _error(
        err.error,
        err.description,
        err.status,
        retry_after=err.retry_after,
        interval=err.interval,
    )


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


#: The view a device signs itself out with: it only ever takes access away, so it
#: works while device sign-in is turned off.
REVOKE_VIEW = "device_oauth_bp.device_revoke"


@device_oauth_bp.before_request
def _only_while_on():
    """While device sign-in is off or not ready: 404, as an install without it answers.

    The app then reads discovery, which says why (``turned_off``,
    ``server_not_ready``). Nothing is signed out: a device whose refresh is
    refused now refreshes again once the admin turns device sign-in back on.
    """
    ok, reason = device_auth_ready()
    if ok:
        return None
    if reason == "turned_off" and request.endpoint == REVOKE_VIEW:
        return None
    return _error(reason, TURNED_OFF if reason == "turned_off" else NOT_READY, 404)


@device_oauth_bp.after_request
def _oauth_after_request(response):
    return _no_store(response)


@device_wellknown_bp.after_request
def _wellknown_after_request(response):
    # Every URL in discovery depends on the address the device used (M-8).
    response.vary.add("Host")
    return _no_store(response)


def _too_many(_error_obj):
    return _error("temporarily_unavailable", TOO_MANY, 429, retry_after=60)


def _bad_request(_error_obj):
    return _error("invalid_request", UNREADABLE, 400)


def _server_trouble(error_obj):
    logger.error(f"[device sign-in] unexpected error on a machine endpoint: {error_obj}")
    return _error("server_error", SERVER_TROUBLE, 500)


for _bp in (device_oauth_bp, device_wellknown_bp):
    _bp.register_error_handler(429, _too_many)
    _bp.register_error_handler(400, _bad_request)
    _bp.register_error_handler(413, _bad_request)
    _bp.register_error_handler(500, _server_trouble)


def _read_form():
    """The form body, or the refusal for anything else (a JSON body, for one)."""
    if request.mimetype != FORM_TYPE:
        return None, _error("invalid_request", UNREADABLE)
    return request.form, None


def _plain_http_refusal(ip: str) -> str | None:
    """M-7: why a token may not cross plain HTTP from ``ip``, or None when it may.

    Only the local network may use plain HTTP. A client the server cannot place
    (``unknown``: a trusted proxy that did not name it, or the Docker gateway) is
    refused too, since it may be on the internet; TLS, directly or confirmed by a
    trusted proxy, is enough for anyone.
    """
    if request_is_tls():
        return None
    network = network_class(ip)
    if network == INTERNET:
        return HTTPS_REQUIRED
    if network == UNKNOWN:
        return UNPLACED_HTTPS
    return None


# -- discovery -----------------------------------------------------------------------


def _major_minor(version: str) -> str:
    return ".".join(version.split(".")[:2])


@device_wellknown_bp.route("/.well-known/openalgo-device", methods=["GET"])
@limiter.limit("30 per minute", key_func=key_client)
def discovery():
    """Whether device sign-in is on, and every URL an app needs, from the Host it used."""
    ok, reason = device_auth_ready()
    if not ok:
        return jsonify(
            {"device_sign_in": False, "device_auth_version": DEVICE_AUTH_VERSION, "reason": reason}
        )
    try:
        base = device_facing_base()
    except InvalidHost:
        return _error("invalid_request", BAD_HOST)
    return jsonify(
        {
            "device_sign_in": True,
            "device_auth_version": DEVICE_AUTH_VERSION,
            "openalgo_version": _major_minor(get_version()),
            "device_authorization_endpoint": f"{base}/oauth/device/code",
            "token_endpoint": f"{base}/oauth/device/token",
            "revocation_endpoint": f"{base}/oauth/device/revoke",
            "verification_uri": f"{base}/device",
            "grant_types_supported": [DEVICE_CODE_GRANT, REFRESH_GRANT],
            "token_endpoint_auth_methods_supported": ["none"],
            "clients_supported": list(FIRST_PARTY_CLIENTS),
            "scopes_supported": grantable_names(),
            "scopes_reserved": reserved_names(),
            "api_bearer": True,
            "websocket": websocket_hint(base),
            "chart_sync": _chart_sync_block(base),
            "watchlists": _watchlists_block(base),
        }
    )


def _chart_sync_block(base: str) -> dict:
    """Where a device with Charts reads the web's chart setup (docs/prd/chart-sync.md).

    Built from the same device-facing base as every other URL here, so an app
    never builds these paths itself.
    """
    return {
        "version": CHART_SYNC_VERSION,
        "state_endpoint": f"{base}/chart-sync/api/state",
        "module_endpoint": f"{base}/chart-sync/api/modules/",
        "instrument_endpoint": f"{base}/chart-sync/api/instrument",
    }


def _watchlists_block(base: str) -> dict:
    """Where a device with Charts reads the web's watchlists (docs/prd/chart-sync.md).

    Its presence tells an app this server has the route (OpenAlgo 2.0.3.9 and
    later), so it never probes an older one for it; built from the same
    device-facing base as chart sync's block.
    """
    return {
        "version": WATCHLISTS_VERSION,
        "lists_endpoint": f"{base}/watchlist/api/device/lists",
    }


# -- device authorization (RFC 8628 section 3.1) ---------------------------------------


@device_oauth_bp.route("/code", methods=["POST"])
@limiter.limit("120 per hour", key_func=key_install)
@limiter.limit("10 per minute;30 per hour", key_func=key_client)
def device_code():
    """Start a sign-in: a device code to poll with and a user code to show."""
    form, refused = _read_form()
    if refused is not None:
        return refused
    ip = client_address()
    refusal = _plain_http_refusal(ip)
    if refusal is not None:
        return _error("invalid_request", refusal)
    try:
        base = device_facing_base()
    except InvalidHost:
        return _error("invalid_request", BAD_HOST)
    client_id = form.get("client_id")
    if not client_id:
        return _error("invalid_request", INCOMPLETE)
    try:
        start = svc.start_authorization(
            client_id=client_id,
            scope=form.get("scope"),
            device_name=form.get("device_name"),
            ip=ip,
            host=request.headers.get("Host", ""),
            user_agent=request.headers.get("User-Agent"),
        )
    except svc.DeviceFlowError as err:
        return _flow_error(err)
    verification_uri = f"{base}/device"
    return jsonify(
        {
            "device_code": start.device_code,
            "user_code": start.user_code,
            "verification_uri": verification_uri,
            "verification_uri_complete": f"{verification_uri}?user_code={start.user_code}",
            "expires_in": start.expires_in,
            "interval": start.interval,
        }
    )


# -- token (RFC 8628 section 3.4, RFC 6749 section 6) -----------------------------------


@device_oauth_bp.route("/token", methods=["POST"])
@limiter.limit("120 per minute", key_func=key_client, exempt_when=_not_a_device_code_poll)
@limiter.limit(_token_limit, key_func=key_token_request)
def device_token():
    """The device-code grant (the device's polls) and the refresh grant."""
    form, refused = _read_form()
    if refused is not None:
        return refused
    ip = client_address()
    refusal = _plain_http_refusal(ip)
    if refusal is not None:
        return _error("invalid_request", refusal)
    grant_type = form.get("grant_type")
    if not grant_type:
        return _error("invalid_request", INCOMPLETE)
    if grant_type not in (DEVICE_CODE_GRANT, REFRESH_GRANT):
        return _error("unsupported_grant_type", "This server signs devices in with a code only.")
    client_id = form.get("client_id")
    if not client_id:
        return _error("invalid_request", INCOMPLETE)
    if get_client(client_id) is None:
        return _error("invalid_client", UNKNOWN_CLIENT)
    try:
        if grant_type == DEVICE_CODE_GRANT:
            device_code_value = form.get("device_code")
            if not device_code_value:
                return _error("invalid_request", INCOMPLETE)
            body = svc.poll(device_code=device_code_value, client_id=client_id, ip=ip)
        else:
            refresh_token = form.get("refresh_token")
            if not refresh_token:
                return _error("invalid_request", INCOMPLETE)
            body = svc.refresh(
                refresh_token=refresh_token, client_id=client_id, scope=form.get("scope"), ip=ip
            )
    except svc.DeviceFlowError as err:
        return _flow_error(err)
    return jsonify(body)


# -- revoke (RFC 7009) ----------------------------------------------------------------


@device_oauth_bp.route("/revoke", methods=["POST"])
@limiter.limit("20 per minute", key_func=key_client)
def device_revoke():
    """The app's own Sign out: a recognised refresh token signs its whole device out.

    Always 200 for a form request (RFC 7009 section 2.2), whether or not the
    token was known, so the answer says nothing about it.

    Unlike /code and /token, plain HTTP is not refused here: the request has
    already carried the token by the time it is read, so refusing would leave
    that exposed token working. A token already rotated by someone who replayed
    it first still finds the device, so the sign-out ends their tokens too.
    """
    form, refused = _read_form()
    if refused is not None:
        return refused
    token = form.get("token")
    if token:
        svc.sign_out_by_refresh(token, form.get("client_id") or "")
    return jsonify({})


__all__ = [
    "DEVICE_AUTH_VERSION",
    "DEVICE_CODE_GRANT",
    "MACHINE_VIEWS",
    "REFRESH_GRANT",
    "device_oauth_bp",
    "device_wellknown_bp",
    "key_client",
    "key_install",
    "key_token_request",
]
