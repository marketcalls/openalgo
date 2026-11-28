"""Device sign-in: sign-in requests, approval, devices, refresh and sign-out.

The OAuth 2.0 Device Authorization Grant (RFC 8628) for OpenAlgo's own apps.
A device starts a request (:func:`start_authorization`), the trader looks it up
and approves or denies it on the web (:func:`lookup_request`,
:func:`approve_request`, :func:`deny_request`), and the device polls
(:func:`poll`) until it receives its tokens.

Without an authenticator code (owner decision), five rules protect an
approval: a password check within 10 minutes (the caller passes
``password_fresh``), Trading never ticked for the trader (it is granted only
when posted), the code typed from the device's own screen when the request
came from a different network (three wrong codes deny it), a warning, and the
Connected devices list. The authenticator code is never asked for here.

Every claim is a compare-and-set ``UPDATE`` (``database.device_auth_db``), so
two threads polling, approving or denying one request at once cannot both win.

Design: docs/prd/device-auth.md.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from database import device_auth_db as db
from utils.device_auth import audit as device_audit
from utils.device_auth import codes
from utils.device_auth.client_ip import network_class, same_network
from utils.device_auth.clients import clean_device_name, get_client
from utils.device_auth.public_base import host_is_recognised
from utils.device_auth.scopes import (
    InvalidScope,
    get_scope,
    is_grantable,
    parse_requested,
    sort_scopes,
)
from utils.logging import get_logger

logger = get_logger(__name__)

#: Life of a sign-in request (and of its codes).
DEVICE_CODE_TTL = 600
#: Polling interval the device starts with, and how much slow_down adds.
POLL_INTERVAL = 5
SLOW_DOWN_STEP = 5
MAX_POLL_INTERVAL = 60
#: Pending requests allowed at once, per install and per client address.
MAX_PENDING_INSTALL = 20
MAX_PENDING_PER_ADDRESS = 3
#: Wrong typed codes that deny a request.
MAX_CODE_MISMATCHES = 3
#: Retries when a freshly drawn code collides with a pending one.
_CODE_DRAWS = 5

TOO_MANY_PENDING = "Too many sign-in requests are waiting. Try again in a few minutes."


def _utcnow() -> datetime:
    """The clock, naive UTC as the other tables store it. Patched by tests."""
    return datetime.utcnow()


class DeviceFlowError(Exception):
    """A refusal in the RFC 6749 / RFC 8628 error shape.

    Attributes:
        error: The OAuth error code (``authorization_pending``, ...).
        description: A sentence for a trader.
        status: HTTP status for the machine endpoint.
        retry_after: Seconds for a ``Retry-After`` header, or None.
        interval: The new polling interval on ``slow_down``, or None.
    """

    def __init__(
        self,
        error: str,
        description: str = "",
        status: int = 400,
        *,
        retry_after: int | None = None,
        interval: int | None = None,
    ):
        super().__init__(error)
        self.error = error
        self.description = description
        self.status = status
        self.retry_after = retry_after
        self.interval = interval


@dataclass(frozen=True)
class AuthorizationStart:
    """What the device receives from ``/oauth/device/code``, minus the URLs."""

    device_code: str
    user_code: str
    expires_in: int
    interval: int


def _has_api_key(username: str) -> bool:
    """Whether the account has an API key the devices can use on the server."""
    from database.auth_db import get_api_key

    return bool(get_api_key(username))


def _session():
    return db.db_session


# -- start -----------------------------------------------------------------------


def start_authorization(
    *,
    client_id: str,
    scope: str | None,
    device_name: str | None,
    ip: str,
    host: str,
    user_agent: str | None,
) -> AuthorizationStart:
    """Record a new sign-in request (RFC 8628 section 3.1).

    Args:
        client_id: ``openalgo-mobile`` or ``openalgo-tv``.
        scope: The space-delimited ``scope`` parameter, or None for the
            client's defaults.
        device_name: What the device calls itself.
        ip: The client address from ``utils.device_auth.client_ip``.
        host: The Host header the device used (already validated).
        user_agent: The device's User-Agent.

    Raises:
        DeviceFlowError: ``invalid_client``, ``invalid_scope``, or 429
            ``temporarily_unavailable`` when too many requests are pending.
    """
    client = get_client(client_id)
    if client is None:
        raise DeviceFlowError("invalid_client", "This app is not one that can sign in here.")
    try:
        scopes = parse_requested(scope, list(client.default_scopes))
    except InvalidScope:
        raise DeviceFlowError(
            "invalid_scope", "The app asked for a permission this server does not offer."
        ) from None
    if not scopes:
        raise DeviceFlowError(
            "invalid_scope", "The app asked for a permission this server does not offer."
        )
    name = clean_device_name(device_name, client)
    network = network_class(ip)
    now = _utcnow()
    session = _session()

    pending = session.query(func.count(db.DeviceAuthorization.id)).filter(
        db.DeviceAuthorization.status == db.STATUS_PENDING,
        db.DeviceAuthorization.expires_at > now,
    )
    if pending.scalar() >= MAX_PENDING_INSTALL or (
        pending.filter(db.DeviceAuthorization.request_ip == ip).scalar() >= MAX_PENDING_PER_ADDRESS
    ):
        session.rollback()
        raise DeviceFlowError("temporarily_unavailable", TOO_MANY_PENDING, 429, retry_after=60)

    for _ in range(_CODE_DRAWS):
        device_code = codes.new_device_code()
        user_code = codes.new_user_code()
        row = db.DeviceAuthorization(
            device_code_digest=codes.digest(device_code),
            user_code_digest=codes.digest(codes.normalize_user_code(user_code)),
            client_id=client.client_id,
            device_name=name,
            requested_scopes=" ".join(scopes),
            status=db.STATUS_PENDING,
            interval_seconds=POLL_INTERVAL,
            request_ip=(ip or "")[:45],
            request_network=network,
            request_host=(host or "")[:255],
            user_agent=(user_agent or "")[:200],
            code_mismatches=0,
            created_at=now,
            expires_at=now + timedelta(seconds=DEVICE_CODE_TTL),
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            # A pending request already has this user code: draw again.
            session.rollback()
            continue
        device_audit.audit(
            "request.created",
            ip=ip,
            request_id=row.id,
            client_id=client.client_id,
            device_name=name,
            host=row.request_host,
            network=network,
            scopes_requested=scopes,
        )
        return AuthorizationStart(device_code, user_code, DEVICE_CODE_TTL, POLL_INTERVAL)
    logger.error("Could not draw a free device sign-in code")
    raise DeviceFlowError("temporarily_unavailable", TOO_MANY_PENDING, 429, retry_after=60)


# -- the trader's side --------------------------------------------------------------


def _pending_by_user_code(user_code) -> db.DeviceAuthorization | None:
    normalized = codes.normalize_user_code(user_code)
    if normalized is None:
        return None
    session = _session()
    return (
        session.query(db.DeviceAuthorization)
        .filter(
            db.DeviceAuthorization.user_code_digest == codes.digest(normalized),
            db.DeviceAuthorization.status == db.STATUS_PENDING,
            db.DeviceAuthorization.expires_at > _utcnow(),
        )
        .first()
    )


def _scopes_of(text: str | None) -> list[str]:
    return sort_scopes((text or "").split())


def lookup_request(*, user_code, viewer: str, viewer_ip: str) -> dict | None:
    """The approval page's data for a pending request, or None.

    None for an unknown, expired or already decided code. On a different
    network the code itself is left out (``show_code`` False), so the trader
    must type it from the device's own screen. Audited as ``request.viewed``.
    """
    row = _pending_by_user_code(user_code)
    if row is None:
        return None
    client = get_client(row.client_id)
    same = same_network(row.request_ip or "", viewer_ip or "")
    recognised = bool(row.request_host) and host_is_recognised(row.request_host)
    scopes = []
    for name in _scopes_of(row.requested_scopes):
        entry = get_scope(name)
        if entry is None or not is_grantable(name):
            continue
        scopes.append(
            {
                "name": entry.name,
                "label": entry.label,
                "description": entry.description,
                "ticked": entry.default_ticked,
            }
        )
    page = {
        "client_id": row.client_id,
        "client_name": client.display_name if client else row.client_id,
        "device_name": row.device_name,
        "scopes": scopes,
        "request_ip": row.request_ip,
        "request_network": row.request_network,
        "request_host": row.request_host if recognised else None,
        "host_recognised": recognised,
        "age_seconds": max(0, int((_utcnow() - row.created_at).total_seconds())),
        "expires_in": max(0, int((row.expires_at - _utcnow()).total_seconds())),
        "same_network": same,
        "show_code": same,
        "viewer_ip": viewer_ip,
        "viewer_network": network_class(viewer_ip or ""),
    }
    if same:
        page["user_code"] = codes.format_user_code(codes.normalize_user_code(user_code))
    _session().rollback()
    device_audit.audit(
        "request.viewed", ip=viewer_ip, request_id=row.id, viewer=viewer, same_network=same
    )
    return page


def _refuse(reason: str) -> dict:
    return {"ok": False, "reason": reason}


def _count_mismatch(row_id: int) -> int:
    """Add one wrong typed code to the request; return the new count (0 if gone)."""
    session = _session()
    model = db.DeviceAuthorization
    changed = (
        session.query(model)
        .filter(model.id == row_id, model.status == db.STATUS_PENDING)
        .update({"code_mismatches": model.code_mismatches + 1}, synchronize_session=False)
    )
    session.commit()
    if changed != 1:
        return 0
    return session.query(model.code_mismatches).filter(model.id == row_id).scalar() or 0


def _deny(row_id: int, reason: str, ip: str | None) -> bool:
    won = db.claim(
        db.DeviceAuthorization,
        row_id,
        where={"status": db.STATUS_PENDING},
        values={"status": db.STATUS_DENIED, "deny_reason": reason, "decided_at": _utcnow()},
    )
    if won:
        device_audit.audit("request.denied", ip=ip, request_id=row_id, reason=reason)
    return won


def approve_request(
    *,
    user_code,
    scopes,
    typed_code,
    user: str,
    ip: str,
    password_fresh: bool,
) -> dict:
    """Approve a pending request for the scopes the trader ticked.

    Args:
        user_code: The code from the link or the page.
        scopes: The ticked scopes (a list of names).
        typed_code: The code the trader typed, required on a different network.
        user: The signed-in OpenAlgo username.
        ip: The approving browser's client address.
        password_fresh: Whether the password was checked within 10 minutes.

    Returns:
        ``{"ok": True}`` or ``{"ok": False, "reason": ...}`` with one of
        ``gone``, ``not_fresh``, ``no_api_key``, ``invalid_scope``,
        ``code_required``, ``code_mismatch``, ``denied``.
    """
    row = _pending_by_user_code(user_code)
    if row is None:
        return _refuse("gone")
    row_id = row.id
    request_ip = row.request_ip or ""
    requested = set(_scopes_of(row.requested_scopes))
    _session().rollback()

    if not password_fresh:
        return _refuse("not_fresh")
    if not _has_api_key(user):
        return _refuse("no_api_key")
    if not isinstance(scopes, list) or not scopes:
        return _refuse("invalid_scope")
    if not all(isinstance(s, str) for s in scopes):
        return _refuse("invalid_scope")
    wanted = set(scopes)
    if not wanted <= requested or not all(is_grantable(s) for s in wanted):
        return _refuse("invalid_scope")
    granted = sort_scopes(wanted)

    same = same_network(request_ip, ip or "")
    code_typed = False
    if not same:
        typed = codes.normalize_user_code(typed_code) if typed_code else None
        if typed is None:
            return _refuse("code_required")
        expected = codes.normalize_user_code(user_code)
        if not hmac.compare_digest(typed, expected or ""):
            attempt = _count_mismatch(row_id)
            if attempt == 0:
                return _refuse("gone")
            device_audit.audit("request.code_mismatch", ip=ip, request_id=row_id, attempt=attempt)
            if attempt >= MAX_CODE_MISMATCHES:
                _deny(row_id, "code_mismatch", ip)
                return _refuse("denied")
            return _refuse("code_mismatch")
        code_typed = True

    now = _utcnow()
    won = db.claim(
        db.DeviceAuthorization,
        row_id,
        where={"status": db.STATUS_PENDING},
        values={
            "status": db.STATUS_APPROVED,
            "granted_scopes": " ".join(granted),
            "approved_by": user,
            "approver_ip": (ip or "")[:45],
            "approver_network": network_class(ip or ""),
            "decided_at": now,
        },
    )
    if not won:
        return _refuse("gone")
    device_audit.warn(
        "request.approved",
        ip=ip,
        request_id=row_id,
        scopes=granted,
        approved_by=user,
        same_network=same,
        code_typed=code_typed,
    )
    return {"ok": True}


def deny_request(*, user_code, username: str, ip: str) -> bool:
    """The trader pressed Deny. True when this call denied a pending request."""
    row = _pending_by_user_code(user_code)
    if row is None:
        return False
    row_id = row.id
    _session().rollback()
    return _deny(row_id, "trader", ip)


# -- the device's side ---------------------------------------------------------------


def _redeem(row_id: int, ip: str) -> dict:
    """Exchange an approved request for tokens. Added with the device grants."""
    raise DeviceFlowError("authorization_pending", "Waiting for approval.")


def poll(*, device_code, client_id, ip: str) -> dict:
    """The device-code grant (RFC 8628 section 3.4).

    Returns:
        The token response once the request has been approved.

    Raises:
        DeviceFlowError: ``authorization_pending``, ``slow_down`` (with the
            new ``interval``), ``access_denied``, ``expired_token``,
            ``invalid_grant`` or ``invalid_request``.
    """
    if not isinstance(device_code, str) or not device_code or len(device_code) > 128:
        raise DeviceFlowError("invalid_request", "The sign-in request is incomplete.")
    session = _session()
    model = db.DeviceAuthorization
    row = session.query(model).filter(model.device_code_digest == codes.digest(device_code)).first()
    if row is None or row.client_id != client_id or row.status == db.STATUS_CONSUMED:
        session.rollback()
        raise DeviceFlowError("invalid_grant", "This sign-in is no longer valid. Start again.")

    now = _utcnow()
    row_id, status, expires_at = row.id, row.status, row.expires_at
    interval, last_poll = row.interval_seconds or POLL_INTERVAL, row.last_poll_at
    session.rollback()

    if last_poll is not None and (now - last_poll).total_seconds() < interval:
        new_interval = min(interval + SLOW_DOWN_STEP, MAX_POLL_INTERVAL)
        session.query(model).filter(model.id == row_id).update(
            {"interval_seconds": new_interval, "last_poll_at": now}, synchronize_session=False
        )
        session.commit()
        raise DeviceFlowError(
            "slow_down", "Polling too often; wait longer between checks.", interval=new_interval
        )
    session.query(model).filter(model.id == row_id).update(
        {"last_poll_at": now}, synchronize_session=False
    )
    session.commit()

    if status == db.STATUS_DENIED:
        raise DeviceFlowError("access_denied", "The sign-in was denied on the OpenAlgo web.")
    if expires_at <= now or status == db.STATUS_EXPIRED:
        raise DeviceFlowError("expired_token", "The sign-in code expired. Start again.")
    if status == db.STATUS_PENDING:
        raise DeviceFlowError("authorization_pending", "Waiting for approval.")
    if status == db.STATUS_APPROVED:
        return _redeem(row_id, ip)
    raise DeviceFlowError("invalid_grant", "This sign-in is no longer valid. Start again.")


__all__ = [
    "DEVICE_CODE_TTL",
    "AuthorizationStart",
    "DeviceFlowError",
    "approve_request",
    "deny_request",
    "lookup_request",
    "poll",
    "start_authorization",
]
