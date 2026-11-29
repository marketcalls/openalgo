"""Chart sync routes: the web saves its /trading setup for devices to read.

``PUT /chart-sync/api/state`` is the web's save and ``GET /chart-sync/api/summary``
its own bookkeeping (the store's identity, revision and pruned contexts). Both
take the signed-in session (``check_session_validity``) and the app's global
CSRF protection, which already gate them. **Neither reads the
``Authorization`` header**: a reverse proxy may add one (oauth2-proxy with
``pass-authorization-header``), and such an install must keep saving, so the
header is neither read nor refused.

The save reads every credential the server holds first; when one cannot be
read it answers 503 ``check_unavailable`` and stores nothing. A body over 1 MiB
is refused before it is read.

Errors are answered here in the API's shape, ``{"status": "error", "message",
"reason"}``, with a sentence a trader can read: the app-wide handlers are built
for browsers (a 500 redirects to ``/error``, a 429 to ``/rate-limited``), and
Flask consults a blueprint's handler for a status before the app's, so this
blueprint's 400 handler also answers the CSRF check (``reason: "csrf"``), which
the web resends once with a fresh token. Views return their own JSON and never
``abort()``, so a 404 here never reaches the app's 404 tracker.

**Reads.** ``GET /chart-sync/api/state`` (the document and the module
manifest, with an ETag) and ``GET /chart-sync/api/modules/<sha256>`` (one
module's bytes by content hash) take the signed-in session or a device token
with ``read:charts`` (Charts), through device sign-in's own guard
(``utils/device_auth/guard.session_or_device``): a request with a Bearer header
is decided by the token alone and never reads the web session, one without
goes through ``check_session_validity`` as today. ``GET
/chart-sync/api/instrument`` is for devices only (the guard's token check and
nothing else), so the web keeps ``/openscript/instrument``.

**No custom JavaScript indicator reaches a device in this release** (OpenAlgo
2.0.3.7 with app 0.2.0, owner decision): a device's manifest lists none (each
is skipped as ``not_on_devices``, ``chart_sync_service.device_manifest``) and
the module route answers a device asking for one with a JSON 404. OpenScript
sources are served to devices; the web session gets the full listing.

**Secrets.** A device never receives a credential. Each read takes every
credential the server holds first and serves nothing while they cannot be read
(503 ``check_unavailable``); the state reply is searched for each one before it
leaves, a module's bytes are searched as they are served, and the instrument
facts likewise.
"""

from __future__ import annotations

import re
from functools import wraps

from flask import Blueprint, Response, g, jsonify, request, session
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException

from limiter import limiter
from services import chart_sync_modules, chart_sync_service
from services.chart_sync_service import ChartSyncUnavailable
from services.openscript_instrument_service import get_instrument_facts
from utils.chart_sync.credentials import CredentialsUnavailable, account_credentials
from utils.chart_sync.document import (
    LIMITS,
    MALFORMED_MESSAGE,
    TOO_LARGE_MESSAGE,
    ChartSetupError,
    parse_save_request,
)
from utils.device_auth.guard import (
    DeviceAuthError,
    authenticate_device_request,
    current_username,
    device_auth_error_response,
    note_device_use,
    record_refusal,
    session_or_device,
)
from utils.device_auth.scopes import READ_CHARTS
from utils.logging import get_logger
from utils.session import check_session_validity
from utils.thread_safe_cache import LockedTTLCache
from utils.version import get_version

logger = get_logger(__name__)

chart_sync_bp = Blueprint("chart_sync", __name__, url_prefix="/chart-sync")

SAVE_RATE_LIMIT = "60 per minute"
SUMMARY_RATE_LIMIT = "30 per minute"
STATE_RATE_LIMIT = "60 per minute"
MODULE_RATE_LIMIT = "300 per minute"
INSTRUMENT_RATE_LIMIT = "120 per minute"
#: How often a paused save is logged while credentials cannot be read.
PAUSED_LOG_EVERY_S = 3_600

