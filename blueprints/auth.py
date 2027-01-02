import hashlib
import os
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

from flask import (
    Blueprint,
    Response,
    abort,
    after_this_request,
    current_app,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    request,
    session,
    url_for,
)
from flask_wtf.csrf import generate_csrf
from itsdangerous import BadSignature, URLSafeTimedSerializer

from database.auth_db import invalidate_user_auth_cache, upsert_auth
from database.settings_db import get_smtp_settings, set_smtp_settings
from database.user_db import (  # Import the function
    User,
    authenticate_user,
    clear_password_reset_grants,
    db_session,
    find_user_by_email,
    find_user_by_exact_username,
    find_user_by_username,
    issue_password_reset_grant,
    password_reset_grant_is_open,
    reset_password_with_grant,
)
from extensions import socketio
from limiter import limiter  # Import the limiter instance
from utils.config import build_external_url
from utils.email_debug import debug_smtp_connection
from utils.email_utils import send_password_reset_email, send_test_email
from utils.ip_helper import get_real_ip, rate_limit_address, visitor_at
from utils.logging import get_logger
from utils.session import (
    check_session_validity,
    check_signed_in,
    is_session_valid,
    mark_signed_in,
    revoke_user_tokens,
)

# Initialize logger
logger = get_logger(__name__)

# Access environment variables
LOGIN_RATE_LIMIT_MIN = os.getenv("LOGIN_RATE_LIMIT_MIN", "5 per minute")
LOGIN_RATE_LIMIT_HOUR = os.getenv("LOGIN_RATE_LIMIT_HOUR", "25 per hour")
RESET_RATE_LIMIT = os.getenv("RESET_RATE_LIMIT", "15 per hour")  # Password reset rate limit

#: Wrong passwords the account takes in all. Four visitors' worth, so that no
#: single stranger can use it up.
ACCOUNT_PASSWORD_LIMIT = "25 per minute;100 per hour"
KNOWN_VISITOR_DAYS = 30
KNOWN_BROWSER_SECONDS = 365 * 24 * 60 * 60

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _visitor_is_known() -> bool:
    """Whether a sign-in succeeded from this visitor's address lately."""
    from database.auth_db import get_sign_in_addresses

    return rate_limit_address() in map(visitor_at, get_sign_in_addresses(KNOWN_VISITOR_DAYS))


def _known_browser_signer() -> URLSafeTimedSerializer:
    """Signs the mark of a known browser.

    Security: a new password and turning 2FA for sign-in on or off end every
    mark, so those of someone who knew the old password give no more guesses.
    """
    user = find_user_by_username()
    account = f"{user.password_hash}:{user.is_totp_required_for('login')}" if user else ""
    digest = hashlib.sha256(account.encode()).hexdigest()
    return URLSafeTimedSerializer(str(current_app.secret_key), salt=f"known-browser:{digest}")


def _known_browser_cookie() -> str:
    return f"{current_app.config['SESSION_COOKIE_NAME']}_known"


def _remember_browser() -> None:
    """Mark the browser a sign-in just succeeded in. The mark signs nobody in."""
    mark = _known_browser_signer().dumps(secrets.token_hex(16))

    @after_this_request
    def store(response: Response) -> Response:
        response.set_cookie(
            _known_browser_cookie(),
            mark,
            max_age=KNOWN_BROWSER_SECONDS,
            httponly=True,
            samesite="Lax",
            secure=current_app.config["SESSION_COOKIE_SECURE"],
        )
        return response


def _known_browser() -> str | None:
    """The browser asking, when a sign-in succeeded in it before."""
    try:
        return _known_browser_signer().loads(
            request.cookies.get(_known_browser_cookie(), ""), max_age=KNOWN_BROWSER_SECONDS
        )
    except BadSignature:
        return None


def _account_limit(limit: str, applies: Callable[[], bool] = lambda: True):
    """Limit the failed attempts at the account, counted over all visitors.

    Security: the limits above it count each visitor, so without this one the
    guesses at a password or a 6-digit code grow with the addresses a stranger
    has. A route reports a failed attempt with ``_attempt_failed`` and accepts
    attempts by POST only. A stranger who uses this limit up must not keep the
    trader out: a browser that signed in before has a count of its own, and at
    an address that signed in lately only the visitor's own limits apply.
    """
    return limiter.limit(
        limit,
        key_func=lambda: _known_browser() or "account",
        exempt_when=lambda: request.method != "POST" or not applies() or _visitor_is_known(),
        deduct_when=lambda response: g.get("account_attempt_failed", False),
    )


def _attempt_failed() -> None:
    g.account_attempt_failed = True


def _checks_reset_code() -> bool:
    body = request.get_json(silent=True) if request.is_json else request.form
    return isinstance(body, Mapping) and body.get("step") == "totp"


