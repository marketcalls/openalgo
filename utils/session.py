import os
from datetime import datetime, timedelta
from functools import wraps

import pytz
from flask import redirect, session, url_for

from utils.logging import get_logger

logger = get_logger(__name__)


def _expiry_turned_off() -> bool:
    """Whether the operator turned the daily expiry off for every login."""
    return os.getenv("DISABLE_SESSION_EXPIRY", "false").lower() == "true"


def is_session_expiry_disabled():
    """Check if session expiry is disabled (e.g., for crypto brokers with 24/7 markets).

    True when DISABLE_SESSION_EXPIRY is set (the install script sets it when a
    crypto broker such as deltaexchange is chosen), or when the broker whose
    keys are in use is a crypto broker by its plugin.json. One broker is logged
    in at a time, so this follows whichever it is.
    """
    if _expiry_turned_off():
        return True
    # The installer sets the flag when a crypto broker is chosen at install
    # time. A crypto broker whose keys are saved in OpenAlgo was never seen by
    # the installer, so the broker logged in decides as well: its plugin.json
    # says whether it trades around the clock. The stored session names it,
    # not the environment, which changes as soon as a login is started.
    try:
        from utils.broker_keys import broker_type, logged_in_broker

        return broker_type(logged_in_broker()) == "crypto"
    except Exception:
        return False


def _login_outlives_rollover() -> bool:
    """Whether this browser's own login runs past the daily rollover.

    Security: the broker logged in now need not be the one this browser logged
    in to. After a change to a crypto broker, a login to the broker before it
    has ended, however long the crypto login runs, and so has a sign-in that
    never reached a broker.
    """
    if _expiry_turned_off():
        return True
    if not is_session_expiry_disabled():
        return False
    from utils.broker_keys import logged_in_broker

    return session.get("broker") == logged_in_broker()


def get_session_expiry_time(broker=None):
    """Get session expiry time set to 3 AM IST next day.

    Args:
        broker: The broker being logged in to, when known. A login computes its
            cookie lifetime before its session is stored, so the stored session
            still names the previous broker (or none) at that moment; passing
            the broker lets a crypto login get its year-long cookie.
    """
    crypto_login = False
    if broker:
        try:
            from utils.broker_keys import broker_type

            crypto_login = broker_type(broker) == "crypto"
        except Exception:
            crypto_login = False
    # Skip expiry for crypto brokers (24/7 markets)
    if crypto_login or is_session_expiry_disabled():
        logger.debug("Session expiry disabled (crypto broker / 24/7 market)")
        return timedelta(days=365)

    now_utc = datetime.now(pytz.timezone("UTC"))
    now_ist = now_utc.astimezone(pytz.timezone("Asia/Kolkata"))

    # Get configured expiry time or default to 3 AM
    expiry_time = os.getenv("SESSION_EXPIRY_TIME", "03:00")
    hour, minute = map(int, expiry_time.split(":"))

    target_time_ist = now_ist.replace(hour=hour, minute=minute, second=0, microsecond=0)

    # If current time is past target time, set expiry to next day
    if now_ist > target_time_ist:
        target_time_ist += timedelta(days=1)

    remaining_time = target_time_ist - now_ist
    logger.debug(f"Session expiry time set to: {target_time_ist}")
    return remaining_time


def set_session_login_time():
    """Set the session login time in IST"""
    now_utc = datetime.now(pytz.timezone("UTC"))
    now_ist = now_utc.astimezone(pytz.timezone("Asia/Kolkata"))
    session["login_time"] = now_ist.isoformat()
    logger.info(f"Session login time set to: {now_ist}")


def mark_signed_in():
    """Record when this browser signed in to OpenAlgo (password, and TOTP if on).

    The sign-in time is what a logout elsewhere and the daily rollover are
    measured against, before a broker login exists and after it. It is always
    later than the last revocation: a clock that ticks coarsely (about 15 ms on
    Windows with Python 3.12) could otherwise stamp a sign-in with the very
    instant a logout elsewhere, or this request's own broker switch, recorded,
    and the new sign-in would read as ended.
    """
    now = datetime.now(pytz.UTC)
    username = session.get("user")
    if username:
        from database.auth_db import get_pre_broker_revoked_at, get_sessions_revoked_at

        for revoked_at in (get_sessions_revoked_at(username), get_pre_broker_revoked_at(username)):
            if revoked_at is not None and now <= revoked_at:
                now = revoked_at + timedelta(microseconds=1)
    session["auth_at"] = now.isoformat()


