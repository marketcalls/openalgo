import importlib
import os
import re
import threading
import time
from datetime import datetime, date
from threading import Thread

import pytz
from flask import current_app as app
from flask import g, jsonify, redirect, request, session, url_for

from database.auth_db import get_feed_token as db_get_feed_token
from utils.ip_helper import get_real_ip
from database.auth_db import upsert_auth
from database.master_contract_status_db import (
    check_if_ready,
    get_exchange_stats_from_db,
    get_last_download_time,
    get_last_downloaded_broker,
    init_broker_status,
    mark_status_ready_without_download,
    update_download_stats,
    update_status,
)
from utils import real_threading
from utils.constants import CRYPTO_BROKERS
from utils.db_sessions import releases_scoped_sessions
from utils.logging import get_logger
from utils.session import get_session_expiry_time, mark_signed_in, set_session_login_time

logger = get_logger(__name__)

# Timezones
IST = pytz.timezone("Asia/Kolkata")
UTC = pytz.utc

_auth_check_state = threading.local()

_CONFIRMED_AUTH_ERROR_PATTERNS = (
    re.compile(r"\binvalid[_\s-]+auth(?:entication)?\b", re.IGNORECASE),
    re.compile(r"\binvalid[_\s-]+(?:access[_\s-]+)?token\b", re.IGNORECASE),
    re.compile(
        r"\b(?:access[_\s-]+)?token[_\s-]+(?:(?:is|has|was)[_\s-]+)?(?:expired|invalid|revoked)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bexpired[_\s-]+(?:access[_\s-]+)?token\b", re.IGNORECASE),
    re.compile(r"\bsession[_\s-]+(?:is[_\s-]+)?(?:expired|invalid|ended)\b", re.IGNORECASE),
    re.compile(r"\binvalid[_\s-]+session(?:\s+key)?\b", re.IGNORECASE),
    re.compile(r"\bnot\s+logged\s+in\b", re.IGNORECASE),
    re.compile(r"\binvalid\s+input\s*:\s*uid\b", re.IGNORECASE),
    re.compile(r"\bunauthorized\b", re.IGNORECASE),
    re.compile(r"\bcould not authenticate\b", re.IGNORECASE),
    re.compile(r"\bplease\s+(?:re-?)?login\b", re.IGNORECASE),
    re.compile(r"\bauthentication\s+failed\b", re.IGNORECASE),
)

_CONFIRMED_AUTH_ERROR_CODES = frozenset(
    {
        "invalid_authentication",
        "tokenexception",
        "dh-901",
        "dh-906",
        "ag8001",
        "ab1004",
        "mo8001",
        "mo8002",
        "-8",
        "-15",
        "-16",
        "-17",
    }
)


def begin_broker_auth_check() -> None:
    """Start tracking whether a resume probe receives a confirmed auth rejection."""
    _auth_check_state.active = True
    _auth_check_state.rejection_reason = None


def mark_broker_auth_rejected(reason: str | None = None) -> None:
    """Record a confirmed broker auth rejection while a resume probe is active."""
    if not getattr(_auth_check_state, "active", False):
        return
    if not getattr(_auth_check_state, "rejection_reason", None):
        _auth_check_state.rejection_reason = str(reason or "authentication rejected")


def consume_broker_auth_rejection(*, end: bool = False) -> str | None:
    """Return and clear any confirmed auth rejection recorded on this thread."""
    reason = getattr(_auth_check_state, "rejection_reason", None)
    _auth_check_state.rejection_reason = None
    if end:
        _auth_check_state.active = False
    return reason


def is_confirmed_auth_error(
    message: object = None,
    *,
    status_code: int | None = None,
    error_type: object = None,
    error_code: object = None,
) -> bool:
    """Return True only when a response unambiguously indicates rejected/expired auth."""
    if status_code == 401:
        return True
    if status_code == 429:
        return False

    for token in (error_type, error_code):
        if token is not None and str(token).strip().lower() in _CONFIRMED_AUTH_ERROR_CODES:
            return True

    if message is None:
        return False
    text = str(message).strip()
    if not text:
        return False
    lowered = text.lower()
    if (
        "rate limit" in lowered
        or "too many requests" in lowered
        or "timed out" in lowered
        or "timeout" in lowered
    ):
        return False
    return any(pattern.search(text) for pattern in _CONFIRMED_AUTH_ERROR_PATTERNS)


def maybe_mark_http_auth_rejection(
    response: object = None,
    payload: object = None,
    *,
    broker_label: str = "",
) -> str | None:
    """Record confirmed auth rejection from an HTTP response/payload; tolerate non-dict JSON."""
    status_code = getattr(response, "status_code", None)
    raw_text = None
    if payload is None and response is not None:
        try:
            payload = response.json()
        except Exception:
            raw_text = getattr(response, "text", None)

    body = payload if isinstance(payload, dict) else {}
    msg = (
        body.get("errorMessage")
        or body.get("message")
        or body.get("errors")
        or body.get("error")
        or body.get("emsg")
        or (raw_text[:200] if isinstance(raw_text, str) and raw_text else None)
    )
    err_type = body.get("errorType") or body.get("error_type")
    err_code = body.get("errorCode") or body.get("errorcode") or body.get("code")

    if is_confirmed_auth_error(
        msg,
        status_code=status_code,
        error_type=err_type,
        error_code=err_code,
    ):
        prefix = f"{broker_label} " if broker_label else ""
        reason = str(msg or err_type or err_code or f"{prefix}HTTP {status_code}".strip())
        mark_broker_auth_rejected(reason)
        return reason
    return None