def _hash_reset_token(token: str) -> str:
    """
    Hash a password-reset token for storage in the session.

    Flask's default session is a signed - not encrypted - cookie, so anything
    put in it is readable by whoever holds the cookie. Storing the raw reset
    token there means the caller who *requested* the reset can read it straight
    back out of their own cookie, without ever seeing the email it was sent to.
    Since the reset endpoint is unauthenticated by necessity, that caller may be
    an attacker who supplied someone else's address. Keeping only the hash means
    the raw token exists solely in the email (or the TOTP response, which is
    handed to a user who has already proven possession of the authenticator).

    Args:
        token: The raw reset token.

    Returns:
        str: Hex-encoded SHA-256 digest of the token.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utcnow_iso() -> str:
    """ISO timestamp used for TOTP freshness markers in the session."""
    from datetime import datetime

    return datetime.utcnow().isoformat()


# How long the password→TOTP step is allowed to dawdle before the pending
# session marker is expired. Short window — we want a stolen browser session
# without the TOTP app to time out, not allow indefinite retry.
_PENDING_TOTP_MAX_AGE_SECS = 300  # 5 minutes


def _pending_totp_is_fresh() -> bool:
    """True if the password step happened within the last 5 minutes."""
    started = session.get("pending_totp_started_at")
    if not started:
        return False
    try:
        from datetime import datetime, timedelta

        ts = datetime.fromisoformat(started)
        return datetime.utcnow() - ts <= timedelta(seconds=_PENDING_TOTP_MAX_AGE_SECS)
    except (TypeError, ValueError):
        return False


def _clear_pending_totp() -> None:
    session.pop("pending_totp_user", None)
    session.pop("pending_totp_started_at", None)


def _stamp_password_check() -> None:
    """Device approvals need a password check within 10 minutes; a login is one.

    Best effort: without the stamp the approval page asks for the password.
    """
    try:
        from utils.device_auth.freshness import stamp_password_verified

        stamp_password_verified()
    except Exception:
        logger.exception("Could not record the password check for device approvals")


@auth_bp.teardown_app_request
def _drop_staged_broker_keys(exception=None):
    """Every request, app-wide: drop a broker login's staged keys and slot, and any pin.

    Even when a view did not reach its own cleanup: a pooled thread (gthread)
    or a keep-alive greenlet (eventlet) serves the next request with the same
    context, and must read the process's keys (utils.broker_keys).
    """
    try:
        from utils.auth_utils import end_broker_login
        from utils.broker_keys import clear_pin

        end_broker_login()
        clear_pin()
    except Exception:
        logger.exception("Could not drop a request's broker keys")


@auth_bp.errorhandler(429)
def ratelimit_handler(e):
    return jsonify(status="error", message="Too many login attempts. Please wait a minute and try again."), 429


@auth_bp.route("/csrf-token", methods=["GET"])
def get_csrf_token():
    """Return a CSRF token for React SPA to use in form submissions."""
    token = generate_csrf()
    return jsonify({"csrf_token": token})


def _drop_expired_login() -> None:
    """Sign this browser out when its login is from before the daily rollover.

    Security: app.py's rollover check skips /auth/broker/, so those routes
    apply it. A copied cookie from an earlier day must not join the broker
    session of today or start a broker login. It clears this cookie only:
    revoking the broker token here could end the login of today.
    """
    if session.get("logged_in") and not is_session_valid():
        session.clear()


@auth_bp.route("/broker/login", methods=["POST"])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
def start_broker_login():
    """Start a login to one broker and return the address that begins it.

    A CSRF-checked POST, so another site cannot start a login in the trader's
    browser. The server checks the broker may be used now, reads its keys,
    records a pending login for this browser and builds the broker's sign-in
    address. The keys go into the environment only at the callback, under the
    login slot. The callback accepts the broker's answer only for a login
    started here.

    Another broker may be logged in: its session ends when this login
    completes, as in OpenAlgo Desktop. Refused up front while that broker
    still runs Live automation (utils/broker_switch.py).
    """
    _drop_expired_login()
    if "user" not in session:
        return jsonify({"status": "error", "message": "Sign in to OpenAlgo first."}), 401

    from utils.broker_keys import BrokerKeysRefused, enabled_brokers, keys_for_login
    from utils.broker_login import start_broker_login as begin_login

    data = request.get_json(silent=True) or {}
    broker = str(data.get("broker") or request.form.get("broker") or "").strip().lower()
    if broker not in enabled_brokers():
        return jsonify({"status": "error", "message": "Choose a broker from the list."}), 400
    # A login asked for after Open Dashboard was refused: the broker ended the
    # session this browser still holds, so it must not be sent back to it.
    relogin = data.get("relogin", False)
    if not isinstance(relogin, bool):
        return jsonify({"status": "error", "message": "Choose a broker from the list."}), 400

    if not relogin and session.get("broker") == broker and _browser_session_live():
        return jsonify({"status": "success", "url": "/dashboard"})

    try:
        keys = keys_for_login(broker)
    except BrokerKeysRefused as exc:
        return jsonify({"status": "error", "message": str(exc)}), 409

    # The broker logged in now, or last if a logout ended it while its
    # automation kept running, must not be replaced under that automation.
    from utils.broker_switch import refusal_for_login

    refusal = refusal_for_login(broker, session["user"])
    if refusal:
        return jsonify({"status": "error", "message": refusal}), 409

    from utils.broker_login import BrokerLoginRefused

    try:
        url = begin_login(keys)
    except BrokerLoginRefused:
        return jsonify(
            {"status": "error", "message": "The broker login could not be started. Try again."}
        ), 500
    return jsonify({"status": "success", "url": url})


@auth_bp.route("/broker/resume", methods=["POST"])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
def resume_broker_session():
    """Join the broker session that is logged in now, from Select Broker.

    Open Dashboard on the logged-in broker's card. That session may have been
    opened on another device, so this browser joins it the way a sign-in does
    (_try_resume_broker_session): the stored token is checked with the broker
    first. A browser already on the session goes straight to the dashboard
    only while that session is still live; a cookie left on a session that
    was revoked is dropped and the stored session checked like any other.
    A CSRF-checked POST.
    """
    _drop_expired_login()
    if "user" not in session:
        return jsonify({"status": "error", "message": "Sign in to OpenAlgo first."}), 401
    if session.get("logged_in"):
        if _browser_session_live():
            return jsonify({"status": "success", "redirect": "/dashboard"})
        session.pop("logged_in", None)
        session.pop("broker", None)
        session.pop("session_id", None)
    resumed = _try_resume_broker_session(session["user"])
    if resumed is None:
        if g.get("broker_resume_outcome") == "unknown":
            message = "The broker did not answer. Try again, or log in to the broker again."
        else:
            message = "That broker session has ended. Log in to the broker again."
        return jsonify({"status": "error", "message": message}), 409
    return resumed


def _browser_session_live() -> bool:
    """Whether this browser's broker session is the live one, with a token stored.

    The cookie alone says only that this browser once joined a session: the
    broker may have refused the token since, or the rollover ended it.
    """
    from database.auth_db import get_auth_token
    from utils.broker_keys import live_broker

    broker = session.get("broker")
    if not session.get("logged_in") or not broker or live_broker() != broker:
        return False
    return bool(get_auth_token(session.get("user")))


@auth_bp.route("/check-setup", methods=["GET"])
def check_setup_required():
    """Check if initial setup is required (no users exist)."""
    needs_setup = find_user_by_username() is None
    return jsonify({"status": "success", "needs_setup": needs_setup})


def _broker_validation_failure_reason(funds_data):
    """Return a reason when a broker funds response represents auth/API failure."""
    if not funds_data:
        return "empty funds response"

    if not isinstance(funds_data, dict):
        return None

    status = str(funds_data.get("status", "")).lower()
    if status in {"error", "failed", "failure"}:
        return str(
            funds_data.get("message")
            or funds_data.get("errorMessage")
            or funds_data.get("errors")
            or funds_data.get("error")
            or "broker returned error status"
        )

    for key in ("errorType", "errorCode", "errorMessage", "errors", "error"):
        value = funds_data.get(key)
        if value:
            return str(value)

    return None


def _try_resume_broker_session(username):
    """
    Check if the user has an existing valid broker session in the DB.
    If so, validate it with a lightweight funds API call and resume
    the session without requiring broker OAuth re-authentication.

    The resume holds the broker slot alone from the first read to the commit,
    so no login starts or commits while the stored session is checked, and it
    calls the broker with that broker's keys staged for this request only.
    Before storing anything it re-reads the stored session: one that changed
    while it was checked is not resumed.

    A token the broker issued before the rollover is revoked without asking
    the broker, and so is one the broker refuses: either way the session has
    ended, and Select Broker must offer a login rather than Open Dashboard.
    A check that fails without a refusal (a timeout, a rate limit, an outage)
    keeps the token. ``g.broker_resume_outcome`` says which: "ended" or
    "unknown" when None is returned.

    Returns a JSON response if session was resumed, or None to proceed
    with normal broker OAuth flow.
    """
    from database.auth_db import decrypt_token, get_auth_token_dbquery
    from utils.auth_utils import begin_broker_login, end_broker_login
    from utils.broker_keys import BrokerKeysRefused, publication_generation, token_still_current

    g.pop("broker_resume_outcome", None)
    try:
        auth_obj = get_auth_token_dbquery(username)
        if not auth_obj or auth_obj.is_revoked:
            return None

        # Decrypt the stored broker token
        auth_token = decrypt_token(auth_obj.auth)
        if not auth_token:
            return None

        broker = auth_obj.broker
        feed_token = decrypt_token(auth_obj.feed_token) if auth_obj.feed_token else None
        user_id = auth_obj.user_id

        # The stored session's broker may not be the one whose keys the
        # process holds (a restart, or keys saved in OpenAlgo), so its keys
        # are staged for the check. Refused while any login holds the slot.
        try:
            begin_broker_login(broker, exclusive=True)
        except BrokerKeysRefused as exc:
            logger.info(f"Not resuming the {broker} session for {username}: {exc}")
            return None
        g.broker_publish_if = publication_generation()
        g.broker_login_is_resume = True
        # A sign-out while the stored session is checked stops its commit.
        g.broker_login_started_at = datetime.now(UTC)

        if not token_still_current(username, broker):
            # Issued before the rollover: dead at the broker, whoever resumed it today.
            logger.info(f"The stored {broker} token of {username} is from before the rollover")
            _revoke_dead_session(username, broker, auth_token, "token_expired")
            g.broker_resume_outcome = "ended"
            return None

        outcome, detail = _token_check(broker, auth_token)
        if outcome == "refused":
            logger.info(f"{broker} refused the stored token of {username}: {detail}")
            _revoke_dead_session(username, broker, auth_token, "broker_refused")
            g.broker_resume_outcome = "ended"
            return None
        if outcome == "unknown":
            logger.info(f"Could not check the stored {broker} token of {username}: {detail}")
            g.broker_resume_outcome = "unknown"
            return None

        # The session checked must still be the one stored: a logout, a
        # revoke or a new login meanwhile is not undone by resuming.
        if not _stored_session_unchanged(username, broker, auth_token):
            logger.info(f"Not resuming the {broker} session for {username}: it changed meanwhile")
            return None

        # Token is valid — resume the session via handle_auth_success
        logger.info(f"Resuming existing broker session for {username} (broker: {broker})")

        from utils.auth_utils import handle_auth_success
        # Call handle_auth_success for its side effects (session setup, DB upsert,
        # master contract loading) but ignore its response format — the login
        # endpoint must always return JSON for the React frontend's fetch() call.
        # Whether it stored the session is what it records in g.
        try:
            handle_auth_success(
                auth_token=auth_token,
                user_session_key=username,
                broker=broker,
                feed_token=feed_token,
                user_id=user_id,
            )
        except Exception as e:
            logger.error(f"handle_auth_success failed during resume: {e}", exc_info=True)
        if not g.get("broker_login_completed"):
            # Refused or failed: clear partial session state and fall through to OAuth
            session.pop("logged_in", None)
            session.pop("broker", None)
            session.pop("session_id", None)
            return None

        logger.info(f"Session resume complete for {username}, redirecting to dashboard")
        return jsonify({
            "status": "success",
            "message": "Broker session resumed",
            "redirect": "/dashboard",
            "broker": broker,
        }), 200

    except Exception as e:
        logger.error(f"Error trying to resume broker session: {e}", exc_info=True)
        return None
    finally:
        end_broker_login()


def _stored_session_unchanged(username, broker, auth_token):
    """Whether the stored broker session is still `broker` with `auth_token`, read afresh."""
    from database.auth_db import Auth, decrypt_token

    try:
        row = Auth.query.populate_existing().filter_by(name=username).first()
    except Exception:
        logger.exception("Could not re-read the stored broker session")
        return False
    return bool(
        row
        and not row.is_revoked
        and row.broker == broker
        and row.auth
        and decrypt_token(row.auth) == auth_token
    )


def _token_check(broker: str, auth_token: str) -> tuple[str, str]:
    """Ask the broker whether ``auth_token`` still works, with a funds call.

    The plugins return the same empty or error result for a refused token and
    for a timeout or an outage, so the broker's own answers are watched
    (utils.httpx_client.watch_for_refused_token): a failed check is a refusal
    only when the broker said so.

    Returns:
        ("valid" | "refused" | "unknown", why the check failed).
    """
    import importlib

    from utils.httpx_client import watch_for_refused_token

    failure = None
    with watch_for_refused_token() as refused:
        try:
            broker_module = importlib.import_module(f"broker.{broker}.api.funds")
            if hasattr(broker_module, "test_auth_token"):
                is_valid, error_message = broker_module.test_auth_token(auth_token)
                if not is_valid:
                    failure = str(error_message or "the token test failed")
            if failure is None:
                failure = _broker_validation_failure_reason(
                    broker_module.get_margin_data(auth_token)
                )
        except Exception as e:
            # A plugin raises whatever its client raised: a boundary.
            logger.exception(f"Could not check the stored {broker} token")
            failure = f"{type(e).__name__}: {e}"
    if failure is None:
        return "valid", ""
    return ("refused" if refused else "unknown"), failure


def _revoke_dead_session(username: str, broker: str, auth_token: str, reason: str) -> bool:
    """Revoke a stored broker session the broker has ended, if it is still the one stored.

    The check is the write's fence: a login that stored a new token since the
    session was read is never revoked by this. The devices' session records go
    with it, as at the daily expiry; no browser's sign-in ends, so the one
    asking can go straight on to log in to the broker.

    Returns:
        bool: Whether the session was revoked.
    """
    from database.auth_db import AuthCommitRefused, clear_user_sessions, log_login_attempt

    def fence() -> tuple[str, str] | None:
        if _stored_session_unchanged(username, broker, auth_token):
            return None
        return "login_failed", "The broker session changed while it was checked."

    try:
        # The broker is kept on the row so the feed teardown finds its pool.
        upsert_auth(username, "", broker, revoke=True, fence=fence)
    except AuthCommitRefused:
        logger.info(f"Not revoking the {broker} session of {username}: it changed meanwhile")
        return False
    except Exception:
        logger.exception(f"Could not revoke the ended {broker} session of {username}")
        return False
    clear_user_sessions(username)
    log_login_attempt(
        username,
        get_real_ip(),
        request.headers.get("User-Agent", ""),
        status="failed",
        login_type="resume",
        broker=broker,
        failure_reason=reason,
    )
    logger.info(f"Revoked the ended {broker} session of {username} ({reason})")
    return True


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
@_account_limit(ACCOUNT_PASSWORD_LIMIT)
def login():
    # Handle POST requests first (for React SPA / AJAX login)
    if request.method == "POST":
        logger.info(f"[LOGIN] POST from IP={get_real_ip()}, UA={request.headers.get('User-Agent', '')[:80]}")
        logger.info(f"[LOGIN] Session state: user={session.get('user')}, logged_in={session.get('logged_in')}, broker={session.get('broker')}")

        # Check if setup is required
        if find_user_by_username() is None:
            logger.info("[LOGIN] No users exist, redirecting to setup")
            return jsonify(
                {
                    "status": "error",
                    "message": "Please complete initial setup first.",
                    "redirect": "/setup",
                }
            ), 400

        # Check if already logged in (check logged_in first — it means
        # broker auth is complete; "user" alone means only password was done)
        if session.get("logged_in"):
            if is_session_valid():
                logger.info("[LOGIN] Already fully logged in, redirecting to /dashboard")
                return jsonify(
                    {"status": "success", "message": "Already logged in", "redirect": "/dashboard"}
                ), 200

            logger.info("[LOGIN] Existing session expired; clearing before password login")
            revoke_user_tokens()
            session.clear()

        if "user" in session:
            logger.info("[LOGIN] User in session but not logged_in, redirecting to /broker")
            return jsonify(
                {"status": "success", "message": "Already logged in", "redirect": "/broker"}
            ), 200

        username = request.form["username"]
        password = request.form["password"]

        ip = get_real_ip()
        ua = request.headers.get("User-Agent", "")

        if authenticate_user(username, password):
            logger.info(f"[LOGIN] Password auth success for: {username}")
            # Start every authenticated session from a clean slate.
            #
            # This runs after the password check but BEFORE any authenticated
            # value is written: session["user"] is set immediately below, and
            # "logged_in" is not set until broker auth completes in
            # handle_auth_success(). So nothing authenticated is discarded here.
            #
            # This is state hygiene, not a session-fixation fix. Flask signs the
            # whole session into the cookie (SecureCookieSessionInterface), so
            # there is no server-side session id an attacker could pre-plant and
            # later reuse. What it does prevent is leftovers from an abandoned
            # earlier flow surviving into the authenticated session: a
            # password-reset token, a stale broker key, or a half-finished TOTP
            # park being layered under the new values instead of replaced.
            #
            # Safe for CSRF: POST /auth/login is exempt (no session exists yet)
            # and the frontend re-fetches a token from /auth/csrf-token before
            # each mutating request. session.permanent is set in
            # handle_auth_success() once broker auth succeeds.
            session.clear()

            # If the user has 2FA enabled for login, defer setting session["user"]
            # until TOTP is verified. This is the gate that prevents an attacker
            # with only the password from progressing to broker login. We park
            # the username on a transient key that POST /auth/login/totp will
            # consume on success, and clear on failure or timeout.
            user = find_user_by_exact_username(username)
            if user is not None and user.is_totp_required_for("login"):
                session.pop("user", None)
                session["pending_totp_user"] = username
                session["pending_totp_started_at"] = _utcnow_iso()
                logger.info(f"[LOGIN] TOTP required for: {username}; awaiting second factor")
                return jsonify(
                    {"status": "totp_required", "message": "Enter the 6-digit code from your authenticator app."}
                ), 200

            session["user"] = username  # Set the username in the session
            mark_signed_in()
            _stamp_password_check()
            _remember_browser()

            # Try to resume existing broker session (skip OAuth if token still valid)
            resumed = _try_resume_broker_session(username)
            logger.info(f"[LOGIN] Resume result: {resumed is not None}, type={type(resumed).__name__ if resumed else 'None'}")
            if resumed:
                logger.info("[LOGIN] Returning resume response to frontend")
                from database.auth_db import log_login_attempt
                log_login_attempt(username, ip, ua, status="success",
                                  login_type="resume", broker=session.get("broker"))
                return resumed

            # No valid broker session — redirect to broker login
            logger.info("[LOGIN] No valid broker session, redirecting to /broker")
            from database.auth_db import log_login_attempt
            log_login_attempt(username, ip, ua, status="success", login_type="password")
            return jsonify({"status": "success"}), 200
        else:
            _attempt_failed()
            from database.auth_db import log_login_attempt
            log_login_attempt(username, get_real_ip(),
                              request.headers.get("User-Agent", ""),
                              status="failed", login_type="password",
                              failure_reason="invalid_credentials")
            return jsonify({"status": "error", "message": "Invalid credentials"}), 401

    # Handle GET requests - redirect to React frontend
    if find_user_by_username() is None:
        return redirect("/setup")

    if session.get("logged_in"):
        if is_session_valid():
            return redirect("/dashboard")

        revoke_user_tokens()
        session.clear()

    if "user" in session:
        return redirect("/broker")

    return redirect("/login")


@auth_bp.route("/login/totp", methods=["POST"])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
@_account_limit(LOGIN_RATE_LIMIT_HOUR)
def login_totp():
    """Second factor for the dashboard login flow.

    Only reachable after a successful password step on a user that has
    ``totp_required_for_login`` enabled. The password step deliberately
    leaves ``session["user"]`` unset and parks the username on
    ``session["pending_totp_user"]`` so an attacker with only the
    password cannot progress.

    On success: sets ``session["user"]`` and stamps
    ``session["totp_verified_at"]`` so downstream code (notably the
    Phase 2 OAuth ``/oauth/authorize`` endpoint) can require a fresh
    TOTP.
    """
    if not _pending_totp_is_fresh():
        _clear_pending_totp()
        return jsonify(
            {
                "status": "error",
                "message": "Login session expired. Please sign in again.",
                "redirect": "/login",
            }
        ), 401

    pending_username = session.get("pending_totp_user")
    if not pending_username:
        return jsonify({"status": "error", "message": "No pending login. Sign in first."}), 401

    data = request.get_json(silent=True) or {}
    totp_code = (data.get("totp_code") or request.form.get("totp_code") or "").strip()
    if not totp_code:
        return jsonify({"status": "error", "message": "TOTP code is required."}), 400

    user = find_user_by_exact_username(pending_username)
    if user is None or not user.verify_totp(totp_code):
        _attempt_failed()
        from database.auth_db import log_login_attempt

        log_login_attempt(
            pending_username,
            get_real_ip(),
            request.headers.get("User-Agent", ""),
            status="failed",
            login_type="totp",
            failure_reason="invalid_totp",
        )
        # Don't clear the pending marker on a single bad code — let the
        # rate limiter handle brute force. The 5-min freshness window
        # caps total attempts anyway.
        return jsonify({"status": "error", "message": "Invalid TOTP code."}), 401

    # Promote the pending login to a real session.
    session["user"] = pending_username
    session["totp_verified_at"] = _utcnow_iso()
    mark_signed_in()
    _stamp_password_check()
    _clear_pending_totp()
    _remember_browser()

    ip = get_real_ip()
    ua = request.headers.get("User-Agent", "")
    from database.auth_db import log_login_attempt

    # Try resuming an existing broker session, same path as plain login.
    resumed = _try_resume_broker_session(pending_username)
    if resumed:
        log_login_attempt(
            pending_username, ip, ua, status="success",
            login_type="totp_resume", broker=session.get("broker"),
        )
        return resumed

    log_login_attempt(pending_username, ip, ua, status="success", login_type="totp")
    return jsonify({"status": "success"}), 200


@auth_bp.route("/2fa/status", methods=["GET"])
@check_session_validity
def two_factor_status():
    """Return the signed-in user's current 2FA configuration."""
    user = find_user_by_exact_username(session["user"])
    if user is None:
        return jsonify({"status": "error", "message": "User not found."}), 404
    return jsonify(
        {
            "status": "success",
            "totp_enabled": bool(user.totp_enabled),
            "totp_required_for_login": bool(user.totp_required_for_login),
            "totp_required_for_mcp": bool(user.totp_required_for_mcp),
            "totp_required_for_password_reset": bool(user.totp_required_for_password_reset),
            "last_totp_verified_at": session.get("totp_verified_at"),
        }
    )