def _parse_instant(raw):
    """An ISO timestamp from the session as an aware datetime, or None."""
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = pytz.timezone("Asia/Kolkata").localize(value)
    return value


def _signed_in_at():
    """When this browser signed in: the password sign-in, else the broker login."""
    return _parse_instant(session.get("auth_at")) or _parse_instant(session.get("login_time"))


def sign_in_revoked():
    """Whether a logout, password change or reset ended this sign-in elsewhere.

    The session is a signed cookie and a copy can sit on another device, so a
    logout records the instant (database.auth_db.revoke_all_sessions) and every
    sign-in from before it is refused here. A logout from a sign-in with no
    broker login (revoke_pre_broker_sessions) ends every sign-in from before it
    that has not reached a broker login either.
    """
    username = session.get("user")
    signed_in = _signed_in_at()
    if not username or signed_in is None:
        return False
    from database.auth_db import get_pre_broker_revoked_at, get_sessions_revoked_at

    revoked_at = get_sessions_revoked_at(username)
    if revoked_at is not None and signed_in <= revoked_at:
        return True
    if session.get("logged_in"):
        return False
    pre_broker = get_pre_broker_revoked_at(username)
    return pre_broker is not None and signed_in <= pre_broker


def end_session_if_signed_out():
    """Clear this browser's session when its sign-in has ended.

    Two cases, both checked on every request:

    - A logout, password change or password reset on any device ended it.
    - It signed in with a password but never completed a broker login, and the
      daily rollover has passed since. A sign-in from before this check carries
      no sign-in time and has to sign in again once.

    A session with a broker login is left to is_session_valid() and the
    rollover hook in app.py, which also revoke the broker token.

    Returns:
        bool: True when the session was cleared.
    """
    if "user" not in session:
        return False
    reason = None
    if sign_in_revoked():
        reason = "ended by a logout or password change"
    elif not session.get("logged_in"):
        signed_in = _parse_instant(session.get("auth_at"))
        if signed_in is None:
            reason = "has no sign-in time"
        elif not _login_outlives_rollover() and signed_in < last_rollover_boundary():
            reason = "is from before the daily rollover"
    if reason is None:
        return False
    logger.info(f"Clearing a browser session that {reason}")
    session.clear()
    return True


def is_session_valid():
    """Check if the current session is valid"""
    if not session.get("logged_in"):
        logger.debug("Session invalid: 'logged_in' flag not set")
        return False

    # If no login time is set, consider session invalid
    if "login_time" not in session:
        logger.debug("Session invalid: 'login_time' not in session")
        return False

    if sign_in_revoked():
        logger.info("Session invalid: ended by a logout or password change")
        return False

    # Skip expiry check for crypto brokers (24/7 markets)
    if _login_outlives_rollover():
        logger.debug("Session expiry disabled (crypto broker / 24/7 market)")
        return True

    now_utc = datetime.now(pytz.timezone("UTC"))
    now_ist = now_utc.astimezone(pytz.timezone("Asia/Kolkata"))

    # Parse login time
    login_time = datetime.fromisoformat(session["login_time"])

    # The most recent rollover: today's once it has passed, yesterday's before
    # it. Comparing only against today's let any older login through between
    # midnight and the rollover, whether it was a day old or a month old.
    daily_expiry = _todays_rollover_boundary(now_ist)
    if now_ist < daily_expiry:
        daily_expiry -= timedelta(days=1)

    if login_time < daily_expiry:
        logger.info(f"Session expired at {daily_expiry} IST")
        return False

    logger.debug(
        f"Session valid. Current time: {now_ist}, Login time: {login_time}, Daily expiry: {daily_expiry}"
    )
    return True


