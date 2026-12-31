"""Device sign-in on the live feed: verify a socket's token and check each action.

A device signs in to the WebSocket proxy with ``{"action": "authenticate",
"access_token": "<token>"}`` instead of the API key. The token is the one it
uses on ``/api/v1``: verified against the trusted signing keys, then its
device (the grant) must still be signed in and belong to the token's user.

Fail closed (I-6): the proxy records a device socket's state together with
``user_mapping`` and before any broker step, checks every action once at
dispatch against :data:`ACTION_SCOPES`, refuses everything on a signed-in
socket whose kind it does not know, and never lets an open socket switch
between the API key and a token.

This module writes no audit file (two processes trimming one file would
race); the proxy writes INFO lines with the device id and the client address.
Its database reads go through ``utils.db_sessions.session_cleanup()``. Its one
write, a device's last use, never runs on the event loop: the loop hands it to
one writer thread (:func:`record_use`), because a write waits for openalgo.db's
lock and a broker login's master contract download holds it for seconds.

Design: docs/prd/device-auth.md, "WebSocket proxy".
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from utils import real_threading
from utils.db_sessions import session_cleanup
from utils.device_auth import device_auth_ready
from utils.device_auth.client_ip import client_address_from_headers
from utils.device_auth.scopes import READ_ACCOUNT, READ_MARKET, sort_scopes
from utils.device_auth.tokens import LEEWAY, DeviceTokenError, verify_device_access_token
from utils.logging import get_logger

logger = get_logger(__name__)

AUTH_KIND_API_KEY = "api_key"
AUTH_KIND_DEVICE = "device"

#: How often the proxy looks for expired and signed-out device sockets.
SWEEP_SECONDS = 15
#: How long past its token's expiry a device socket may stay open.
EXPIRY_GRACE = LEEWAY
#: Failed device sign-ins after which a socket is closed.
MAX_AUTH_FAILURES = 3

#: Close codes the app acts on: 4401 refresh and reconnect, 4403 back to sign-in.
CLOSE_EXPIRED = (4401, "sign-in expired")
CLOSE_FAILED = (4401, "sign-in failed")
CLOSE_SIGNED_OUT = (4403, "device signed out")
#: The admin turned device sign-in off. 4403, so the app refreshes once: the
#: token endpoint's 404 sends it to discovery, which says turned off, and
#: nothing signs it out.
CLOSE_TURNED_OFF = (4403, "device sign-in turned off")

#: The same sentences as the /api/v1 Bearer check (utils/device_auth/guard.py)
#: where both say the same thing; LAPSED is the live feed's own (design).
LAPSED = "Your device's sign-in has lapsed. Refresh it and connect again."
SIGNED_OUT = "This device was signed out. Sign in again from the app."
NOT_VALID = "This device's sign-in is not valid. Sign in again from the app."
TURNED_OFF = "Device sign-in is turned off on this server."
NOT_READY = "Device sign-in is not ready on this server. Admin, Device sign-in says why."
OTHER_WAY = "This connection is already signed in another way. Open a new connection."
OTHER_DEVICE = "This connection is signed in for another device. Open a new connection."
UNKNOWN_KIND = "This connection's sign-in could not be confirmed. Open a new connection."
NO_MARKET = "This device was not given market data access."
NO_ACCOUNT = "This device was not given account access."
NOT_FOR_DEVICES = "Signed-in devices cannot do that on the live feed."
SERVER_FAULT = "The live feed could not finish signing in. Try again in a moment."

#: What each action needs on a device socket; None is any valid device token.
#: An action not listed is refused for device sockets.
ACTION_SCOPES: dict[str, str | None] = {
    "authenticate": None,
    "auth": None,
    "ping": None,
    "get_broker_info": None,
    "get_supported_brokers": None,
    "subscribe": READ_MARKET,
    "unsubscribe": READ_MARKET,
    "unsubscribe_all": READ_MARKET,
    "subscribe_orders": READ_ACCOUNT,
    "unsubscribe_orders": READ_ACCOUNT,
}

_MISSING_SCOPE = {READ_MARKET: NO_MARKET, READ_ACCOUNT: NO_ACCOUNT}

# Patched by tests.
_now = time.time


@dataclass
class DeviceSocket:
    """A socket signed in with a device token.

    Attributes:
        grant_id: The device's grant id (the token's ``did``).
        username: The OpenAlgo user (the token's ``sub``).
        scopes: What the token allows and the device still holds.
        exp: When the token lapses, epoch seconds.
        client_id: ``openalgo-mobile`` or ``openalgo-tv``.
        address: The client address resolved from the handshake.
    """

    grant_id: str
    username: str
    scopes: frozenset[str]
    exp: int
    client_id: str = ""
    address: str = ""

    def scope_list(self) -> list[str]:
        return sort_scopes(self.scopes)


class DeviceSocketError(Exception):
    """A device token was refused on the socket.

    Attributes:
        message: The sentence the socket is answered with.
        reason: ``turned_off``, ``server_not_ready``, ``expired``,
            ``malformed``, ``bad_signature``, ``wrong_token`` or ``signed_out``.
        grant_id: The device the token named, when the token was genuine.
    """

    def __init__(self, message: str, *, reason: str, grant_id: str | None = None):
        super().__init__(message)
        self.message = message
        self.reason = reason
        self.grant_id = grant_id


def now() -> float:
    """The proxy's clock for device expiry, epoch seconds."""
    return _now()


def lapsed(device: DeviceSocket, at: float | None = None) -> bool:
    """Whether the socket's token is past its expiry and the grace."""
    return (now() if at is None else at) > device.exp + EXPIRY_GRACE


def verify_for_socket(token) -> DeviceSocket:
    """Verify a device access token and its grant for a socket.

    The switch is read from the database, not this process's copy: the
    admin changes it in the web process. The signature is checked next,
    before any other database read; then the grant must be live and belong
    to the token's user and app.

    Raises:
        DeviceSocketError: The token is refused; the message is for the app.
        Exception: Anything else is a fault of the server, never a refusal.
    """
    ready, why = device_auth_ready(fresh=True)
    if not ready:
        if why == "server_not_ready":
            raise DeviceSocketError(NOT_READY, reason="server_not_ready")
        raise DeviceSocketError(TURNED_OFF, reason="turned_off")
    with session_cleanup():
        try:
            claims = verify_device_access_token(token)
        except DeviceTokenError as err:
            if err.kind == "expired":
                raise DeviceSocketError(LAPSED, reason="expired") from None
            raise DeviceSocketError(NOT_VALID, reason=err.kind) from None
        grant_id = claims["did"]
        from services import device_auth_service

        snapshot = device_auth_service.live_grant(grant_id)
    if (
        snapshot is None
        or snapshot.username != claims["sub"]
        or snapshot.client_id != claims["client_id"]
    ):
        raise DeviceSocketError(SIGNED_OUT, reason="signed_out", grant_id=grant_id)
    scopes = frozenset(claims["scope"].split()) & frozenset(snapshot.scopes)
    return DeviceSocket(
        grant_id=grant_id,
        username=claims["sub"],
        scopes=scopes,
        exp=int(claims["exp"]),
        client_id=claims["client_id"],
    )


def refusal(proxy, client_id: int, action) -> tuple[str, str] | None:
    """Why a signed-in socket may not run ``action`` now, as (code, sentence).

    None when it may, or when the socket is not signed in at all (the
    handlers then answer as they do today). A socket in ``user_mapping`` with
    no known kind, or a device socket without its device state, is refused
    every action.
    """
    if client_id not in proxy.user_mapping:
        return None
    kind = getattr(proxy, "auth_kind", {}).get(client_id)
    if kind == AUTH_KIND_API_KEY:
        return None
    device = getattr(proxy, "device_sockets", {}).get(client_id)
    if kind != AUTH_KIND_DEVICE or device is None:
        return "AUTHENTICATION_ERROR", UNKNOWN_KIND
    if action not in ACTION_SCOPES:
        return "NOT_PERMITTED", NOT_FOR_DEVICES
    needed = ACTION_SCOPES[action]
    if needed is None:
        return None
    if lapsed(device):
        return "AUTHENTICATION_ERROR", LAPSED
    if needed not in device.scopes:
        return "NOT_PERMITTED", _MISSING_SCOPE[needed]
    return None


def allowed(proxy, client_id: int, action) -> bool:
    """Whether the socket may run ``action`` now (see :func:`refusal`)."""
    return refusal(proxy, client_id, action) is None


def socket_address(websocket) -> str:
    """The client address of a live feed connection, from its peer and handshake headers.

    The same trusted-proxy rule as HTTP (``client_address_from_headers``).
    """
    if websocket is None:
        return ""
    remote = getattr(websocket, "remote_address", None)
    if isinstance(remote, (tuple, list)) and remote:
        peer = str(remote[0])
    elif isinstance(remote, str):
        peer = remote
    else:
        peer = ""
    request = getattr(websocket, "request", None)
    headers = getattr(request, "headers", None)
    if headers is None:
        headers = getattr(websocket, "request_headers", None)
    try:
        return client_address_from_headers(peer, headers or {})
    except Exception:
        logger.exception("Could not resolve a live feed connection's address")
        return peer


# -- last use, written off the loop ------------------------------------------------

#: Devices whose last use waits for the writer, with the newest address. One
#: entry per device, so a device reconnecting while openalgo.db is locked never
#: queues more than one write.
_pending_uses: dict[str, str] = {}
#: Guards _pending_uses and _writing; held for dict work only, never for I/O,
#: so the loop thread never waits on it for longer than a dict copy.
_uses_changed = real_threading.Condition()
_writing = False
_writer = None
_writer_lock = real_threading.Lock()


def record_use(device: DeviceSocket) -> None:
    """Record the device's last use on the live feed (at most once a minute).

    Hands the write to the writer thread and returns at once: the database
    waits up to 15 s for a locked openalgo.db (``database/__init__.py``),
    which on the event loop would freeze every socket, API-key ones included.
    Never raises, never waits.
    """
    try:
        with _uses_changed:
            _pending_uses[device.grant_id] = device.address
            _uses_changed.notify_all()
        _start_writer()
    except Exception:
        logger.exception(f"Could not record the last use of device {device.grant_id}")


def _start_writer() -> None:
    """Start the writer thread once (again, if it ever died)."""
    global _writer
    with _writer_lock:
        if _writer is not None and _writer.is_alive():
            return
        _writer = real_threading.Thread(target=_write_uses, name="device-last-use", daemon=True)
        _writer.start()


def _write_uses() -> None:
    """The writer thread: write each handed-over last use, one device at a time."""
    global _writing
    while True:
        with _uses_changed:
            while not _pending_uses:
                _uses_changed.wait()
            batch = dict(_pending_uses)
            _pending_uses.clear()
            _writing = True
        try:
            for grant_id, address in batch.items():
                _write_use(grant_id, address)
        finally:
            with _uses_changed:
                _writing = False
                _uses_changed.notify_all()


def _write_use(grant_id: str, address: str) -> None:
    try:
        from services import device_auth_service

        with session_cleanup():
            device_auth_service.touch(grant_id, ip=address, via="ws")
    except Exception:
        logger.exception(f"Could not record the last use of device {grant_id}")


def _flush_uses_for_tests(timeout: float = 5.0) -> bool:
    """Wait until every handed-over last use is written. Never call it on the loop."""
    deadline = time.monotonic() + timeout
    with _uses_changed:
        while _pending_uses or _writing:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _uses_changed.wait(remaining)
    return True


def forget_grant(grant_id: str) -> None:
    """Drop this process's cached copy of a device's grant, after it was signed out.

    The proxy runs in its own process, so the web process's invalidation does
    not reach its cache: a new socket could otherwise sign in on the cached
    "live" copy for up to 30 seconds.
    """
    try:
        from services import device_auth_service

        device_auth_service.grant_cache.invalidate(grant_id)
    except Exception:
        logger.exception(f"Could not drop the cached sign-in of device {grant_id}")


def sign_in_turned_off() -> bool:
    """Whether the admin turned device sign-in off, read from the database (the sweep's check).

    False when the database cannot be read: an unreadable switch never
    closes sockets that a working one would keep, and every new sign-in is
    refused meanwhile (it reads the switch as off).
    """
    from utils.device_auth import settings

    stored = settings.read()
    return stored is not None and not stored.enabled


def revoked_among(grant_ids) -> set[str]:
    """The devices among ``grant_ids`` that are no longer signed in. One query.

    Signed out, or gone from the table (a sign-out older than the retention).
    Not through the grant cache: this is the fallback for a sign-out whose
    message the bus dropped. A failed read raises, so the caller never takes
    it for "all signed out".
    """
    ids = {g for g in grant_ids if isinstance(g, str) and g}
    if not ids:
        return set()
    from database import device_auth_db as db

    model = db.DeviceGrant
    with session_cleanup():
        rows = (
            db.db_session.query(model.public_id)
            .filter(model.public_id.in_(ids), model.revoked_at.is_(None))
            .all()
        )
    return ids - {row.public_id for row in rows}


__all__ = [
    "ACTION_SCOPES",
    "AUTH_KIND_API_KEY",
    "AUTH_KIND_DEVICE",
    "CLOSE_EXPIRED",
    "CLOSE_FAILED",
    "CLOSE_SIGNED_OUT",
    "CLOSE_TURNED_OFF",
    "DeviceSocket",
    "DeviceSocketError",
    "allowed",
    "forget_grant",
    "lapsed",
    "record_use",
    "refusal",
    "revoked_among",
    "sign_in_turned_off",
    "socket_address",
    "verify_for_socket",
]