@auth_bp.route("/2fa/configure", methods=["POST"])
@check_session_validity
def two_factor_configure():
    """Enable / disable 2FA and set per-purpose flags atomically.

    The user must verify a current TOTP code in the same request whether
    they are turning the master switch on or off — both transitions are
    sensitive enough to demand proof of TOTP-app access. If the master is
    off in the new state, every per-purpose flag is forced to False as
    well so the stored config is consistent.
    """
    data = request.get_json(silent=True) or {}
    totp_code = (data.get("totp_code") or "").strip()
    if not totp_code:
        return jsonify({"status": "error", "message": "TOTP code is required to change 2FA settings."}), 400

    user = find_user_by_exact_username(session["user"])
    if user is None:
        return jsonify({"status": "error", "message": "User not found."}), 404

    if not user.verify_totp(totp_code):
        return jsonify({"status": "error", "message": "Invalid TOTP code."}), 401

    enabled = bool(data.get("totp_enabled", False))
    # Per-purpose flags are interpreted only when the master is on. When
    # the master is off they are forced False to avoid stale-on-disk
    # configuration that would silently re-engage on the next enable.
    purpose_login = bool(data.get("totp_required_for_login", False)) if enabled else False
    purpose_mcp = bool(data.get("totp_required_for_mcp", False)) if enabled else False
    purpose_reset = bool(data.get("totp_required_for_password_reset", False)) if enabled else False

    user.totp_enabled = enabled
    user.totp_required_for_login = purpose_login
    user.totp_required_for_mcp = purpose_mcp
    user.totp_required_for_password_reset = purpose_reset
    db_session.commit()

    # Stamp the session so any downstream "fresh TOTP" check considers
    # this verification recent. Useful in the same-page UX where a user
    # toggles 2FA and immediately uses an OAuth flow.
    session["totp_verified_at"] = _utcnow_iso()

    logger.info(
        f"[2FA] User {user.username} set enabled={enabled} "
        f"login={purpose_login} mcp={purpose_mcp} reset={purpose_reset}"
    )

    return jsonify(
        {
            "status": "success",
            "totp_enabled": enabled,
            "totp_required_for_login": purpose_login,
            "totp_required_for_mcp": purpose_mcp,
            "totp_required_for_password_reset": purpose_reset,
        }
    )