def get_master_contract_cutoff(broker: str):
    """
    Get master contract cutoff time and reference timezone for the given broker.

    Indian exchange brokers:
        Reads MASTER_CONTRACT_CUTOFF_TIME (default "08:00").
        Timezone: IST.  The Indian exchanges publish a complete symbol list once
        daily before market open; 08:00 IST is a safe cache boundary.

    Crypto brokers (CRYPTO_BROKERS):
        Reads CRYPTO_MASTER_CONTRACT_CUTOFF_TIME (default "00:00").
        Timezone: UTC.  Crypto markets run 24/7 on UTC; new expiry series can
        appear at any time.  The default "00:00" UTC means: cache is valid for
        the current UTC calendar day — the first login of each UTC day fetches
        fresh data, subsequent logins reuse it.

    Returns:
        tuple: (hour: int, minute: int, tz: tzinfo)
    """
    if broker.lower() in CRYPTO_BROKERS:
        env_val = os.getenv("CRYPTO_MASTER_CONTRACT_CUTOFF_TIME", "00:00")
        default = (0, 0)
        env_name = "CRYPTO_MASTER_CONTRACT_CUTOFF_TIME"
        tz = UTC
        tz_label = "UTC"
    else:
        env_val = os.getenv("MASTER_CONTRACT_CUTOFF_TIME", "08:00")
        default = (8, 0)
        env_name = "MASTER_CONTRACT_CUTOFF_TIME"
        tz = IST
        tz_label = "IST"

    try:
        parts = env_val.split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        return hour, minute, tz
    except (ValueError, IndexError):
        logger.warning(
            f"Invalid {env_name}: {env_val!r}, using default "
            f"{default[0]:02d}:{default[1]:02d} {tz_label}"
        )
        return default[0], default[1], tz


def should_download_master_contract(broker):
    """
    Determine if master contract should be downloaded based on smart download logic.

    Rules:
    - If never downloaded before: always download
    - If downloaded today (in broker's reference timezone) after cutoff: skip, use cached
    - If downloaded before cutoff today: download fresh
    - If downloaded on a previous day: download fresh

    Indian brokers use IST and a default 08:00 IST cutoff.
    Crypto brokers use UTC and a default 00:00 UTC cutoff (once per UTC day).

    Returns:
        tuple: (should_download: bool, reason: str)
    """
    last_download = get_last_download_time(broker)

    if last_download is None:
        return True, "No previous download found"

    # Check if a different broker downloaded more recently (symtoken has stale data)
    last_broker = get_last_downloaded_broker()
    if last_broker and last_broker != broker:
        return True, f"Broker changed from {last_broker} to {broker}, symtoken needs refresh"

    # Get cutoff time and reference timezone for this broker
    cutoff_hour, cutoff_minute, tz = get_master_contract_cutoff(broker)
    tz_label = "UTC" if tz is UTC else "IST"

    # Current calendar date in the broker's reference timezone
    now_tz = datetime.now(tz)
    today_tz = now_tz.date()

    # Normalise the stored download timestamp into the broker's reference timezone
    if last_download.tzinfo is None:
        last_download_tz = IST.localize(last_download).astimezone(tz)
    else:
        last_download_tz = last_download.astimezone(tz)

    download_date = last_download_tz.date()
    download_time_minutes = last_download_tz.hour * 60 + last_download_tz.minute
    cutoff_time_minutes = cutoff_hour * 60 + cutoff_minute

    # Different calendar day in reference timezone → always re-download
    if download_date != today_tz:
        return True, f"Last download was on {download_date} {tz_label}, today is {today_tz}"

    # Same calendar day — use cache if downloaded after cutoff, otherwise re-download
    if download_time_minutes >= cutoff_time_minutes:
        return (
            False,
            f"Already downloaded today at {last_download_tz.strftime('%H:%M')} {tz_label} "
            f"(after {cutoff_hour:02d}:{cutoff_minute:02d} cutoff)",
        )
    else:
        return True, f"Download was before {cutoff_hour:02d}:{cutoff_minute:02d} {tz_label} cutoff"


