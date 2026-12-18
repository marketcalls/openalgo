"""
WhatsApp Bot Service — pair, connect, send, and command dispatch.

Wraps the `wars` library (PyO3 binding over whatsapp-rust). wars is a
synchronous, single-process WhatsApp Web client: one paired session per
process. OpenAlgo already runs `gunicorn -w 1` for SocketIO compatibility,
so the one-process-only constraint costs nothing.

Lifecycle:

    [unpaired]  --start_pair-->  [pairing: temp DB + QR loop]
                                          |
                              on_connected from wars
                                          |
                                          v
                        export_session bytes -> encrypt -> openalgo.db
                                          |
                                          v
    [paired, idle]  --start_bot-->  [paired, connected]
                                          |
                              wars background thread polls
                                          |
                              incoming msgs -> @on_message -> _dispatch_command
                                          |
                              outbound sends from alert_service -> send_sync
                                          |
                              live session saved back: 60 s after each
                              login, every 5 minutes, and at stop
                                          |
                                       stop_bot
                                          |
                                          v
                                  [paired, idle]

    WhatsApp logs the device out (wars on_disconnect)
        -> session cleared, every surface says to pair again  -> [unpaired]

wars imports happen lazily inside methods so missing wheels never block the
Flask app from booting; the /whatsapp UI surfaces a clear install hint instead.
"""

from __future__ import annotations

import os

# Quiet wars / whatsapp-rust / wacore log spam from WhatsApp's multi-device
# protocol. These are not actionable for the operator and contain no
# sensitive data (LIDs are not phone numbers — they're WhatsApp's privacy-
# preserving identifiers). Three sources need suppressing:
#
#   wacore::send                      WARN "Failed to encrypt for device:
#                                          <stale-LID>: session ... not found.
#                                          Skipping." — fires when sending to
#                                          contacts whose linked-device list
#                                          has stale entries; wars skips them
#                                          and delivery to live devices still
#                                          succeeds.
#   whatsapp_rust::message            WARN "Decryption still failed after
#                                          PN->LID migration: SessionNotFound"
#                                          / "Dispatching UndecryptableMessage
#                                          event" — fires when an incoming
#                                          message arrives from a device wars
#                                          has no Signal session for; wars
#                                          dispatches an UndecryptableMessage
#                                          event but keeps running.
#   wacore_libsignal::protocol::      ERROR "Message from <LID> failed to
#     session_cipher                        decrypt; ... No current session"
#                                          — the lower-level libsignal log
#                                          that whatsapp_rust::message already
#                                          handles above. Silence at source.
#
# Default policy: error for everything, off for the three noisy targets.
# Set RUST_LOG in the shell/.env to override for diagnostics (setdefault
# means an explicit operator-set value always wins).
_RUST_LOG_DEFAULT = (
    "error"
    ",wacore::send=off"
    ",whatsapp_rust::message=off"
    ",wacore_libsignal::protocol::session_cipher=off"
)
os.environ.setdefault("RUST_LOG", _RUST_LOG_DEFAULT)

import atexit
import collections
import hashlib
import math
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from database.whatsapp_db import (
    clear_rejected_session,
    clear_session_blob,
    get_bot_config,
    load_session_blob,
    log_command,
    refresh_session_blob,
    save_session_blob,
    update_bot_config,
)
from services import whatsapp_logout_notice as logout_notice
from utils.db_sessions import remove_all_scoped_sessions
from utils.logging import get_logger
from utils.shared_executors import get_executor
from utils.shutdown import register_shutdown_hook

logger = get_logger(__name__)

#: What a start is told while the previous connection is still being made.
CONNECTING_MESSAGE = "WhatsApp is still connecting. Check the status in a few seconds."
#: What a start is told when the previous connection would not close in time.
CLOSING_MESSAGE = "WhatsApp is still closing the previous connection. Try again in a few seconds."
#: The error a queued send reports when its connection ended before sending it.
SEND_ABANDONED_ERROR = "WhatsApp disconnected before this message was sent."
#: What every surface says once WhatsApp has logged the paired device out: the
#: server log, the /whatsapp page, the send endpoints and Flow's WhatsApp node.
LOGGED_OUT_MESSAGE = (
    "WhatsApp logged this device out, so alerts cannot be sent. "
    "Pair it again from the /whatsapp page in OpenAlgo."
)
#: Seconds a start or stop waits for the previous bot thread to finish.
BOT_JOIN_SECONDS = 10.0
#: Seconds a process exit waits for the bot to save its session and stop.
SHUTDOWN_JOIN_SECONDS = 2.0
#: Seconds after a login before the live session is first saved back, so the
#: writes WhatsApp and the client make just after logging in are in it.
SESSION_FIRST_SAVE_SECONDS = 60.0
#: Seconds between later saves of the live session.
SESSION_SAVE_INTERVAL_SECONDS = 300.0
#: The shared pool slash commands run on, one at a time and in arrival order.
_COMMAND_POOL = "whatsapp_commands"
#: The first bytes of every SQLite database file.
_SQLITE_MAGIC = b"SQLite format 3\x00"
#: Seconds the helper process copying the live session is given to finish.
SESSION_DUMP_TIMEOUT_SECONDS = 30.0
#: Run by that helper: copy the session file named first into the one named second.
_SESSION_DUMP_SCRIPT = (
    "import sqlite3, sys\n"
    "src = sqlite3.connect(sys.argv[1])\n"
    "dst = sqlite3.connect(sys.argv[2])\n"
    "try:\n"
    "    src.backup(dst)\n"
    "finally:\n"
    "    dst.close()\n"
    "    src.close()\n"
)


def _is_rust_panic(exc: BaseException) -> bool:
    """True for pyo3's PanicException, which derives from BaseException.

    wars raises it when its client is touched from a thread other than its
    creator, among other Rust-side failures. ``except Exception`` lets it
    through, which is how a failed send used to come back as neither sent nor
    failed while the pump thread died.
    """
    return type(exc).__name__ == "PanicException"


def _thread_alive(thread: threading.Thread | None) -> bool:
    """True while ``thread`` runs, or has been registered and not yet started."""
    return thread is not None and (thread.ident is None or thread.is_alive())


def _is_session_snapshot(blob: Any) -> bool:
    """True for a SQLite database of at least two pages, which a session is.

    Snapshotting a session file that is no longer there does not fail: SQLite
    creates an empty file and the copy is a valid database of one page. Stored,
    it would restore as a device that was never paired, so it is refused here.
    """
    if not isinstance(blob, (bytes, bytearray)) or not blob.startswith(_SQLITE_MAGIC):
        return False
    if len(blob) < 100:
        return False
    page_size = int.from_bytes(blob[16:18], "big")
    if page_size == 1:  # how the header writes 65536
        page_size = 65536
    return page_size > 0 and len(blob) >= 2 * page_size


