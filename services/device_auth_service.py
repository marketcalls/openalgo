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

import calendar
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from database import device_auth_db as db
from utils import oauth_keys
from utils.device_auth import audit as device_audit
from utils.device_auth import codes, tokens
from utils.device_auth.client_ip import network_class, same_network
from utils.device_auth.clients import clean_device_name, get_client
from utils.device_auth.public_base import host_is_recognised
from utils.device_auth.revocation_bus import publish_device_revoked
from utils.device_auth.scopes import (
    WRITE_ORDERS,
    InvalidScope,
    get_scope,
    is_grantable,
    parse_requested,
    sort_scopes,
)
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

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

#: A refresh token lapses this long after it was issued (rolling).
REFRESH_TTL = timedelta(days=30)
#: Absolute life of a grant that includes Trading (M-5). Pending the owner's
#: final word; one constant, so changing the period is a one-line change.
TRADING_GRANT_LIFETIME = timedelta(days=90)
#: A rotated token presented again within this, once, gets a fresh successor (M-4).
RETRY_GRACE = timedelta(seconds=60)
#: How long the grant cache trusts a row; every sign-out invalidates at once.
GRANT_CACHE_SECONDS = 30
#: Last use is written at most this often per grant.
TOUCH_EVERY = timedelta(minutes=1)
#: The Connected devices "New" label, and how long sign-outs stay listed.
NEW_FOR = timedelta(hours=24)
RECENT_FOR = timedelta(days=30)
#: Retention.
REQUEST_RETENTION = timedelta(days=1)
GRANT_RETENTION = timedelta(days=30)
ROTATED_RETENTION = timedelta(days=31)

TOO_MANY_PENDING = "Too many sign-in requests are waiting. Try again in a few minutes."
NO_LONGER_VALID = "This device's sign-in is no longer valid. Sign in again from the app."

#: public_id -> GrantSnapshot or None. Filled through get_or_load, so a load
#: that overlapped a sign-out is never stored (I-5).
grant_cache = LockedTTLCache(maxsize=2048, ttl=GRANT_CACHE_SECONDS)
#: public_id -> when last use was last written.
_touched = LockedTTLCache(maxsize=4096, ttl=300)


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
    # Retention runs at startup and on each new sign-in request.
    purge_expired(now)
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
    """Claim an approved request once and create its device, in one commit."""
    # Prepare the signing key before the write transaction: creating one
    # writes oauth_signing_keys, which would wait on this transaction's lock.
    oauth_keys.ensure_signing_key()
    session = _session()
    now = _utcnow()
    try:
        won = db.claim_in(
            session,
            db.DeviceAuthorization,
            row_id,
            where={"status": db.STATUS_APPROVED},
            values={"status": db.STATUS_CONSUMED, "consumed_at": now},
        )
        if not won:
            session.rollback()
            raise DeviceFlowError("invalid_grant", "This sign-in is no longer valid. Start again.")
        row = session.get(db.DeviceAuthorization, row_id, populate_existing=True)
        result = _create_grant(session, row)
        session.commit()
    except DeviceFlowError:
        raise
    except Exception:
        session.rollback()
        logger.exception("Could not finish a device sign-in")
        raise DeviceFlowError(
            "server_error", "The server could not finish the sign-in. Try again.", 500
        ) from None
    device_audit.audit(
        "token.issued",
        ip=ip,
        device_id=result["device_id"],
        client_id=result["_client_id"],
        scopes=result["scope"].split(),
        jti=result.pop("_jti"),
    )
    result.pop("_client_id")
    return result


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


# -- devices -----------------------------------------------------------------------


@dataclass(frozen=True)
class GrantSnapshot:
    """What the gate and the proxy need to know about a live device."""

    public_id: str
    username: str
    client_id: str
    scopes: frozenset
    absolute_expires_at: datetime | None
    expires_at: datetime


def _reset_caches_for_tests() -> None:
    grant_cache.invalidate()
    _touched.clear()