def _todays_rollover_boundary(now_ist=None):
    """Return today's session-expiry boundary (default 03:00 IST) as a
    timezone-aware IST datetime. Mirrors the boundary used by is_session_valid().

    Accepts an existing IST snapshot so a caller that already read the clock
    compares against the same instant its date was derived from, rather than
    two reads that could straddle the boundary.
    """
    if now_ist is None:
        now_ist = datetime.now(pytz.timezone("UTC")).astimezone(pytz.timezone("Asia/Kolkata"))
    expiry_time = os.getenv("SESSION_EXPIRY_TIME", "03:00")
    hour, minute = map(int, expiry_time.split(":"))
    return now_ist.replace(hour=hour, minute=minute, second=0, microsecond=0)


def last_rollover_boundary(now_ist=None):
    """Return the most recent session-expiry boundary as an IST datetime.

    Today's boundary once it has passed, yesterday's before it: between
    midnight and 03:00 IST the trading session that is still running began at
    yesterday's boundary. Anything authenticated before this instant belongs to
    a session that has ended.
    """
    if now_ist is None:
        now_ist = datetime.now(pytz.timezone("UTC")).astimezone(pytz.timezone("Asia/Kolkata"))
    boundary = _todays_rollover_boundary(now_ist)
    if now_ist < boundary:
        boundary -= timedelta(days=1)
    return boundary


def get_trading_session_date():
    """Return the current trading session's date as an ISO string (IST).

    A trading session runs from SESSION_EXPIRY_TIME (default 03:00 IST) to the
    same time next day, matching the broker token rollover. Between midnight
    and that boundary the session still belongs to the *previous* calendar
    date, so anything bucketed "per trading day" must use this rather than
    ``date.today()`` - which is also the server's local date and may not be IST
    at all on a host outside India.
    """
    now_ist = datetime.now(pytz.timezone("UTC")).astimezone(pytz.timezone("Asia/Kolkata"))
    boundary = _todays_rollover_boundary(now_ist)
    if now_ist < boundary:
        return (now_ist - timedelta(days=1)).date().isoformat()
    return now_ist.date().isoformat()


def get_exchange_date(moment: datetime | None = None) -> str:
    """Return the exchange day's date as an ISO string (IST), now or at an aware ``moment``.

    It ends at 03:00 IST, when every Indian exchange is closed. The trading session
    ends at SESSION_EXPIRY_TIME, which may be set to a time when one is open.
    """
    now_ist = (moment or datetime.now(pytz.timezone("UTC"))).astimezone(
        pytz.timezone("Asia/Kolkata")
    )
    return (now_ist - timedelta(hours=3)).date().isoformat()


def last_exchange_date(session_date: str) -> str:
    """Return the exchange day a trading session ends in, as an ISO string (IST).

    That is the session's own date, or the next one if SESSION_EXPIRY_TIME is after 03:00.
    """
    next_day = datetime.fromisoformat(session_date) + timedelta(days=1)
    end = _todays_rollover_boundary(pytz.timezone("Asia/Kolkata").localize(next_day))
    return get_exchange_date(end - timedelta(microseconds=1))


def _has_fresher_session(username, current_session_id=None):
    """Return True if an active session for ``username`` (other than
    ``current_session_id``) authenticated at or after today's rollover boundary.

    A post-boundary active session means another device has already
    re-established the single shared broker token after the daily ~3 AM expiry,
    so a stale cookie crossing the boundary must NOT trigger the global token
    revoke. See the multi-session audit (finding #1).
    """
    try:
        from database.auth_db import get_active_sessions

        boundary = _todays_rollover_boundary()
        ist = pytz.timezone("Asia/Kolkata")
        for sess in get_active_sessions(username):
            if current_session_id and sess.get("session_id") == current_session_id:
                continue
            raw = sess.get("login_time")
            if not raw:
                continue
            try:
                login_dt = datetime.fromisoformat(raw)
            except ValueError:
                continue
            # SQLite returns naive datetimes (tz stripped on storage); the value
            # is IST wall-clock, so localize it before comparing.
            if login_dt.tzinfo is None:
                login_dt = ist.localize(login_dt)
            if login_dt >= boundary:
                return True
    except Exception as e:
        logger.warning(f"Error checking for fresher sessions for {username}: {e}")
    return False


def has_login_this_trading_session(username) -> bool:
    """Return True if ``username`` has an active session that authenticated at
    or after today's rollover boundary (default 03:00 IST).

    Unlike ``is_session_valid()``, this reads only the database and never
    touches the Flask request-scoped ``session``, so background threads can ask
    it. Used at boot to decide whether the stored broker token belongs to the
    current trading session: Indian broker tokens die at the daily rollover, and
    only a login after that boundary re-establishes one.
    """
    return _has_fresher_session(username)