def load_existing_master_contract(broker):
    """
    Load existing master contract data without re-downloading.

    This function:
    1. Marks the status as ready (using cached data)
    2. Loads symbols into memory cache
    3. Runs sandbox catch-up tasks

    Returns:
        bool: True if successful, False otherwise
    """
    try:
        # Mark status as ready using cached data
        if not mark_status_ready_without_download(broker):
            logger.warning(f"No existing download found for {broker}, cannot use cache")
            return False

        # Load symbols into memory cache
        try:
            from database.master_contract_cache_hook import hook_into_master_contract_download

            logger.info(f"Loading symbols from existing cache for broker: {broker}")
            hook_into_master_contract_download(broker)
        except Exception as cache_error:
            logger.exception(f"Failed to load symbols into cache: {cache_error}")
            # Don't fail if cache loading fails

        # Run catch-up tasks for sandbox mode
        try:
            from sandbox.catch_up_processor import run_catch_up_tasks

            run_catch_up_tasks()
        except Exception as catch_up_error:
            logger.exception(f"Failed to run catch-up tasks: {catch_up_error}")
            # Don't fail if catch-up fails

        logger.info(f"Successfully loaded existing master contract for {broker}")
        return True

    except Exception as e:
        logger.exception(f"Error loading existing master contract for {broker}: {e}")
        return False


def is_ajax_request():
    """Check if the current request is an AJAX/fetch request from React."""
    # Check for common AJAX indicators
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    # Check if request accepts JSON (React fetch typically sends this)
    accept = request.headers.get("Accept", "")
    if "application/json" in accept:
        return True
    # Check content type for form submissions from React
    content_type = request.headers.get("Content-Type", "")
    if request.method == "POST" and "multipart/form-data" in content_type:
        # React form submissions use FormData
        return True
    return False


def validate_password_strength(password):
    """
    Validate password strength according to security requirements.

    Requirements:
    - Minimum 8 characters
    - At least 1 uppercase letter (A-Z)
    - At least 1 lowercase letter (a-z)
    - At least 1 number (0-9)
    - At least 1 special character (!@#$%^&*)

    Args:
        password (str): The password to validate

    Returns:
        tuple: (is_valid: bool, error_message: str or None)
    """
    if not password:
        return False, "Password is required"

    if len(password) < 8:
        return False, "Password must be at least 8 characters long"

    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least 1 uppercase letter (A-Z)"

    if not re.search(r"[a-z]", password):
        return False, "Password must contain at least 1 lowercase letter (a-z)"

    if not re.search(r"[0-9]", password):
        return False, "Password must contain at least 1 number (0-9)"

    if not re.search(r"[!@#$%^&*]", password):
        return False, "Password must contain at least 1 special character (!@#$%^&*)"

    return True, None


def mask_api_credential(credential, show_chars=4):
    """
    Mask API credentials for display, returning a fixed-length output.

    Returns ``credential[:show_chars] + '*' * 8`` regardless of the
    credential's actual length. The fixed-length suffix matters because:

    1. It hides the secret's true length so an over-the-shoulder viewer
       (or screenshot) cannot infer "this is a 64-char Zerodha secret"
       vs "this is a 32-char Fyers secret" from the asterisk count.
    2. It bounds the rendered string so a long token (some brokers issue
       80+ char keys) cannot overflow a UI column layout.

    Mirrors ``blueprints/broker_credentials.mask_secret``.

    Args:
        credential (str): The credential to mask
        show_chars (int): Number of characters to show from the beginning

    Returns:
        str: Masked credential string of fixed length, or "" if input is empty.
    """
    if not credential:
        return ""
    if len(credential) <= show_chars:
        # Edge case: credential shorter than the prefix budget. Show only
        # the mask suffix to avoid revealing the entire short value.
        return "*" * 8

    return credential[:show_chars] + "*" * 8


# --- Master contract download: one at a time per broker ---------------------
#
# A download deletes the broker's whole symbol table and inserts it again. Two
# of them at once (a login racing a forced re-download, or two logins) would
# interleave those deletes and inserts and leave a table that is neither. So a
# download claims its broker first, and a second start while one runs is
# refused. The lock guards the set only; the download runs outside it.

#: Shown when a download is refused because one is already running.
MASTER_CONTRACT_BUSY_MESSAGE = (
    "A master contract download is already running. Wait for it to finish, then try again."
)

_master_contract_lock = real_threading.Lock()
_master_contract_running: set[str] = set()


def _claim_master_contract_download(broker: str) -> bool:
    """Mark ``broker``'s download as running. False if it already was."""
    with _master_contract_lock:
        if broker in _master_contract_running:
            return False
        _master_contract_running.add(broker)
        return True


def _release_master_contract_download(broker: str) -> None:
    with _master_contract_lock:
        _master_contract_running.discard(broker)


def is_master_contract_download_running(broker: str) -> bool:
    """Return True while a master contract download for ``broker`` is running."""
    with _master_contract_lock:
        return broker in _master_contract_running


