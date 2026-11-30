"""Device sign-in: the session API behind the approval page and Connected devices.

The approval page (``/device``) and the Connected devices page (``/devices``)
read and write through these eight routes. Every one needs an OpenAlgo
sign-in, not a broker login (``check_signed_in``): a device is linked to the
OpenAlgo account, not to today's broker session. The POSTs are CSRF-checked by
the app's ``CSRFProtect`` (only the three machine endpoints of
``blueprints/device_oauth.py`` are exempt), and every limit is keyed on the
session's user, so the trader's own sessions share one budget and nobody
else's traffic can spend it.

Answers are ``{"status": "success", ...}`` or ``{"status": "error", "reason":
<code>, "message": <sentence>}``; the page shows the sentence and branches on
the reason. Nothing here is cached by the browser.

Always registered by ``utils/device_auth/startup.py``. While device sign-in is
off or not ready (the admin's switch, Admin, Device sign-in, read on every
request) a new approval is refused: looking a request up and approving one
answer ``turned_off`` or ``server_not_ready``. Listing devices and signing them
out only ever take access away, so they work whatever the switch says, and the
catalogue reports the switch for the pages.

Design: docs/prd/device-auth.md, "Session JSON API", "Rate limits",
"Approval page" and "Connected devices page".
"""

from __future__ import annotations

from functools import wraps

from flask import Blueprint, jsonify, request, session
from werkzeug.exceptions import HTTPException

from limiter import limiter
from services import device_auth_service as svc
from utils.device_auth import device_auth_enabled, device_auth_ready, device_write_enabled
from utils.device_auth.client_ip import client_address
from utils.device_auth.freshness import approvals_locked, confirm_password, password_is_fresh
from utils.device_auth.scopes import SCOPES, is_grantable
from utils.logging import get_logger
from utils.session import check_signed_in

logger = get_logger(__name__)

devices_bp = Blueprint("devices", __name__, url_prefix="/devices/api")

LOOKUP_LIMIT_MINUTE = "10 per minute"
LOOKUP_LIMIT_HOUR = "50 per hour"
CONFIRM_LIMIT = "5 per minute"
DECIDE_LIMIT = "10 per minute"
MANAGE_LIMIT = "30 per minute"
CATALOGUE_LIMIT = "60 per minute"

#: What the trader reads for each refusal, by the ``reason`` the page branches on.
SENTENCES = {
    "gone": "This code has expired or was already used. Start the sign-in again on your device.",
    "not_fresh": "Confirm your password to approve.",
    "no_api_key": (
        "Create your API key on the API Key page first. "
        "Your devices use it on the server and never see it."
    ),
    "invalid_scope": "Tick at least one of the permissions this device asked for.",
    "code_required": "Type the code your device shows.",
    "code_mismatch": (
        "That code does not match the one on your device. Check the device and type it again."
    ),
    "denied": (
        "That code did not match three times, so this sign-in was denied. "
        "Start the sign-in again on your device."
    ),
    "locked": (
        "Device approvals are locked for 15 minutes after five wrong passwords. Try again later."
    ),
    "wrong": "That password is not right. Try again.",
    "totp_required": "Enter the 6-digit code from your authenticator app as well.",
    "unknown_device": "This device is not signed in any more.",
    "busy": "Too many requests in a short time. Wait a minute and try again.",
    "failed": "That did not work. Try again in a moment.",
    "turned_off": (
        "Device sign-in is turned off on this server. An admin can turn it on in Admin, "
        "Device sign-in."
    ),
    "server_not_ready": (
        "Device sign-in is not ready on this server. Admin, Device sign-in says why."
    ),
}
#: The same refusal when the confirmation also asked for the authenticator code.
WRONG_WITH_CODE = "That password or authenticator code is not right. Try again."

_STATUS = {
    "gone": 404,
    "not_fresh": 403,
    "locked": 403,
    "no_api_key": 409,
    "invalid_scope": 400,
    "code_required": 400,
    "code_mismatch": 400,
    "denied": 410,
    "wrong": 400,
    "totp_required": 400,
    "unknown_device": 404,
    "busy": 429,
    "failed": 500,
    "turned_off": 403,
    "server_not_ready": 503,
}

APPROVED = "Done. Go back to your device; it signs in within a few seconds."
DENIED = "Denied. That device cannot sign in with this code."
SIGNED_OUT = "Signed out. That device has to sign in again to use OpenAlgo."


def _user_key() -> str:
    """Rate-limit key: the session's user, so one trader's sessions share a budget."""
    return f"devices-user:{session.get('user') or ''}"


_decide_limit = limiter.shared_limit(DECIDE_LIMIT, scope="devices_decide", key_func=_user_key)
_manage_limit = limiter.shared_limit(MANAGE_LIMIT, scope="devices_manage", key_func=_user_key)


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _ok(payload: dict | None = None):
    return _no_store(jsonify({"status": "success", **(payload or {})}))