def _epoch(when: datetime) -> int:
    return calendar.timegm(when.utctimetuple())


def _iso(when: datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") + "Z" if when else None


def _response(grant: db.DeviceGrant, refresh_token: str, scopes: list[str], now: datetime) -> dict:
    not_after = _epoch(grant.absolute_expires_at) if grant.absolute_expires_at else None
    access, expires_in, jti = tokens.issue_device_access_token(
        username=grant.username,
        client_id=grant.client_id,
        grant_public_id=grant.public_id,
        scope=" ".join(scopes),
        not_after=not_after,
    )
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "refresh_token": refresh_token,
        "scope": " ".join(scopes),
        "device_id": grant.public_id,
        "_jti": jti,
        "_client_id": grant.client_id,
    }


def _new_refresh_row(session, grant, parent_id, now) -> str:
    """Add a refresh token row for ``grant``; return its plaintext."""
    plaintext = codes.new_refresh_token()
    expires = now + REFRESH_TTL
    if grant.absolute_expires_at is not None:
        expires = min(expires, grant.absolute_expires_at)
    session.add(
        db.DeviceRefreshToken(
            grant_id=grant.id,
            token_digest=codes.digest(plaintext),
            parent_id=parent_id,
            created_at=now,
            expires_at=expires,
        )
    )
    grant.expires_at = expires
    grant.last_refresh_at = now
    return plaintext


def _create_grant(session, request_row) -> dict:
    """Create the device for a just-claimed request: grant, first refresh token, access token.

    Runs inside the caller's transaction; the caller commits.
    """
    now = _utcnow()
    scopes = _scopes_of(request_row.granted_scopes)
    absolute = now + TRADING_GRANT_LIFETIME if WRITE_ORDERS in scopes else None
    grant = db.DeviceGrant(
        public_id=secrets.token_urlsafe(16),
        username=request_row.approved_by,
        client_id=request_row.client_id,
        device_name=request_row.device_name,
        scopes=" ".join(scopes),
        created_at=now,
        approved_ip=request_row.approver_ip,
        approved_network=request_row.approver_network,
        requested_ip=request_row.request_ip,
        requested_network=request_row.request_network,
        absolute_expires_at=absolute,
        last_refresh_at=now,
        expires_at=now + REFRESH_TTL,
    )
    session.add(grant)
    session.flush()
    refresh_token = _new_refresh_row(session, grant, None, now)
    request_row.grant_id = grant.id
    session.flush()
    return _response(grant, refresh_token, scopes, now)


def _grant_ended(grant: db.DeviceGrant, now: datetime) -> bool:
    return grant.absolute_expires_at is not None and now >= grant.absolute_expires_at