@auth_bp.route("/broker", methods=["GET", "POST"])
@limiter.limit(LOGIN_RATE_LIMIT_MIN)
@limiter.limit(LOGIN_RATE_LIMIT_HOUR)
def broker_login():
    if session.get("logged_in"):
        # Only bounce to the dashboard when the stored broker token is still
        # valid. When it is revoked/expired (daily rollover, broker-side
        # revocation), this page is the canonical re-auth entry point --
        # unconditionally redirecting away left users stranded with no UI
        # path to reconnect (issue #1400).
        from database.auth_db import get_auth_token

        if get_auth_token(session.get("user")):
            return redirect("/dashboard")
        logger.info(
            f"Broker token invalid for {session.get('user')} - allowing re-authentication"
        )
    if request.method == "GET":
        if "user" not in session:
            return redirect("/login")

        # Redirect to React broker selection page
        return redirect("/broker")


def _sign_out_devices(username):
    """Sign every device of ``username`` out, because its password changed.

    Called once the new password is stored, by each view that stores one
    (docs/prd/device-auth.md, "Revocation"). Best effort: a failure is logged
    and never undoes the change. It runs whether or not device sign-in is
    turned on, because a device kept while it is off works again when it is
    turned back on. A logout, the daily logout and a new API key never call
    this: devices stay signed in through those.
    """
    try:
        from sqlalchemy import inspect

        from database import device_auth_db
        from services.device_auth_service import sign_out_all

        # An install that never created the device tables has no device.
        if not inspect(device_auth_db.engine).has_table(device_auth_db.DeviceGrant.__tablename__):
            return
        signed_out = sign_out_all(username, reason="password_changed")
        if signed_out:
            logger.info(f"Password changed for {username}: signed {signed_out} device(s) out")
    except Exception:
        logger.exception(
            "The password was changed, but the devices signed in to OpenAlgo could not be "
            "signed out. Sign them out on Connected devices."
        )