CSRF_MESSAGE = "Your session's form token expired. The chart setup will be saved again in a moment."
RATE_LIMITED_MESSAGE = "Too many chart setup requests. Try again in a minute."
SERVER_MESSAGE = "The chart setup could not be saved or read. Try again in a minute."
NOT_FOUND_MESSAGE = "This chart setup address does not exist. Update OpenAlgo or the app."
METHOD_MESSAGE = "This chart setup address does not take that kind of request."
DEVICE_INDICATOR_MESSAGE = (
    "Custom JavaScript indicators are not sent to devices yet. They run on the OpenAlgo web."
)
SYMBOL_MESSAGE = "Pick a symbol from the search to read its details."
EXCHANGE_MESSAGE = "Pick the symbol again from the search, so its exchange comes with it."

# What the instrument route accepts: blueprints/openscript.py's rules, copied
# (a blueprint does not import another's privates) and pinned equal by a test.
EXCHANGE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,19}$")
MAX_SYMBOL_LENGTH = 64

#: Present while a paused save was logged in the last hour. ``setdefault`` runs
#: under the cache's lock, so of several requests at once exactly one logs.
_paused_log = LockedTTLCache(maxsize=1, ttl=PAUSED_LOG_EVERY_S)


def _rate_key() -> str:
    """Limits count per account; a request without one counts per address."""
    user = session.get("user")
    return f"chart-sync:{user}" if user else f"chart-sync-address:{get_remote_address()}"


def _read_rate_key() -> str:
    """A device counts per device (its grant), never reading the session; a browser per account."""
    identity = g.get("device_identity")
    if identity is not None:
        return f"chart-sync-device:{identity.grant_id}"
    return _rate_key()


def _device_only(scope: str):
    """Admit a device token holding ``scope`` and nothing else, through device sign-in's guard.

    The token path of ``session_or_device`` without its browser path: a request
    with no Bearer header is the guard's 401, whatever cookie it carries.
    """

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            try:
                identity = authenticate_device_request(scope)
            except DeviceAuthError as err:
                record_refusal(err, endpoint=request.path)
                return device_auth_error_response(err)
            note_device_use(identity)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _is_device() -> bool:
    """Whether the guard admitted this request on a device token."""
    return g.get("device_identity") is not None


def _held_credentials(username: str):
    """Every credential the server holds for the account, or the 503 that pauses the read."""
    try:
        return account_credentials(username), None
    except CredentialsUnavailable as unavailable:
        _log_paused(unavailable.message)
        return None, _error(503, unavailable.message, "check_unavailable")