def refresh(*, refresh_token, client_id, scope, ip: str) -> dict:
    """The refresh grant, rotating the token every time (RFC 6749 section 6).

    A token rotated less than 60 s ago, presented again by the same client
    while its successor is unused, gets a fresh successor once (M-4). Any other
    presentation of a used token is reuse: the device is signed out.

    Raises:
        DeviceFlowError: ``invalid_request``, ``invalid_client``,
            ``invalid_grant`` or ``invalid_scope``.
    """
    if not isinstance(refresh_token, str) or not refresh_token or len(refresh_token) > 128:
        raise DeviceFlowError("invalid_request", "The sign-in refresh is incomplete.")
    if get_client(client_id) is None:
        raise DeviceFlowError("invalid_client", "This app is not one that can sign in here.")
    oauth_keys.ensure_signing_key()
    session = _session()
    rt_model, grant_model = db.DeviceRefreshToken, db.DeviceGrant
    token = (
        session.query(rt_model).filter(rt_model.token_digest == codes.digest(refresh_token)).first()
    )
    if token is None:
        session.rollback()
        raise DeviceFlowError("invalid_grant", NO_LONGER_VALID)
    grant = session.get(grant_model, token.grant_id)
    now = _utcnow()
    if grant is None or grant.revoked_at is not None or grant.client_id != client_id:
        session.rollback()
        raise DeviceFlowError("invalid_grant", NO_LONGER_VALID)
    public_id = grant.public_id
    if _grant_ended(grant, now):
        session.rollback()
        sign_out(public_id, reason="trading_period_ended")
        raise DeviceFlowError(
            "invalid_grant", "This device's Trading period ended. Approve it again on the web."
        )
    granted = _scopes_of(grant.scopes)
    scopes = granted
    if scope is not None and str(scope).strip():
        asked = str(scope).split()
        if not set(asked) <= set(granted):
            session.rollback()
            raise DeviceFlowError("invalid_scope", "A refresh can only keep or narrow permissions.")
        scopes = sort_scopes(asked)

    token_id = token.id
    if token.revoked_at is None:
        if token.expires_at <= now:
            session.rollback()
            raise DeviceFlowError("invalid_grant", NO_LONGER_VALID)
        if db.claim_in(
            session,
            rt_model,
            token_id,
            where={"revoked_at": None},
            values={"revoked_at": now, "revoke_reason": "rotated", "used_at": now},
        ):
            return _rotate(session, grant, token_id, scopes, now, ip, grace=False)
        # Lost the claim to a concurrent refresh: decide on what it wrote.
        session.rollback()
        token = session.get(rt_model, token_id, populate_existing=True)
        grant = session.get(grant_model, grant.id, populate_existing=True)
        if grant is None or grant.revoked_at is not None:
            session.rollback()
            raise DeviceFlowError("invalid_grant", NO_LONGER_VALID)

    if (
        token.revoke_reason == "rotated"
        and token.revoked_at is not None
        and now - token.revoked_at < RETRY_GRACE
        and token.grace_used_at is None
    ):
        successor = (
            session.query(rt_model)
            .filter(rt_model.parent_id == token_id)
            .order_by(rt_model.id.desc())
            .first()
        )
        if (
            successor is not None
            and successor.used_at is None
            and successor.revoked_at is None
            and db.claim_in(
                session,
                rt_model,
                token_id,
                where={"grace_used_at": None},
                values={"grace_used_at": now},
            )
            and db.claim_in(
                session,
                rt_model,
                successor.id,
                where={"revoked_at": None, "used_at": None},
                values={"revoked_at": now, "revoke_reason": "superseded"},
            )
        ):
            return _rotate(session, grant, token_id, scopes, now, ip, grace=True)

    session.rollback()
    _reuse_detected(public_id, ip)
    raise DeviceFlowError("invalid_grant", NO_LONGER_VALID)


def _rotate(session, grant, parent_id, scopes, now, ip, *, grace: bool) -> dict:
    try:
        grant = session.get(db.DeviceGrant, grant.id, populate_existing=True)
        plaintext = _new_refresh_row(session, grant, parent_id, now)
        grant.scopes = " ".join(scopes)
        grant.last_used_at = now
        grant.last_used_ip = (ip or "")[:45]
        grant.last_used_via = "refresh"
        session.flush()
        result = _response(grant, plaintext, scopes, now)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Could not rotate a device refresh token")
        raise DeviceFlowError(
            "server_error", "The server could not refresh the sign-in. Try again.", 500
        ) from None
    public_id = result["device_id"]
    # A narrowed refresh changes what the grant allows: drop the cached copy.
    grant_cache.invalidate(public_id)
    device_audit.audit(
        "token.refreshed", ip=ip, device_id=public_id, jti=result.pop("_jti"), grace=grace
    )
    result.pop("_client_id")
    return result


def _reuse_detected(public_id: str, ip: str | None) -> None:
    signed_out = sign_out(public_id, reason="reuse_detected")
    if signed_out:
        device_audit.warn("refresh.reuse_detected", ip=ip, device_id=public_id)