def try_start_master_contract_download(broker: str, *, reset_status: bool = False) -> bool:
    """Start a background master contract download unless one is running.

    Args:
        broker: The broker whose master contract to download.
        reset_status: Reset the broker's status row to pending once the claim
            is won, before the download starts. A caller that resets the row
            for a new download passes this rather than resetting it first: a
            reset made before the claim, when the claim is then refused,
            overwrites the status of the download that holds it, and that
            download may already have written success and never write again.
            The row would then read pending, not ready, until the next login.

    Returns:
        True if a download was started, False if one for ``broker`` was
        already running (nothing is started and the status row is untouched).
    """
    if not _claim_master_contract_download(broker):
        logger.info(f"Master contract download for {broker} already running; not starting another")
        return False
    try:
        if reset_status:
            init_broker_status(broker)
        thread = Thread(target=_run_claimed_download, args=(broker,), daemon=True)
        thread.start()
    except BaseException:
        _release_master_contract_download(broker)
        raise
    return True


def _run_claimed_download(broker: str):
    """Run a download whose claim the caller already holds, then release it."""
    try:
        return _download_master_contract(broker)
    finally:
        _release_master_contract_download(broker)


def try_start_cached_master_contract_load(broker: str) -> bool:
    """Load today's saved master contract in the background unless a download runs.

    The cached load resets the status row, marks it ready and loads the symbol
    cache from the table. While a download runs, that table is being deleted
    and rewritten and the download owns the row, so a login taking this path
    then (a forced re-download in flight) reset the row, reported the contract
    ready and cached a partial universe. It claims the broker like a download
    does, so the two never overlap, and when refused it does nothing: the
    running download marks the contract ready and loads the cache itself.

    Returns:
        True if the load was started, False if a download for ``broker`` was
        already running (nothing is started and the status row is untouched).
    """
    if not _claim_master_contract_download(broker):
        logger.info(f"Master contract download for {broker} running; not loading the saved copy")
        return False
    try:
        init_broker_status(broker)
        thread = Thread(target=_run_claimed_cached_load, args=(broker,), daemon=True)
        thread.start()
    except BaseException:
        _release_master_contract_download(broker)
        raise
    return True


def _run_claimed_cached_load(broker: str):
    """Run a cached load whose claim the caller already holds, then release it."""
    try:
        return load_existing_master_contract(broker)
    finally:
        _release_master_contract_download(broker)


def symbols_already_loaded(broker: str) -> bool:
    """True when the symbol cache already holds ``broker``'s current contract.

    The cache holds this broker's symbols and is inside its session (until the
    daily reset), the status row says the contract is ready, and no download
    for the broker is rewriting the table. A cached load would then rebuild the
    same cache from the same table, which takes seconds of a single worker.
    """
    if is_master_contract_download_running(broker):
        return False
    try:
        from database.token_db_enhanced import get_cache

        snap = get_cache().valid_snapshot()
    except Exception:
        logger.exception("Could not read the symbol cache")
        return False
    return snap is not None and snap.active_broker == broker and check_if_ready(broker)


@releases_scoped_sessions
def _run_catch_up_tasks_quietly():
    try:
        from sandbox.catch_up_processor import run_catch_up_tasks

        run_catch_up_tasks()
    except Exception:
        logger.exception("Failed to run catch-up tasks")


def start_master_contract_for_login(broker: str) -> str:
    """Bring the master contract up to date for a login that has committed.

    Downloads when the smart download rule says so. Otherwise loads today's
    saved contract into the symbol cache, unless the cache already holds it:
    a second device resuming the session, or any later login the same day,
    used to rebuild the whole cache (about 170,000 symbols, seconds of the one
    worker) to end up with what it already had (issue #2533). The sandbox
    catch-up that the cached load runs still runs.

    Returns:
        "download", "cached" or "loaded": the path taken.
    """
    # The check reads only the last download time and broker, which
    # resetting the status row does not touch, so it can come first.
    should_download, reason = should_download_master_contract(broker)
    logger.info(f"Smart download check for {broker}: should_download={should_download}, reason={reason}")

    if should_download:
        # Initialize the status row and start the download in a background
        # thread, unless one for this broker is already running. That one
        # owns the row, so it is reset only once this download's claim is
        # won: resetting it first would leave it pending after the running
        # download had already reported success.
        try_start_master_contract_download(broker, reset_status=True)
        return "download"

    if symbols_already_loaded(broker):
        logger.info(f"Skipping download for {broker}: {reason}; its symbols are already loaded")
        Thread(target=_run_catch_up_tasks_quietly, daemon=True, name="login-catch-up").start()
        return "loaded"

    # Use cached data - load the existing master contract - unless a
    # download for this broker is running, for the same reason as above.
    logger.info(f"Skipping download for {broker}: {reason}")
    try_start_cached_master_contract_load(broker)
    return "cached"


# --- The refresh at the cutoff ----------------------------------------------
#
# A contract downloaded before the cutoff (08:00 IST by default) may predate the
# day's list, so the smart download rule fetches it again at the next login.
# When that login is a second device resuming the session in market hours, the
# download and cache rebuild take the single worker for close to a minute
# (issue #2533). So a contract downloaded before the cutoff is refreshed at the
# cutoff itself, before the market opens, and a later login finds it fresh.
# A login still downloads when it finds a contract from before the cutoff (the
# app restarted after the cutoff, or the refresh failed): a stale contract all
# day costs more than one slow minute.