def _not_on_devices() -> tuple[int, dict[str, str], bytes]:
    body = jsonify(
        {"status": "error", "message": DEVICE_INDICATOR_MESSAGE, "reason": "not_on_devices"}
    ).get_data()
    headers = {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    return 404, headers, body


def _device_module(username: str, sha256: str, patterns) -> tuple[int, dict[str, str], bytes]:
    """A module for a device: OpenScript sources only (no custom JavaScript indicator yet).

    The listing names what a device may have. A hash it lists as OpenScript is
    served as plain text (an indicator file with the very same bytes would
    otherwise lend its content type); one it lists as an indicator is the JSON
    404 that says why. Any other hash goes to the service for its own 404, and
    if the file it finds is an indicator written since this listing, the device
    gets the same 404, never the bytes.
    """
    listing = chart_sync_modules.manifest(username, credentials=patterns)
    offered = {entry.sha256 for entry in listing.openscript}
    script_type = chart_sync_modules.CONTENT_TYPES["openscript"]
    if sha256 not in offered and sha256 in {entry.sha256 for entry in listing.indicators}:
        return _not_on_devices()
    status, headers, body = chart_sync_modules.module_reply(username, sha256, credentials=patterns)
    if status == 200:
        if sha256 not in offered and headers.get("Content-Type") != script_type:
            return _not_on_devices()
        headers = {**headers, "Content-Type": script_type}
    return status, headers, body


def _reply(status: int, headers: dict[str, str], body: bytes) -> Response:
    """A ``(status, headers, body)`` from the service as the response, bytes as they are."""
    response = Response(body, status=status)
    for name, value in headers.items():
        response.headers[name] = value
    if status == 304:
        response.headers.pop("Content-Type", None)
    return response


def _error(status: int, message: str, reason: str | None = None, headers: dict | None = None):
    payload = {"status": "error", "message": message}
    if reason is not None:
        payload["reason"] = reason
    response = jsonify(payload)
    response.status_code = status
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def _too_large():
    return _error(413, TOO_LARGE_MESSAGE, "request_too_large")


def _log_paused(message: str) -> None:
    mark = object()
    if _paused_log.setdefault("logged", mark) is mark:
        logger.warning(message)


@chart_sync_bp.route("/api/state", methods=["PUT"])
@check_session_validity
@limiter.limit(SAVE_RATE_LIMIT, key_func=_rate_key)
def save_state():
    """Store what changed in this browser's chart setup."""
    username = session.get("user")
    length = request.content_length
    if length is not None and length > LIMITS["request"]:
        return _too_large()
    try:
        try:
            held = account_credentials(username)
        except CredentialsUnavailable as unavailable:
            _log_paused(unavailable.message)
            return _error(503, unavailable.message, "check_unavailable")
        raw = request.stream.read(LIMITS["request"] + 1)
        if len(raw) > LIMITS["request"]:
            return _too_large()
        parsed = parse_save_request(raw, secrets=held.values())
        result = chart_sync_service.save(username, parsed, openalgo_version=get_version())
    except ChartSetupError as refused:
        return _error(refused.status, refused.message, refused.reason)
    except ChartSyncUnavailable as unavailable:
        return _error(503, unavailable.message, unavailable.reason)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart setup could not be saved")
        return _error(500, SERVER_MESSAGE)
    if parsed.removed_private or parsed.removed_credentials:
        logger.warning(
            f"Chart setup save: removed {parsed.removed_private} setting(s) named like a key "
            f"or token and {parsed.removed_credentials} value(s) or name(s) holding a saved "
            "key or token before storing it"
        )
    data = result.as_json()
    data["devices_reading"] = chart_sync_service.devices_reading(username)
    return jsonify({"status": "success", "data": data})


@chart_sync_bp.route("/api/summary", methods=["GET"])
@check_session_validity
@limiter.limit(SUMMARY_RATE_LIMIT, key_func=_rate_key)
def get_summary():
    """The store's identity, revision and pruned contexts, for this browser's bookkeeping."""
    try:
        data = chart_sync_service.summary(session.get("user"))
    except ChartSyncUnavailable as unavailable:
        return _error(503, unavailable.message, unavailable.reason)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart setup summary could not be read")
        return _error(500, SERVER_MESSAGE)
    return jsonify({"status": "success", "data": data})


@chart_sync_bp.route("/api/state", methods=["GET"])
@session_or_device(READ_CHARTS)
@limiter.limit(STATE_RATE_LIMIT, key_func=_read_rate_key)
def get_state():
    """The chart setup and the module manifest, with an ETag, for the session or a device.

    ``?v=<n>`` is the highest envelope version the reader knows (1 when absent)
    and ``?budget=<bytes>`` bounds the drawings; ``If-None-Match`` and
    ``Accept-Encoding`` are honoured as ``state_reply`` says.
    """
    username = current_username()
    try:
        version = chart_sync_service.negotiate_version(request.args.get("v"))
        budget = chart_sync_service.parse_budget(request.args.get("budget"))
        held, paused = _held_credentials(username)
        if paused is not None:
            return paused
        listing = chart_sync_modules.manifest(username, credentials=held.patterns)
        modules, digest = listing.as_json(), listing.digest
        if _is_device():
            modules, digest = chart_sync_service.device_manifest(modules)
        reply = chart_sync_service.state_reply(
            username,
            manifest=modules,
            manifest_digest=digest,
            credentials=held.values(),
            version=version,
            budget=budget,
            if_none_match=request.headers.get("If-None-Match"),
            accept_encoding=request.headers.get("Accept-Encoding"),
        )
    except ChartSetupError as refused:
        return _error(refused.status, refused.message, refused.reason)
    except ChartSyncUnavailable as unavailable:
        return _error(503, unavailable.message, unavailable.reason)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart setup could not be read")
        return _error(500, SERVER_MESSAGE)
    return _reply(*reply)


@chart_sync_bp.route("/api/modules/<sha256>", methods=["GET"])
@session_or_device(READ_CHARTS)
@limiter.limit(MODULE_RATE_LIMIT, key_func=_read_rate_key)
def get_module(sha256: str):
    """One module's bytes by the SHA-256 the manifest listed, for the session or a device."""
    username = current_username()
    held, paused = _held_credentials(username)
    if paused is not None:
        return paused
    try:
        if _is_device():
            reply = _device_module(username, sha256, held.patterns)
        else:
            reply = chart_sync_modules.module_reply(username, sha256, credentials=held.patterns)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Chart module could not be read")
        return _error(500, SERVER_MESSAGE)
    return _reply(*reply)


@chart_sync_bp.route("/api/instrument", methods=["GET"])
@_device_only(READ_CHARTS)
@limiter.limit(INSTRUMENT_RATE_LIMIT, key_func=_read_rate_key)
def get_instrument():
    """The instrument facts an OpenScript study reads, for ``?symbol=&exchange=``, to a device.

    The same ``get_instrument_facts`` and the same answer as the web's
    ``/openscript/instrument``, searched for every credential before it leaves.
    """
    symbol = (request.args.get("symbol") or "").strip()
    exchange = (request.args.get("exchange") or "").strip().upper()
    if not symbol or len(symbol) > MAX_SYMBOL_LENGTH or not symbol.isprintable():
        return _error(400, SYMBOL_MESSAGE, "malformed")
    if not EXCHANGE_CODE.fullmatch(exchange):
        return _error(400, EXCHANGE_MESSAGE, "malformed")
    held, paused = _held_credentials(current_username())
    if paused is not None:
        return paused
    try:
        facts = get_instrument_facts(symbol, exchange)
        reply = chart_sync_service.checked_reply({"status": "success", **facts}, held.values())
    except HTTPException:
        raise
    except Exception:
        logger.exception("Instrument facts could not be read for a device")
        return _error(500, SERVER_MESSAGE)
    return _reply(*reply)


# ---------------------------------------------------------------------------
# Errors in the API's shape
# ---------------------------------------------------------------------------


@chart_sync_bp.errorhandler(400)
def _bad_request(error):
    if isinstance(error, CSRFError):
        return _error(400, CSRF_MESSAGE, "csrf")
    return _error(400, MALFORMED_MESSAGE, "malformed")


@chart_sync_bp.errorhandler(404)
def _not_found(error):
    return _error(404, NOT_FOUND_MESSAGE, "not_found")


@chart_sync_bp.errorhandler(405)
def _method_not_allowed(error):
    allowed = getattr(error, "valid_methods", None)
    headers = {"Allow": ", ".join(allowed)} if allowed else None
    return _error(405, METHOD_MESSAGE, "method_not_allowed", headers)


@chart_sync_bp.errorhandler(413)
def _request_too_large(error):
    return _too_large()


@chart_sync_bp.errorhandler(429)
def _rate_limited(error):
    return _error(429, RATE_LIMITED_MESSAGE, "rate_limited", {"Retry-After": "60"})


@chart_sync_bp.errorhandler(500)
def _server_error(error):
    logger.exception("Chart sync request failed")
    return _error(500, SERVER_MESSAGE)


@chart_sync_bp.errorhandler(503)
def _unavailable(error):
    return _error(503, chart_sync_service.UNAVAILABLE_MESSAGE, "unavailable")