def sign_out(public_id: str, *, reason: str) -> bool:
    """Sign one device out: the grant and every refresh token, then the cache and the feed.

    The cache is invalidated strictly after the commit, and the proxy is told
    after that (I-5).

    Returns:
        True when this call signed a live device out.
    """
    if not public_id:
        return False
    session = _session()
    grant_model, rt_model = db.DeviceGrant, db.DeviceRefreshToken
    now = _utcnow()
    try:
        grant = session.query(grant_model).filter(grant_model.public_id == public_id).first()
        if grant is None:
            session.rollback()
            return False
        grant_id, username = grant.id, grant.username
        won = db.claim_in(
            session,
            grant_model,
            grant_id,
            where={"revoked_at": None},
            values={"revoked_at": now, "revoke_reason": reason[:32]},
        )
        if not won:
            session.rollback()
            return False
        session.query(rt_model).filter(
            rt_model.grant_id == grant_id, rt_model.revoked_at.is_(None)
        ).update({"revoked_at": now, "revoke_reason": "grant_revoked"}, synchronize_session=False)
        session.commit()
    except Exception:
        session.rollback()
        raise
    grant_cache.invalidate(public_id)
    publish_device_revoked(public_id, username)
    device_audit.warn("device.signed_out", device_id=public_id, reason=reason)
    return True


def sign_out_all(username: str, *, reason: str, replace_signing_key: bool = False) -> int:
    """Sign every device of ``username`` out; optionally replace the signing key now (M-9).

    Every sign-in request not collected yet is refused too (denied with
    ``reason``): one ``username`` approved, or its device would sign in after
    this sign-out, and one still waiting, which belongs to no account until it
    is approved (OpenAlgo has one). Each is a compare-and-set from pending or
    approved to denied, and an approval is one from pending to approved, so an
    approval already past its session checks when the password changes either
    lands first and is denied here, or finds the request gone. A request
    started after the read below cannot be one of those: its approval is sent
    after it exists, so its session is checked after this sign-out began.

    The claims come first, so a device that collects its request meanwhile has
    committed its grant before the grants are read here, and is signed out
    with the rest.

    Returns:
        How many devices were signed out.
    """
    session = _session()
    grant_model, rt_model = db.DeviceGrant, db.DeviceRefreshToken
    request_model = db.DeviceAuthorization
    now = _utcnow()
    not_collected = (db.STATUS_PENDING, db.STATUS_APPROVED)
    of_this_account = request_model.approved_by.is_(None) | (request_model.approved_by == username)
    try:
        uncollected = [
            row.id
            for row in session.query(request_model.id).filter(
                request_model.status.in_(not_collected), of_this_account
            )
        ]
        refused = []
        for row_id in uncollected:
            claimed = (
                session.query(request_model)
                .filter(
                    request_model.id == row_id,
                    request_model.status.in_(not_collected),
                    of_this_account,
                )
                .update(
                    {
                        "status": db.STATUS_DENIED,
                        "deny_reason": reason[:32],
                        # A waiting request is decided now; an approved one keeps when.
                        "decided_at": func.coalesce(request_model.decided_at, now),
                    },
                    synchronize_session=False,
                )
            )
            if claimed == 1:
                refused.append(row_id)
        live = (
            session.query(grant_model.id, grant_model.public_id)
            .filter(grant_model.username == username, grant_model.revoked_at.is_(None))
            .all()
        )
        ids = [row.id for row in live]
        if ids:
            session.query(grant_model).filter(
                grant_model.id.in_(ids), grant_model.revoked_at.is_(None)
            ).update({"revoked_at": now, "revoke_reason": reason[:32]}, synchronize_session=False)
            session.query(rt_model).filter(
                rt_model.grant_id.in_(ids), rt_model.revoked_at.is_(None)
            ).update(
                {"revoked_at": now, "revoke_reason": "grant_revoked"}, synchronize_session=False
            )
        session.commit()
    except Exception:
        session.rollback()
        raise
    # Every entry, not only these: a grant created meanwhile is covered too.
    grant_cache.invalidate()
    for row_id in refused:
        device_audit.audit("request.denied", request_id=row_id, reason=reason)
    for row in live:
        publish_device_revoked(row.public_id, username)
        device_audit.warn("device.signed_out", device_id=row.public_id, reason=reason)
    if replace_signing_key:
        tokens.replace_signing_key_now()
        device_audit.warn("signing_key.replaced", by=username)
    return len(live)