#: Seconds between attempts while another download for the broker runs.
_CUTOFF_REFRESH_RETRY_SECONDS = 60
#: Attempts before a refresh that keeps finding a download running gives up.
_CUTOFF_REFRESH_ATTEMPTS = 15

_cutoff_refresh_lock = real_threading.Lock()
#: broker -> the cutoff its waiting refresh fires at. One waiter per broker.
_cutoff_refresh_pending: dict[str, datetime] = {}


def cutoff_refresh_due_at(broker: str, now: datetime | None = None) -> datetime | None:
    """The cutoff at which today's contract needs refreshing, or None.

    Due when the broker's last download was today, before the cutoff, and the
    cutoff has not yet passed. Times are read in the broker's reference
    timezone, as should_download_master_contract reads them.
    """
    last_download = get_last_download_time(broker)
    if last_download is None:
        return None

    cutoff_hour, cutoff_minute, tz = get_master_contract_cutoff(broker)
    now_tz = now.astimezone(tz) if now is not None else datetime.now(tz)
    if last_download.tzinfo is None:
        last_download_tz = IST.localize(last_download).astimezone(tz)
    else:
        last_download_tz = last_download.astimezone(tz)

    cutoff_at = now_tz.replace(hour=cutoff_hour, minute=cutoff_minute, second=0, microsecond=0)
    if last_download_tz.date() != now_tz.date():
        return None
    if last_download_tz >= cutoff_at or now_tz >= cutoff_at:
        return None
    return cutoff_at


def run_cutoff_refresh(broker: str) -> str:
    """Refresh ``broker``'s contract if it is still logged in and still stale.

    Returns:
        "started", "fresh" (a login refreshed it already), "not logged in"
        (signed out, or another broker since), or "busy" (a download for the
        broker is running; the caller tries again).
    """
    from utils.broker_keys import live_broker

    if live_broker() != broker:
        logger.info(f"Master contract refresh at the cutoff skipped: {broker} is not logged in")
        return "not logged in"
    should_download, reason = should_download_master_contract(broker)
    if not should_download:
        logger.info(f"Master contract refresh at the cutoff not needed for {broker}: {reason}")
        return "fresh"
    if not try_start_master_contract_download(broker, reset_status=True):
        return "busy"
    logger.info(f"Master contract refresh at the cutoff started for {broker}: {reason}")
    return "started"


@releases_scoped_sessions
def _await_cutoff_refresh(broker: str, due_at: datetime) -> None:
    try:
        while True:
            remaining = (due_at - datetime.now(due_at.tzinfo)).total_seconds()
            if remaining <= 0:
                break
            # In steps, so a clock change or a suspended host is noticed.
            time.sleep(min(remaining, 60))
        for attempt in range(_CUTOFF_REFRESH_ATTEMPTS):
            if attempt:
                time.sleep(_CUTOFF_REFRESH_RETRY_SECONDS)
            if run_cutoff_refresh(broker) != "busy":
                break
        else:
            logger.warning(
                f"Master contract refresh at the cutoff for {broker} gave up: "
                "a download kept running. The next login will download it."
            )
    except Exception:
        logger.exception(f"Master contract refresh at the cutoff failed for {broker}")
    finally:
        with _cutoff_refresh_lock:
            if _cutoff_refresh_pending.get(broker) == due_at:
                del _cutoff_refresh_pending[broker]


def schedule_cutoff_refresh(broker: str, now: datetime | None = None) -> datetime | None:
    """Refresh ``broker``'s contract at the cutoff if it was downloaded before it.

    Called when a download finishes and when the app starts. Idempotent: one
    waiting refresh per broker and cutoff.

    Returns:
        The cutoff the refresh fires at, or None when none is due.
    """
    if not broker:
        return None
    due_at = cutoff_refresh_due_at(broker, now)
    if due_at is None:
        return None
    with _cutoff_refresh_lock:
        if _cutoff_refresh_pending.get(broker) == due_at:
            return due_at
        _cutoff_refresh_pending[broker] = due_at
    try:
        Thread(
            target=_await_cutoff_refresh,
            args=(broker, due_at),
            daemon=True,
            name=f"master-contract-cutoff-refresh-{broker}",
        ).start()
    except BaseException:
        with _cutoff_refresh_lock:
            if _cutoff_refresh_pending.get(broker) == due_at:
                del _cutoff_refresh_pending[broker]
        raise
    logger.info(
        f"Master contract for {broker} was downloaded before the cutoff; "
        f"refreshing it at {due_at.strftime('%H:%M %Z')}"
    )
    return due_at


def async_master_contract_download(broker):
    """
    Asynchronously download the master contract and emit a WebSocket event upon completion,
    with the 'broker' parameter specifying the broker for which to download the contract.

    Tracks download duration and exchange-wise statistics for smart download feature.

    Only one download per broker runs at a time. Called while one is already
    running, this starts nothing and returns an error result saying so.
    """
    if not _claim_master_contract_download(broker):
        logger.info(
            f"Master contract download for {broker} already running; this request was not started"
        )
        return {"status": "error", "message": MASTER_CONTRACT_BUSY_MESSAGE}
    return _run_claimed_download(broker)