@auth_bp.route("/reset-password", methods=["GET", "POST"])
@limiter.limit(RESET_RATE_LIMIT)  # Password reset rate limit
@_account_limit(RESET_RATE_LIMIT, applies=_checks_reset_code)
def reset_password():
    # The React frontend has the page. Flask also sends HEAD here.
    if request.method != "POST":
        return redirect("/reset-password")

    # Handle JSON requests from React frontend
    if request.is_json:
        data = request.get_json()
        step = data.get("step")
        email = data.get("email")
    else:
        # Fall back to form data for compatibility
        step = request.form.get("step")
        email = request.form.get("email")

    # Debug logging for CSRF issues
    logger.debug(f"Password reset step: {step}, Session: {session.keys()}")

    if step == "email":
        user = find_user_by_email(email)

        # Always show the same response to prevent user enumeration
        if user:
            session["reset_email"] = email

        # Return success regardless of whether email exists (prevents enumeration)
        return jsonify({"status": "success", "message": "Email verified"})

    elif step == "select_totp":
        session["reset_method"] = "totp"
        return jsonify({"status": "success", "method": "totp"})

    elif step == "select_email":
        user = find_user_by_email(email)

        # Per-user 2FA gate: when the account has password-reset 2FA enabled,
        # the email path is intentionally unavailable. Forces the TOTP route.
        # The check runs ONLY for known emails — for unknown emails we fall
        # through to the generic "email sent if account exists" response so
        # we don't leak whether the account exists.
        if user is not None and user.is_totp_required_for("password_reset"):
            return jsonify(
                {
                    "status": "error",
                    "message": "This account requires TOTP for password reset. "
                    "Please choose 'Authenticator app' instead.",
                }
            ), 400

        session["reset_method"] = "email"

        # Check if SMTP is configured
        smtp_settings = get_smtp_settings()
        if not smtp_settings or not smtp_settings.get("smtp_server"):
            return jsonify(
                {
                    "status": "error",
                    "message": "Email reset is not available. Please use TOTP authentication.",
                }
            ), 400

        if user:
            try:
                # Generate a secure token for the email reset
                token = secrets.token_urlsafe(32)
                # The server keeps its own record of the reset, so the link
                # works once and lapses when the email says it does. Without
                # the record no email is sent: its link could not be used.
                if not issue_password_reset_grant(user.id, _hash_reset_token(token), "email"):
                    raise RuntimeError("the password reset could not be recorded")
                session["reset_token"] = _hash_reset_token(token)
                session["reset_email"] = email

                # Create reset link. Built from HOST_SERVER rather than
                # url_for(_external=True) so a poisoned Host header cannot
                # redirect the emailed link - and the token in it - to an
                # attacker-controlled origin.
                reset_link = build_external_url(
                    url_for("auth.reset_password_email", token=token)
                )
                send_password_reset_email(email, reset_link, user.username)
                logger.info(f"Password reset email sent to {email}")

            except Exception as e:
                logger.exception(f"Failed to send password reset email to {email}: {e}")
                return jsonify(
                    {
                        "status": "error",
                        "message": "Failed to send reset email. Please try TOTP authentication instead.",
                    }
                ), 500

        # Return success regardless of whether email exists (prevents enumeration)
        return jsonify({"status": "success", "message": "Reset email sent if account exists"})

    elif step == "totp":
        if request.is_json:
            totp_code = data.get("totp_code")
        else:
            totp_code = request.form.get("totp_code")

        user = find_user_by_email(email)

        if user and user.verify_totp(totp_code):
            # Generate a secure token for the password reset
            token = secrets.token_urlsafe(32)
            # Recorded on the server as well as in the cookie: the cookie is
            # the browser's to keep and copy, so on its own it could not make
            # the token single-use or let it lapse.
            if not issue_password_reset_grant(user.id, _hash_reset_token(token), "totp"):
                return jsonify(
                    {
                        "status": "error",
                        "message": "The password reset could not be started. Please try again.",
                    }
                ), 500
            session["reset_token"] = _hash_reset_token(token)
            session["reset_email"] = email

            return jsonify({"status": "success", "message": "TOTP verified", "token": token})
        else:
            _attempt_failed()
            return jsonify(
                {"status": "error", "message": "Invalid TOTP code. Please try again."}
            ), 400

    elif step == "password":
        if request.is_json:
            token = data.get("token")
            password = data.get("password")
        else:
            token = request.form.get("token")
            password = request.form.get("password")

        # Verify token against the hashes held in the session (handles both TOTP
        # and email reset tokens). Constant-time comparison, and a missing
        # session entry never counts as a match.
        submitted = _hash_reset_token(token) if token else ""
        valid_token = any(
            stored and secrets.compare_digest(submitted, stored)
            for stored in (session.get("reset_token"), session.get("email_reset_token"))
        )
        if not valid_token or email != session.get("reset_email"):
            return jsonify({"status": "error", "message": "Invalid or expired reset token."}), 400

        # Validate password strength
        from utils.auth_utils import validate_password_strength

        is_valid, error_message = validate_password_strength(password)
        if not is_valid:
            return jsonify({"status": "error", "message": error_message}), 400

        # The cookie says this browser was approved. The server's own record
        # says whether that approval is still open: it is used up here, in
        # the same transaction that writes the password, so a copy of this
        # cookie and token kept from before cannot set the password again,
        # and of two requests arriving together one wins.
        user = find_user_by_email(email)
        if user is not None and not reset_password_with_grant(user.id, submitted, password):
            return jsonify({"status": "error", "message": "Invalid or expired reset token."}), 400
        if user:
            # Security: a password reset means we cannot trust any other
            # active session for this account. Kick every device — the
            # operator (or attacker) chose the reset path because they
            # could prove control of the email/TOTP, not because every
            # logged-in browser is theirs. Force re-login everywhere.
            from database.auth_db import clear_user_sessions, revoke_all_sessions
            clear_user_sessions(user.username)
            revoke_all_sessions(user.username)
            # The phone and TV apps too: the email and authenticator paths
            # both store the password here (reset_password_email only opens
            # the form).
            _sign_out_devices(user.username)
            socketio.emit("force_logout", {
                "message": "Your password was reset. Please log in again with the new password.",
            })

            # Clear reset session data for security
            session.pop("reset_token", None)
            session.pop("reset_email", None)
            session.pop("reset_method", None)
            session.pop("email_reset_token", None)

            return jsonify(
                {"status": "success", "message": "Your password has been reset successfully."}
            )
        else:
            return jsonify({"status": "error", "message": "Error resetting password."}), 400

    return jsonify({"status": "error", "message": "Invalid step"}), 400


@auth_bp.route("/reset-password-email/<token>", methods=["GET"])
def reset_password_email(token):
    """Handle password reset via email link - validates token and redirects to React"""
    try:
        # Validate the token format
        if not token or len(token) != 43:  # URL-safe base64 tokens are 43 chars for 32 bytes
            flash("Invalid reset link.", "error")
            return redirect("/reset-password?error=invalid_link")

        # Check if this token was issued (its hash is stored in session during
        # email send)
        stored_token = session.get("reset_token")
        if not stored_token or not secrets.compare_digest(
            _hash_reset_token(token), stored_token
        ):
            flash("Invalid or expired reset link.", "error")
            return redirect("/reset-password?error=expired_link")

        # Get the email associated with this reset token
        reset_email = session.get("reset_email")
        if not reset_email:
            flash("Reset session expired. Please start again.", "error")
            return redirect("/reset-password?error=session_expired")

        # The link is good only while the server's record of the reset is
        # open: not used already, and not past the hour the email promises.
        user = find_user_by_email(reset_email)
        if user is None or not password_reset_grant_is_open(user.id, stored_token):
            flash("Invalid or expired reset link.", "error")
            return redirect("/reset-password?error=expired_link")

        # Set up session for password reset (email verification counts as verified)
        session["email_reset_token"] = _hash_reset_token(token)

        # Redirect to React password reset page with token and email in URL
        # React will read these and show the password form
        return redirect(f"/reset-password?token={token}&email={reset_email}&verified=true")

    except Exception as e:
        logger.exception(f"Error processing email reset link: {e}")
        flash("Invalid or expired reset link.", "error")
        return redirect("/reset-password?error=processing_error")