def sign_out_by_refresh(refresh_token: str, client_id: str) -> None:
    """RFC 7009 revocation with a refresh token: signs that device out. Never raises."""
    if not isinstance(refresh_token, str) or not refresh_token or len(refresh_token) > 128:
        return
    try:
        session = _session()
        rt_model = db.DeviceRefreshToken
        token = (
            session.query(rt_model)
            .filter(rt_model.token_digest == codes.digest(refresh_token))
            .first()
        )
        grant = session.get(db.DeviceGrant, token.grant_id) if token is not None else None
        public_id = grant.public_id if grant is not None and grant.client_id == client_id else None
        session.rollback()
        if public_id:
            sign_out(public_id, reason="device_signed_out")
    except Exception:
        _session().rollback()
        logger.exception("Could not sign a device out from its revocation request")


def _load_grant(public_id: str) -> GrantSnapshot | None:
    session = _session()
    try:
        grant = (
            session.query(db.DeviceGrant)
            .filter(db.DeviceGrant.public_id == public_id, db.DeviceGrant.revoked_at.is_(None))
            .first()
        )
        if grant is None:
            return None
        return GrantSnapshot(
            public_id=grant.public_id,
            username=grant.username,
            client_id=grant.client_id,
            scopes=frozenset(_scopes_of(grant.scopes)),
            absolute_expires_at=grant.absolute_expires_at,
            expires_at=grant.expires_at,
        )
    finally:
        session.rollback()


def live_grant(public_id: str) -> GrantSnapshot | None:
    """The device if it is signed in now, through the 30 s cache (I-5)."""
    if not isinstance(public_id, str) or not public_id or len(public_id) > 64:
        return None
    snapshot = grant_cache.get_or_load(public_id, lambda: _load_grant(public_id))
    if snapshot is None:
        return None
    now = _utcnow()
    if _grant_ended(snapshot, now) or snapshot.expires_at <= now:
        return None
    return snapshot


