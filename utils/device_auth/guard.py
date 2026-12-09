"""One Bearer check for device tokens, usable by any blueprint.

:func:`authenticate_device_request` is steps 1 to 5 of the device path in the
design: the switch, the ``Authorization`` header, the token, the scope, and
the live grant. The /api/v1 gate (``api_gate.py``) is this plus the API-key
precedence rule, the scope map and the API-key substitution; the WebSocket
proxy uses the same verifier and grant check with its own action table.

A view that devices may also call opts in by replacing
``@check_session_validity`` with ``@session_or_device("<scope>")`` and reading
the user through :func:`current_username` instead of ``session["user"]``. A
view only devices may call takes ``@device_only("<scope>")``: the token path
alone, so the web session and the API key never reach it.

**Independence from the web session.** A request with a Bearer header is
decided by the token alone, a session cookie next to it is ignored, and nothing
on that path calls ``check_session_validity``, ``is_session_valid`` or reads
``flask.session``: the daily 03:00 logout never touches a device. Tokens are
read from the ``Authorization`` header only, never from a query string or a
body field.

Design: docs/prd/device-auth.md, "Token auth outside /api/v1" and "The device
path".
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import wraps

from flask import g, has_request_context, jsonify, request

from utils.device_auth import device_auth_ready, device_write_enabled

# ANY_SCOPE: a required scope that any one granted scope satisfies (/api/v1/ping).
from utils.device_auth.api_scope_map import ANY_SCOPE
from utils.device_auth.scopes import WRITE_ORDERS, get_scope, is_grantable
from utils.device_auth.tokens import DeviceTokenError, verify_device_access_token
from utils.logging import get_logger

logger = get_logger(__name__)

REALM = "openalgo"

TURNED_OFF = "Device sign-in is turned off on this server."
NOT_READY = "Device sign-in is not ready on this server. Admin, Device sign-in says why."
NO_SIGN_IN = "This request did not carry a valid sign-in. Sign in again from the app."
NOT_VALID = "This device's sign-in is not valid. Sign in again from the app."
EXPIRED = "This device's sign-in has expired. The app renews it on its own; try again."
SIGNED_OUT = "This device was signed out. Sign in again from the app."
NOT_FOR_DEVICES = "Signed-in devices cannot use this part of the API. Use your API key for it."
TRADING_OFF = "Trading from signed-in devices is turned off on this server."
NOTHING_GRANTED = "This device has no permissions left. Sign it out and sign it in again."

_WHAT = {
    "read:market": "to read market data",
    "read:account": "to see your account",
    "write:orders": "to trade",
    "read:charts": "to read charts",
}

#: RFC 6750 section 2.1 b64token.
_B64TOKEN = re.compile(r"^[A-Za-z0-9\-._~+/]+=*$")

#: Refusal reasons that are audited as ``api.refused`` (the token was genuine).
AUDITED_REASONS = frozenset({"scope", "not_for_devices", "signed_out", "no_api_key"})


@dataclass(frozen=True)
class DeviceIdentity:
    """Who a verified device request is, and what it may do.

    Attributes:
        username: The OpenAlgo username (the token's ``sub``).
        client_id: ``openalgo-mobile`` or ``openalgo-tv``.
        grant_id: The device's public id (the token's ``did``).
        scopes: What the device may do now: the token's scopes that the
            grant still holds and the server still grants.
        jti: The token's id, for audit.
        exp: The token's expiry, epoch seconds.
    """

    username: str
    client_id: str
    grant_id: str
    scopes: frozenset
    jti: str
    exp: int


class DeviceAuthError(Exception):
    """A device request was refused.

    Attributes:
        status: 401 or 403.
        error: The RFC 6750 error code (``invalid_request``, ``invalid_token``,
            ``insufficient_scope``).
        message: A sentence for a trader.
        scope: The scope that was needed, named in ``WWW-Authenticate``.
        count_toward_ban: True for a token with a bad signature or
            unparseable contents; never for a genuine token that expired.
        reason: Why, for audit (``scope``, ``not_for_devices``,
            ``signed_out``, ``no_api_key``, ...).
        device_id: The device's public id when the token was genuine.
    """

    def __init__(
        self,
        status: int,
        error: str,
        message: str,
        *,
        scope: str | None = None,
        count_toward_ban: bool = False,
        reason: str | None = None,
        device_id: str | None = None,
    ):
        super().__init__(error)
        self.status = status
        self.error = error
        self.message = message
        self.scope = scope
        self.count_toward_ban = count_toward_ban
        self.reason = reason
        self.device_id = device_id


def bearer_token() -> str | None:
    """The token of an ``Authorization: Bearer`` header, or None when there is none.

    Only the header is read. An empty value is returned as ``""`` so the caller
    can refuse it as a malformed request.
    """
    header = request.headers.get("Authorization")
    if header is None:
        return None
    scheme, _, value = header.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip()


def _effective(scopes) -> set[str]:
    """The scopes the server grants now: Trading drops out while writes are off."""
    return {s for s in scopes if is_grantable(s)}


def _scope_refusal(required: str | None, granted: set[str], device_id: str) -> None:
    if required is None:
        raise DeviceAuthError(
            403,
            "insufficient_scope",
            NOT_FOR_DEVICES,
            reason="not_for_devices",
            device_id=device_id,
        )
    if required == ANY_SCOPE:
        if not granted:
            raise DeviceAuthError(
                403, "insufficient_scope", NOTHING_GRANTED, reason="scope", device_id=device_id
            )
        return
    if required == WRITE_ORDERS and not device_write_enabled():
        raise DeviceAuthError(
            403,
            "insufficient_scope",
            TRADING_OFF,
            scope=required,
            reason="scope",
            device_id=device_id,
        )
    if required in granted:
        return
    entry = get_scope(required)
    label = entry.label if entry is not None else required
    what = _WHAT.get(required, f"to use {label}")
    raise DeviceAuthError(
        403,
        "insufficient_scope",
        f"This device was not allowed {what}. Sign it out and sign it in again with "
        f"{label} ticked.",
        scope=required,
        reason="scope",
        device_id=device_id,
    )


def authenticate_device_request(required_scope: str | None) -> DeviceIdentity:
    """Verify the request's Bearer device token for one scope.

    Steps 1 to 5 of the device path: the switch, the header, the token (its
    signature first, before any database read), the scope, the live grant.
    Never reads the session cookie and never calls ``check_session_validity``.

    Args:
        required_scope: A scope name, :data:`ANY_SCOPE`, or None for a view
            devices may not use at all.

    Raises:
        DeviceAuthError: On any refusal.
    """
    ok, reason = device_auth_ready()
    if not ok:
        message = TURNED_OFF if reason == "turned_off" else NOT_READY
        raise DeviceAuthError(401, "invalid_token", message, reason=reason)

    token = bearer_token()
    if not token or not _B64TOKEN.match(token):
        raise DeviceAuthError(401, "invalid_request", NO_SIGN_IN, reason="no_token")
    try:
        claims = verify_device_access_token(token)
    except DeviceTokenError as err:
        raise DeviceAuthError(
            401,
            "invalid_token",
            EXPIRED if err.kind == "expired" else NOT_VALID,
            count_toward_ban=err.kind in ("malformed", "bad_signature"),
            reason=err.kind,
        ) from None

    device_id = claims["did"]
    granted = _effective(claims["scope"].split())
    _scope_refusal(required_scope, granted, device_id)

    from services import device_auth_service

    snapshot = device_auth_service.live_grant(device_id)
    if (
        snapshot is None
        or snapshot.username != claims["sub"]
        or snapshot.client_id != claims["client_id"]
    ):
        raise DeviceAuthError(
            401, "invalid_token", SIGNED_OUT, reason="signed_out", device_id=device_id
        )
    # A refresh may have narrowed the grant since this token was issued.
    granted &= set(snapshot.scopes)
    _scope_refusal(required_scope, granted, device_id)
    return DeviceIdentity(
        username=claims["sub"],
        client_id=claims["client_id"],
        grant_id=device_id,
        scopes=frozenset(granted),
        jti=claims["jti"],
        exp=claims["exp"],
    )


def device_auth_error_response(err: DeviceAuthError):
    """The API's error shape plus the OAuth fields and ``WWW-Authenticate`` (RFC 6750)."""
    response = jsonify({"status": "error", "message": err.message, "error": err.error})
    response.status_code = err.status
    challenge = f'Bearer realm="{REALM}", error="{err.error}"'
    if err.scope:
        challenge += f', scope="{err.scope}"'
    response.headers["WWW-Authenticate"] = challenge
    response.headers["Cache-Control"] = "no-store"
    return response