@auth_bp.route("/change", methods=["GET", "POST"])
@check_session_validity
def change_password():
    if "user" not in session:
        # If the user is not logged in, redirect to login page
        if request.is_json:
            return jsonify({"status": "error", "message": "Not authenticated"}), 401
        return redirect("/login")

    # GET requests redirect to React profile page
    if request.method == "GET":
        return redirect("/profile")

    # Handle POST requests - change password
    # Support both JSON and form data
    if request.is_json:
        data = request.get_json()
        old_password = data.get("old_password") or data.get("current_password")
        new_password = data.get("new_password")
        confirm_password = data.get("confirm_password", new_password)
    else:
        old_password = request.form.get("old_password") or request.form.get("current_password")
        new_password = request.form.get("new_password")
        confirm_password = request.form.get("confirm_password", new_password)

    username = session["user"]
    user = User.query.filter_by(username=username).first()

    if user and user.check_password(old_password):
        if new_password == confirm_password:
            # Validate password strength
            from utils.auth_utils import validate_password_strength

            is_valid, error_message = validate_password_strength(new_password)
            if not is_valid:
                return jsonify({"status": "error", "message": error_message}), 400

            user_id = user.id
            user.set_password(new_password)
            db_session.commit()
            # A reset approved before this change would set another password.
            clear_password_reset_grants(user_id)

            # Security: a password change is a strong signal of suspected
            # compromise (or routine rotation). Either way, every active
            # session for this account should be re-authenticated. Kick all
            # devices — including the current one — and let the user log
            # in again with the new password. This prevents an attacker
            # who already has a valid cookie from continuing to hold it.
            from database.auth_db import clear_user_sessions, revoke_all_sessions
            clear_user_sessions(username)
            revoke_all_sessions(username)
            _sign_out_devices(username)
            socketio.emit("force_logout", {
                "message": "Your password was changed. Please log in again with the new password.",
            })
            session.clear()

            return jsonify(
                {"status": "success", "message": "Your password has been changed successfully."}
            )
        else:
            return jsonify(
                {"status": "error", "message": "New password and confirm password do not match."}
            ), 400
    else:
        return jsonify({"status": "error", "message": "Current password is incorrect."}), 400


@auth_bp.route("/smtp-config", methods=["POST"])
@check_signed_in
def configure_smtp():
    if "user" not in session:
        # For AJAX requests, return JSON
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json:
            return jsonify({"status": "error", "message": "Not authenticated"}), 401
        flash("You must be logged in to configure SMTP settings.", "warning")
        return redirect(url_for("auth.login"))

    try:
        smtp_server = request.form.get("smtp_server")
        smtp_port = int(request.form.get("smtp_port", 587))
        smtp_username = request.form.get("smtp_username")
        smtp_password = request.form.get("smtp_password")
        smtp_use_tls = request.form.get("smtp_use_tls") == "on"
        smtp_from_email = request.form.get("smtp_from_email")
        smtp_helo_hostname = request.form.get("smtp_helo_hostname")

        # Only update password if provided
        if smtp_password and smtp_password.strip():
            set_smtp_settings(
                smtp_server=smtp_server,
                smtp_port=smtp_port,
                smtp_username=smtp_username,
                smtp_password=smtp_password,
                smtp_use_tls=smtp_use_tls,
                smtp_from_email=smtp_from_email,
                smtp_helo_hostname=smtp_helo_hostname,
            )
        else:
            # Update without password change
            set_smtp_settings(
                smtp_server=smtp_server,
                smtp_port=smtp_port,
                smtp_username=smtp_username,
                smtp_use_tls=smtp_use_tls,
                smtp_from_email=smtp_from_email,
                smtp_helo_hostname=smtp_helo_hostname,
            )

        logger.info(f"SMTP settings updated by user: {session['user']}")

        # For AJAX requests, return JSON
        if (
            request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or request.is_json
            or "multipart/form-data" in request.content_type
        ):
            return jsonify({"status": "success", "message": "SMTP settings updated successfully"})

        flash("SMTP settings updated successfully.", "success")

    except Exception as e:
        logger.exception(f"Error updating SMTP settings: {str(e)}")
        # For AJAX requests, return JSON
        if request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.is_json:
            return jsonify(
                {"status": "error", "message": f"Error updating SMTP settings: {str(e)}"}
            ), 500
        flash(f"Error updating SMTP settings: {str(e)}", "error")

    return redirect(url_for("auth.change_password") + "?tab=smtp")


@auth_bp.route("/test-smtp", methods=["POST"])
@check_signed_in
def test_smtp():
    if "user" not in session:
        return jsonify(
            {"success": False, "message": "You must be logged in to test SMTP settings."}
        ), 401

    try:
        test_email = request.form.get("test_email")
        if not test_email:
            return jsonify(
                {"success": False, "message": "Please provide a test email address."}
            ), 400

        # Validate email format
        email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        if not re.match(email_pattern, test_email):
            return jsonify(
                {"success": False, "message": "Please provide a valid email address."}
            ), 400

        # Send test email
        result = send_test_email(test_email, sender_name=session["user"])

        if result["success"]:
            logger.info(f"Test email sent successfully by user: {session['user']} to {test_email}")
            return jsonify({"success": True, "message": result["message"]}), 200
        else:
            logger.warning(f"Test email failed for user: {session['user']} - {result['message']}")
            return jsonify({"success": False, "message": result["message"]}), 400

    except Exception as e:
        error_msg = f"Error sending test email: {str(e)}"
        logger.exception(f"Test email error for user {session['user']}: {e}")
        return jsonify({"success": False, "message": error_msg}), 500


@auth_bp.route("/debug-smtp", methods=["POST"])
@check_signed_in
def debug_smtp():
    if "user" not in session:
        return jsonify(
            {"success": False, "message": "You must be logged in to debug SMTP settings."}
        ), 401

    try:
        logger.info(f"SMTP debug requested by user: {session['user']}")
        result = debug_smtp_connection()

        return jsonify(
            {
                "success": result["success"],
                "message": result["message"],
                "details": result["details"],
            }
        ), 200

    except Exception as e:
        error_msg = f"Error debugging SMTP: {str(e)}"
        logger.exception(f"SMTP debug error for user {session['user']}: {e}")
        return jsonify(
            {"success": False, "message": error_msg, "details": [f"Unexpected error: {e}"]}
        ), 500


# Throttle active-session heartbeat DB writes to at most one per device per
# this many seconds. The SPA polls /session-status frequently; without a throttle
# every poll would write to active_sessions.last_seen.
HEARTBEAT_THROTTLE_SECONDS = 30


def _touch_session_heartbeat():
    """Refresh last_seen for this device's active session (throttled).

    Wired into the SPA's /session-status poll so active_sessions.last_seen
    tracks real liveness instead of staying frozen at login_time. See the
    multi-session audit (finding #2). Throttled via the Flask session cookie
    so a busy poll loop doesn't write to the DB on every request.
    """
    sid = session.get("session_id")
    if not sid:
        return
    now = datetime.now(UTC)
    last = session.get("last_heartbeat")
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < HEARTBEAT_THROTTLE_SECONDS:
                return
        except (ValueError, TypeError):
            pass
    try:
        from database.auth_db import update_session_last_seen

        update_session_last_seen(sid)
        session["last_heartbeat"] = now.isoformat()
    except Exception as e:
        logger.warning(f"Error updating session heartbeat: {e}")