def _stored_login(username):
    """The stored broker login, read afresh. A login stored since gives another value."""
    from database.auth_db import Auth

    row = Auth.query.populate_existing().filter_by(name=username).first()
    return (row.broker, row.auth, bool(row.is_revoked)) if row else None


def _drop_this_device():
    """Remove this browser's row from the active sessions, and nothing else."""
    session_id = session.get("session_id")
    if not session_id:
        return
    try:
        from database.auth_db import remove_session

        remove_session(session_id)
    except Exception as session_error:
        logger.warning(f"Error removing stale session row: {session_error}")


def revoke_user_tokens(revoke_db_tokens=True):
    """
    Revoke auth tokens for the current user when session expires.

    Also publishes cache invalidation events via ZeroMQ for multi-process deployments.
    This ensures WebSocket proxy and other processes clear their stale cached tokens.
    See GitHub issue #765 for details on the cross-process cache synchronization problem.

    Args:
        revoke_db_tokens (bool): If True, revokes the token in the database (Invalidates API Key).
                                 If False, only clears local caches (Preserves API Key).
    """
    if "user" in session:
        username = session.get("user")
        try:
            from database.auth_db import (
                AuthCommitRefused,
                auth_commit_guard,
                clear_user_sessions,
                invalidate_user_auth_cache,
                upsert_auth,
            )

            login_to_end = _stored_login(username)

            # Clear cache entries first to prevent stale data access. One
            # call that never raises: a membership test then a delete could
            # lose the entry to another thread in between and skip the rest.
            invalidate_user_auth_cache(username)

            # Multi-device guard (audit #1): this is the daily-rollover auto-expiry
            # of a STALE cookie. If another device has already re-authenticated
            # AFTER today's boundary, the single shared broker token in the DB is
            # fresh — not stale. Running the global teardown here would revoke that
            # fresh token, tear down its WebSocket feed (the ZeroMQ invalidation
            # below reaches the proxy and disconnects the adapter), and force-logout
            # every device. Suppress it: drop only THIS device's session row and
            # return, leaving the caller to clear just this cookie. The same holds
            # while a crypto broker is logged in: its token does not end at the
            # rollover, so a cookie that did is from an earlier broker.
            if revoke_db_tokens and (
                is_session_expiry_disabled()
                or _has_fresher_session(username, session.get("session_id"))
            ):
                logger.info(
                    f"Auto-expiry: the broker login of {username} is newer than this "
                    f"device's or runs past the daily rollover. Logging out only this "
                    f"device; the shared broker token and the other devices stay"
                )
                _drop_this_device()
                return

            # Publish cache invalidation event via ZeroMQ for other processes
            # This notifies WebSocket proxy and other processes to clear their stale caches
            try:
                from database.cache_invalidation import publish_all_cache_invalidation
                publish_all_cache_invalidation(username)
                logger.debug(f"Published cache invalidation for user: {username}")
            except Exception as invalidation_error:
                # Don't fail logout if cache invalidation fails
                logger.warning(f"Failed to publish cache invalidation for user {username}: {invalidation_error}")

            # Clear symbol cache on logout/session expiry
            try:
                from database.master_contract_cache_hook import clear_cache_on_logout

                clear_cache_on_logout()
            except Exception as cache_error:
                logger.exception(f"Error clearing symbol cache: {cache_error}")

            # Clear settings cache on logout/session expiry
            try:
                from database.settings_db import clear_settings_cache

                clear_settings_cache()
            except Exception as cache_error:
                logger.exception(f"Error clearing settings cache: {cache_error}")

            # Clear telegram cache on logout/session expiry
            try:
                from database.telegram_db import clear_telegram_cache

                clear_telegram_cache()
            except Exception as cache_error:
                logger.exception(f"Error clearing telegram cache: {cache_error}")

            if revoke_db_tokens:
                # Revoke the auth token in database, unless a login completed
                # since the check above
                def fence():
                    if _stored_login(username) == login_to_end and not _has_fresher_session(
                        username, session.get("session_id")
                    ):
                        return None
                    return "login_failed", "Another broker login completed meanwhile."

                def superseded():
                    """Whether a login was stored since. It closes the old feed itself."""
                    try:
                        stored = _stored_login(username)
                    except Exception:
                        logger.exception("Could not read whether another login was stored")
                        return False
                    if stored is None or stored[2]:
                        return False
                    logger.info(f"Auto-expiry: {username} logged in again, nothing more to end")
                    return True

                # The devices go under the same guard, and the slow feed teardown
                # comes last: a login that completes meanwhile keeps its own.
                after = []
                try:
                    with auth_commit_guard():
                        inserted_id = upsert_auth(
                            username, "", "", revoke=True, fence=fence, defer=after
                        )
                        clear_user_sessions(username)
                except AuthCommitRefused:
                    logger.info(f"Auto-expiry: {username} logged in again meanwhile, token kept")
                    _drop_this_device()
                    return
                if inserted_id is not None:
                    logger.info(f"Auto-expiry: Revoked auth tokens for user: {username}")
                else:
                    logger.error(f"Auto-expiry: Failed to revoke auth tokens for user: {username}")

                if superseded():
                    return
                try:
                    from extensions import socketio

                    socketio.emit(
                        "force_logout",
                        {
                            "message": (
                                "Session expired at market close. Please log in again "
                                "and complete broker authentication."
                            ),
                        },
                    )
                    socketio.emit(
                        "active_sessions_update",
                        {
                            "count": 0,
                            "sessions": [],
                        },
                    )
                    logger.info(f"Auto-expiry: Broadcast force logout for user: {username}")
                except Exception as socket_error:
                    logger.warning(f"Error broadcasting auto-expiry logout: {socket_error}")

                if superseded():
                    return
                for effect in after:
                    effect()
            else:
                logger.info(
                    f"Auto-expiry: Skipped DB revocation for user: {username} (Preserving API access)"
                )

        except Exception as e:
            logger.exception(f"Error revoking tokens during auto-expiry for user {username}: {e}")