def _refuse(reason: str, message: str | None = None):
    body = {"status": "error", "reason": reason, "message": message or SENTENCES[reason]}
    return _no_store(jsonify(body)), _STATUS[reason]


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _answers(view):
    """Turn an unexpected failure into a sentence; the detail goes to the log."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except HTTPException:
            raise
        except Exception:
            logger.exception(f"Device sign-in page request failed: {request.path}")
            return _refuse("failed")

    return wrapper


def _find_user(username: str):
    """The signed-in ``User``. Patched by tests."""
    from database.user_db import find_user_by_exact_username

    return find_user_by_exact_username(username)


def _has_api_key(username: str) -> bool:
    return svc._has_api_key(username)


def _needs_code(username: str) -> bool:
    user = _find_user(username)
    return bool(user is not None and user.is_totp_required_for("login"))


def _while_on(view):
    """Refuse a step toward a new sign-in while device sign-in is off or not ready."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        ok, reason = device_auth_ready()
        if not ok:
            return _refuse(reason)
        return view(*args, **kwargs)

    return wrapper


@devices_bp.errorhandler(429)
def _too_many(_error):
    return _refuse("busy")


@devices_bp.route("/catalogue", methods=["GET"])
@check_signed_in
@limiter.limit(CATALOGUE_LIMIT, key_func=_user_key)
@_answers
def catalogue():
    """The scope catalogue, both switches, and what the approval page needs to know first."""
    username = session["user"]
    scopes = [
        {
            "name": s.name,
            "label": s.label,
            "description": s.description,
            "grantable": is_grantable(s.name),
            "default_ticked": s.default_ticked,
        }
        for s in SCOPES
    ]
    return _ok(
        {
            "scopes": scopes,
            "device_auth_enabled": device_auth_enabled(),
            "write_enabled": device_write_enabled(),
            "has_api_key": _has_api_key(username),
            "password_fresh": password_is_fresh(),
            "password_needs_totp": _needs_code(username),
            "approvals_locked": approvals_locked(username),
        }
    )


@devices_bp.route("/request/lookup", methods=["POST"])
@check_signed_in
@limiter.limit(LOOKUP_LIMIT_MINUTE, key_func=_user_key)
@limiter.limit(LOOKUP_LIMIT_HOUR, key_func=_user_key)
@_answers
@_while_on
def lookup():
    """A pending request by its code; a POST, so the code is not in a logged query string."""
    page = svc.lookup_request(
        user_code=_body().get("user_code"),
        viewer=session["user"],
        viewer_ip=client_address(),
    )
    if page is None:
        return _refuse("gone")
    return _ok({"request": page})


@devices_bp.route("/confirm-password", methods=["POST"])
@check_signed_in
@limiter.limit(CONFIRM_LIMIT, key_func=_user_key)
@_answers
def confirm():
    """The page's own password check: what the login form asks, nothing more."""
    data = _body()
    user = _find_user(session["user"])
    if user is None:
        return _refuse("wrong")
    ok, reason = confirm_password(user, data.get("password"), data.get("totp_code"))
    if ok:
        return _ok({"password_fresh": True})
    if reason == "wrong" and user.is_totp_required_for("login"):
        return _refuse("wrong", WRONG_WITH_CODE)
    return _refuse(reason)


@devices_bp.route("/request/approve", methods=["POST"])
@check_signed_in
@_decide_limit
@_answers
@_while_on
def approve():
    """Approve a request for the ticked scopes, with the typed code on another network."""
    username = session["user"]
    if approvals_locked(username):
        return _refuse("locked")
    data = _body()
    result = svc.approve_request(
        user_code=data.get("user_code"),
        scopes=data.get("scopes"),
        typed_code=data.get("typed_code"),
        user=username,
        ip=client_address(),
        password_fresh=password_is_fresh(),
    )
    if result.get("ok"):
        return _ok({"message": APPROVED})
    return _refuse(result.get("reason") or "failed")


@devices_bp.route("/request/deny", methods=["POST"])
@check_signed_in
@_decide_limit
@_answers
def deny():
    """The trader pressed Deny."""
    denied = svc.deny_request(
        user_code=_body().get("user_code"), username=session["user"], ip=client_address()
    )
    if not denied:
        return _refuse("gone")
    return _ok({"message": DENIED})


@devices_bp.route("/list", methods=["GET"])
@check_signed_in
@_manage_limit
@_answers
def list_devices():
    """This account's devices: active ones, and those signed out in the last 30 days."""
    return _ok(svc.list_devices(session["user"]))


@devices_bp.route("/<device_id>/sign-out", methods=["POST"])
@check_signed_in
@_manage_limit
@_answers
def sign_out(device_id):
    """Sign one of this account's devices out, at once."""
    snapshot = svc.live_grant(device_id)
    if snapshot is None or snapshot.username != session["user"]:
        return _refuse("unknown_device")
    if not svc.sign_out(device_id, reason="signed_out"):
        return _refuse("unknown_device")
    return _ok({"message": SIGNED_OUT})


@devices_bp.route("/sign-out-all", methods=["POST"])
@check_signed_in
@_manage_limit
@_answers
def sign_out_all():
    """Sign every device out; with ``replace_signing_key`` true, also replace the key now (M-9)."""
    replace = _body().get("replace_signing_key") is True
    count = svc.sign_out_all(session["user"], reason="signed_out", replace_signing_key=replace)
    return _ok({"signed_out": count, "signing_key_replaced": replace})


__all__ = ["SENTENCES", "devices_bp"]
