"""A password check within 10 minutes before a device approval.

The owner removed the authenticator code from device approvals, so a copied
web session cookie must not be enough to sign a device in: Approve needs a
password check within the last :data:`FRESH_SECONDS`. The login form stamps
the session (after the login authenticator step when the trader has one), and
so does the approval page's own "Confirm your password" step
(:func:`confirm_password`), which asks exactly what the login form asks.

Five wrong confirmations in 15 minutes lock device approvals for 15 minutes
for the account, whatever request they were made for (I-4). The budget is
in-process, which is correct under the mandatory single worker; its read,
change and write happen under the cache's own real lock and touch memory
only.

Nothing here reads or writes ``totp_verified_at``: Remote MCP's own freshness
rule is unchanged.

Design: docs/prd/device-auth.md, "Without an authenticator code, what protects
the approval" and "Further rules".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from flask import session

from utils.device_auth import audit as device_audit
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

#: How long a password check lets the trader approve devices (the life of a device code).
FRESH_SECONDS = 600
#: Wrong confirmations within FAILURE_WINDOW_SECONDS that lock approvals ...
MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 900
#: ... for this long.
LOCK_SECONDS = 900
#: A stamp this far in the future (a clock set back) still reads as fresh.
_CLOCK_SKEW_SECONDS = 60

SESSION_KEY = "password_verified_at"


@dataclass(frozen=True)
class _Budget:
    """One account's recent wrong confirmations, and until when approvals are locked."""

    failures: tuple[datetime, ...]
    locked_until: datetime | None


#: username -> _Budget. Single-user installs hold one entry; the bound only
#: guards against a misuse. The TTL outlives both the window and the lock, so
#: an entry never expires while it still matters (its timestamps decide).
_budget = LockedTTLCache(maxsize=64, ttl=FAILURE_WINDOW_SECONDS + LOCK_SECONDS + 60)


def _now() -> datetime:
    """The clock, aware UTC. Patched by tests."""
    return datetime.now(UTC)


def _reset_for_tests() -> None:
    _budget.clear()


def _authenticate(username: str, password: str) -> bool:
    """The login form's own password check. Patched by tests."""
    from database.user_db import authenticate_user

    return bool(authenticate_user(username, password))


def _parse(raw) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


def stamp_password_verified() -> None:
    """Record in the session that the password was checked now."""
    session[SESSION_KEY] = _now().isoformat()


def password_is_fresh() -> bool:
    """Whether this session's password was checked within the last 10 minutes.

    A session from before the upgrade carries no stamp and must confirm.
    """
    stamped = _parse(session.get(SESSION_KEY))
    if stamped is None:
        return False
    age = (_now() - stamped).total_seconds()
    return -_CLOCK_SKEW_SECONDS <= age <= FRESH_SECONDS


def _locked(entry: _Budget | None, now: datetime) -> bool:
    return entry is not None and entry.locked_until is not None and now < entry.locked_until


def approvals_locked(username: str) -> bool:
    """Whether five wrong confirmations in 15 minutes locked this account's approvals."""
    return _locked(_budget.get(username), _now())


def _record_failure(username: str) -> tuple[int, bool]:
    """Count one wrong confirmation. Returns the failures in the window and whether it locked."""
    now = _now()
    window = timedelta(seconds=FAILURE_WINDOW_SECONDS)
    with _budget.lock:
        entry = _budget.get(username)
        failures = tuple(t for t in (entry.failures if entry else ()) if now - t < window)
        failures += (now,)
        count = len(failures)
        locked_until = entry.locked_until if _locked(entry, now) else None
        if count >= MAX_FAILURES:
            locked_until = now + timedelta(seconds=LOCK_SECONDS)
            failures = ()
        _budget[username] = _Budget(failures, locked_until)
    return count, locked_until is not None


def _record_success(username: str) -> bool:
    """Start the count again. False when a lock landed meanwhile, which then stands."""
    now = _now()
    with _budget.lock:
        entry = _budget.get(username)
        if _locked(entry, now):
            return False
        _budget.pop(username, None)
    return True


def confirm_password(user, password, totp_code) -> tuple[bool, str | None]:
    """The approval page's "Confirm your password" step.

    Asks what the login form asks: the password, plus the authenticator code
    only when ``user.is_totp_required_for("login")``. Never more than a fresh
    login would.

    Args:
        user: The signed-in ``User``.
        password: The password as typed.
        totp_code: The authenticator code, or None.

    Returns:
        ``(True, None)`` after stamping the session, or ``(False, reason)``
        with ``locked`` (approvals are locked; nothing was checked),
        ``totp_required`` (the code is needed; nothing was checked or counted)
        or ``wrong`` (counted toward the account's budget).
    """
    username = user.username
    if approvals_locked(username):
        device_audit.audit("reauth.failed", user=username, locked=True, checked=False)
        return False, "locked"
    needs_code = bool(user.is_totp_required_for("login"))
    code = totp_code.strip() if isinstance(totp_code, str) else ""
    if needs_code and not code:
        return False, "totp_required"

    ok = isinstance(password, str) and bool(password) and _authenticate(username, password)
    if ok and needs_code:
        ok = bool(user.verify_totp(code))
    if not ok:
        count, locked = _record_failure(username)
        device_audit.warn("reauth.failed", user=username, failures_in_window=count, locked=locked)
        return False, "locked" if locked else "wrong"

    if not _record_success(username):
        return False, "locked"
    stamp_password_verified()
    device_audit.audit("reauth.ok", user=username, failures_in_window=0)
    return True, None


__all__ = [
    "FAILURE_WINDOW_SECONDS",
    "FRESH_SECONDS",
    "LOCK_SECONDS",
    "MAX_FAILURES",
    "SESSION_KEY",
    "approvals_locked",
    "confirm_password",
    "password_is_fresh",
    "stamp_password_verified",
]