def _write_touch(public_id: str, ip: str, via: str, now: datetime) -> None:
    session = _session()
    try:
        session.query(db.DeviceGrant).filter(db.DeviceGrant.public_id == public_id).update(
            {"last_used_at": now, "last_used_ip": (ip or "")[:45], "last_used_via": via[:8]},
            synchronize_session=False,
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Could not record a device's last use")


def touch(public_id: str, *, ip: str, via: str) -> None:
    """Record a device's last use (``api``, ``ws`` or ``refresh``), at most once a minute."""
    now = _utcnow()
    last = _touched.get(public_id)
    if last is not None and now - last < TOUCH_EVERY:
        return
    _touched[public_id] = now
    _write_touch(public_id, ip, via, now)


def _labels(scopes: list[str]) -> list[str]:
    return [get_scope(s).label for s in scopes if get_scope(s) is not None]


def _device_row(grant: db.DeviceGrant, now: datetime) -> dict:
    client = get_client(grant.client_id)
    scopes = _scopes_of(grant.scopes)
    return {
        "device_id": grant.public_id,
        "device_name": grant.device_name,
        "client_id": grant.client_id,
        "client_name": client.display_name if client else grant.client_id,
        "scopes": scopes,
        "scope_labels": _labels(scopes),
        "new": now - grant.created_at < NEW_FOR,
        "approved_at": _iso(grant.created_at),
        "approved_ip": grant.approved_ip,
        "approved_network": grant.approved_network,
        "requested_ip": grant.requested_ip,
        "requested_network": grant.requested_network,
        "last_used_at": _iso(grant.last_used_at),
        "last_used_ip": grant.last_used_ip,
        "last_used_network": network_class(grant.last_used_ip) if grant.last_used_ip else None,
        "last_used_via": grant.last_used_via,
        "lapses_at": _iso(grant.expires_at),
        "trading_ends_at": _iso(grant.absolute_expires_at),
    }


def list_devices(username: str) -> dict:
    """Connected devices: active ones, and those signed out or lapsed in the last 30 days."""
    session = _session()
    now = _utcnow()
    cutoff = now - RECENT_FOR
    try:
        rows = (
            session.query(db.DeviceGrant)
            .filter(db.DeviceGrant.username == username)
            .order_by(db.DeviceGrant.created_at.desc())
            .all()
        )
        active, recent = [], []
        for grant in rows:
            row = _device_row(grant, now)
            if grant.revoked_at is not None:
                ended, reason = grant.revoked_at, grant.revoke_reason or "signed_out"
            elif _grant_ended(grant, now):
                ended, reason = grant.absolute_expires_at, "trading_period_ended"
            elif grant.expires_at <= now:
                ended, reason = grant.expires_at, "lapsed"
            else:
                active.append(row)
                continue
            if ended >= cutoff:
                row["new"] = False
                row["ended_at"] = _iso(ended)
                row["reason"] = reason
                recent.append(row)
        return {"active": active, "recent": recent}
    finally:
        session.rollback()


def purge_expired(now: datetime | None = None) -> dict:
    """Retention: old requests, old rotated tokens, and devices gone for 30 days.

    Returns:
        Counts removed: ``requests``, ``tokens``, ``grants``.
    """
    now = now or _utcnow()
    session = _session()
    req, grant_model, rt_model = db.DeviceAuthorization, db.DeviceGrant, db.DeviceRefreshToken
    gone_before = now - GRANT_RETENTION
    try:
        requests = (
            session.query(req)
            .filter(req.created_at < now - REQUEST_RETENTION)
            .delete(synchronize_session=False)
        )
        doomed = [
            row.id
            for row in session.query(grant_model.id).filter(
                (grant_model.revoked_at < gone_before)
                | (grant_model.revoked_at.is_(None) & (grant_model.expires_at < gone_before))
                | (
                    grant_model.revoked_at.is_(None)
                    & (grant_model.absolute_expires_at < gone_before)
                )
            )
        ]
        token_count = 0
        if doomed:
            session.query(req).filter(req.grant_id.in_(doomed)).update(
                {"grant_id": None}, synchronize_session=False
            )
            session.query(rt_model).filter(rt_model.grant_id.in_(doomed)).update(
                {"parent_id": None}, synchronize_session=False
            )
            token_count += (
                session.query(rt_model)
                .filter(rt_model.grant_id.in_(doomed))
                .delete(synchronize_session=False)
            )
            session.query(grant_model).filter(grant_model.id.in_(doomed)).delete(
                synchronize_session=False
            )
        old_rotated = [
            row.id
            for row in session.query(rt_model.id).filter(
                rt_model.revoke_reason.in_(("rotated", "superseded")),
                rt_model.revoked_at < now - ROTATED_RETENTION,
            )
        ]
        if old_rotated:
            session.query(rt_model).filter(rt_model.parent_id.in_(old_rotated)).update(
                {"parent_id": None}, synchronize_session=False
            )
            token_count += (
                session.query(rt_model)
                .filter(rt_model.id.in_(old_rotated))
                .delete(synchronize_session=False)
            )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Could not clear old device sign-in rows")
        return {"requests": 0, "tokens": 0, "grants": 0}
    return {"requests": requests, "tokens": token_count, "grants": len(doomed)}


__all__ = [
    "DEVICE_CODE_TTL",
    "REFRESH_TTL",
    "TRADING_GRANT_LIFETIME",
    "AuthorizationStart",
    "DeviceFlowError",
    "GrantSnapshot",
    "approve_request",
    "deny_request",
    "grant_cache",
    "list_devices",
    "live_grant",
    "lookup_request",
    "poll",
    "purge_expired",
    "refresh",
    "sign_out",
    "sign_out_all",
    "sign_out_by_refresh",
    "start_authorization",
    "touch",
]