def _download_master_contract(broker):
    """Download the master contract for ``broker``. The caller holds its claim."""
    start_time = time.time()

    # Update status to downloading
    update_status(broker, "downloading", "Master contract download in progress")

    # Dynamically construct the module path based on the broker
    module_path = f"broker.{broker}.database.master_contract_db"

    # Dynamically import the module
    try:
        master_contract_module = importlib.import_module(module_path)
    except ImportError as error:
        logger.error(f"Error importing {module_path}: {error}")
        update_status(broker, "error", f"Failed to import master contract module: {str(error)}")
        return {"status": "error", "message": "Failed to import master contract module"}

    # Use the dynamically imported module's master_contract_download function
    try:
        master_contract_status = master_contract_module.master_contract_download()

        # Brokers disagree on what `name` holds for a derivative row - the
        # underlying root, or the contract description. Every lookup that
        # resolves an underlying wants the root, so settle it here, on the one
        # path all 35+ brokers share, before anything reads the table.
        try:
            from database.symbol import normalize_derivative_underlyings

            normalize_derivative_underlyings()
        except Exception as normalize_error:
            logger.exception(f"Could not normalize derivative underlyings: {normalize_error}")

        # Most brokers return the socketio.emit result, we need to check completion
        # by looking at the module's actual completion

        # Try to get the symbol count from the database
        try:
            from database.token_db import get_symbol_count

            total_symbols = get_symbol_count()
        except Exception:
            total_symbols = None

        # Since socketio.emit doesn't return a meaningful value, we check if no exception was raised
        update_status(
            broker, "success", "Master contract download completed successfully", total_symbols
        )
        logger.info(f"Master contract download completed for {broker}")

        # Calculate download duration and get exchange stats
        duration_seconds = int(time.time() - start_time)
        exchange_stats = get_exchange_stats_from_db()

        # Update download statistics for smart download tracking
        update_download_stats(broker, duration_seconds, exchange_stats)
        logger.info(f"Download stats recorded: {duration_seconds}s, exchanges: {list(exchange_stats.keys())}")

        # Load symbols into memory cache after successful download
        try:
            from database.master_contract_cache_hook import hook_into_master_contract_download

            logger.info(f"Loading symbols into memory cache for broker: {broker}")
            hook_into_master_contract_download(broker)
        except Exception as cache_error:
            logger.exception(f"Failed to load symbols into cache: {cache_error}")
            # Don't fail the whole process if cache loading fails

        # Run catch-up tasks for sandbox mode (T+1 settlement, daily PnL reset)
        try:
            from sandbox.catch_up_processor import run_catch_up_tasks

            run_catch_up_tasks()
        except Exception as catch_up_error:
            logger.exception(f"Failed to run catch-up tasks: {catch_up_error}")
            # Don't fail the whole process if catch-up fails

        # Downloaded before the cutoff: refresh at the cutoff, before the
        # market opens, rather than at the next login (issue #2533).
        try:
            schedule_cutoff_refresh(broker)
        except Exception:
            logger.exception(f"Could not schedule the cutoff refresh for {broker}")

    except Exception as e:
        logger.exception(f"Error during master contract download for {broker}: {str(e)}")
        update_status(broker, "error", f"Master contract download error: {str(e)}")
        return {"status": "error", "message": str(e)}

    logger.info("Master Contract Database Processing Completed")

    return master_contract_status


def begin_broker_login(broker, exclusive=False):
    """Hold the broker slot and stage this broker's keys for this request.

    For a login's callback, and for a resume of the stored session
    (`exclusive`: no login may start or commit while it is checked). The keys
    are staged, not written to the process: every other request (the
    logged-in broker's orders, funds and feed) keeps reading the process's
    keys. They become the process's only when the login commits
    (handle_auth_success). End with end_broker_login(), however the request
    ends.

    Returns:
        BrokerKeys: The keys this login uses.

    Raises:
        BrokerKeysRefused: While another login holds the slot, or when no key
            is configured for the broker.
    """
    from utils.broker_keys import hold_login_slot, stage_broker_keys

    g.broker_login_slot = hold_login_slot(broker, exclusive=exclusive)
    keys, g.broker_login_stage = stage_broker_keys(broker)
    g.broker_login_keys = keys
    return keys


def end_broker_login():
    """Drop what begin_broker_login() staged and give the slot back.

    Nothing is put back: the process's keys changed only if the login
    committed. Safe to call twice, and when nothing was begun.

    Returns:
        bool: Whether the login committed (handle_auth_success stored it).
    """
    from utils.broker_keys import release_login_slot, unstage_broker_keys

    unstage_broker_keys(g.pop("broker_login_stage", None))
    g.pop("broker_login_keys", None)
    g.pop("broker_login_started_at", None)
    g.pop("broker_publish_if", None)
    completed = bool(g.pop("broker_login_completed", False))
    release_login_slot(g.pop("broker_login_slot", None))
    return completed