def _export_live_session(wa) -> bytes:
    """Snapshot the session of a client that keeps running afterwards.

    Bot thread only. wars 0.1.4's ``export_session()`` copies the session file
    with Python's own sqlite3 while the client holds it open through the SQLite
    built into wars. Two SQLite libraries in one process share its file locks,
    so when the Python connection closes it finds no other user, folds the
    write-ahead log into the file and deletes the log and its index while the
    client is still writing to them. The client's writes then go to deleted
    files, every later snapshot misses them, and within the hour its saves and
    sends fail with "disk I/O error". A separate process has locks of its own,
    so the copy is made there and SQLite sees the client as the user it is.

    A client with no session file (the in-memory default, or a test double)
    exports itself. Remove this once wars exports through its own connection.
    """
    db_path = getattr(wa, "_db_path", None)
    inner = getattr(wa, "_inner", None)
    if not isinstance(db_path, str) or inner is None or "mode=memory" in db_path:
        return wa.export_session()
    # The client saves to disk every 30 s; land its pending writes first.
    inner.flush()
    fd, dump_path = tempfile.mkstemp(suffix=".db", prefix="openalgo_wa_dump_")
    os.close(fd)
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c", _SESSION_DUMP_SCRIPT, db_path, dump_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=SESSION_DUMP_TIMEOUT_SECONDS,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"session copy exited with code {result.returncode}")
        with open(dump_path, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(dump_path)
        except OSError:
            pass


class _BotGeneration:
    """One run of the bot thread, and the channels only that run uses.

    Each start gets fresh ones, so a run that is ending can never take a
    command, an inbound event or a stop meant for the run after it.
    """

    __slots__ = (
        "gen_id",
        "stop",
        "ready",
        "cmd_queue",
        "inbound",
        "thread",
        "saved",
        "next_save",
        "save_trouble",
        "logged_out",
    )

    def __init__(self, gen_id: int) -> None:
        self.gen_id = gen_id
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.cmd_queue: queue.Queue[tuple] = queue.Queue()
        # Appended to by wars' tokio threads (see _register_handlers), drained
        # by this run's pump. append/popleft are atomic under the GIL.
        self.inbound: collections.deque = collections.deque()
        self.thread: threading.Thread | None = None
        # The session bytes stored for this run: the ones it started from,
        # then each one it saved. A save is written only over these.
        self.saved: bytes | None = None
        # time.monotonic() at which the pump next saves the session.
        self.next_save: float = math.inf
        # True while saves keep failing, so a run of failures is logged once.
        self.save_trouble = False
        # WhatsApp logged this run's device out. Nothing of it is saved again.
        self.logged_out = False


# wars supports E.164 digit strings as JIDs anywhere a "to" is accepted.
# We still normalize internally so cached lookups are stable.
_PHONE_RE = re.compile(r"\D")

# E.164 spec allows up to 15 digits including country code. Minimum 7 is the
# shortest plausible national number (most countries are >= 8). Anything
# outside this band is almost certainly a typo; we reject early to avoid
# wars round-tripping garbage to WhatsApp.
_PHONE_MIN_DIGITS = 7
_PHONE_MAX_DIGITS = 15


def normalize_phone(raw) -> str:
    """Strip non-digits and validate E.164 length. Returns "" if the input
    can't plausibly be a phone number. wars accepts 919xxx or '+91 98xxx'
    equally; we canonicalize to bare digits.

    Accepts ``str`` or ``int`` — some JSON clients send a 12-digit phone as
    a bare number literal which Python's json parser hands us as an
    ``int``. We coerce defensively so the regex below never sees a non-str.

    Floats are **rejected** outright. ``str(919346668666.0)`` would produce
    ``"919346668666.0"``, and after stripping non-digits we'd silently send
    to ``9193466686660`` (a 13-digit number that is not the operator's
    actual contact). Better to fail the call than send to the wrong number.
    JSON has no integer/float distinction so any phone number above 2^53
    can also arrive as a float from a non-Python client; refusing is the
    correct response in both cases.
    """
    if raw is None or isinstance(raw, bool):
        # bool is a subclass of int, but `True`/`False` is never a phone.
        return ""
    if isinstance(raw, float):
        return ""
    text = raw if isinstance(raw, str) else str(raw)
    digits = _PHONE_RE.sub("", text)
    if not (_PHONE_MIN_DIGITS <= len(digits) <= _PHONE_MAX_DIGITS):
        return ""
    return digits


# Attachment paths are server-local file paths the caller wants to forward
# over WhatsApp. Without bounds, a leaked API key could exfiltrate any file
# the OpenAlgo process can read (/etc/passwd, env files, broker token DB,
# etc.) by sending it to an attacker-controlled WhatsApp number.
#
# Defense in depth:
#   1. Reject anything that isn't an absolute path or that contains traversal
#      tokens (``..``).
#   2. Resolve the real path (follows one layer of symlinks) and require the
#      result to live under WHATSAPP_ATTACHMENT_ROOTS — a comma-separated
#      whitelist read from .env. If unset, we default to the project's
#      `db/attachments/` directory only.
#   3. Reject anything inside obviously sensitive system trees so a
#      misconfigured allowlist can't accidentally expose secrets.
_DENY_ROOTS = (
    "/etc",
    "/proc",
    "/sys",
    "/root",
    "/var/log",
    "C:\\Windows",
    "C:\\Users\\Default",
)


def _default_attachment_roots() -> list[str]:
    raw = os.getenv("WHATSAPP_ATTACHMENT_ROOTS", "")
    roots = [r.strip() for r in raw.split(",") if r.strip()] if raw else []
    if not roots:
        # Default sandbox: a single directory beside the project's db/.
        roots = [os.path.abspath(os.path.join(os.getcwd(), "db", "attachments"))]
    return [os.path.abspath(r) for r in roots]


def validate_attachment_path(path: str | None) -> str | None:
    """Return the resolved path if it is safe to read, else None.

    Callers should treat None as "reject" and bail out before passing the
    value to wars. Logs the rejection reason but never logs the raw path
    (which may itself be sensitive)."""
    if not path:
        return None
    try:
        if ".." in path.replace("\\", "/").split("/"):
            logger.warning("Attachment path rejected: contains traversal token")
            return None
        if not os.path.isabs(path):
            logger.warning("Attachment path rejected: not absolute")
            return None
        resolved = os.path.realpath(path)
        # Reject sensitive system paths up-front.
        for deny in _DENY_ROOTS:
            if resolved.lower().startswith(deny.lower()):
                logger.warning("Attachment path rejected: inside denied system tree")
                return None
        roots = _default_attachment_roots()
        if not any(
            resolved.lower().startswith(os.path.abspath(r).lower() + os.sep)
            or resolved.lower() == os.path.abspath(r).lower()
            for r in roots
        ):
            logger.warning("Attachment path rejected: outside WHATSAPP_ATTACHMENT_ROOTS allowlist")
            return None
        if not os.path.isfile(resolved):
            logger.warning("Attachment path rejected: not a regular file")
            return None
        return resolved
    except OSError:
        logger.warning("Attachment path rejected: stat failed")
        return None


def phone_to_jid(phone_digits: str) -> str:
    """Build the WhatsApp 1:1 JID from E.164 digits."""
    return f"{phone_digits}@s.whatsapp.net"


def jid_to_phone(jid: str) -> str:
    """Extract digits from a JID. Group JIDs (`...@g.us`) return empty."""
    if not jid or "@s.whatsapp.net" not in jid:
        return ""
    return jid.split("@", 1)[0]


def is_self_chat(chat: str, author: str, is_group: bool) -> bool:
    """Whether a message the linked account sent is in its chat with itself.

    ``author`` is the message's own sender, never the chat in its place: a
    chat with someone else is the other person's JID, and a JID's device
    suffix (``:12``) does not change whose it is.
    """
    if is_group or not chat or not author:
        return False
    chat_user, _, chat_server = chat.partition("@")
    author_user, _, author_server = author.partition("@")
    chat_user = chat_user.split(":", 1)[0]
    return (
        bool(chat_user)
        and chat_server == author_server
        and chat_user == author_user.split(":", 1)[0]
    )


class SentTexts:
    """The texts this device sent lately, so a copy coming back is not read as the owner's.

    A message the device sends to its own account lands in the same chat,
    from the same account, as one the owner types there. Only digests are
    kept, for ten minutes, and a copy is recognised once.
    """

    SECONDS = 600.0
    LIMIT = 256

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._sent: collections.deque[tuple[float, str]] = collections.deque(maxlen=self.LIMIT)

    @staticmethod
    def _digest(text: str) -> str:
        return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

    def add(self, text: str | None) -> None:
        if text and text.strip():
            with self._lock:
                self._sent.append((self._clock(), self._digest(text)))

    def came_back(self, text: str) -> bool:
        """Whether ``text`` is a copy of one sent lately; each sent text matches once."""
        digest = self._digest(text)
        oldest = self._clock() - self.SECONDS
        with self._lock:
            while self._sent and self._sent[0][0] < oldest:
                self._sent.popleft()
            for index, (_when, sent) in enumerate(self._sent):
                if sent == digest:
                    del self._sent[index]
                    return True
        return False


# Sentinel exception raised when wars isn't installed. Callers catch this and
# surface a friendly install message instead of a stack trace.
class WarsNotInstalled(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "wars package is not installed. Run `uv sync` or `uv pip install wars` "
            "to enable the WhatsApp integration."
        )


def _import_wars():
    try:
        import wars  # type: ignore

        return wars
    except Exception as e:  # ImportError or compile errors on first install
        raise WarsNotInstalled() from e


class WhatsAppBotService:
    """One singleton per process. Owns the wars client, the pairing state
    machine, and the slash-command dispatcher."""

    # PyO3 thread-confinement: `wars.WhatsApp` is `#[pyclass(unsendable)]`,
    # which panics on every method call from a thread other than the one
    # that created it. We therefore park the long-lived wars instance on a
    # dedicated worker thread (`_bot_thread`) and funnel all `wa.*` calls
    # through `_cmd_queue`. Request threads enqueue and wait on an Event
    # for the result — the worker is the only thread that ever touches the
    # PyO3 object directly. Same pattern the Telegram service uses for PTB,
    # for the same reason.
    SEND_TIMEOUT: float = 30.0

    def __init__(
        self,
        first_save_seconds: float = SESSION_FIRST_SAVE_SECONDS,
        save_interval_seconds: float = SESSION_SAVE_INTERVAL_SECONDS,
    ) -> None:
        """Create the service.

        Args:
            first_save_seconds: Seconds after a login before the live session
                is first saved back to the database.
            save_interval_seconds: Seconds between later saves.
        """
        self._wa = None  # owned exclusively by _bot_thread for its lifetime
        self._lock = threading.RLock()
        # A logout is told, and a new pairing or an unlink takes over, one at a
        # time, so the later of the two always has the last word. Taken before
        # _lock, never while the bot thread is joined.
        self._logout_lock = threading.Lock()
        self._is_running = False
        self._is_paired = False
        # WhatsApp logged the paired device out and it has not been paired
        # again since. Kept in memory: the pairing it describes was cleared
        # from the database, and after a restart the page shows the device as
        # unpaired, which asks for the same action.
        self._logged_out = False
        self._first_save_seconds = float(first_save_seconds)
        self._save_interval_seconds = float(save_interval_seconds)
        self._sent = SentTexts()

        # Worker thread + cross-thread command channel. One generation at a
        # time: a start refuses while the current generation's thread is
        # connecting, and retires it (stop, join) when it is alive but no
        # longer connected, before a new one is created. Two live generations
        # meant two wars clients for one device, each pump calling the other's
        # thread-confined client, and WhatsApp dropping one of the connections.
        # Plain threading primitives: under eventlet the bot thread is itself
        # a greenlet, and under gthread every party here is a real thread.
        self._bot_thread: threading.Thread | None = None
        self._bot_thread_id: int | None = None  # used for re-entrancy in send_sync
        self._gen: _BotGeneration | None = None
        self._gen_counter = 0

        # Inbound channel for wars callbacks. wars fires on_message/on_disconnect
        # (and on_qr/on_pair_code during pairing) from its **own native tokio OS
        # threads**, never from a greenlet. Touching any eventlet-monkey-patched
        # resource (SocketIO emit, the DB session, a green Event/Queue wait) from
        # those threads poisons the eventlet hub — `greenlet.error: Cannot switch
        # to a different thread` — and hangs the whole gunicorn worker (#1479).
        # So the callbacks do ONE thing: append raw primitives to a deque
        # (atomic under the GIL, no green primitive), the one belonging to the
        # generation that registered them (_BotGeneration.inbound). The bot-loop
        # greenlet drains it and performs all green work safely on the hub.

        # Pairing state — read by REST /pair/status, written by the pairing
        # thread. Protected by _lock.
        self._pair_state: dict[str, Any] = {
            "status": "idle",  # idle | starting | awaiting_scan | paired | failed
            "qr_data_url": None,
            "pair_code": None,
            "error": None,
            "started_at": None,
            "paired_at": None,
        }
        self._pair_thread: threading.Thread | None = None
        self._pair_temp_db: str | None = None
        self._pair_wa = None  # wars.WhatsApp instance owned by the pairing thread

    # ------------------------------------------------------------------
    # Public state
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def is_paired(self) -> bool:
        if self._is_paired:
            return True
        return bool(get_bot_config().get("is_paired"))

    def is_ready(self) -> bool:
        """True iff the bot can actually deliver a message right now —
        paired AND the wars background loop is connected. Callers in the
        send path should gate on this so callers see a clear "pair first"
        error instead of a silent queue."""
        return self._is_running and self._wa is not None and self.is_paired

    def unavailable_reason(self) -> str | None:
        """Why nothing can be sent right now, in words for a trader, when known.

        Returns:
            LOGGED_OUT_MESSAGE once WhatsApp has logged the paired device out,
            until it is paired again. None otherwise, and callers keep the
            message they have always given.
        """
        with self._lock:
            if self._logged_out and not (self._is_running and self._wa is not None):
                return LOGGED_OUT_MESSAGE
        return None

    def status_payload(self) -> dict[str, Any]:
        """The ``whatsapp_status`` event, and what /whatsapp/config adds to its config.

        ``status_message`` is new and optional: a client that does not read it
        sees the two fields it always had.
        """
        return {
            "is_running": self._is_running,
            "is_paired": self.is_paired,
            "status_message": self.unavailable_reason(),
        }

    def get_pair_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._pair_state)

    # ------------------------------------------------------------------
    # Pairing — generates QR data URLs and emits them via SocketIO so the
    # frontend can render them inline without ever writing a PNG to disk.
    # ------------------------------------------------------------------

    def start_pair(
        self,
        phone: str | None = None,
        owner_user_id: int | None = None,
        owner_username: str | None = None,
    ) -> tuple[bool, str]:
        """Begin pairing. Non-blocking — runs in a background thread.

        If `phone` is provided (E.164 digits), wars will request a pair-code
        from WhatsApp instead of a QR. Both modes coexist; either works.

        `owner_user_id` + `owner_username` come from the Flask session of the
        logged-in admin who clicked Pair. Saved alongside the session blob
        so the bot's command handlers can resolve the operator's api_key
        without any per-WhatsApp-user linking flow.
        """
        with self._lock:
            if self._pair_state["status"] in ("starting", "awaiting_scan"):
                return False, "Pairing already in progress"
            if self._is_running:
                return False, "Bot is currently connected. Stop it before re-pairing."

            try:
                _import_wars()  # presence check; the worker thread imports again
            except WarsNotInstalled as e:
                return False, str(e)

            # File-backed temp DB — required because wars.export_session()
            # cannot snapshot an in-memory DB (Rust + Python use different
            # SQLite library instances). 0600 perms; deleted as soon as we
            # have the bytes.
            fd, tmp_path = tempfile.mkstemp(suffix=".db", prefix="openalgo_wa_pair_")
            os.close(fd)
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                # Windows doesn't honor chmod the same way; best-effort.
                pass

            self._pair_temp_db = tmp_path
            self._pair_state = {
                "status": "starting",
                "qr_data_url": None,
                "pair_code": None,
                "error": None,
                "started_at": datetime.utcnow().isoformat(),
                "paired_at": None,
            }

            t = threading.Thread(
                target=self._run_pair,
                args=(tmp_path, phone, owner_user_id, owner_username),
                daemon=True,
                name="WhatsAppPairThread",
            )
            self._pair_thread = t
            t.start()
            return True, "Pairing started. Watch for QR or pair code."

    def _run_pair(
        self,
        temp_db_path: str,
        phone: str | None,
        owner_user_id: int | None = None,
        owner_username: str | None = None,
    ) -> None:
        """Worker thread: opens a temp-DB wars client, streams QR / pair code
        via SocketIO, waits for the phone-side scan, then exports + encrypts +
        persists the session blob and unlinks the temp file.

        The authoritative "paired" signal is ``wars.wait_until_ready()``: it
        unblocks only when WhatsApp has confirmed the device is paired AND
        the websocket is online. We do NOT register an on_connected callback
        — wars fires that on every socket-up event (including the initial
        handshake before pairing), which would race finalize with an empty
        session blob. We also skip on_disconnect because wars cycles the
        temp connection on its own after a successful pair, and that would
        otherwise flip our state back to "failed".
        """
        finalized = False
        try:
            wars = _import_wars()
            wa = wars.WhatsApp(temp_db_path)
            self._pair_wa = wa
            logger.info("WhatsApp pair: temp wars client created, registering handlers")

            # on_qr / on_pair_code fire on wars' tokio threads — marshal only.
            pair_inbound: collections.deque = collections.deque()

            @wa.on_qr
            def _on_qr(code: str) -> None:
                pair_inbound.append(("qr", code))

            @wa.on_pair_code
            def _on_pair_code(code: str) -> None:
                pair_inbound.append(("pair_code", code))

            def _drain_pair_events() -> None:
                # Runs on THIS greenlet, so emitting the QR / updating _pair_state
                # is hub-safe (doing it on the tokio callback thread hung the
                # worker — that is the #1479 pairing freeze).
                while pair_inbound:
                    try:
                        kind, code = pair_inbound.popleft()
                    except IndexError:
                        break
                    if kind == "qr":
                        try:
                            data_url = wars.qr_to_data_url(code)
                        except Exception:
                            logger.exception("WhatsApp pair: qr_to_data_url failed")
                            data_url = None
                        with self._lock:
                            self._pair_state["status"] = "awaiting_scan"
                            self._pair_state["qr_data_url"] = data_url
                        self._emit("whatsapp_qr", {"data_url": data_url})
                        logger.info("WhatsApp pair: QR emitted (rotation)")
                    elif kind == "pair_code":
                        with self._lock:
                            self._pair_state["status"] = "awaiting_scan"
                            self._pair_state["pair_code"] = code
                        self._emit("whatsapp_pair_code", {"code": code})
                        logger.info("WhatsApp pair: pair code issued")

            logger.info("WhatsApp pair: calling wars.connect(phone=%r)", phone)
            wa.connect(phone=phone)

            # Poll for pairing completion while draining QR/pair-code events on
            # this greenlet. `time.sleep` is eventlet-monkey-patched under
            # gunicorn, so it yields the hub — the web app stays responsive for
            # the whole up-to-300s scan window. (`is_connected()` returns the same
            # `is_logged_in` signal the old `wait_until_ready` blocked on.)
            logger.info("WhatsApp pair: waiting for phone-side scan (up to 300s)")
            deadline = time.monotonic() + 300
            while True:
                _drain_pair_events()
                if wa.is_connected():
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("Pairing timed out — please try again")
                time.sleep(0.25)

            # WhatsApp confirmed the pair. Finalize on this greenlet — the temp
            # wars instance is "paired+online", so export_session has what it needs.
            logger.info("WhatsApp pair: scan detected — pairing succeeded")
            self._finalize_pair(wa, temp_db_path, owner_user_id, owner_username)
            finalized = True

        except WarsNotInstalled as e:
            logger.warning("WhatsApp pair: wars not installed: %s", e)
            with self._lock:
                self._pair_state["status"] = "failed"
                self._pair_state["error"] = str(e)
            self._emit("whatsapp_pair_status", self.get_pair_state())
        except TimeoutError as e:
            logger.warning("WhatsApp pair: wait_until_ready timed out: %s", e)
            with self._lock:
                self._pair_state["status"] = "failed"
                self._pair_state["error"] = "Pairing timed out — please try again"
            self._emit("whatsapp_pair_status", self.get_pair_state())
        except Exception as e:
            logger.exception("WhatsApp pair: worker crashed")
            with self._lock:
                self._pair_state["status"] = "failed"
                self._pair_state["error"] = str(e)
            self._emit("whatsapp_pair_status", self.get_pair_state())
        finally:
            # Cleanup if we didn't reach "paired" state. _finalize_pair owns
            # the disconnect + unlink when it succeeds, so we only run this
            # branch on the failure paths.
            if not finalized:
                with self._lock:
                    if self._pair_wa is not None:
                        try:
                            self._pair_wa.disconnect()
                        except Exception:
                            logger.debug("pair: temp-DB disconnect raised", exc_info=True)
                    self._cleanup_pair_temp()

    def _finalize_pair(
        self,
        wa,
        temp_db_path: str,
        owner_user_id: int | None = None,
        owner_username: str | None = None,
    ) -> None:
        """Export the wars session from the temp client, encrypt+persist the
        blob into openalgo.db, then disconnect the temp client and auto-start
        the long-lived bot from the saved bytes."""
        try:
            logger.info("WhatsApp pair: exporting session bytes from temp client")
            blob = wa.export_session()
            if not blob:
                raise RuntimeError("wars export_session returned empty bytes")
            logger.info("WhatsApp pair: exported %d bytes", len(blob))

            own_phone = None
            own_jid = None
            bot_username = None
            # wars doesn't yet expose a stable "get my JID" API on every
            # version, so we try a few common attributes and gracefully skip
            # if none are present.
            for attr in ("own_jid", "self_jid", "my_jid"):
                if hasattr(wa, attr):
                    try:
                        own_jid = getattr(wa, attr)
                        if callable(own_jid):
                            own_jid = own_jid()
                    except Exception:
                        own_jid = None
                    if own_jid:
                        break
            if own_jid:
                own_phone = jid_to_phone(str(own_jid))
            logger.info("WhatsApp pair: identified own_jid=%r own_phone=%r", own_jid, own_phone)

            ok = save_session_blob(
                blob=blob,
                own_jid=str(own_jid) if own_jid else None,
                own_phone=own_phone,
                bot_username=bot_username,
                owner_user_id=owner_user_id,
                owner_username=owner_username,
            )
            if not ok:
                raise RuntimeError("Persisting WhatsApp session blob failed")
            logger.info("WhatsApp pair: session blob encrypted and saved to openalgo.db")

            with self._logout_lock:
                with self._lock:
                    self._pair_state["status"] = "paired"
                    self._pair_state["paired_at"] = datetime.utcnow().isoformat()
                    self._is_paired = True
                    self._logged_out = False
                logout_notice.paired_again()

            # Emit BOTH events. whatsapp_paired carries the identity; the
            # status event re-broadcasts the full pair_state for any client
            # that missed the first one.
            self._emit(
                "whatsapp_paired",
                {"own_phone": own_phone, "own_jid": str(own_jid) if own_jid else None},
            )
            self._emit("whatsapp_pair_status", self.get_pair_state())
            logger.info("WhatsApp pair: emitted whatsapp_paired + whatsapp_pair_status")

            # Disconnect the temp-DB instance — the long-lived bot connects
            # from the encrypted blob via from_bytes() and lives separately.
            try:
                wa.disconnect()
                logger.info("WhatsApp pair: temp client disconnected")
            except Exception:
                logger.debug("WhatsApp pair: temp-DB disconnect raised", exc_info=True)

            self._cleanup_pair_temp()

            # Auto-start the live bot so the user is immediately ready to send.
            ok_start, msg = self.start_bot()
            logger.info("WhatsApp pair: auto-start bot ok=%s msg=%s", ok_start, msg)

        except Exception as e:
            logger.exception("WhatsApp pair finalize failed")
            with self._lock:
                self._pair_state["status"] = "failed"
                self._pair_state["error"] = str(e)
            self._emit("whatsapp_pair_status", self.get_pair_state())

    def _cleanup_pair_temp(self) -> None:
        path = self._pair_temp_db
        self._pair_temp_db = None
        self._pair_wa = None
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                logger.debug("Could not unlink pair temp DB: %s", path)

    # ------------------------------------------------------------------
    # Long-lived connection — uses the encrypted session blob.
    # ------------------------------------------------------------------

    def _live_generation(self) -> _BotGeneration | None:
        """The current generation while its thread runs. Call with _lock held."""
        gen = self._gen
        if gen is not None and _thread_alive(gen.thread):
            return gen
        return None

    def start_bot(self) -> tuple[bool, str]:
        """Connect the paired device on a bot thread of its own.

        Single flight. While the current bot thread is connecting, a second
        start is refused rather than creating a second wars client from the
        same session. A thread that is alive but no longer connected (WhatsApp
        dropped it) is stopped and joined first, on its own thread, so its
        client is disconnected before the new one exists.

        Returns:
            ``(success, message)``.
        """
        retire: _BotGeneration | None = None
        with self._lock:
            live = self._live_generation()
            if live is not None:
                if self._is_running and self._wa is not None:
                    return True, "Bot already running"
                if not live.ready.is_set():
                    return False, CONNECTING_MESSAGE
                live.stop.set()
                retire = live

        if retire is not None:
            self._join_generation(retire)
            if _thread_alive(retire.thread):
                return False, CLOSING_MESSAGE

        blob = load_session_blob()
        if not blob:
            return (
                False,
                self.unavailable_reason() or "Device not paired. Pair from /whatsapp first.",
            )

        try:
            _import_wars()  # presence check; worker thread imports again
        except WarsNotInstalled as e:
            return False, str(e)

        with self._lock:
            live = self._live_generation()
            if live is not None:
                # Another start won while this one read the session.
                if self._is_running and self._wa is not None:
                    return True, "Bot already running"
                return False, CONNECTING_MESSAGE
            self._gen_counter += 1
            gen = _BotGeneration(self._gen_counter)
            gen.thread = threading.Thread(
                target=self._bot_loop,
                args=(blob, gen),
                daemon=True,
                name="WhatsAppBotThread",
            )
            self._gen = gen
            self._bot_thread = gen.thread
        try:
            gen.thread.start()
        except BaseException:
            with self._lock:
                if self._gen is gen:
                    self._gen = None
                    self._bot_thread = None
            raise

        # Block (outside the lock) until the worker either succeeds or fails.
        if not gen.ready.wait(timeout=15):
            return False, "Bot thread did not come up within 15s"
        with self._lock:
            up = self._gen is gen and self._is_running
        if not up:
            return False, "Bot thread exited during startup. Check the server logs for the cause."
        return True, "Bot started"

    def _join_generation(self, gen: _BotGeneration, seconds: float | None = None) -> None:
        """Wait for a generation's thread to finish, BOT_JOIN_SECONDS by default."""
        if seconds is None:
            seconds = BOT_JOIN_SECONDS
        thread = gen.thread
        if thread is None:
            return
        deadline = time.monotonic() + min(1.0, seconds)
        while thread.ident is None and time.monotonic() < deadline:
            time.sleep(0.01)  # registered, about to start
        if thread.ident is not None and thread.is_alive():
            thread.join(timeout=seconds)
            if thread.is_alive():
                logger.warning("WhatsApp bot thread did not exit within %ss", seconds)

    def _bot_loop(self, blob: bytes, gen: _BotGeneration | None = None) -> None:
        """Long-lived worker. Owns its wars client for its entire lifetime so all
        PyO3 method calls on the wars instance happen on this thread.

        Its client is the local ``wa``; ``self._wa`` is published only while
        this is the current generation, and cleared by it only then.

        It also keeps the stored session current. The client works from a
        private copy of the session that it keeps writing to, and a restart
        restores whatever the database holds, so the pump saves the live
        session back a short while after each login, then every few minutes,
        and once more on the way out. A restart that restored the snapshot
        taken at pairing was logged out by WhatsApp every time.
        """
        if gen is None:
            gen = self._gen or _BotGeneration(0)
        gen.saved = blob
        wa = None
        connected = False
        try:
            wars = _import_wars()
            wa = wars.WhatsApp.from_bytes(blob)
            # wars has just registered, with atexit, the deletion of the file
            # this client keeps its session in. atexit runs the most recently
            # registered first, so the exit stop registered after it runs, and
            # saves the session, while that file is still there. Under the
            # hooks in utils.shutdown the stop has already happened by then.
            atexit.unregister(self.stop_for_exit)
            atexit.register(self.stop_for_exit)
            self._register_handlers(wa, gen.inbound)
            try:
                wa.connect()
            except Exception:
                logger.exception("WhatsApp bot loop: wars.connect failed")
                return
            connected = True

            with self._lock:
                publish = self._gen is gen and not gen.stop.is_set()
                if publish:
                    self._wa = wa
                    self._bot_thread_id = threading.get_ident()
                    self._is_running = True
                    self._is_paired = True
                    self._logged_out = False
            if publish:
                update_bot_config({"is_active": True})
                self._emit("whatsapp_status", self.status_payload())
                logger.info("WhatsApp bot thread up and connected")
            gen.next_save = time.monotonic() + self._first_save_seconds
            gen.ready.set()

            # Pump loop. Each iteration: (1) drain inbound wars events that the
            # callbacks marshaled here from tokio threads, (2) save the session
            # when it is due, then (3) wait briefly for an outbound send
            # command. All of it runs on this greenlet, so every green
            # operation (DB, SocketIO, wars.send) is hub-safe, and every call
            # on the client is made from the thread that created it.
            # Slash commands are handed to their own pool by _handle_inbound,
            # so a command's broker round trip never holds up a send.
            while not gen.stop.is_set():
                # (1) inbound wars events (on_message / on_connected / on_disconnect)
                while gen.inbound:
                    try:
                        evt = gen.inbound.popleft()
                    except IndexError:
                        break
                    self._handle_inbound(wa, evt, gen)

                # (2) the live session, written back when it has changed
                if time.monotonic() >= gen.next_save:
                    self._save_session(wa, gen)
                    gen.next_save = time.monotonic() + self._save_interval_seconds

                # (3) outbound send commands from request greenlets
                try:
                    cmd = gen.cmd_queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                op, args, kwargs, result_holder, event = cmd
                try:
                    if op == "send":
                        result_holder["result"] = self._send_on_bot_thread(*args, **kwargs)
                    else:
                        result_holder["error"] = f"unknown op: {op}"
                except Exception as e:
                    logger.exception("WhatsApp bot loop: op '%s' raised", op)
                    result_holder["error"] = str(e)
                except BaseException as e:
                    if not _is_rust_panic(e):
                        raise
                    logger.error("WhatsApp bot loop: op '%s' failed inside wars: %s", op, e)
                    result_holder["error"] = (
                        "WhatsApp's connection library failed while sending. "
                        "Restart the bot from the WhatsApp page."
                    )
                finally:
                    event.set()

        except Exception:
            logger.exception("WhatsApp bot loop crashed during startup")
        finally:
            # Clean shutdown — must happen on this same thread to satisfy
            # PyO3's unsendable check. The last save comes first, while the
            # client is still connected: export flushes the client's pending
            # writes, which it can only do connected.
            if connected and wa is not None:
                self._notice_pending_logout(wa, gen)
                self._save_session(wa, gen)
                try:
                    wa.disconnect()
                except Exception:
                    logger.debug("WhatsApp bot disconnect raised", exc_info=True)
                except BaseException as e:
                    if not _is_rust_panic(e):
                        raise
                    logger.debug("WhatsApp bot disconnect panicked", exc_info=True)
            with self._lock:
                current = self._gen is gen
                if current:
                    self._wa = None
                    self._bot_thread_id = None
                    self._is_running = False
            self._fail_pending_sends(gen)
            if current:
                try:
                    update_bot_config({"is_active": False})
                except Exception:
                    pass
                self._emit("whatsapp_status", self.status_payload())
            gen.ready.set()  # unblock any waiter on a failed startup

    def _save_session(self, wa, gen: _BotGeneration) -> None:
        """Write the live session back to the database when it has changed.

        Bot thread only: export touches the client. Never raises, because a
        save that fails must not take the bot down with it; a run of failures
        is logged once, and the next success starts a new run.

        Saved only while whatsapp-rust reports the device logged in. That is
        when its store is known to hold the paired device; a snapshot taken
        after a logout, or of a session file already deleted, restores as a
        device that was never paired.
        """
        if gen.logged_out or gen.saved is None:
            return
        try:
            if not wa.is_connected():
                return
            blob = _export_live_session(wa)
            if not _is_session_snapshot(blob):
                raise RuntimeError("WhatsApp returned an empty session snapshot")
            blob = bytes(blob)
            if blob == gen.saved:
                gen.save_trouble = False
                return
            if refresh_session_blob(blob, expected=gen.saved):
                gen.saved = blob
                gen.save_trouble = False
                logger.debug("WhatsApp session saved (%d bytes)", len(blob))
                return
            # Refused: the device was unlinked, logged out or paired again
            # since this run read the session. Not an error, and every later
            # save of this run is refused the same way.
            if not gen.save_trouble:
                logger.info(
                    "WhatsApp session not saved: the device is no longer paired with this session"
                )
            gen.save_trouble = True
        except Exception:
            self._report_save_failure(gen)
        except BaseException as exc:
            if not _is_rust_panic(exc):
                raise
            self._report_save_failure(gen)

    @staticmethod
    def _report_save_failure(gen: _BotGeneration) -> None:
        """Log a failed save once per run of failures. Call from an except block."""
        if not gen.save_trouble:
            logger.exception(
                "Could not save the WhatsApp session. The bot keeps running and "
                "tries again in a few minutes."
            )
        gen.save_trouble = True

    def _notice_pending_logout(self, wa, gen: _BotGeneration) -> None:
        """Handle a logout the pump had not reached yet, before the last save.

        Other events left in the queue are dropped, as they always were when
        the pump stopped.
        """
        while gen.inbound:
            try:
                evt = gen.inbound.popleft()
            except IndexError:
                break
            if evt and evt[0] == "logged_out":
                self._handle_inbound(wa, evt, gen)

    def stop_for_exit(self) -> None:
        """Save the session and stop the bot because the process is exiting.

        Registered with utils.shutdown (the gunicorn hooks and the development
        server's signal handler) and with atexit (the eventlet worker started
        without the hooks reaches only atexit). Waits SHUTDOWN_JOIN_SECONDS at
        most, so a bot thread stuck in a send cannot hold up the rest of the
        shutdown. Never raises.
        """
        try:
            self.stop_bot(join_seconds=SHUTDOWN_JOIN_SECONDS)
        except Exception:
            logger.exception("Could not stop the WhatsApp bot while shutting down")

    @staticmethod
    def _fail_pending_sends(gen: _BotGeneration) -> None:
        """Answer every send still queued for a generation that has ended.

        Otherwise each caller sat out the whole SEND_TIMEOUT for a message this
        connection was never going to send.
        """
        while True:
            try:
                _op, _args, _kwargs, result_holder, event = gen.cmd_queue.get_nowait()
            except queue.Empty:
                return
            result_holder["error"] = SEND_ABANDONED_ERROR
            event.set()

    def stop_bot(self, join_seconds: float | None = None) -> tuple[bool, str]:
        """Stop the bot thread, including one that is connecting or disconnected.

        The thread saves the session one last time before it disconnects.

        Args:
            join_seconds: How long to wait for the thread; BOT_JOIN_SECONDS
                when None.

        Returns:
            ``(True, message)``: "Bot stopped" when it was connected, and "Bot is
            not running" otherwise, as before. A thread still alive in the
            second case is stopped too, rather than left to run beside the
            next start.
        """
        with self._lock:
            was_running = self._is_running
            live = self._live_generation()
            if live is None and not was_running:
                return True, "Bot is not running"
            if live is not None:
                live.stop.set()
            elif self._gen is not None:
                self._gen.stop.set()
        if live is not None:
            self._join_generation(live, join_seconds)
        with self._lock:
            if self._live_generation() is None:
                self._bot_thread = None
        logger.info("WhatsApp bot stopped")
        return True, "Bot stopped" if was_running else "Bot is not running"

    def unlink(self) -> tuple[bool, str]:
        """Stop, then wipe the encrypted session blob. User must re-pair."""
        try:
            self.stop_bot()
        except Exception:
            pass
        ok = clear_session_blob()
        with self._logout_lock:
            with self._lock:
                self._is_paired = False
                self._logged_out = False
            if ok:
                logout_notice.unlinked()
        self._emit(
            "whatsapp_status", {"is_running": False, "is_paired": False, "status_message": None}
        )
        return ok, "Device unlinked" if ok else "Failed to unlink"

    # ------------------------------------------------------------------
    # Outbound — single trader-facing entry point. Text, image, document,
    # self-send, single-recipient, and small broadcast (up to 5) all flow
    # through one function. Sync; non-blocking dispatch happens in the
    # alert_executor pool.
    # ------------------------------------------------------------------

    # Conservative cap. WhatsApp's automated-behavior thresholds tolerate
    # a handful of distinct contacts per batch but flag bulk patterns; 5 is
    # well inside the "normal usage" envelope. The cap also stops a typo
    # from blasting a recipient list into a ToS-grade broadcast.
    MAX_RECIPIENTS: int = 5

    def _ensure_running(self) -> bool:
        return self._is_running and self._wa is not None

    # Sentinel returned by _resolve_recipients for the "send to self" case.
    # We don't know the operator's own JID because wars 0.1.3 doesn't expose
    # it as a Python attribute. wars.send() with no recipient — the
    # README-documented single-arg form — internally routes to the paired
    # device's own number, so we substitute this marker and special-case
    # it in _send_on_bot_thread.
    _SELF_MARKER = "<self>"

    def _resolve_recipients(self, to: Any) -> list[str]:
        """Normalize `to` into a list of recipient strings.

        Accepted shapes:
            None / "" / [] -> [_SELF_MARKER] (single-arg wars.send → owner)
            "9198..."      -> single recipient (digits, +91..., JID, or group JID)
            ["a", "b", ...] -> list (capped at MAX_RECIPIENTS)
        """
        if (
            to is None
            or (isinstance(to, str) and not to.strip())
            or (isinstance(to, list) and not to)
        ):
            return [self._SELF_MARKER]
        if isinstance(to, str):
            # An explicit own_jid passed in (e.g. captured lazily from a
            # prior is_from_me=True message) is fine — wars.send(jid, text)
            # accepts a JID directly. The self-marker path is only for
            # callers who explicitly asked for "send to owner".
            return [to]
        if isinstance(to, (list, tuple)):
            return [str(x) for x in to if x]
        return []

    def send_sync(
        self,
        to: Any = None,
        text: str | None = None,
        image: str | None = None,
        document: str | None = None,
        caption: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Unified WhatsApp send. Thread-safe entry point — request threads
        enqueue and wait for the bot worker thread to actually call wars.send
        (PyO3 requires wars to be touched only from its creator thread).

        Recipients (`to`):
            None / "" / []          send to self (paired device's own number)
            "919876543210"          digits, +91..., or a full JID
            "120363...@g.us"        group JID
            ["a", "b", "c"]         broadcast (capped at MAX_RECIPIENTS=5)

        Returns a small report dict so callers can detect partial failures:
            {"sent": [<jid>, ...],
             "failed": [{"to": <jid>, "error": "<msg>"}, ...],
             "skipped": int}
        """
        result_holder: dict[str, Any] = {}
        event = threading.Event()
        command = (
            "send",
            (to, text, image, document, caption, filename),
            {},
            result_holder,
            event,
        )
        on_bot_thread = False
        with self._lock:
            gen = self._gen
            connected = self._is_running and self._wa is not None and gen is not None
            # Re-entrancy: code running on the bot thread itself can call
            # send_sync without deadlocking on its own command queue. Slash
            # commands no longer run there (see _handle_inbound), but anything
            # that does keeps this path.
            on_bot_thread = connected and threading.get_ident() == self._bot_thread_id
            if connected and not on_bot_thread:
                # Queued for the generation connected now, whose pump alone
                # touches its wars client. Put under the lock that clears the
                # connection, so a pump that ends after this answers it on its
                # way out (SEND_ABANDONED_ERROR) instead of leaving it to time
                # out. An unbounded queue's put never blocks.
                gen.cmd_queue.put(command)
        if not connected:
            logger.warning("WhatsApp send: bot not running, dropping message")
            return {
                "sent": [],
                "failed": [
                    {"to": "<bot>", "error": self.unavailable_reason() or "Bot not connected"}
                ],
                "skipped": 0,
            }
        if on_bot_thread:
            return self._send_on_bot_thread(to, text, image, document, caption, filename)

        if not event.wait(timeout=self.SEND_TIMEOUT):
            return {
                "sent": [],
                "failed": [{"to": "<bot>", "error": "send timeout"}],
                "skipped": 0,
            }
        if "error" in result_holder:
            return {
                "sent": [],
                "failed": [{"to": "<bot>", "error": result_holder["error"]}],
                "skipped": 0,
            }
        return result_holder.get("result", {"sent": [], "failed": [], "skipped": 0})

    def _send_on_bot_thread(
        self,
        to: Any = None,
        text: str | None = None,
        image: str | None = None,
        document: str | None = None,
        caption: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """The real wars.send dispatcher. Must only run on `_bot_thread`."""
        report: dict[str, Any] = {"sent": [], "failed": [], "skipped": 0}

        recipients = self._resolve_recipients(to)
        if not recipients:
            report["failed"].append({"to": "<self>", "error": "No recipient resolved"})
            return report
        if len(recipients) > self.MAX_RECIPIENTS:
            report["skipped"] = len(recipients) - self.MAX_RECIPIENTS
            recipients = recipients[: self.MAX_RECIPIENTS]

        media_kwargs: dict[str, Any] = {}
        if image:
            media_kwargs["image"] = image
        if document:
            media_kwargs["document"] = document
        if filename and document:
            media_kwargs["filename"] = filename
        if image:
            cap = caption or text
            if cap:
                media_kwargs["caption"] = cap

        for jid in recipients:
            try:
                if jid == self._SELF_MARKER:
                    # Self-send. PREFER the captured owner JID (reliable): sending
                    # explicitly to own_jid lands in the "Message Yourself" chat.
                    # The single-arg wars.send("text") "route to owner" form does
                    # NOT reliably deliver in wars 0.1.3 (it returns without error
                    # but nothing arrives), so we only use it as a last-resort
                    # fallback when own_jid hasn't been captured yet.
                    cfg_jid = get_bot_config().get("own_jid")
                    if media_kwargs:
                        if not cfg_jid:
                            raise RuntimeError(
                                "Self-send with media needs the owner JID. "
                                "Send any /command from your phone first so "
                                "we can capture it, then retry."
                            )
                        ret = self._wa.send(cfg_jid, **media_kwargs)
                        if document and (text or caption):
                            self._wa.send(cfg_jid, text or caption)
                    elif cfg_jid:
                        ret = self._wa.send(cfg_jid, text or "")  # explicit owner JID
                    else:
                        # The documented route-to-owner form, and it is a real
                        # path rather than a last resort.
                        #
                        # The comment above this block was written against wars
                        # 0.1.3. The installed library is 0.1.4, whose `send`
                        # documents `wa.send("Hello there")  # text -> owner`
                        # as one of its calling shapes and raises ValueError
                        # when no owner is configured, so a failure here is
                        # loud rather than silent. It is how the playground
                        # delivers today with no captured JID on this install.
                        #
                        # Attempted rather than refused, because refusing it
                        # blocks the only self-send an install has before its
                        # first inbound message: `own_jid` is captured from an
                        # is_from_me message, and wars 0.1.4 exposes no
                        # attribute to ask for it, so pairing alone never
                        # fills it in.
                        ret = self._wa.send(text or "")
                elif media_kwargs:
                    ret = self._wa.send(jid, **media_kwargs)
                    if document and (text or caption):
                        self._wa.send(jid, text or caption)
                else:
                    ret = self._wa.send(jid, text or "")
                logger.info("WhatsApp send to %s -> %r", jid, ret)
                self._sent.add(text)
                self._sent.add(caption)
                report["sent"].append(jid)
            except Exception as e:
                logger.exception("WhatsApp send to %s failed", jid)
                report["failed"].append({"to": jid, "error": str(e)})

        return report

    # ------------------------------------------------------------------
    # Inbound command dispatch.
    # ------------------------------------------------------------------

    def _register_handlers(self, wa, inbound: collections.deque) -> None:
        # These callbacks run on wars' native tokio OS threads. They must do
        # NOTHING that touches an eventlet-monkey-patched resource (DB, SocketIO,
        # green Event/Queue): see the inbound note in __init__. They only
        # extract plain primitives (reading PyO3 fields is GIL-safe) and append
        # to this client's generation's deque; `_handle_inbound` does the real
        # work on the bot greenlet.
        @wa.on_message
        def _handle(msg) -> None:
            try:
                inbound.append(
                    (
                        "message",
                        bool(getattr(msg, "is_from_me", False)),
                        (getattr(msg, "sender", "") or getattr(msg, "chat", "") or ""),
                        getattr(msg, "chat", "") or "",
                        getattr(msg, "text", None) or "",
                        getattr(msg, "sender", "") or "",
                        bool(getattr(msg, "is_group", False)),
                    )
                )
            except Exception:
                # Never let a callback raise on a tokio thread.
                logger.debug("WhatsApp on_message marshal failed", exc_info=True)

        # wars calls this for whatsapp-rust's Connected event: every successful
        # login, the first one and each after the client reconnected by itself.
        @wa.on_connected
        def _on_connected() -> None:
            try:
                inbound.append(("connected",))
            except Exception:
                logger.debug("WhatsApp on_connected marshal failed", exc_info=True)

        # Despite the name, wars 0.1.4 calls this only for whatsapp-rust's
        # LoggedOut event, never for a dropped connection (whatsapp-rust
        # reconnects from those by itself and reports Connected again).
        @wa.on_disconnect
        def _on_disconnect() -> None:
            try:
                inbound.append(("logged_out",))
            except Exception:
                logger.debug("WhatsApp on_disconnect marshal failed", exc_info=True)

    def _on_logged_out(self, gen: _BotGeneration | None) -> None:
        """WhatsApp logged the paired device out. Runs on the bot thread.

        WhatsApp ended this device's session (it was removed under Linked
        devices on the phone, or its login was refused), and whatsapp-rust
        stops reconnecting after that: the device cannot come back without a
        new pairing. So its session is cleared from the database rather than
        left marked paired, where every restart restored it only to be logged
        out again, and every surface says to pair again. The trader is told
        once, through the Inbox and the other alert channels; the owner and
        the pairing time are read before the clear forgets them. A pairing
        that finishes meanwhile wins: either it is stored before the check
        below and nobody is told, or it waits and settles what was told.
        """
        if gen is not None:
            gen.logged_out = True
        with self._lock:
            current = gen is None or self._gen is gen
            if current:
                self._is_running = False
        if not current:
            logger.info("WhatsApp logged out an earlier connection; the current one is unaffected")
            return

        config = get_bot_config()
        cleared = gen is not None and gen.saved is not None and clear_rejected_session(gen.saved)
        with self._logout_lock:
            if gen is not None and gen.saved is not None:
                stored = load_session_blob()
                if stored and stored != gen.saved:
                    logger.info("WhatsApp logged out a session that a new pairing has replaced")
                    return
            with self._lock:
                first = not self._logged_out
                self._logged_out = True
                if cleared:
                    self._is_paired = False
            if first:
                logout_notice.tell_trader(config.get("owner_username"), config.get("paired_at"))
        logger.warning(LOGGED_OUT_MESSAGE)
        self._emit("whatsapp_status", self.status_payload())

    def _on_connected(self, gen: _BotGeneration | None) -> None:
        """whatsapp-rust logged in. Runs on the bot thread.

        The running state follows the client: a generation that is still the
        current one is marked running again (nothing to do when it already is).
        A save is brought forward to a short while after this login, so the
        writes it causes reach the database. A logged-out generation stays
        down: WhatsApp does not take a logged-out device back.
        """
        if gen is None:
            return
        gen.next_save = min(gen.next_save, time.monotonic() + self._first_save_seconds)
        with self._lock:
            if self._gen is not gen or gen.stop.is_set() or gen.logged_out or self._wa is None:
                return
            restored = not self._is_running
            self._is_running = True
            self._is_paired = True
            self._logged_out = False
        if restored:
            update_bot_config({"is_active": True})
            logger.info("WhatsApp connection is back")
            self._emit("whatsapp_status", self.status_payload())

    def _handle_inbound(self, wa, evt: tuple, gen: _BotGeneration | None = None) -> None:
        """Process one marshaled wars event on the bot-loop greenlet, where all
        green operations (DB, SocketIO, wars.send) are hub-safe.

        A slash command is handed to the command pool rather than run here:
        its handlers call the OpenAlgo API over HTTP and wait on the broker,
        and while they did that on this thread no send could go out, so a
        chart alert arriving during a /closeall waited out its whole timeout.
        """
        try:
            kind = evt[0]
            if kind == "logged_out":
                self._on_logged_out(gen)
                return
            if kind == "connected":
                self._on_connected(gen)
                return

            # kind == "message"
            _, is_from_me, sender, chat, text, author, is_group = evt

            # Lazy own-JID capture from the first is_from_me message we observe.
            if is_from_me:
                self._maybe_capture_own_jid(sender)

            text = (text or "").strip()
            if not text:
                return
            # SECURITY: a copy of what this device sent is never read as the
            # owner's, so a bot's or an alert's words cannot run a command.
            if is_from_me and self._sent.came_back(text):
                return
            if is_from_me and is_self_chat(chat, author, is_group) and self._to_agent(text):
                return
            if not text.startswith("/"):
                return
            # Single-user OpenAlgo: only the operator's own device (is_from_me)
            # may drive the bot; messages from any other contact are ignored so
            # a random sender cannot run /closeall.
            if not is_from_me:
                logger.debug("WhatsApp command from non-owner ignored")
                return
            self._submit_command(chat, sender, text)
        except Exception:
            logger.exception("WhatsApp inbound handler crashed")

    def _to_agent(self, text: str) -> bool:
        """Hand a message from the owner's chat with themselves to the agent: whether it took it.

        A slash command the agent does not know stays with this bot. With no
        owner recorded for the device there is nobody to hand it to, and the
        message is dropped.
        """
        from services.agent import whatsapp_chat

        if text.startswith("/") and not whatsapp_chat.is_command(text):
            return False
        owner = get_bot_config().get("owner_username")
        if owner:
            whatsapp_chat.on_self_chat(str(owner), text)
        return True

    def _submit_command(self, chat: str, sender_jid: str, text: str) -> None:
        """Queue a slash command on the command pool, one at a time, in order."""
        get_executor(_COMMAND_POOL, 1).submit(self._run_command, chat, sender_jid, text)

    def _run_command(self, chat: str, sender_jid: str, text: str) -> None:
        """Run one slash command on the command pool.

        The handlers never touch the wars client: every reply goes through
        send_sync, which from this thread queues it for the bot thread's pump.
        The pool thread outlives the command, so it releases the database
        sessions the command opened.
        """
        try:
            self._dispatch_command(None, chat, sender_jid, text)
        except Exception:
            logger.exception("WhatsApp command failed")
        finally:
            remove_all_scoped_sessions()

    def _maybe_capture_own_jid(self, sender_jid: str) -> None:
        """Persist sender_jid as the device's own JID + own_phone if we
        don't have one yet. Idempotent — once set we never overwrite."""
        if not sender_jid or "@s.whatsapp.net" not in sender_jid:
            return
        cfg = get_bot_config()
        if cfg.get("own_jid"):
            return
        # We don't want to re-encrypt the blob — there's no API for
        # "update identity only". Cheapest path: a tiny dedicated DB helper.
        from database.whatsapp_db import _persist_owner_identity  # noqa: E501

        try:
            _persist_owner_identity(sender_jid, jid_to_phone(sender_jid))
            self._emit("whatsapp_status", self.status_payload())
            logger.info("WhatsApp: captured own_jid=%s lazily", sender_jid)
        except Exception:
            logger.exception("Failed to persist own_jid")

    def _dispatch_command(self, wa, chat: str, sender_jid: str, text: str) -> None:
        """Parse `/cmd arg1 arg2 ...` and route to the matching handler. Runs on
        the command pool (see _run_command). Caller has already authenticated
        this as a message from the single-user operator (is_from_me=True)."""
        parts = text.split()
        cmd = parts[0].lower().lstrip("/")
        args = parts[1:]

        handlers: dict[str, Callable[..., None]] = {
            "start": self._cmd_help,
            "help": self._cmd_help,
            "menu": self._cmd_help,
            "status": self._cmd_status,
            "orderbook": self._cmd_orderbook,
            "tradebook": self._cmd_tradebook,
            "positions": self._cmd_positions,
            "holdings": self._cmd_holdings,
            "funds": self._cmd_funds,
            "pnl": self._cmd_pnl,
            "quote": self._cmd_quote,
            "closeall": self._cmd_closeall,
            "mode": self._cmd_mode,
        }
        handler = handlers.get(cmd)
        if not handler:
            self.send_sync(chat, "Unknown command. Send /help for the list.")
            return
        log_command(sender_jid, cmd, {"args": args})
        try:
            # Command handlers take (wa, msg, chat, sender_jid, args); `msg` is
            # unused by all of them, and we no longer carry the wars message
            # object across threads, so pass None.
            handler(wa, None, chat, sender_jid, args)
        except Exception:
            logger.exception("WhatsApp command handler raised: %s", cmd)
            self.send_sync(chat, "An error occurred handling that command.")

    # ----- command handlers -----

    def _cmd_help(self, wa, msg, chat, sender_jid, args) -> None:
        self.send_sync(
            chat,
            "OpenAlgo WhatsApp Bot\n"
            "/status - connection + paired status\n"
            "/orderbook - today's orders\n"
            "/tradebook - today's trades\n"
            "/positions - open positions\n"
            "/holdings - holdings\n"
            "/funds - account funds\n"
            "/pnl - net P&L\n"
            "/quote <symbol> [exchange] - last traded price\n"
            "/closeall - square off all positions\n"
            "/mode - live or analyze mode\n"
            "/bots, /bot N - pick the bot you talk to here\n"
            "/new - a new chat with your bot\n"
            "/stop - stop your bot's answer",
        )

    def _cmd_status(self, wa, msg, chat, sender_jid, args) -> None:
        cfg = get_bot_config()
        lines = [
            f"Bot connected: {'yes' if cfg.get('is_active') else 'no'}",
            f"Device paired: {'yes' if cfg.get('is_paired') else 'no'}",
        ]
        if cfg.get("own_phone"):
            lines.append(f"Paired number: +{cfg['own_phone']}")
        if cfg.get("owner_username"):
            lines.append(f"Owner: {cfg['owner_username']}")
        self.send_sync(chat, "\n".join(lines))

    # SDK helpers. Single-user OpenAlgo — the operator who paired the device
    # is the only identity that can issue commands. We look up their api_key
    # from auth_db using the owner_user_id captured at pair time, so the
    # operator never has to /link or paste credentials from the phone.

    def _sdk_client_for_owner(self):
        cfg = get_bot_config()
        # The `api_keys` table's `user_id` column is keyed by **username**
        # (not the numeric users.id) — verified via PRAGMA on the live DB.
        # We must filter by owner_username, not owner_user_id, or the lookup
        # silently returns None and the command prints "No API key on file"
        # even when one clearly exists.
        owner_username = cfg.get("owner_username")
        if not owner_username:
            return None, (
                "No owner recorded for this paired device. Re-pair from the "
                "/whatsapp page while logged in to OpenAlgo."
            )
        try:
            from database.auth_db import get_api_key_for_tradingview

            api_key = get_api_key_for_tradingview(owner_username)
        except Exception:
            logger.exception("Failed to load owner api_key from auth_db")
            return None, "Could not load OpenAlgo API key for the owner."
        if not api_key:
            return None, (
                "No API key on file for the owner. Generate one at /apikey "
                "on the web UI, then try again."
            )
        host_url = os.getenv("HOST_SERVER", "http://127.0.0.1:5000")
        try:
            from openalgo import api as openalgo_api  # type: ignore
        except Exception:
            return None, "openalgo SDK not available on this server."
        try:
            return openalgo_api(api_key=api_key, host=host_url), None
        except Exception as e:
            logger.exception("Failed to create openalgo client")
            return None, f"SDK error: {e}"

    def _sdk_client(self, sender_jid: str):
        # Backward-compatible alias kept for the existing command handlers
        # below; ignores sender_jid (single-user gate is enforced upstream
        # in _register_handlers via is_from_me=True).
        return self._sdk_client_for_owner()

    def _cmd_orderbook(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.orderbook()
            self._send_truncated(chat, "Orderbook", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch orderbook: {e}")

    def _cmd_tradebook(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.tradebook()
            self._send_truncated(chat, "Tradebook", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch tradebook: {e}")

    def _cmd_positions(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.positionbook()
            self._send_truncated(chat, "Positions", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch positions: {e}")

    def _cmd_holdings(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.holdings()
            self._send_truncated(chat, "Holdings", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch holdings: {e}")

    def _cmd_funds(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.funds()
            self._send_truncated(chat, "Funds", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch funds: {e}")

    def _cmd_pnl(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            # The SDK exposes a per-symbol P&L via the pnl namespace; fall
            # back to positionbook aggregate if it's not present.
            if hasattr(client, "pnl"):
                resp = client.pnl()
            else:
                resp = client.positionbook()
            self._send_truncated(chat, "P&L", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch P&L: {e}")

    def _cmd_quote(self, wa, msg, chat, sender_jid, args) -> None:
        if not args:
            self.send_sync(chat, "Usage: /quote <symbol> [exchange]")
            return
        symbol = args[0].upper()
        exchange = args[1].upper() if len(args) > 1 else "NSE"
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.quotes(symbol=symbol, exchange=exchange)
            self._send_truncated(chat, f"Quote {symbol} {exchange}", resp)
        except Exception as e:
            self.send_sync(chat, f"Failed to fetch quote: {e}")

    def _cmd_closeall(self, wa, msg, chat, sender_jid, args) -> None:
        client, err = self._sdk_client(sender_jid)
        if err:
            self.send_sync(chat, err)
            return
        try:
            resp = client.closeposition()
            self.send_sync(chat, f"Close-all response:\n{self._format_dict(resp)}")
        except Exception as e:
            self.send_sync(chat, f"Close-all failed: {e}")

    def _cmd_mode(self, wa, msg, chat, sender_jid, args) -> None:
        try:
            from database.settings_db import get_analyze_mode

            mode = "analyze" if get_analyze_mode() else "live"
        except Exception:
            mode = "unknown"
        self.send_sync(chat, f"Trading mode: {mode}")

    # ----- formatting helpers -----

    def _format_dict(self, value: Any, depth: int = 0) -> str:
        if isinstance(value, dict):
            return "\n".join(f"{k}: {self._format_dict(v, depth + 1)}" for k, v in value.items())
        if isinstance(value, list):
            if not value:
                return "(empty)"
            return "\n".join(f"- {self._format_dict(v, depth + 1)}" for v in value[:10])
        return str(value)

    def _send_truncated(self, chat: str, title: str, payload: Any) -> None:
        body = self._format_dict(payload)
        if len(body) > 3500:
            body = body[:3500] + "\n...(truncated)"
        self.send_sync(chat, f"*{title}*\n{body}")

    # ------------------------------------------------------------------
    # SocketIO push helper — used by pair flow and status updates.
    # ------------------------------------------------------------------

    def _emit(self, event: str, payload: Any) -> None:
        try:
            from extensions import socketio

            socketio.emit(event, payload)
        except Exception:
            # Don't let a missing SocketIO context break the bot. The REST
            # /pair/status endpoint serves the same data via polling.
            logger.debug("SocketIO emit failed for %s", event, exc_info=True)


whatsapp_bot_service = WhatsAppBotService()

# The gunicorn hooks (the gthread worker, and eventlet when started through the
# launcher) and the development server's signal handler stop the process
# through utils.shutdown. Registered as a late hook, so alerts raised while the
# strategies stop can still go out.
register_shutdown_hook(
    whatsapp_bot_service.stop_for_exit,
    name="whatsapp_bot",
    budget_s=SHUTDOWN_JOIN_SECONDS + 1.0,
)