@auth_bp.route("/session-status", methods=["GET"])
def get_session_status():
    """Return current session status for React SPA.

    Security: app.py's rollover check skips this route, so it applies
    is_session_valid() itself. A copied cookie from before the rollover must
    not read the account's current API key. Nothing is cleared or revoked
    here: a tab left open overnight polls this route, and the next page
    request or sign-in ends the session and its broker token.
    """
    if "user" not in session or (session.get("logged_in") and not is_session_valid()):
        # Return 200 with authenticated: false instead of 401
        # This prevents unnecessary console errors in the browser.
        # session_needs_https: the session cookie is HTTPS-only on this install,
        # so a page opened over plain http keeps no sign-in (the device approval
        # page says to use the domain instead of looping on the login page).
        return jsonify(
            {
                "status": "success",
                "message": "Not authenticated",
                "authenticated": False,
                "logged_in": False,
                "session_needs_https": bool(current_app.config.get("SESSION_COOKIE_SECURE")),
            }
        ), 200

    # Refresh this device's liveness heartbeat on every poll (throttled).
    if session.get("logged_in"):
        _touch_session_heartbeat()

    # If session claims to be logged in with broker, validate the auth token exists
    if session.get("logged_in") and session.get("broker"):
        from database.auth_db import get_api_key_for_tradingview, get_auth_token

        auth_token = get_auth_token(session.get("user"))
        if auth_token is None:
            # The BROKER token is gone (daily rollover / revocation) but the
            # APP session is still valid. Do NOT clear or downgrade the
            # session here: `logged_in` doubles as the app-session flag in
            # utils/session.is_session_valid(), so popping it makes every
            # @check_session_validity route (including /auth/dashboard-data)
            # hard-logout the user before the reconnect UI can render
            # (issue #1400). Keep the session intact and just flag the state;
            # /auth/dashboard-data returns BROKER_SESSION_EXPIRED and the
            # dashboard renders the Reconnect Broker action, while
            # /auth/broker admits the user for re-authentication.
            logger.info(
                f"Session status: broker token invalid for user {session.get('user')} - "
                "broker reconnect required"
            )
            return jsonify(
                {
                    "status": "success",
                    "authenticated": True,
                    "logged_in": True,
                    "user": session.get("user"),
                    "broker": session.get("broker"),
                    "broker_session_expired": True,
                }
            ), 200

        # Get API key for the user
        api_key = get_api_key_for_tradingview(session.get("user"))

        # Include active session count
        from database.auth_db import get_active_sessions
        active_count = len(get_active_sessions(session.get("user")))

        return jsonify(
            {
                "status": "success",
                "authenticated": True,
                "logged_in": session.get("logged_in", False),
                "user": session.get("user"),
                "broker": session.get("broker"),
                "api_key": api_key,
                "active_sessions": active_count,
            }
        )

    # Include active session count
    from database.auth_db import get_active_sessions
    active_count = len(get_active_sessions(session.get("user")))

    return jsonify(
        {
            "status": "success",
            "authenticated": True,
            "logged_in": session.get("logged_in", False),
            "user": session.get("user"),
            "broker": session.get("broker"),
            "active_sessions": active_count,
        }
    )