def _commit_refusal(username, broker):
    """Why a login to `broker` may not be stored now, as (error code, sentence), or None.

    Checked before anything is written, so a refused login changes nothing:
    the logged-in broker stays connected.

    - The request lost its login slot: it ran past the slot's lease and a
      login to another broker took over. It may only discard its result.
    - The broker's keys changed while the login ran: its token belongs to
      keys that are no longer saved.
    - The trader was signed out (a logout, a password change or reset) after
      this login started: a started login is not a way back in.
    - The broker logged in before still runs Live automation, which would
      otherwise trade through this one (utils/broker_switch.py).
    - A resume validated an older session while a login committed.
    """
    from utils.broker_keys import (
        broker_title,
        keys_digest,
        login_slot_held,
        publication_generation,
        resolve,
    )
    from utils.broker_switch import refusal_for_login

    holder = g.get("broker_login_slot")
    if holder is not None and not login_slot_held(holder):
        return "login_failed", "This login took too long and another one took over. Log in again."
    staged = g.get("broker_login_keys")
    if staged is not None:
        current = resolve(broker)
        if current is None or keys_digest(current) != keys_digest(staged):
            return (
                "login_failed",
                f"Your {broker_title(broker)} keys changed while this login was in progress. "
                "Nothing was stored. Log in again.",
            )
    started = g.get("broker_login_started_at")
    if started is not None:
        from database.auth_db import get_pre_broker_revoked_at, get_sessions_revoked_at

        revoked = get_sessions_revoked_at(username)
        if not session.get("logged_in"):
            pre_broker = get_pre_broker_revoked_at(username)
            if pre_broker is not None and (revoked is None or pre_broker > revoked):
                revoked = pre_broker
        if revoked is not None and revoked >= started:
            return (
                "signed_out",
                "Your OpenAlgo sign-in ended while this broker login was in progress. "
                "Sign in and log in to the broker again.",
            )
    if session.get("user"):
        # This browser's own sign-in, ended by a sign-out the started time above
        # does not cover (one between its password sign-in and a resume).
        from utils.session import sign_in_revoked

        if sign_in_revoked():
            return (
                "signed_out",
                "Your OpenAlgo sign-in ended while this broker login was in progress. "
                "Sign in and log in to the broker again.",
            )
    refusal = refusal_for_login(broker, username)
    if refusal:
        return "switch_refused", refusal
    publish_if = g.get("broker_publish_if")
    if publish_if is not None and publication_generation() != publish_if:
        return "login_failed", "Another broker login completed meanwhile. Log in again."
    return None


def _refused_login(refused, broker):
    """The answer to a login whose commit was refused. Nothing was stored."""
    code, message = refused
    logger.info(f"Login to {broker} not stored: {message}")
    if is_ajax_request():
        return jsonify({"status": "error", "message": message}), 409
    return redirect(login_error_address(code, broker))