def _track_junk_token(ip: str) -> None:
    """Count a token with a bad signature or unparseable contents toward the IP ban."""
    try:
        from database.traffic_db import InvalidAPIKeyTracker

        token = bearer_token() or ""
        digest = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()[:16]
        InvalidAPIKeyTracker.track_invalid_api_key(ip, digest)
    except Exception as exc:
        logger.warning(f"[device sign-in] could not count a refused token toward the ban: {exc}")


def record_refusal(err: DeviceAuthError, *, endpoint: str | None) -> None:
    """Feed the IP ban and the audit log from one refusal.

    A junk token counts toward the ban against the resolver's client address,
    except an ``unknown`` one (an untrusted Docker gateway: banning it bans
    everyone). A refusal of a genuine token is audited as ``api.refused``.
    """
    from utils.device_auth import audit
    from utils.device_auth.client_ip import client_address, counts_toward_ban

    ip = client_address()
    if err.count_toward_ban and counts_toward_ban(ip):
        _track_junk_token(ip)
    if err.reason in AUDITED_REASONS:
        audit.audit(
            "api.refused", ip=ip, device_id=err.device_id, endpoint=endpoint, reason=err.reason
        )


def note_device_use(identity: DeviceIdentity, *, via: str = "api") -> None:
    """Record the identity for the request and the device's last use (once a minute)."""
    g.device_identity = identity
    try:
        from services import device_auth_service
        from utils.device_auth.client_ip import client_address

        device_auth_service.touch(identity.grant_id, ip=client_address(), via=via)
    except Exception:
        logger.exception("Could not record a device's last use")