@auth_bp.route("/active-sessions", methods=["GET"])
@check_session_validity
def active_sessions():
    """Return the list of active sessions for the current user."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    from database.auth_db import get_active_sessions
    sessions = get_active_sessions(session["user"])
    current_session_id = session.get("session_id")

    return jsonify({
        "status": "success",
        "count": len(sessions),
        "current_session_id": current_session_id,
        "sessions": sessions,
    })


@auth_bp.route("/app-info", methods=["GET"])
def get_app_info():
    """Return app information including version for React SPA."""
    from utils.version import get_version

    return jsonify({"status": "success", "version": get_version(), "name": "OpenAlgo"})


@auth_bp.route("/analyzer-mode", methods=["GET"])
@check_session_validity
def get_analyzer_mode_status():
    """Return current analyzer mode status for React SPA."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    try:
        from database.settings_db import get_analyze_mode

        current_mode = get_analyze_mode()

        return jsonify(
            {
                "status": "success",
                "data": {
                    "mode": "analyze" if current_mode else "live",
                    "analyze_mode": current_mode,
                },
            }
        )
    except Exception as e:
        logger.exception(f"Error getting analyzer mode: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@auth_bp.route("/analyzer-toggle", methods=["POST"])
@check_session_validity
def toggle_analyzer_mode_session():
    """Toggle analyzer mode for React SPA using session authentication."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    if not session.get("logged_in"):
        return jsonify({"status": "error", "message": "Broker not connected"}), 401

    try:
        from services.analyzer_service import MODE_BUSY_MESSAGE, apply_analyze_mode
        from utils.keyed_locks import LockBusy

        # Toggle the current mode and start or stop the execution engine and
        # square-off scheduler to match, as one step: the current mode is read
        # under the same lock, so two clicks cannot both toggle from one value.
        try:
            new_mode = apply_analyze_mode(toggle=True)
        except LockBusy:
            return jsonify({"status": "error", "message": MODE_BUSY_MESSAGE}), 409

        return jsonify(
            {
                "status": "success",
                "data": {
                    "mode": "analyze" if new_mode else "live",
                    "analyze_mode": new_mode,
                    "message": f"Switched to {'Analyze' if new_mode else 'Live'} mode",
                },
            }
        )

    except Exception as e:
        logger.exception(f"Error toggling analyzer mode: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@auth_bp.route("/dashboard-data", methods=["GET"])
@check_session_validity
def get_dashboard_data():
    """Return dashboard funds data using session authentication for React SPA."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    if not session.get("logged_in"):
        # App session valid, broker not connected (fresh login or downgraded
        # by session-status after a token rollover) -- the right CTA is the
        # broker reconnect flow, not /login (issue #1400).
        return jsonify(
            {
                "status": "error",
                "code": "BROKER_SESSION_EXPIRED",
                "message": "Broker not connected - please connect your broker",
            }
        ), 401

    login_username = session["user"]
    broker = session.get("broker")

    if not broker:
        return jsonify({"status": "error", "message": "Broker not set in session"}), 400

    try:
        from database.auth_db import get_api_key_for_tradingview, get_auth_token
        from database.settings_db import get_analyze_mode
        from services.funds_service import get_funds

        AUTH_TOKEN = get_auth_token(login_username)

        if AUTH_TOKEN is None:
            # The APP session is still valid -- it is the BROKER token that is
            # revoked/expired. The machine-readable code lets the dashboard
            # point the user at /broker (reconnect) instead of /login, which
            # would just bounce them back (issue #1400).
            logger.warning(f"No auth token found for user {login_username}")
            return jsonify(
                {
                    "status": "error",
                    "code": "BROKER_SESSION_EXPIRED",
                    "message": "Broker session expired - please reconnect your broker",
                }
            ), 401

        # Check if in analyze mode
        if get_analyze_mode():
            api_key = get_api_key_for_tradingview(login_username)
            if api_key:
                success, response, status_code = get_funds(api_key=api_key)
            else:
                return jsonify(
                    {"status": "error", "message": "API key required for analyze mode"}
                ), 400
        else:
            success, response, status_code = get_funds(auth_token=AUTH_TOKEN, broker=broker)

        if not success:
            logger.error(f"Failed to get funds data: {response.get('message', 'Unknown error')}")
            return jsonify(
                {"status": "error", "message": response.get("message", "Failed to get funds")}
            ), status_code

        margin_data = response.get("data", {})

        if not margin_data:
            logger.error(f"Failed to get margin data for user {login_username}")
            return jsonify({"status": "error", "message": "Failed to get margin data"}), 500

        return jsonify({"status": "success", "data": margin_data})

    except Exception as e:
        logger.exception(f"Error fetching dashboard data: {e}")
        return jsonify({"status": "error", "message": "Internal server error"}), 500


def _is_foreign_initiated() -> bool:
    """True when the request was initiated by a page we do not serve.

    Logout is far more than "destroy a cookie" here: it revokes the broker
    token, publishes CACHE_INVALIDATE_ALL (tearing down the shared WebSocket
    feed), clears every device's session and flushes the symbol cache. That
    makes a forced logout a real availability attack on a live trading session,
    so it must not be reachable from someone else's page.

    Flask-WTF never CSRF-validates GET, and SESSION_COOKIE_SAMESITE="Lax" still
    attaches the session cookie to top-level cross-site navigations, so a plain
    link is enough without this check. Fetch metadata is the signal that covers
    it. "same-site" is rejected too: OpenAlgo is a single self-hosted origin, so
    a same-site-but-not-same-origin caller is another app sharing the host -
    ports are not part of the same-site check, which is exactly the situation on
    a developer or self-hosted box running several services on localhost.

    A missing header is treated as trusted. Mounting this attack requires a
    browser (the victim's cookie has to be attached automatically), and every
    browser new enough to do that sends Sec-Fetch-Site; a client old enough to
    omit it is not carrying the cookie either.
    """
    site = request.headers.get("Sec-Fetch-Site")
    return site is not None and site not in ("same-origin", "none")


def _end_broker_session(username, message):
    """Log every device out: revoke the broker token and end every sign-in.

    What a logout does once a broker is connected, and what choosing another
    broker does to the live one (end_broker_session_for_switch).
    """
    # Clear cache entries before database update to prevent stale data
    # access. Never a membership test then a delete: another thread can
    # drop the entry between the two, and the KeyError used to escape
    # here, after the browser session was cleared but before the broker
    # token below was revoked. invalidate_user_auth_cache never raises.
    invalidate_user_auth_cache(username)
    logger.info(f"Cleared cached broker session for user: {username}")

    try:
        from database.master_contract_cache_hook import clear_cache_on_logout

        clear_cache_on_logout()
        logger.info("Cleared symbol cache on logout")
    except Exception as cache_error:
        logger.exception(f"Error clearing symbol cache on logout: {cache_error}")

    inserted_id = upsert_auth(username, "", "", revoke=True)
    if inserted_id is not None:
        logger.info(f"Auth Revoked in the Database for user: {username}")
    else:
        logger.error(f"Failed to upsert auth token for user: {username}")

    # Every device: the sign-ins end with the broker session.
    from database.auth_db import clear_user_sessions, revoke_all_sessions

    clear_user_sessions(username)
    revoke_all_sessions(username)

    socketio.emit("force_logout", {"message": message})
    socketio.emit("active_sessions_update", {"count": 0, "sessions": []})


def end_broker_session_keeping_this_browser(username, message):
    """End the broker session on every device; this browser stays signed in.

    The same teardown as a logout, for an end this browser asked for: the
    trader goes on to log in to a broker, so only the other devices sign in
    to OpenAlgo again.
    """
    _end_broker_session(username, message)
    session.pop("logged_in", None)
    session.pop("broker", None)
    mark_signed_in()


def end_broker_session_for_switch(username, live, chosen, after=None):
    """Sign every other device out because a login to another broker completed.

    As OpenAlgo Desktop does when the logged-in broker changes. Called inside
    the login's commit (utils.auth_utils.handle_auth_success), once the new
    broker's token is stored: that replaced the old token and handed back its
    feed teardown, so nothing here revokes a token, which would revoke the new
    one. The browser that logged in stays signed in: the commit stamps its
    sign-in after this. The notices go into ``after``, run once the commit's
    guard is released.
    """
    from database.auth_db import clear_user_sessions, revoke_all_sessions
    from utils.broker_keys import broker_title

    invalidate_user_auth_cache(username)
    clear_user_sessions(username)
    revoke_all_sessions(username)

    def notify():
        try:
            from database.master_contract_cache_hook import clear_cache_on_logout

            clear_cache_on_logout()
        except Exception:
            logger.exception("Error clearing the symbol cache on a broker switch")
        socketio.emit(
            "force_logout",
            {
                "message": f"OpenAlgo was logged out of {broker_title(live)} because a login to "
                f"{broker_title(chosen)} completed."
            },
        )

    if after is not None:
        after.append(notify)
    else:
        notify()
    logger.info(f"Ended the {live} broker session for {username}: {chosen} is logged in now")


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    # Checked before anything is torn down, so a rejected request leaves the
    # session exactly as it was rather than logging the victim out.
    if _is_foreign_initiated():
        logger.warning(
            f"Rejected cross-origin logout from IP={get_real_ip()} "
            f"Sec-Fetch-Site={request.headers.get('Sec-Fetch-Site')}"
        )
        abort(403)

    was_logged_in = bool(session.get("logged_in"))
    username = session.get("user")

    # Wipe the browser session before teardown so a revocation or notification
    # failure cannot leave the user stuck in a half-logged-in state.
    session.clear()

    if was_logged_in and username:
        _end_broker_session(username, "You have been logged out from another device.")
        logger.info(f"Session cleared for user: {username}")
    elif username:
        # A sign-in that never reached a broker login: a copy of its cookie
        # must stop working too. The devices on the broker session stay.
        from database.auth_db import revoke_pre_broker_sessions

        revoke_pre_broker_sessions(username)
        logger.info(f"Sign-in ended for user: {username}")

    # For POST requests (AJAX from React), return JSON
    if request.method == "POST":
        return jsonify({"status": "success", "message": "Logged out successfully"})

    # For GET requests (traditional), redirect to login page
    return redirect(url_for("auth.login"))


@auth_bp.route("/profile-data", methods=["GET"])
@check_signed_in
def get_profile_data():
    """Return profile data for React SPA."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    username = session["user"]

    try:
        # Get SMTP settings
        smtp_settings = get_smtp_settings()

        # Mask SMTP password - just indicate if it's set
        if smtp_settings and smtp_settings.get("smtp_password"):
            smtp_settings = dict(smtp_settings)
            smtp_settings["smtp_password"] = True
        elif smtp_settings:
            smtp_settings = dict(smtp_settings)
            smtp_settings["smtp_password"] = False

        # Generate TOTP QR code
        user = User.query.filter_by(username=username).first()
        qr_code = None
        totp_secret = None

        if user:
            try:
                import base64
                import io

                import qrcode

                qr = qrcode.QRCode(version=1, box_size=10, border=5)
                qr.add_data(user.get_totp_uri())
                qr.make(fit=True)

                img_buffer = io.BytesIO()
                qr.make_image(fill_color="black", back_color="white").save(img_buffer, format="PNG")
                qr_code = base64.b64encode(img_buffer.getvalue()).decode()
                # Use the public getter that decrypts the at-rest ciphertext.
                # `user.totp_secret` is the raw column value (ciphertext);
                # `get_totp_secret()` returns the plaintext with a fallback
                # for pre-migration rows.
                totp_secret = user.get_totp_secret()
            except Exception as e:
                logger.exception(f"Error generating TOTP QR code: {e}")

        return jsonify(
            {
                "status": "success",
                "data": {
                    "username": username,
                    "smtp_settings": smtp_settings,
                    "qr_code": qr_code,
                    "totp_secret": totp_secret,
                },
            }
        )

    except Exception as e:
        logger.exception(f"Error getting profile data: {e}")
        return jsonify({"status": "error", "message": "Failed to get profile data"}), 500


@auth_bp.route("/change-password", methods=["POST"])
@check_signed_in
def change_password_api():
    """Change password API endpoint for React SPA."""
    if "user" not in session:
        return jsonify({"status": "error", "message": "Not authenticated"}), 401

    username = session["user"]
    old_password = request.form.get("old_password")
    new_password = request.form.get("new_password")
    confirm_password = request.form.get("confirm_password")

    if not all([old_password, new_password, confirm_password]):
        return jsonify({"status": "error", "message": "All fields are required"}), 400

    user = User.query.filter_by(username=username).first()

    if not user or not user.check_password(old_password):
        return jsonify({"status": "error", "message": "Current password is incorrect"}), 400

    if new_password != confirm_password:
        return jsonify({"status": "error", "message": "New passwords do not match"}), 400

    # Validate password strength
    from utils.auth_utils import validate_password_strength

    is_valid, error_message = validate_password_strength(new_password)
    if not is_valid:
        return jsonify({"status": "error", "message": error_message}), 400

    try:
        user_id = user.id
        user.set_password(new_password)
        db_session.commit()
        # A reset approved before this change would set another password.
        clear_password_reset_grants(user_id)
        logger.info(f"Password changed successfully for user: {username}")

        # Security: a password change should invalidate every active session
        # for this account, including the current browser. The user logs in
        # again with the new password — typical 5-second flow — and any
        # attacker holding a stolen cookie is kicked out at the same moment.
        from database.auth_db import clear_user_sessions, revoke_all_sessions
        clear_user_sessions(username)
        revoke_all_sessions(username)
        _sign_out_devices(username)
        socketio.emit("force_logout", {
            "message": "Your password was changed. Please log in again with the new password.",
        })
        session.clear()

        return jsonify({"status": "success", "message": "Password changed successfully"})
    except Exception as e:
        logger.exception(f"Error changing password: {e}")
        return jsonify({"status": "error", "message": "Failed to change password"}), 500