def handle_auth_success(auth_token, user_session_key, broker, feed_token=None, user_id=None):
    """
    Handles common tasks after successful authentication.
    - Refuses to store a login that may not commit (_commit_refusal)
    - Stores auth token in the database, then makes its keys the process's
    - Ends another broker's live session on every other device (one broker at a time)
    - Sets session parameters
    - Initiates asynchronous master contract download (smart: skips if downloaded after 8 AM IST)

    The old broker's session ends only once the new token is stored, so a
    login that fails at any step leaves the logged-in broker connected.
    """
    refused = _commit_refusal(user_session_key, broker)
    if refused is not None:
        return _refused_login(refused, broker)

    from database.auth_db import AuthCommitRefused, auth_commit_guard
    from utils.broker_keys import (
        live_broker,
        publish_broker_keys,
        published_snapshot,
        resolve,
        restore_published,
    )

    keys = g.get("broker_login_keys") or resolve(broker)
    published = {}
    after = []

    def fence():
        # The same checks again, under the commit guard and immediately before
        # the token write: a sign-out, a key change or another login that
        # landed since the checks above refuses the write instead of losing
        # to it.
        refusal = _commit_refusal(user_session_key, broker)
        if refusal is not None:
            return refusal
        # Then this broker's keys become the process's, before its token can
        # be read: a request reading the new token reads the new keys. A
        # resume publishes only if no other keys were published while it ran.
        if keys is not None:
            published["snapshot"] = published_snapshot()
            if not publish_broker_keys(keys, if_generation=g.get("broker_publish_if")):
                published.pop("snapshot")
                return "login_failed", "Another broker login completed meanwhile. Log in again."
        return None

    with auth_commit_guard():
        previous = live_broker()
        try:
            inserted_id = upsert_auth(
                user_session_key,
                auth_token,
                broker,
                feed_token=feed_token,
                user_id=user_id,
                fence=fence,
                defer=after,
            )
        except AuthCommitRefused as exc:
            return _refused_login((exc.code, exc.message), broker)
        except Exception:
            logger.exception(f"Could not store the {broker} session for {user_session_key}")
            inserted_id = None
        if not inserted_id:
            # Published, then not stored: the keys go back to the token that is.
            if "snapshot" in published:
                restore_published(published["snapshot"])
            logger.error(f"Failed to upsert auth token for user {user_session_key}")
            if is_ajax_request():
                return jsonify(
                    {
                        "status": "error",
                        "message": "Failed to store authentication token. Please try again.",
                    }
                ), 500
            return redirect(url_for("auth.broker_login"))
        logger.info(f"Database record upserted with ID: {inserted_id}")

        # One broker at a time: the session of the broker logged in before ends
        # on every other device, in the same commit as this one is stored.
        if previous and previous != broker:
            from blueprints.auth import end_broker_session_for_switch

            end_broker_session_for_switch(user_session_key, previous, broker, after=after)

        # This browser's sign-in dates from this commit, so a sign-out after it
        # ends it, a session the XTS post-back opens without a cookie included.
        mark_signed_in()

        # Set session parameters
        session["logged_in"] = True
        # NOTE: do NOT store the broker auth_token in the Flask session. Flask's
        # default session is a signed-but-unencrypted client-side cookie, so any
        # value placed here is readable by anyone who obtains the cookie (XSS,
        # browser-extension, HAR/profile leak). The encrypted DB copy retrieved
        # via get_auth_token() is the single source of truth for broker calls.
        if feed_token:
            session["FEED_TOKEN"] = feed_token  # Store feed token in session if available
        if user_id:
            session["USER_ID"] = user_id  # Store user ID in session if available
        session["user_session_key"] = user_session_key
        session["broker"] = broker

        # Set session expiry and login time
        app.config["PERMANENT_SESSION_LIFETIME"] = get_session_expiry_time(broker)
        session.permanent = True
        set_session_login_time()  # Set the login timestamp

    # The feed teardown and the notices, once the guard is released.
    for effect in after:
        try:
            effect()
        except Exception:
            logger.exception(f"Could not finish the switch to {broker}")

    # Register active session for multi-device tracking
    import secrets
    session_id = secrets.token_hex(32)
    session["session_id"] = session_id  # Store in cookie for logout cleanup

    from database.auth_db import register_session, get_active_sessions
    register_session(
        username=user_session_key,
        session_id=session_id,
        device_info=request.headers.get("User-Agent", "")[:500],
        ip_address=get_real_ip(),
        broker=broker,
    )

    # Emit session count update via SocketIO (event-driven, no polling)
    from extensions import socketio
    active = get_active_sessions(user_session_key)
    socketio.emit("active_sessions_update", {
        "count": len(active),
        "sessions": active,
    })

    logger.info(f"User {user_session_key} logged in successfully with broker {broker}")

    # Log OAuth login attempt (resume logins are logged separately in auth.py)
    try:
        from database.auth_db import log_login_attempt
        log_login_attempt(
            username=user_session_key,
            ip_address=get_real_ip(),
            device_info=request.headers.get("User-Agent", ""),
            status="success",
            login_type="oauth",
            broker=broker,
        )
    except Exception:
        pass  # Don't block login if logging fails

    # The callback keeps this broker's keys staged until it ends; they are
    # published above.
    g.broker_login_completed = True

    # Smart download: download, load today's saved contract, or keep the one
    # the symbol cache already holds.
    start_master_contract_for_login(broker)

    # Return JSON for AJAX requests (React), redirect for OAuth callbacks
    if is_ajax_request():
        return jsonify(
            {
                "status": "success",
                "message": "Authentication successful",
                "redirect": "/dashboard",
            }
        ), 200
    return redirect(url_for("dashboard_bp.dashboard"))


def login_error_address(code, broker=None):
    """Where a refused or failed broker login sends the browser.

    Select Broker shows a fixed sentence for the code, on that broker's card
    when the address names it (``&broker=<id>``), as OpenAlgo Desktop does.
    The broker defaults to the one in the callback's route.
    """
    from urllib.parse import quote

    if broker is None and request.view_args:
        broker = request.view_args.get("broker")
    address = f"/broker?error={quote(code, safe='')}"
    if broker and re.fullmatch(r"[a-z0-9_]+", broker):
        address += f"&broker={broker}"
    return address


def handle_auth_failure(error_message, forward_url="broker.html"):
    """
    Handles common tasks after failed authentication.
    Returns JSON for AJAX requests, redirect for OAuth callbacks.
    """
    logger.error(f"Authentication error: {error_message}")
    if is_ajax_request():
        return jsonify({"status": "error", "message": error_message}), 401
    else:
        # For OAuth callbacks, back to broker selection, which shows a fixed
        # sentence for the code. The broker's own message stays in the log:
        # it can carry text a trader cannot act on.
        return redirect(login_error_address("login_failed"))


def get_feed_token():
    """
    Get the feed token from session or database.
    Returns None if feed token doesn't exist or broker doesn't support it.
    """
    if "FEED_TOKEN" in session:
        return session["FEED_TOKEN"]

    # If not in session but user is logged in, try to get from database
    if "logged_in" in session and session["logged_in"] and "user_session_key" in session:
        return db_get_feed_token(session["user_session_key"])

    return None