def session_or_device(scope: str):
    """Decorator for a session-protected view that devices may also call.

    A request with a Bearer header is decided by the token alone (a cookie
    next to it is ignored); a request without one goes through
    ``check_session_validity`` exactly as today. On the token path
    ``g.device_identity`` is set and :func:`current_username` returns its user.
    """

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if bearer_token() is None:
                # Looked up when called, so the browser path is exactly today's.
                from utils import session as session_utils

                return session_utils.check_session_validity(view)(*args, **kwargs)
            try:
                identity = authenticate_device_request(scope)
            except DeviceAuthError as err:
                record_refusal(err, endpoint=request.path)
                return device_auth_error_response(err)
            note_device_use(identity)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def device_only(scope: str):
    """Decorator for a view only a device may call: a token holding ``scope``, nothing else.

    The token path of :func:`session_or_device` without its browser path: a
    request with no Bearer header is refused as one with no sign-in (401
    ``invalid_request``), whatever session cookie or API key it carries, and
    the session is never read. Chart sync's ``/chart-sync/api/instrument`` and
    the watchlists a device reads (``/watchlist/api/device/lists``) use it.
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


def current_username() -> str | None:
    """``session["user"]`` for a browser, the token's ``sub`` for a device."""
    if not has_request_context():
        return None
    identity = g.get("device_identity")
    if identity is not None:
        return identity.username
    from flask import session

    return session.get("user")


__all__ = [
    "ANY_SCOPE",
    "DeviceAuthError",
    "DeviceIdentity",
    "authenticate_device_request",
    "bearer_token",
    "current_username",
    "device_auth_error_response",
    "device_only",
    "note_device_use",
    "record_refusal",
    "session_or_device",
]
