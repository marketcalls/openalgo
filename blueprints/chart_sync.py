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

The device read routes (``GET /chart-sync/api/state`` and
``/chart-sync/api/modules/<sha256>``) join this blueprint once device sign-in is
merged; their reply logic is ``services.chart_sync_service.state_reply``.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException

from limiter import limiter
from services import chart_sync_service
from services.chart_sync_service import ChartSyncUnavailable
from utils.chart_sync.credentials import CredentialsUnavailable, account_credentials
from utils.chart_sync.document import (
    LIMITS,
    MALFORMED_MESSAGE,
    TOO_LARGE_MESSAGE,
    ChartSetupError,
    parse_save_request,
)
from utils.logging import get_logger
from utils.session import check_session_validity
from utils.thread_safe_cache import LockedTTLCache
from utils.version import get_version

logger = get_logger(__name__)

chart_sync_bp = Blueprint("chart_sync", __name__, url_prefix="/chart-sync")

SAVE_RATE_LIMIT = "60 per minute"
SUMMARY_RATE_LIMIT = "30 per minute"
#: How often a paused save is logged while credentials cannot be read.
PAUSED_LOG_EVERY_S = 3_600

CSRF_MESSAGE = "Your session's form token expired. The chart setup will be saved again in a moment."
RATE_LIMITED_MESSAGE = "Too many chart setup requests. Try again in a minute."
SERVER_MESSAGE = "The chart setup could not be saved or read. Try again in a minute."
NOT_FOUND_MESSAGE = "This chart setup address does not exist. Update OpenAlgo or the app."
METHOD_MESSAGE = "This chart setup address does not take that kind of request."

#: Present while a paused save was logged in the last hour. ``setdefault`` runs
#: under the cache's lock, so of several requests at once exactly one logs.
_paused_log = LockedTTLCache(maxsize=1, ttl=PAUSED_LOG_EVERY_S)


def _rate_key() -> str:
    """Limits count per account; a request without one counts per address."""
    user = session.get("user")
    return f"chart-sync:{user}" if user else f"chart-sync-address:{get_remote_address()}"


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