def check_session_validity(f):
    """Decorator to check session validity before executing route"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_session_valid():
            # Only an expired broker session is torn down. A sign-in that has
            # not reached a broker login yet (the broker login page, Profile)
            # is not expired, just not far enough for this route: it is
            # refused and kept, and it never held the broker token, so it must
            # not revoke it. Tearing it down signed the trader out whenever
            # those pages touched a route like this, such as the error reporter.
            if session.get("logged_in"):
                revoke_user_tokens()
                session.clear()

            # Check if this is an AJAX/fetch request
            from flask import jsonify, request

            is_ajax = (
                request.headers.get("X-Requested-With") == "XMLHttpRequest"
                or request.headers.get("Accept", "").startswith("application/json")
                or request.content_type == "application/json"
                or request.is_json
            )

            if is_ajax:
                # Return JSON response for AJAX requests instead of redirect
                # This prevents consuming rate limits on the login endpoint
                logger.info("Invalid session detected - returning 401 for AJAX request")
                return jsonify(
                    {
                        "status": "error",
                        "error": "session_expired",
                        "message": "Your session has expired. Please log in again.",
                    }
                ), 401

            logger.info("Invalid session detected - redirecting to login")
            return redirect(url_for("auth.login"))
        logger.debug("Session validated successfully")
        return f(*args, **kwargs)

    return decorated_function


def check_signed_in(f):
    """Admit a trader signed in to OpenAlgo, with or without a broker login.

    For Profile, where a new install adds its first broker's keys before any
    broker login, as OpenAlgo Desktop allows. A session with a broker login
    gets the full check_session_validity; one without is admitted while its
    sign-in stands (end_session_if_signed_out); anyone else is refused the
    same way check_session_validity refuses.
    """
    validated = check_session_validity(f)

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get("logged_in"):
            return validated(*args, **kwargs)
        if "user" in session and not end_session_if_signed_out():
            return f(*args, **kwargs)
        return validated(*args, **kwargs)

    return decorated_function


def invalidate_session_if_invalid(f):
    """Decorator to invalidate session if invalid without redirecting"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_session_valid() and session.get("logged_in"):
            logger.info("Invalid session detected - clearing session")
            # Revoke tokens before clearing session
            revoke_user_tokens()
            session.clear()
        return f(*args, **kwargs)

    return decorated_function
