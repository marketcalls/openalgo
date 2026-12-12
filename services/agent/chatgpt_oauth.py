# Partly ported from OpenMausBot (server/drivers/chatgpt-plan-auth.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Sign in with ChatGPT: run the agent on a ChatGPT plan through OpenAI's documented flow.

The protocol is OpenAI's "ChatGPT plan usage" for open-source and self-hosted
tools (https://developers.openai.com/siwc/token-sharing-open-source/, read
4 Dec 2026): a browser authorization with PKCE and a loopback callback on
``127.0.0.1``, an issued per-install client id, a verified ID token, and access
tokens used as the bearer for ``https://api.openai.com/v1/responses``.

Custody: one ``ag_secret`` row, ``oauth:chatgpt_plan``, encrypted like every
other agent secret, holding::

    {
      "client_id": "<issued client id>",
      "subject": "<verified ID token sub>",
      "email": "<verified email, optional>",
      "host_id": "urn:uuid:<this server's ext_agent_host_id>",
      "transferred": true,            # only for a record imported from another computer
      "tokens": {                     # absent after a disconnect or a terminal refresh error
        "access": "...", "refresh": "...", "id": "...",
        "scopes": ["openid", ...],
        "expires_at": <unix seconds>,
        "earliest_refresh_at": <unix seconds, optional>
      }
    }

Threads, all from ``utils.real_threading``:

* ``chatgpt-sign-in``: one per sign-in, at most one at a time. It owns the
  loopback listener, a real socket from ``runtime.original("socket")``, for at
  most 15 minutes and one valid callback, then exchanges the code.
* ``chatgpt-refresh``: one for the process. Every change to the stored record
  (refresh, sign-in commit, disconnect, import) runs here, one at a time, so a
  rotating refresh token is never presented twice. It writes the database
  through ``run_on_hub``.

Request code never waits on a real lock across I/O: it reads an in-memory copy
of the record under ``_lock`` and waits for the refresh thread with
``real_threading.wait_for``.
"""

from __future__ import annotations

import base64
import collections
import copy
import hashlib
import hmac
import ipaddress
import json
import math
import re
import secrets
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import jwt

from services.agent import events
from utils.logging import get_logger
from utils.real_threading import (
    Event,
    Lock,
    Queue,
    Thread,
    join,
    on_hub_thread,
    run_on_hub,
    wait_for,
)
from utils.runtime import original as _original_module

logger = get_logger(__name__)

__all__ = [
    "BILLING_METERED",
    "BILLING_SUBSCRIPTION",
    "CALLBACK_HOST",
    "CALLBACK_PATH",
    "CALLBACK_PORT",
    "DIRECT_SCOPE",
    "LOGIN_AUTHORISED",
    "LOGIN_CANCELLED",
    "LOGIN_EXPIRED",
    "LOGIN_FAILED",
    "LOGIN_IDLE",
    "LOGIN_PENDING",
    "LOOPBACK_ONLY_SENTENCE",
    "MODEL_PREFIX",
    "PROVIDER_ID",
    "SECRET_NAME",
    "ChatGptOAuthError",
    "LoginStatus",
    "SignOut",
    "access_token",
    "apply_billing",
    "billing_mode",
    "cancel_login",
    "direct_sign_in_refusal",
    "ensure_ready",
    "forget",
    "inference_base",
    "is_authorised",
    "is_subscription_model",
    "is_subscription_turn",
    "login_status",
    "start_login",
    "status",
    "use_test_issuer",
    "verify_and_store_record",
]

PROVIDER_ID = "chatgpt"
MODEL_PREFIX = f"{PROVIDER_ID}/"

SECRET_NAME = "oauth:chatgpt_plan"
LEGACY_SECRET_NAME = "oauth:chatgpt"
SETTING_HOST_ID = "chatgpt_host_id"
SETTING_RECONNECT_REQUIRED = "chatgpt_reconnect_required"

BILLING_SUBSCRIPTION = "subscription"
BILLING_METERED = "metered"

LOGIN_IDLE = "idle"
LOGIN_PENDING = "pending"
LOGIN_AUTHORISED = "authorised"
LOGIN_EXPIRED = "expired"
LOGIN_FAILED = "failed"
LOGIN_CANCELLED = "cancelled"

TERMINAL_LOGIN_STATES = frozenset({LOGIN_AUTHORISED, LOGIN_EXPIRED, LOGIN_FAILED, LOGIN_CANCELLED})

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
AGENT_NAME_HINT = "openalgo"
DIRECT_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = ("openid", "profile", "email", "offline_access", "resource.invoke", DIRECT_SCOPE)

# OpenAI (developers.openai.com/siwc/token-sharing-open-source/sign-in, read
# 4 Dec 2026): the callback is http on 127.0.0.1 with this exact path, only the
# port may vary between sign-ins, and localhost is not accepted.
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 1455
CALLBACK_PATH = "/auth/callback"

LOGIN_LIFETIME_SECONDS = 15 * 60
ACCESS_TOKEN_MARGIN_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 1_048_576
ID_TOKEN_ALGORITHMS = ("RS256", "ES256")
ID_TOKEN_LEEWAY_SECONDS = 30
MAX_TOKEN_LIFETIME_SECONDS = 86_400
# OpenAI (developers.openai.com/siwc/token-sharing-open-source/, read 4 Dec
# 2026): a refresh token lasts 30 days and rotates on each use.
REFRESH_TOKEN_LIFETIME_SECONDS = 30 * 86_400

REFRESH_WAIT_SECONDS = 50.0
COMMIT_WAIT_SECONDS = 30.0
FORGET_WAIT_SECONDS = 60.0
IMPORT_WAIT_SECONDS = 40.0
HUB_CALL_TIMEOUT_SECONDS = 20.0

# OpenAI (developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery,
# read 4 Dec 2026): these mean the refresh token is unusable.
TERMINAL_REFRESH_ERRORS = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)

# Security invariant: a proxy (nginx, Docker, a tunnel) makes every request look
# like it comes from loopback, so any of these headers means the browser is not
# on this machine and its 127.0.0.1 callback would never reach this listener.
FORWARDING_HEADERS = (
    "Forwarded",
    "X-Forwarded-For",
    "X-Forwarded-Host",
    "X-Real-IP",
    "CF-Connecting-IP",
    "True-Client-IP",
    "X-Client-IP",
)

_ACCEPT_SLICE_SECONDS = 0.25
_CALLBACK_READ_SECONDS = 5.0
_MAX_REQUEST_HEAD_BYTES = 8192
_CANCEL_JOIN_SECONDS = 3.0
_REVOKE_RETRY_SECONDS = 0.25
_MAX_CODE_CHARS = 4096

_HOST_ID_PATTERN = re.compile(
    r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_.~:-]{1,256}")

SIGN_IN_SENTENCE = "Sign in with ChatGPT in agent settings to use your ChatGPT plan."
CONSENT_SENTENCE = (
    "ChatGPT plan usage is not allowed for OpenAlgo. Sign in with ChatGPT again in agent "
    "settings and allow plan usage."
)
SIGN_IN_AGAIN_SENTENCE = "ChatGPT ended this sign-in. Sign in with ChatGPT again in agent settings."
UNREADABLE_SENTENCE = (
    "The saved ChatGPT sign-in could not be read. Sign in with ChatGPT again in agent settings."
)
LOOPBACK_ONLY_SENTENCE = (
    "Sign in with ChatGPT can only start from a browser on the computer running OpenAlgo. "
    "For a remote server or a Docker install, sign in on your own computer with the OpenAlgo "
    "sign-in tool, then transfer the sign-in to this server."
)

_PREPARING = "Preparing the ChatGPT sign-in..."
_START_FAILED = "The ChatGPT sign-in could not start. Try again."
_LISTENER_FAILED = (
    "OpenAlgo could not open a local port for the ChatGPT sign-in. Close other programs that "
    "are signing in to ChatGPT and try again."
)
_EXPIRED = "The ChatGPT sign-in expired before it finished. Start again."
_CANCELLED = "Sign-in cancelled."
_NOT_APPROVED = "ChatGPT sign-in was not approved. You can start again from agent settings."
_REGISTRATION_INCOMPLETE = "ChatGPT did not finish registering OpenAlgo. Start the sign-in again."
_REGISTRATION_MISMATCH = (
    "ChatGPT answered for a different OpenAlgo registration. Start the sign-in again."
)
_EXCHANGE_FAILED = "ChatGPT could not finish this sign-in. Start again."
_INCOMPLETE = "ChatGPT returned an incomplete sign-in. Start again."
_UNVERIFIED = (
    "ChatGPT's account details could not be verified. Nothing was changed. Start the sign-in again."
)
_DIFFERENT_ACCOUNT = (
    "ChatGPT returned a different account from the one OpenAlgo is signed in to. Nothing was "
    "changed. To switch accounts, disconnect ChatGPT and remove the saved account first."
)
_CHANGED_DURING = (
    "The saved ChatGPT sign-in changed while this sign-in was in progress. Start again."
)
_UNREACHABLE = (
    "OpenAlgo could not reach ChatGPT securely. Check this server's internet connection and "
    "try again; the saved sign-in is kept."
)
_KEYS_UNAVAILABLE = (
    "ChatGPT's account keys are unavailable right now. Try again later; the saved sign-in is kept."
)
_RENEW_LATER = (
    "ChatGPT could not renew access right now. Try again shortly; the saved sign-in is kept."
)
_RENEW_NOT_YET = "ChatGPT is not ready to renew access yet. Try again in a minute."
_RENEW_UNVERIFIED = (
    "ChatGPT's renewed sign-in could not be verified. Sign in with ChatGPT again in agent settings."
)
_REGISTRATION_REFUSED = (
    "ChatGPT no longer accepts OpenAlgo's registration for this sign-in. Disconnect ChatGPT, "
    "remove the saved account and sign in again."
)
_RENEW_SLOW = "ChatGPT is taking too long to renew access. Try again shortly."
_SLOW_ANSWER = "ChatGPT is taking too long to answer. Try again."
_SAVE_FAILED = "OpenAlgo could not save the ChatGPT sign-in. Try again."
_READ_FAILED = "OpenAlgo could not read the saved ChatGPT sign-in. Try again."
_HOST_ID_FAILED = "OpenAlgo could not save this server's ChatGPT identity. Try again."
_UNEXPECTED = "The ChatGPT sign-in failed unexpectedly. Try again."
_IMPORT_INVALID = "This file is not a ChatGPT sign-in made by the OpenAlgo sign-in tool."
_IMPORT_NO_PLAN = (
    "This sign-in does not allow ChatGPT plan usage. Run the sign-in tool again and allow plan "
    "usage."
)
_IMPORT_ENDED = (
    "ChatGPT no longer accepts this sign-in, because it is too old or was ended. Nothing was "
    "changed. Run the sign-in tool again."
)
_IMPORT_CHECK_LATER = (
    "ChatGPT could not check this sign-in right now. Nothing was changed. Get a new import code "
    "and try again shortly."
)
_IMPORT_SLOW = (
    "ChatGPT is taking too long to check this sign-in. In a minute, look at ChatGPT in "
    "OpenAlgo's agent settings: if it shows as connected, the sign-in arrived. If not, get a new "
    "import code and try again."
)

_REVOKED_MESSAGE = "ChatGPT is disconnected and OpenAlgo's access to your plan was revoked."
_NOT_REVOKED_MESSAGE = (
    "ChatGPT is disconnected here, but ChatGPT did not confirm that OpenAlgo's access was "
    "revoked. Remove OpenAlgo's access in ChatGPT Settings as well."
)
_TRANSFERRED_MESSAGE = (
    "ChatGPT is disconnected here. A sign-in transferred from another computer cannot be revoked "
    "from this server, so remove OpenAlgo's access in ChatGPT Settings as well."
)
_NOTHING_MESSAGE = "ChatGPT was not connected."
_ACCOUNT_REMOVED_MESSAGE = "The saved ChatGPT account was removed from OpenAlgo."

_PAGE_FINISHING = (
    "OpenAlgo is finishing your ChatGPT sign-in. You can close this tab and return to OpenAlgo."
)
_PAGE_DENIED = "ChatGPT sign-in was not approved. You can close this tab and return to OpenAlgo."
_PAGE_INVALID = (
    "This sign-in link is not valid or has expired. Return to OpenAlgo and start the sign-in again."
)

_TRANSIENT_SENTENCES = frozenset(
    {
        _UNREACHABLE,
        _KEYS_UNAVAILABLE,
        _RENEW_LATER,
        _RENEW_SLOW,
        _SLOW_ANSWER,
        _SAVE_FAILED,
        _READ_FAILED,
        _HOST_ID_FAILED,
        _UNEXPECTED,
        _IMPORT_CHECK_LATER,
        _IMPORT_SLOW,
    }
)

_real_sleep = _original_module("time").sleep


class ChatGptOAuthError(RuntimeError):
    """A ChatGPT sign-in operation failed; ``str()`` is the trader's sentence."""

    @property
    def transient(self) -> bool:
        """Whether the same request may succeed later: a network, server or storage failure.

        Returns:
            True for a failure that says nothing about the sign-in itself.
        """
        return str(self) in _TRANSIENT_SENTENCES


_issuer = ISSUER
_resource = RESOURCE


def use_test_issuer(origin: str | None) -> None:
    """Point the flow at a synthetic issuer on this machine, or back at OpenAI.

    Security invariant: only an ``http://127.0.0.1:<port>`` origin is accepted,
    so nothing can send a token anywhere but OpenAI or this machine.

    Args:
        origin: ``http://127.0.0.1:<port>``, or None for OpenAI's endpoints.

    Raises:
        ValueError: For any other origin.
    """
    global _issuer, _resource
    if origin is None:
        _issuer, _resource = ISSUER, RESOURCE
        return
    parts = urlsplit(origin)
    if (
        parts.scheme != "http"
        or parts.hostname != CALLBACK_HOST
        or parts.port is None
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("A test issuer must be an http://127.0.0.1:<port> origin")
    base = f"http://{CALLBACK_HOST}:{parts.port}"
    _issuer, _resource = base, f"{base}/v1"


def inference_base() -> str:
    """Where plan turns and the model list go: OpenAI's API, or the test issuer.

    Returns:
        ``https://api.openai.com/v1``, or ``http://127.0.0.1:<port>/v1`` under
        :func:`use_test_issuer`.
    """
    return _resource


def _token_url() -> str:
    return f"{_issuer}/api/accounts/oauth/token"


class _AgentDbStore:
    """The record and settings in the agent database."""

    def load(self) -> str | None:
        from database import agent_db

        return agent_db.get_secret(SECRET_NAME)

    def save(self, text: str) -> bool:
        from database import agent_db

        ok, _error = agent_db.set_secret(SECRET_NAME, text)
        return ok

    def delete(self) -> bool:
        from database import agent_db

        return agent_db.delete_secret(SECRET_NAME)

    def present(self) -> bool:
        from database import agent_db

        return agent_db.has_secret(SECRET_NAME)

    def legacy_present(self) -> bool:
        from database import agent_db

        return agent_db.has_secret(LEGACY_SECRET_NAME)

    def delete_legacy(self) -> bool:
        from database import agent_db

        return agent_db.delete_secret(LEGACY_SECRET_NAME)

    def get_setting(self, key: str) -> str | None:
        from database import agent_db

        return agent_db.get_setting(key)

    def set_setting(self, key: str, value: str) -> bool:
        from database import agent_db

        return agent_db.set_setting(key, value)

    def delete_setting(self, key: str) -> bool:
        from database import agent_db

        return agent_db.delete_setting(key)

    def release(self) -> None:
        try:
            from database import agent_db

            agent_db.db_session.remove()
        except Exception:
            logger.debug("Could not release a ChatGPT sign-in database session")


_store: Any = _AgentDbStore()


def _released(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return fn(*args)
    finally:
        _store.release()


def _on_hub(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a database call where it may run: inline on the hub or a plain thread."""
    if on_hub_thread():
        return fn(*args)
    return run_on_hub(_released, fn, *args, timeout=HUB_CALL_TIMEOUT_SECONDS)


@dataclass(frozen=True, slots=True)
class _Stored:
    record: dict[str, Any] | None = field(default=None, repr=False)
    unreadable: bool = False


@dataclass(frozen=True, slots=True)
class _Identity:
    subject: str = field(repr=False)
    email: str | None = field(default=None, repr=False)
    issued_at: float = 0.0
    expires_at: float = 0.0


def _text(value: Any, limit: int = 65_536) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _valid_client_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value != DYNAMIC_CLIENT_ID
        and _CLIENT_ID_PATTERN.fullmatch(value) is not None
    )


def _validated(raw: Any) -> dict[str, Any] | None:
    """A normalised copy of a stored record, or None when it is not one."""
    if not isinstance(raw, dict):
        return None
    if not _valid_client_id(raw.get("client_id")):
        return None
    if not _text(raw.get("subject"), 512) or not _text(raw.get("host_id"), 128):
        return None
    email = raw.get("email")
    if email is not None and not _text(email, 320):
        return None
    transferred = raw.get("transferred", False)
    if not isinstance(transferred, bool):
        return None
    record: dict[str, Any] = {
        "client_id": raw["client_id"],
        "subject": raw["subject"],
        "host_id": raw["host_id"],
    }
    if email is not None:
        record["email"] = email
    if transferred:
        record["transferred"] = True
    tokens = raw.get("tokens")
    if tokens is None:
        return record
    if not isinstance(tokens, dict):
        return None
    scopes = tokens.get("scopes")
    refresh = tokens.get("refresh")
    if (
        not _text(tokens.get("access"))
        or not isinstance(refresh, str)
        or len(refresh) > 65_536
        or not _text(tokens.get("id"))
        or not isinstance(scopes, list)
        or not all(_text(scope, 256) for scope in scopes)
        or not _number(tokens.get("expires_at"))
        or (DIRECT_SCOPE in scopes and not refresh)
    ):
        return None
    clean = {
        "access": tokens["access"],
        "refresh": refresh,
        "id": tokens["id"],
        "scopes": list(scopes),
        "expires_at": float(tokens["expires_at"]),
    }
    earliest = tokens.get("earliest_refresh_at")
    if earliest is not None:
        if not _number(earliest):
            return None
        clean["earliest_refresh_at"] = float(earliest)
    record["tokens"] = clean
    return record


def _canonical(record: dict[str, Any]) -> str:
    return json.dumps(record, sort_keys=True, separators=(",", ":"))


def _read_stored() -> _Stored:
    text = _store.load()
    if not text:
        return _Stored()
    try:
        raw = json.loads(text)
    except ValueError:
        logger.error("The saved ChatGPT sign-in is not readable")
        return _Stored(unreadable=True)
    record = _validated(raw)
    if record is None:
        logger.error("The saved ChatGPT sign-in does not have the expected shape")
        return _Stored(unreadable=True)
    return _Stored(record=record)


def _identity_of(record: dict[str, Any] | None) -> tuple[str, str] | None:
    if record is None:
        return None
    return record["client_id"], record["subject"]


_UNLOADED: Any = object()

_lock = Lock()
_cache: Any = _UNLOADED
_cache_generation = 0
_retry_client_id: str | None = None
_spent: collections.deque[bytes] = collections.deque(maxlen=32)


def _token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _note_spent(refresh_token: str) -> None:
    """Remember, as a digest, a refresh token this process presented or revoked."""
    digest = _token_digest(refresh_token)
    with _lock:
        _spent.append(digest)


def _was_spent(refresh_token: str) -> bool:
    digest = _token_digest(refresh_token)
    with _lock:
        return digest in _spent


def _stored() -> _Stored:
    """A private copy of the stored record, loaded once and then kept current.

    "Nothing stored" is read again on the next call rather than kept, because
    ``agent_db.get_secret`` also answers None when the database is busy.

    Raises:
        ChatGptOAuthError: When the database could not be read.
    """
    global _cache
    with _lock:
        cached, generation = _cache, _cache_generation
    if cached is _UNLOADED:
        try:
            cached = _on_hub(_read_stored)
        except Exception as exc:
            logger.error("Could not read the ChatGPT sign-in: %s", type(exc).__name__)
            raise ChatGptOAuthError(_READ_FAILED) from None
        if cached.record is not None or cached.unreadable:
            with _lock:
                if _cache_generation == generation:
                    _cache = cached
    return _Stored(record=copy.deepcopy(cached.record), unreadable=cached.unreadable)


def _publish(record: dict[str, Any] | None) -> None:
    global _cache, _cache_generation
    with _lock:
        _cache = _Stored(record=copy.deepcopy(record))
        _cache_generation += 1


def _latest() -> _Stored:
    """The record to change, read again from the database on the refresh thread.

    Another process on the same database (a second worker, or a server
    started beside this one) may have rotated the refresh token since this
    process cached the row, and presenting the spent one would end the
    sign-in. OpenAI
    (developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions,
    read 4 Dec 2026): serialize refreshes for a session so two processes do not
    race a rotating token. The cached copy wins only when the row still holds a
    refresh token this process already spent, which means saving its successor
    failed here; a row that cannot be read, or reads as empty, leaves the
    cached copy in use.

    Raises:
        ChatGptOAuthError: When the database could not be read.
    """
    cached = _stored()
    try:
        row = _on_hub(_read_stored)
    except Exception as exc:
        logger.error("Could not read the ChatGPT sign-in: %s", type(exc).__name__)
        raise ChatGptOAuthError(_READ_FAILED) from None
    if row.record is None or row.record == cached.record:
        return cached
    tokens = row.record.get("tokens")
    if tokens and tokens["refresh"] and _was_spent(tokens["refresh"]):
        return cached
    _publish(row.record)
    logger.info("The saved ChatGPT sign-in was changed outside this process; using the saved one")
    return _Stored(record=copy.deepcopy(row.record))


def _delete_record() -> bool:
    """Delete the saved record; True only when no row is left."""
    if _on_hub(_store.delete):
        return True
    return not _on_hub(_store.present)


def _persist(record: dict[str, Any] | None) -> bool:
    """Write the record (None deletes it) and publish it to readers on success."""
    if record is None:
        ok = _delete_record()
    else:
        ok = bool(_on_hub(_store.save, _canonical(record)))
    if ok:
        _publish(record)
    return ok


def _host_id() -> str:
    """This server's ``ext_agent_host_id``, created once and kept in ``ag_setting``."""
    value = _store.get_setting(SETTING_HOST_ID)
    if isinstance(value, str) and _HOST_ID_PATTERN.fullmatch(value):
        return value
    _store.set_setting(SETTING_HOST_ID, f"urn:uuid:{uuid.uuid4()}")
    value = _store.get_setting(SETTING_HOST_ID)
    if isinstance(value, str) and _HOST_ID_PATTERN.fullmatch(value):
        return value
    raise ChatGptOAuthError(_HOST_ID_FAILED)


def _after_sign_in() -> None:
    _store.delete_setting(SETTING_RECONNECT_REQUIRED)
    _store.delete_legacy()


def _reconnect_required() -> bool:
    flag = _store.get_setting(SETTING_RECONNECT_REQUIRED)
    if isinstance(flag, str) and flag.strip().lower() == "true":
        return True
    return bool(_store.legacy_present())


def _new_client() -> httpx.Client:
    return httpx.Client(
        timeout=HTTP_TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"User-Agent": "OpenAlgo", "Accept": "application/json"},
    )


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    data: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """One bounded request; the body is read up to :data:`MAX_RESPONSE_BYTES`.

    Returns:
        ``(status, body)``; ``body`` is ``{}`` unless the reply is a JSON object.

    Raises:
        ChatGptOAuthError: When the request could not complete.
    """
    chunks: list[bytes] = []
    try:
        with client.stream(method, url, data=data) as response:
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise ValueError("oversized response")
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise ValueError("oversized response")
                chunks.append(chunk)
            status = response.status_code
    except Exception as exc:
        logger.error("A ChatGPT sign-in request failed: %s", type(exc).__name__)
        raise ChatGptOAuthError(_UNREACHABLE) from None
    try:
        body = json.loads(b"".join(chunks).decode("utf-8")) if chunks else {}
    except ValueError:
        body = {}
    return status, body if isinstance(body, dict) else {}


def _error_code(body: dict[str, Any]) -> str | None:
    error = body.get("error")
    if isinstance(error, str):
        return error
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        return error["code"]
    return None


def _origin(url: str) -> tuple[str, str | None, int | None] | None:
    try:
        parts = urlsplit(url)
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme)
    except ValueError:
        return None
    return parts.scheme.lower(), (parts.hostname or "").lower(), port


def _split_scopes(value: Any) -> list[str] | None:
    if not isinstance(value, str):
        return None
    scopes = value.split()
    return scopes or None


def _token_set(
    body: dict[str, Any],
    *,
    previous: dict[str, Any] | None = None,
    require_id: bool = False,
    fallback_scopes: list[str] | None = None,
) -> dict[str, Any]:
    """The token part of the record, from a token endpoint reply."""
    access = body.get("access_token")
    token_type = body.get("token_type")
    expires_in = body.get("expires_in")
    scope = body.get("scope")
    id_token = body.get("id_token")
    if (
        not _text(access)
        or not isinstance(token_type, str)
        or token_type.lower() != "bearer"
        or not _number(expires_in)
        or not 0 < expires_in <= MAX_TOKEN_LIFETIME_SECONDS
        or (scope is not None and not isinstance(scope, str))
        or (id_token is not None and not _text(id_token))
        or (require_id and id_token is None)
    ):
        raise ChatGptOAuthError(_INCOMPLETE)
    identity = id_token if id_token is not None else (previous or {}).get("id")
    scopes = _split_scopes(scope) or fallback_scopes or (previous or {}).get("scopes")
    if not identity or not scopes:
        raise ChatGptOAuthError(_INCOMPLETE)
    refresh = body.get("refresh_token")
    refresh = refresh if _text(refresh) else ""
    if DIRECT_SCOPE in scopes and not refresh:
        raise ChatGptOAuthError(_INCOMPLETE)
    tokens: dict[str, Any] = {
        "access": access,
        "refresh": refresh,
        "id": identity,
        "scopes": list(scopes),
        "expires_at": time.time() + float(expires_in),
    }
    earliest = body.get("earliest_refresh_at")
    if _number(earliest):
        tokens["earliest_refresh_at"] = float(earliest)
    return tokens


def _identity_keys(client: httpx.Client) -> jwt.PyJWKSet:
    status, body = _request(client, "GET", f"{_issuer}/.well-known/jwks.json")
    if status != 200:
        raise ChatGptOAuthError(_KEYS_UNAVAILABLE)
    try:
        return jwt.PyJWKSet.from_dict(body)
    except Exception:
        raise ChatGptOAuthError(_KEYS_UNAVAILABLE) from None


def _verify_id_token(
    keys: jwt.PyJWKSet,
    token: str,
    client_id: str,
    *,
    nonce: str | None,
    require_unexpired: bool = True,
) -> _Identity:
    """Signature, issuer, audience equal to ``client_id``, expiry and nonce.

    ``require_unexpired=False`` still requires ``exp`` and ``iat`` and checks
    everything else; the caller decides what an expired token means.

    Raises:
        ChatGptOAuthError: On any mismatch.
    """
    try:
        header = jwt.get_unverified_header(token)
        algorithm, kid = header.get("alg"), header.get("kid")
        if algorithm not in ID_TOKEN_ALGORITHMS or not isinstance(kid, str):
            raise ValueError("unexpected header")
        key = keys[kid]
        if key.algorithm_name != algorithm:
            raise ValueError("key and algorithm disagree")
        claims = jwt.decode(
            token,
            key=key.key,
            algorithms=[algorithm],
            audience=client_id,
            issuer=_issuer,
            leeway=ID_TOKEN_LEEWAY_SECONDS,
            options={
                "require": ["iss", "aud", "sub", "exp", "iat"],
                "verify_exp": require_unexpired,
            },
        )
        subject = claims.get("sub")
        if not _text(subject, 512):
            raise ValueError("no subject")
        issued_at, expires_at = claims.get("iat"), claims.get("exp")
        if not _number(issued_at) or not _number(expires_at):
            raise ValueError("no lifetime")
        if issued_at > time.time() + ID_TOKEN_LEEWAY_SECONDS:
            raise ValueError("issued in the future")
        audience = claims.get("aud")
        if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id:
            raise ValueError("ambiguous audience")
        if nonce is not None:
            seen = claims.get("nonce")
            if not isinstance(seen, str) or not hmac.compare_digest(
                seen.encode("utf-8"), nonce.encode("utf-8")
            ):
                raise ValueError("nonce mismatch")
        email = claims.get("email")
    except Exception:
        raise ChatGptOAuthError(_UNVERIFIED) from None
    return _Identity(
        subject=subject,
        email=email if _text(email, 320) else None,
        issued_at=float(issued_at),
        expires_at=float(expires_at),
    )


class _Job:
    """One unit of work for the refresh thread. Holds tokens, so it has no repr."""

    __slots__ = ("kind", "payload", "done", "result", "error")

    def __init__(self, kind: str, payload: Any = None) -> None:
        self.kind = kind
        self.payload = payload
        self.done = Event()
        self.result: Any = None
        self.error: str | None = None

    def __repr__(self) -> str:
        return f"<chatgpt job {self.kind}>"


_jobs: Any = Queue()
_custody: Any = None
_refresh_job: _Job | None = None


def _enqueue(job: _Job) -> _Job:
    global _custody
    with _lock:
        thread = None
        if _custody is None:
            thread = _custody = Thread(target=_custody_loop, name="chatgpt-refresh", daemon=True)
    if thread is not None:
        try:
            thread.start()
        except Exception as exc:
            with _lock:
                if _custody is thread:
                    _custody = None
            logger.error("Could not start the ChatGPT refresh thread: %s", type(exc).__name__)
            raise ChatGptOAuthError(_UNEXPECTED) from None
    _jobs.put(job)
    return job


def _await(job: _Job, seconds: float, slow: str) -> Any:
    if not wait_for(job.done, seconds):
        raise ChatGptOAuthError(slow)
    if job.error is not None:
        raise ChatGptOAuthError(job.error)
    return job.result


def _custody_loop() -> None:
    client: httpx.Client | None = None
    while True:
        job = _jobs.get()
        try:
            if client is None:
                client = _new_client()
            job.result = _HANDLERS[job.kind](client, job.payload)
        except ChatGptOAuthError as exc:
            job.error = str(exc)
        except Exception as exc:
            logger.error("ChatGPT sign-in work %s failed: %s", job.kind, type(exc).__name__)
            job.error = _UNEXPECTED
        finally:
            job.payload = None
            _store.release()
            _finish_job(job)


def _finish_job(job: _Job) -> None:
    global _refresh_job
    with _lock:
        if _refresh_job is job:
            _refresh_job = None
    job.done.set()


def _shared_refresh() -> _Job:
    global _refresh_job
    with _lock:
        job = _refresh_job
        fresh = job is None
        if fresh:
            job = _refresh_job = _Job("refresh")
    if fresh:
        try:
            _enqueue(job)
        except ChatGptOAuthError as exc:
            job.error = str(exc)
            _finish_job(job)
            raise
    return job


def _keep(record: dict[str, Any]) -> None:
    """Persist a record this process must use even if the database refuses it."""
    try:
        saved = _persist(record)
    except Exception as exc:
        logger.error("Could not save the ChatGPT sign-in: %s", type(exc).__name__)
        saved = False
    if not saved:
        _publish(record)
        logger.error("The ChatGPT sign-in was not saved; this process keeps its copy in memory")


def _clear_tokens(record: dict[str, Any], spent: str) -> dict[str, Any] | None:
    """Drop the tokens unless the row now holds a newer sign-in: a compare-and-clear.

    Returns:
        The newer record, published for this process, when another process
        saved one after ``spent`` was read; None when the tokens were dropped.
    """
    try:
        row = _on_hub(_read_stored).record
    except Exception as exc:
        logger.error("Could not read the ChatGPT sign-in: %s", type(exc).__name__)
        row = None
    newer = (row or {}).get("tokens")
    if (
        newer
        and newer["refresh"]
        and newer["refresh"] != spent
        and not _was_spent(newer["refresh"])
    ):
        _publish(row)
        logger.info("Another process renewed the ChatGPT sign-in first; using its renewal")
        return row
    _keep({key: value for key, value in record.items() if key != "tokens"})
    return None


def _access_of(record: dict[str, Any]) -> str:
    """The access token of a record another process renewed, while it is still valid."""
    tokens = record["tokens"]
    if DIRECT_SCOPE not in tokens["scopes"]:
        raise ChatGptOAuthError(CONSENT_SENTENCE)
    if tokens["expires_at"] > time.time():
        return tokens["access"]
    raise ChatGptOAuthError(_RENEW_LATER)


def _refresh_grant(
    client: httpx.Client, client_id: str, refresh_token: str
) -> tuple[int, dict[str, Any]]:
    _note_spent(refresh_token)
    return _request(
        client,
        "POST",
        _token_url(),
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
            "resource": _resource,
        },
    )


def _do_refresh(client: httpx.Client, _payload: Any) -> str:
    stored = _latest()
    record = stored.record
    tokens = (record or {}).get("tokens")
    if record is None or not tokens:
        raise ChatGptOAuthError(UNREADABLE_SENTENCE if stored.unreadable else SIGN_IN_SENTENCE)
    if DIRECT_SCOPE not in tokens["scopes"]:
        raise ChatGptOAuthError(CONSENT_SENTENCE)
    now = time.time()
    if tokens["expires_at"] > now + ACCESS_TOKEN_MARGIN_SECONDS:
        return tokens["access"]
    if tokens.get("earliest_refresh_at", 0.0) > now:
        if tokens["expires_at"] > now:
            return tokens["access"]
        raise ChatGptOAuthError(_RENEW_NOT_YET)

    # Security invariant: the keys are fetched before the rotating refresh token
    # is spent, so a key outage cannot lose the sign-in.
    keys = _identity_keys(client)
    spent = tokens["refresh"]
    status, body = _refresh_grant(client, record["client_id"], spent)
    if status != 200:
        code = _error_code(body)
        if code in TERMINAL_REFRESH_ERRORS:
            newer = _clear_tokens(record, spent)
            if newer is not None:
                return _access_of(newer)
            logger.warning("ChatGPT ended the saved sign-in; its tokens were cleared")
            raise ChatGptOAuthError(SIGN_IN_AGAIN_SENTENCE)
        if code == "invalid_client":
            raise ChatGptOAuthError(_REGISTRATION_REFUSED)
        raise ChatGptOAuthError(_RENEW_LATER)
    try:
        renewed = _token_set(body, previous=tokens)
        if body.get("id_token") is not None:
            identity = _verify_id_token(keys, renewed["id"], record["client_id"], nonce=None)
            if identity.subject != record["subject"]:
                raise ChatGptOAuthError(_UNVERIFIED)
    except Exception:
        newer = _clear_tokens(record, spent)
        if newer is not None:
            return _access_of(newer)
        logger.warning("ChatGPT's renewed sign-in could not be verified; its tokens were cleared")
        raise ChatGptOAuthError(_RENEW_UNVERIFIED) from None
    _keep({**record, "tokens": renewed})
    logger.info("ChatGPT plan access renewed")
    if DIRECT_SCOPE not in renewed["scopes"]:
        raise ChatGptOAuthError(CONSENT_SENTENCE)
    return renewed["access"]


def _do_commit(_client: httpx.Client, payload: Any) -> bool:
    flow, client_id, identity, tokens = payload
    stored = _latest()
    if _identity_of(stored.record) != flow.previous:
        raise ChatGptOAuthError(_CHANGED_DURING)
    if stored.record is not None and stored.record["subject"] != identity.subject:
        raise ChatGptOAuthError(_DIFFERENT_ACCOUNT)
    if flow.cancel.is_set():
        raise ChatGptOAuthError(_CANCELLED)
    record: dict[str, Any] = {
        "client_id": client_id,
        "subject": identity.subject,
        "host_id": flow.host_id,
        "tokens": tokens,
    }
    if identity.email:
        record["email"] = identity.email
    if not _persist(record):
        raise ChatGptOAuthError(_SAVE_FAILED)
    _on_hub(_after_sign_in)
    return DIRECT_SCOPE in tokens["scopes"]


def _revoke(client: httpx.Client, record: dict[str, Any]) -> bool:
    refresh = record["tokens"]["refresh"]
    _note_spent(refresh)
    try:
        status, body = _request(client, "GET", f"{_issuer}/.well-known/openid-configuration")
    except ChatGptOAuthError:
        return False
    endpoint = body.get("revocation_endpoint")
    if (
        status != 200
        or body.get("issuer") != _issuer
        or not isinstance(endpoint, str)
        or _origin(endpoint) != _origin(_issuer)
    ):
        return False
    for attempt in range(2):
        try:
            status, _body = _request(
                client,
                "POST",
                endpoint,
                data={
                    "token": refresh,
                    "token_type_hint": "refresh_token",
                    "client_id": record["client_id"],
                },
            )
        except ChatGptOAuthError:
            status = None
        if status == 200:
            return True
        if status is not None and status < 500:
            return False
        if attempt == 0:
            _real_sleep(_REVOKE_RETRY_SECONDS)
    return False


def _do_forget(client: httpx.Client, forget_account: bool) -> SignOut:
    global _retry_client_id
    if forget_account:
        with _lock:
            _retry_client_id = None
    stored = _latest()
    record = stored.record
    if record is None:
        if not (stored.unreadable or forget_account):
            return SignOut(removed=False, revoked=True, transferred=False, message=_NOTHING_MESSAGE)
        if not _on_hub(_store.delete):
            if _on_hub(_store.present):
                raise ChatGptOAuthError(_SAVE_FAILED)
            return SignOut(removed=False, revoked=True, transferred=False, message=_NOTHING_MESSAGE)
        _publish(None)
        if stored.unreadable:
            return SignOut(
                removed=True, revoked=False, transferred=False, message=_NOT_REVOKED_MESSAGE
            )
        return SignOut(removed=True, revoked=True, transferred=False, message=_REVOKED_MESSAGE)

    tokens = record.get("tokens")
    transferred = bool(record.get("transferred"))
    if tokens is None and not forget_account:
        return SignOut(
            removed=False, revoked=True, transferred=transferred, message=_NOTHING_MESSAGE
        )
    if tokens is None or (not transferred and not tokens["refresh"]):
        revoked = True
    elif transferred:
        revoked = False
    else:
        revoked = _revoke(client, record)

    if forget_account:
        ok = _persist(None)
    else:
        ok = _persist({key: value for key, value in record.items() if key != "tokens"})
    if not ok:
        raise ChatGptOAuthError(_SAVE_FAILED)

    if tokens is None:
        message = _ACCOUNT_REMOVED_MESSAGE
    elif transferred:
        message = _TRANSFERRED_MESSAGE
    else:
        message = _REVOKED_MESSAGE if revoked else _NOT_REVOKED_MESSAGE
    logger.info(
        "ChatGPT disconnected; remote revocation %s", "confirmed" if revoked else "not confirmed"
    )
    return SignOut(removed=True, revoked=revoked, transferred=transferred, message=message)


def _renew_transferred(
    client: httpx.Client,
    keys: jwt.PyJWKSet,
    client_id: str,
    subject: str,
    tokens: dict[str, Any],
) -> dict[str, Any]:
    """Renew a transferred record whose ID token expired, and verify the successor.

    A successful renewal proves the refresh token is live for this
    registration, and the successor's fresh ID token proves the account.

    Raises:
        ChatGptOAuthError: When ChatGPT refuses, cannot answer, or the
            successor does not verify.
    """
    status, body = _refresh_grant(client, client_id, tokens["refresh"])
    if status != 200:
        code = _error_code(body)
        if code in TERMINAL_REFRESH_ERRORS or code == "invalid_client":
            raise ChatGptOAuthError(_IMPORT_ENDED)
        raise ChatGptOAuthError(_IMPORT_CHECK_LATER)
    try:
        renewed = _token_set(body, previous=tokens)
        if body.get("id_token") is not None:
            identity = _verify_id_token(keys, renewed["id"], client_id, nonce=None)
            if identity.subject != subject:
                raise ChatGptOAuthError(_UNVERIFIED)
    except Exception:
        raise ChatGptOAuthError(_UNVERIFIED) from None
    if DIRECT_SCOPE not in renewed["scopes"]:
        raise ChatGptOAuthError(_IMPORT_NO_PLAN)
    return renewed


def _do_import(client: httpx.Client, payload: dict[str, Any]) -> dict[str, Any]:
    keys = _identity_keys(client)
    identity = _verify_id_token(
        keys, payload["id"], payload["client_id"], nonce=None, require_unexpired=False
    )
    now = time.time()
    if identity.issued_at < now - REFRESH_TOKEN_LIFETIME_SECONDS:
        raise ChatGptOAuthError(_IMPORT_ENDED)
    claimed = payload.get("claimed_subject")
    if claimed is not None and claimed != identity.subject:
        raise ChatGptOAuthError(_UNVERIFIED)
    stored = _latest()
    if stored.record is not None and stored.record["subject"] != identity.subject:
        raise ChatGptOAuthError(_DIFFERENT_ACCOUNT)
    host_id = _on_hub(_host_id)
    tokens: dict[str, Any] = {
        "access": payload["access"],
        "refresh": payload["refresh"],
        "id": payload["id"],
        "scopes": payload["scopes"],
        "expires_at": payload["expires_at"],
    }
    if identity.expires_at + ID_TOKEN_LEEWAY_SECONDS <= now:
        tokens = _renew_transferred(client, keys, payload["client_id"], identity.subject, tokens)
        logger.info(
            "A ChatGPT sign-in uploaded after its ID token expired was renewed and verified"
        )
    record: dict[str, Any] = {
        "client_id": payload["client_id"],
        "subject": identity.subject,
        "host_id": host_id,
        "transferred": True,
        "tokens": tokens,
    }
    if identity.email:
        record["email"] = identity.email
    if not _persist(record):
        raise ChatGptOAuthError(_SAVE_FAILED)
    _on_hub(_after_sign_in)
    logger.info("A ChatGPT sign-in transferred from another computer was imported")
    return {"email": identity.email, "plan_usage_allowed": True}


_HANDLERS: dict[str, Callable[[httpx.Client, Any], Any]] = {
    "refresh": _do_refresh,
    "commit": _do_commit,
    "forget": _do_forget,
    "import": _do_import,
}


def ensure_ready() -> tuple[bool, str | None]:
    """Whether a plan turn can authenticate, without any network work.

    Returns:
        ``(ok, reason)``; ``reason`` is the trader's sentence when not ok.
    """
    try:
        stored = _stored()
    except Exception as exc:
        logger.error("Could not read the ChatGPT sign-in: %s", type(exc).__name__)
        return False, UNREADABLE_SENTENCE
    if stored.unreadable:
        return False, UNREADABLE_SENTENCE
    tokens = (stored.record or {}).get("tokens")
    if not tokens:
        return False, SIGN_IN_SENTENCE
    if DIRECT_SCOPE not in tokens["scopes"]:
        return False, CONSENT_SENTENCE
    if not tokens["refresh"] and tokens["expires_at"] <= time.time():
        return False, SIGN_IN_AGAIN_SENTENCE
    return True, None


def is_authorised() -> bool:
    """Whether a plan turn can authenticate right now. No network work.

    Returns:
        True when :func:`ensure_ready` would succeed.
    """
    return ensure_ready()[0]


def status() -> dict[str, Any]:
    """What the settings panel shows. Never a token, a code or a state.

    Returns:
        ``{provider, authorised, signed_in, account_saved, plan_usage_allowed,
        email, fingerprint, transferred, access_token_expires_at,
        access_token_expired, reconnect_required, message, login}``.
        ``account_saved`` is whether a ChatGPT account and its registration
        are saved, with or without tokens: a sign-in as another account is
        refused until ``forget(forget_account=True)`` removes it.
    """
    from database.agent_db import fingerprint

    stored = _stored()
    record = stored.record or {}
    tokens = record.get("tokens") or {}
    signed_in = bool(tokens)
    allowed = signed_in and DIRECT_SCOPE in tokens.get("scopes", ())
    ready, reason = ensure_ready()
    expires_at = tokens.get("expires_at")
    try:
        reconnect = bool(_reconnect_required()) and not signed_in
    except Exception as exc:
        logger.error("Could not read the ChatGPT reconnect flag: %s", type(exc).__name__)
        reconnect = False
    return {
        "provider": PROVIDER_ID,
        "authorised": ready,
        "signed_in": signed_in,
        "account_saved": bool(record),
        "plan_usage_allowed": allowed,
        "email": record.get("email"),
        "fingerprint": fingerprint(record["client_id"]) if record else None,
        "transferred": bool(record.get("transferred")),
        "access_token_expires_at": expires_at,
        "access_token_expired": bool(
            signed_in and expires_at is not None and expires_at <= time.time()
        ),
        "reconnect_required": reconnect,
        "message": "" if ready else (reason or ""),
        "login": login_status().as_dict(),
    }


def access_token() -> str:
    """The bearer token for one request to the Responses API.

    Returns the saved token while more than a minute of it remains. Otherwise
    one refresh runs on the ``chatgpt-refresh`` thread however many callers
    need it, and every caller waits for that one with ``wait_for``. Safe from
    a greenlet and from a real thread.

    Returns:
        The access token. Use it for this request only; never store or log it.

    Raises:
        ChatGptOAuthError: With the trader's sentence when there is no usable
            sign-in or ChatGPT refused the renewal.
    """
    stored = _stored()
    tokens = (stored.record or {}).get("tokens")
    if not tokens:
        raise ChatGptOAuthError(UNREADABLE_SENTENCE if stored.unreadable else SIGN_IN_SENTENCE)
    if DIRECT_SCOPE not in tokens["scopes"]:
        raise ChatGptOAuthError(CONSENT_SENTENCE)
    if tokens["expires_at"] > time.time() + ACCESS_TOKEN_MARGIN_SECONDS:
        return tokens["access"]
    return _await(_shared_refresh(), REFRESH_WAIT_SECONDS, _RENEW_SLOW)


def _expiry_of(record: Mapping[str, Any]) -> float:
    if _number(record.get("expires_at")):
        return float(record["expires_at"])
    expires_in, saved_at = record.get("expires_in"), record.get("saved_at")
    if _number(expires_in) and isinstance(saved_at, str):
        try:
            saved = datetime.fromisoformat(saved_at.replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        if saved.tzinfo is not None:
            return saved.timestamp() + float(expires_in)
    return 0.0


def verify_and_store_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """Verify a ChatGPT credential record made on another computer and keep it.

    The record is the credential file OpenAI's self-hosted VM page describes,
    as the OpenAlgo sign-in tool writes it: ``client_id`` (the issued client
    id), ``id_token``, ``access_token``, ``refresh_token``, the granted
    ``scopes`` (a list, or ``scope`` as one space-separated string) and either
    ``expires_at`` (Unix seconds) or ``expires_in`` with ``saved_at`` (ISO 8601
    with a zone). ``issuer``, ``subject``, ``email``, ``token_type`` and
    ``ext_agent_host_id`` may be present.

    Checks, in order; any refusal raises and stores nothing:

    1. The shape above, ``client_id`` an issued id (never
       ``dynamic_agent_client``), ``token_type`` Bearer when present and
       ``issuer`` OpenAI's when present.
    2. The granted scopes include ``chatgpt.tokens.use.direct``.
    3. The ID token: signature against the issuer's published keys (RS256 or
       ES256), issuer, audience equal to the record's ``client_id``, and an
       ``iat`` within a refresh token's 30-day life. No nonce: the
       authorization happened on the other computer.
    4. The account comes from the verified ``sub`` only. A ``subject`` in the
       record that differs is refused, and so is any account other than the
       one this server already holds a sign-in for (with or without tokens).
    5. A record whose ID token has expired (one saved with the tool's
       ``--save`` and uploaded later) is renewed once before it is stored, and
       the renewed ID token must verify and name the same account.

    The record is stored as ``oauth:chatgpt_plan`` with this server's own host
    id and ``transferred: true``, so a later Disconnect reports
    ``revoked: false``. The work runs on the ``chatgpt-refresh`` thread and
    the caller waits with ``wait_for``, so this is safe from a request.
    Nothing from the record reaches a log, an exception message or the return.

    Args:
        record: The parsed credential file.

    Returns:
        ``{"email": str | None, "plan_usage_allowed": True}``.

    Raises:
        ChatGptOAuthError: With the trader's sentence; ``transient`` when the
            same record may be accepted later.
    """
    if not isinstance(record, Mapping):
        raise ChatGptOAuthError(_IMPORT_INVALID)
    client_id = record.get("client_id")
    scopes = record.get("scopes")
    if scopes is None:
        scopes = _split_scopes(record.get("scope"))
    token_type = record.get("token_type")
    issuer = record.get("issuer")
    subject = record.get("subject")
    refresh = record.get("refresh_token")
    if (
        not _valid_client_id(client_id)
        or not _text(record.get("id_token"))
        or not _text(record.get("access_token"))
        or not _text(refresh)
        or not isinstance(scopes, list)
        or not all(_text(scope, 256) for scope in scopes)
        or (
            token_type is not None
            and (not isinstance(token_type, str) or token_type.lower() != "bearer")
        )
        or (issuer is not None and issuer != _issuer)
        or (subject is not None and not _text(subject, 512))
    ):
        raise ChatGptOAuthError(_IMPORT_INVALID)
    if DIRECT_SCOPE not in scopes:
        raise ChatGptOAuthError(_IMPORT_NO_PLAN)
    payload = {
        "client_id": client_id,
        "id": record["id_token"],
        "access": record["access_token"],
        "refresh": refresh,
        "scopes": list(scopes),
        "expires_at": _expiry_of(record),
        "claimed_subject": subject,
    }
    return _await(_enqueue(_Job("import", payload)), IMPORT_WAIT_SECONDS, _IMPORT_SLOW)


def is_subscription_model(model_id: str | None) -> bool:
    """Whether a model id is billed against a ChatGPT plan rather than per token.

    Args:
        model_id: A model id, prefixed or bare.

    Returns:
        True when the call is billed to a plan.
    """
    name = (model_id or "").strip()
    if not name:
        return False
    if name.startswith(MODEL_PREFIX):
        return True
    try:
        from services.agent import catalog

        meta = catalog.get_model_meta(name)
    except Exception:
        logger.debug("Could not consult the model catalogue for %s", name)
        return False
    return meta is not None and meta.provider == PROVIDER_ID


def is_subscription_turn(*model_ids: str | None) -> bool:
    """Whether any of the names known for one turn's model is a plan model.

    Args:
        *model_ids: The resolved and the reported model ids.

    Returns:
        True when any of them is billed to a plan.
    """
    return any(is_subscription_model(model_id) for model_id in model_ids)


def billing_mode(model_id: str | None) -> str:
    """Which billing system a turn on this model lands in.

    Args:
        model_id: A model id.

    Returns:
        :data:`BILLING_SUBSCRIPTION` or :data:`BILLING_METERED`.
    """
    return BILLING_SUBSCRIPTION if is_subscription_model(model_id) else BILLING_METERED


def apply_billing(
    model_id: str | None,
    cost_usd: float | None,
    *,
    resolved_model_id: str | None = None,
) -> tuple[str, float | None]:
    """What a usage frame may claim about the price of a turn.

    A plan turn has no per-token price, so its cost is None whatever was
    computed; a metered turn passes through, a genuine 0.0 included.

    Args:
        model_id: The model id the provider reported.
        cost_usd: The computed cost, possibly None.
        resolved_model_id: The id resolved from the operator's row.

    Returns:
        ``(billing, cost_usd)``.
    """
    if is_subscription_turn(model_id, resolved_model_id):
        return BILLING_SUBSCRIPTION, None
    return BILLING_METERED, cost_usd


def direct_sign_in_refusal(remote_addr: str | None, headers: Mapping[str, str]) -> str | None:
    """Why a request may not start the direct sign-in, or None when it may.

    Only a loopback peer with no forwarding header may start it, because the
    browser has to reach this machine's 127.0.0.1 listener.

    Args:
        remote_addr: The socket peer address (``REMOTE_ADDR``).
        headers: The request headers, a case-insensitive mapping.

    Returns:
        :data:`LOOPBACK_ONLY_SENTENCE`, or None.
    """
    if any(headers.get(name) is not None for name in FORWARDING_HEADERS):
        return LOOPBACK_ONLY_SENTENCE
    try:
        address = ipaddress.ip_address((remote_addr or "").strip())
    except ValueError:
        return LOOPBACK_ONLY_SENTENCE
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return None if address.is_loopback else LOOPBACK_ONLY_SENTENCE


@dataclass(frozen=True, slots=True)
class LoginStatus:
    """The one sign-in this module runs at a time.

    Attributes:
        state: One of the ``LOGIN_*`` constants.
        flow_id: Identifies this sign-in; empty when idle.
        started_at: Unix time it started.
        expires_at: Unix time the listener stops waiting.
        message: The trader's sentence for a terminal state.
        authorization_url: OpenAI's page to open, while pending. It carries
            the state and nonce, so it is returned only by the start route and
            is absent from :meth:`as_dict` and the repr.
    """

    state: str = LOGIN_IDLE
    flow_id: str = ""
    started_at: float | None = None
    expires_at: float | None = None
    message: str = ""
    authorization_url: str = field(default="", repr=False)

    @property
    def pending(self) -> bool:
        """Whether the sign-in is still waiting or finishing.

        Returns:
            True while pending.
        """
        return self.state == LOGIN_PENDING

    def as_dict(self) -> dict[str, Any]:
        """The snapshot for a status poll, without the authorization URL.

        Returns:
            A dict of plain types.
        """
        return {
            "state": self.state,
            "flow_id": self.flow_id,
            "started_at": self.started_at,
            "expires_at": self.expires_at,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class SignOut:
    """What a disconnect did.

    Attributes:
        removed: Whether there was a sign-in (or a saved account) to remove.
        revoked: Whether ChatGPT confirmed OpenAlgo's access ended.
        transferred: Whether the sign-in was transferred from another computer.
        message: The trader's sentence.
    """

    removed: bool
    revoked: bool
    transferred: bool
    message: str

    def as_dict(self) -> dict[str, Any]:
        """Render for the HTTP layer.

        Returns:
            A dict of plain types.
        """
        return {
            "removed": self.removed,
            "revoked": self.revoked,
            "transferred": self.transferred,
            "message": self.message,
        }


class _Flow:
    """One sign-in in flight. Holds the state, nonce and verifier, so no repr."""

    __slots__ = (
        "flow_id",
        "state",
        "nonce",
        "verifier",
        "redirect_uri",
        "port",
        "client_id",
        "host_id",
        "previous",
        "deadline",
        "sock",
        "cancel",
        "consumed",
        "thread",
    )

    def __init__(self, **values: Any) -> None:
        for name in self.__slots__:
            setattr(self, name, values.get(name))
        self.cancel = Event()
        self.consumed = False

    def __repr__(self) -> str:
        return f"<chatgpt sign-in {self.flow_id}>"


_login = LoginStatus()
_flow: _Flow | None = None
_claim: object | None = None


def login_status() -> LoginStatus:
    """The current sign-in snapshot. Cheap and safe from a greenlet.

    Returns:
        The snapshot.
    """
    with _lock:
        return _login


def _set_login(**changes: Any) -> LoginStatus:
    global _login
    with _lock:
        _login = replace(_login, **changes)
        snapshot = _login
    events.sign_in_moved(events.CHATGPT)
    return snapshot


def _finish(flow: _Flow, state: str, message: str) -> bool:
    global _login
    with _lock:
        if _flow is not flow or _login.state != LOGIN_PENDING:
            return False
        _login = replace(_login, state=state, message=message, authorization_url="")
    events.sign_in_moved(events.CHATGPT)
    return True


def start_login(*, force: bool = False) -> LoginStatus:
    """Open the loopback listener and return OpenAI's authorization URL.

    No network work: it reads the saved record, binds ``127.0.0.1:1455`` (or a
    free port when that one is taken) and starts the ``chatgpt-sign-in``
    thread. A sign-in already pending is returned as it is unless ``force``.
    The route must refuse a request :func:`direct_sign_in_refusal` refuses.

    Args:
        force: Cancel a pending sign-in and start a new one.

    Returns:
        The snapshot, with ``authorization_url`` set.

    Raises:
        ChatGptOAuthError: When the sign-in could not start.
    """
    global _claim, _login
    with _lock:
        if _claim is not None:
            return _login
        running = _flow is not None and _login.state == LOGIN_PENDING
        if running and not force:
            return _login
        if not running:
            claim = _claim = object()
            _login = LoginStatus(state=LOGIN_PENDING, message=_PREPARING)

    if running:
        cancel_login()
        with _lock:
            if _claim is not None:
                return _login
            claim = _claim = object()
            _login = LoginStatus(state=LOGIN_PENDING, message=_PREPARING)

    try:
        return _open_flow()
    except ChatGptOAuthError as exc:
        _set_login(state=LOGIN_FAILED, message=str(exc), authorization_url="")
        raise
    except Exception as exc:
        logger.error("Sign in with ChatGPT could not start: %s", type(exc).__name__)
        _set_login(state=LOGIN_FAILED, message=_START_FAILED, authorization_url="")
        raise ChatGptOAuthError(_START_FAILED) from None
    finally:
        with _lock:
            if _claim is claim:
                _claim = None


def _bind_listener() -> tuple[Any, int]:
    sockets = _original_module("socket")
    for port in (CALLBACK_PORT, 0):
        sock = sockets.socket(sockets.AF_INET, sockets.SOCK_STREAM)
        try:
            # On Windows SO_REUSEADDR would let another program bind the same
            # port and take the callback, and SO_EXCLUSIVEADDRUSE stops that.
            # On POSIX SO_REUSEADDR only skips TIME_WAIT; two listeners still
            # cannot share the port.
            if hasattr(sockets, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(sockets.SOL_SOCKET, sockets.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(sockets.SOL_SOCKET, sockets.SO_REUSEADDR, 1)
            sock.bind((CALLBACK_HOST, port))
            sock.listen(4)
            sock.settimeout(_ACCEPT_SLICE_SECONDS)
            return sock, sock.getsockname()[1]
        except OSError:
            sock.close()
    raise ChatGptOAuthError(_LISTENER_FAILED)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _open_flow() -> LoginStatus:
    global _flow, _login
    record = _stored().record
    with _lock:
        retry = _retry_client_id
    client_id = (record or {}).get("client_id") or retry
    host_id = _host_id()
    tokens = (record or {}).get("tokens")

    sock, port = _bind_listener()
    try:
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        redirect_uri = f"http://{CALLBACK_HOST}:{port}{CALLBACK_PATH}"
        params = {"client_id": client_id or DYNAMIC_CLIENT_ID, "ext_agent_host_id": host_id}
        # OpenAI (developers.openai.com/siwc/token-sharing-open-source/sign-in,
        # read 4 Dec 2026): agent_name_hint only on first registration,
        # login_hint only when reauthorizing an account.
        if client_id is None:
            params["agent_name_hint"] = AGENT_NAME_HINT
        elif record is not None and record.get("email"):
            params["login_hint"] = record["email"]
        if tokens is not None and DIRECT_SCOPE not in tokens["scopes"]:
            params["prompt"] = "consent"
        params.update(
            {
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "scope": " ".join(SCOPES),
                "resource": _resource,
                "state": state,
                "nonce": nonce,
                "code_challenge_method": "S256",
                "code_challenge": _challenge(verifier),
            }
        )
        url = f"{_issuer}/api/accounts/authorize?{urlencode(params)}"
        flow = _Flow(
            flow_id=uuid.uuid4().hex,
            state=state,
            nonce=nonce,
            verifier=verifier,
            redirect_uri=redirect_uri,
            port=port,
            client_id=client_id,
            host_id=host_id,
            previous=_identity_of(record),
            deadline=time.monotonic() + LOGIN_LIFETIME_SECONDS,
            sock=sock,
        )
        flow.thread = Thread(target=_serve, args=(flow,), name="chatgpt-sign-in", daemon=True)
        now = time.time()
        with _lock:
            _flow = flow
            _login = LoginStatus(
                state=LOGIN_PENDING,
                flow_id=flow.flow_id,
                started_at=now,
                expires_at=now + LOGIN_LIFETIME_SECONDS,
                authorization_url=url,
            )
            snapshot = _login
        flow.thread.start()
        events.sign_in_moved(events.CHATGPT)
    except BaseException:
        sock.close()
        raise
    logger.info("Sign in with ChatGPT started; waiting on %s:%d", CALLBACK_HOST, port)
    return snapshot


def cancel_login() -> bool:
    """Stop a pending sign-in and close its listener.

    Returns:
        True when a pending sign-in was stopped.
    """
    global _login
    with _lock:
        flow = _flow
        if flow is None:
            return False
        pending = _login.state == LOGIN_PENDING
        flow.cancel.set()
        if pending:
            _login = replace(
                _login, state=LOGIN_CANCELLED, message=_CANCELLED, authorization_url=""
            )
    if flow.thread is not None:
        join(flow.thread, timeout=_CANCEL_JOIN_SECONDS)
    if pending:
        logger.info("Sign in with ChatGPT cancelled")
        events.sign_in_moved(events.CHATGPT)
    return pending


def forget(*, forget_account: bool = False) -> SignOut:
    """Disconnect: revoke the refresh token, then clear the tokens either way.

    The revocation endpoint comes from OpenAI's OpenID configuration and must
    share the issuer's origin; the refresh token is posted up to twice. The
    issued client id and account stay, so a later sign-in reuses the
    registration, unless ``forget_account`` removes them too; the next sign-in
    then registers anew with ``dynamic_agent_client`` and may be any account.
    A transferred sign-in is not revoked remotely, and says so.

    Args:
        forget_account: Also remove the saved registration and account.

    Returns:
        The :class:`SignOut`.

    Raises:
        ChatGptOAuthError: When the record could not be cleared.
    """
    global _login
    cancel_login()
    result = _await(_enqueue(_Job("forget", forget_account)), FORGET_WAIT_SECONDS, _SLOW_ANSWER)
    with _lock:
        if _login.state != LOGIN_PENDING:
            _login = LoginStatus()
    events.sign_in_moved(events.CHATGPT)
    return result


def _serve(flow: _Flow) -> None:
    params = None
    try:
        params = _await_callback(flow)
    except Exception as exc:
        logger.error("The ChatGPT sign-in listener failed: %s", type(exc).__name__)
    finally:
        try:
            flow.sock.close()
        except OSError:
            pass
    try:
        if params is not None:
            _complete(flow, params)
        elif not flow.cancel.is_set():
            if _finish(flow, LOGIN_EXPIRED, _EXPIRED):
                logger.info("Sign in with ChatGPT expired unanswered")
    finally:
        _store.release()
        _retire(flow)


def _retire(flow: _Flow) -> None:
    global _flow
    with _lock:
        if _flow is flow:
            _flow = None


def _await_callback(flow: _Flow) -> dict[str, str] | None:
    while not flow.cancel.is_set():
        if time.monotonic() >= flow.deadline:
            return None
        try:
            conn, _peer = flow.sock.accept()
        except TimeoutError:
            continue
        try:
            params = _handle(flow, conn)
        finally:
            conn.close()
        if params is not None:
            return params
    return None


def _read_head(conn: Any) -> bytes | None:
    data = b""
    deadline = time.monotonic() + _CALLBACK_READ_SECONDS
    while b"\r\n\r\n" not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or len(data) > _MAX_REQUEST_HEAD_BYTES:
            return None
        conn.settimeout(remaining)
        chunk = conn.recv(2048)
        if not chunk:
            return None
        data += chunk
    return data.split(b"\r\n\r\n", 1)[0]


def _parse_head(head: bytes) -> tuple[str, str, list[tuple[str, str]]] | None:
    try:
        text = head.decode("ascii")
    except UnicodeDecodeError:
        return None
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        return None
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name or name != name.strip():
            return None
        headers.append((name.lower(), value.strip()))
    return parts[0], parts[1], headers


def _reply(conn: Any, status: int, text: str) -> None:
    reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed"}[status]
    page = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        "<title>OpenAlgo</title></head><body><p>"
        f"{escape(text)}</p></body></html>"
    ).encode()
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(page)}\r\n"
        "Cache-Control: no-store\r\n"
        "Referrer-Policy: no-referrer\r\n"
        "X-Content-Type-Options: nosniff\r\n"
        "Content-Security-Policy: default-src 'none'\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    try:
        conn.sendall(head + page)
    except OSError:
        logger.debug("The browser left before the ChatGPT sign-in page was sent")


def _handle(flow: _Flow, conn: Any) -> dict[str, str] | None:
    """Answer one request on the listener; the callback's parameters if it is the one."""
    try:
        head = _read_head(conn)
    except OSError:
        return None
    request = _parse_head(head) if head is not None else None
    if request is None:
        _reply(conn, 400, _PAGE_INVALID)
        return None
    method, target, headers = request
    if method != "GET":
        _reply(conn, 405, _PAGE_INVALID)
        return None
    hosts = [value for name, value in headers if name == "host"]
    if len(hosts) != 1 or hosts[0].lower() != f"{CALLBACK_HOST}:{flow.port}":
        _reply(conn, 400, _PAGE_INVALID)
        return None
    parts = urlsplit(target)
    if not target.startswith("/") or parts.path != CALLBACK_PATH:
        _reply(conn, 404, _PAGE_INVALID)
        return None
    try:
        pairs = parse_qsl(
            parts.query, keep_blank_values=True, strict_parsing=True, max_num_fields=32
        )
    except ValueError:
        pairs = []
    names = [name for name, _value in pairs]
    params = dict(pairs)
    given = params.get("state", "")
    if (
        not pairs
        or len(names) != len(set(names))
        or not hmac.compare_digest(given.encode("utf-8"), flow.state.encode("utf-8"))
    ):
        _reply(conn, 400, _PAGE_INVALID)
        return None
    with _lock:
        accepted = (
            not flow.consumed
            and _flow is flow
            and _login.state == LOGIN_PENDING
            and not flow.cancel.is_set()
        )
        if accepted:
            flow.consumed = True
    if not accepted:
        _reply(conn, 400, _PAGE_INVALID)
        return None
    _reply(conn, 200, _PAGE_DENIED if "error" in params else _PAGE_FINISHING)
    return params


def _complete(flow: _Flow, params: dict[str, str]) -> None:
    global _retry_client_id
    client: httpx.Client | None = None
    try:
        issued = params.get("client_id")
        if flow.client_id is None and _valid_client_id(issued):
            with _lock:
                _retry_client_id = issued
        if "error" in params:
            raise ChatGptOAuthError(_NOT_APPROVED)
        if flow.client_id is not None:
            if issued is not None and issued != flow.client_id:
                if flow.previous is None:
                    with _lock:
                        _retry_client_id = None
                raise ChatGptOAuthError(_REGISTRATION_MISMATCH)
            client_id = flow.client_id
        elif _valid_client_id(issued):
            client_id = issued
        else:
            raise ChatGptOAuthError(_REGISTRATION_INCOMPLETE)
        code = params.get("code")
        if not _text(code, _MAX_CODE_CHARS):
            raise ChatGptOAuthError(_INCOMPLETE)

        client = _new_client()
        keys = _identity_keys(client)
        status, body = _request(
            client,
            "POST",
            _token_url(),
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": flow.verifier,
                "redirect_uri": flow.redirect_uri,
                "resource": _resource,
            },
        )
        if status != 200:
            raise ChatGptOAuthError(_EXCHANGE_FAILED)
        tokens = _token_set(
            body, require_id=True, fallback_scopes=_split_scopes(params.get("scope"))
        )
        identity = _verify_id_token(keys, tokens["id"], client_id, nonce=flow.nonce)
        if flow.previous is not None and identity.subject != flow.previous[1]:
            raise ChatGptOAuthError(_DIFFERENT_ACCOUNT)

        job = _enqueue(_Job("commit", (flow, client_id, identity, tokens)))
        if not job.done.wait(COMMIT_WAIT_SECONDS):
            flow.cancel.set()
            raise ChatGptOAuthError(_SLOW_ANSWER)
        if job.error is not None:
            raise ChatGptOAuthError(job.error)
        with _lock:
            _retry_client_id = None
        if job.result:
            _finish(flow, LOGIN_AUTHORISED, "")
            logger.info("Sign in with ChatGPT finished; plan usage allowed")
        else:
            _finish(flow, LOGIN_FAILED, CONSENT_SENTENCE)
            logger.info("Sign in with ChatGPT finished without plan usage")
    except ChatGptOAuthError as exc:
        _finish(flow, LOGIN_FAILED, str(exc))
        logger.warning("Sign in with ChatGPT did not finish: %s", exc)
    except Exception as exc:
        logger.error("Sign in with ChatGPT failed: %s", type(exc).__name__)
        _finish(flow, LOGIN_FAILED, _UNEXPECTED)
    finally:
        if client is not None:
            client.close()


def _reset_for_tests() -> None:
    """Forget every in-memory copy, so a test starts from its own store."""
    global _cache, _cache_generation, _login, _flow, _claim, _retry_client_id, _refresh_job
    with _lock:
        flow = _flow
    if flow is not None:
        flow.cancel.set()
        if flow.thread is not None:
            join(flow.thread, timeout=_CANCEL_JOIN_SECONDS)
    with _lock:
        _cache = _UNLOADED
        _cache_generation += 1
        _login = LoginStatus()
        _flow = None
        _claim = None
        _retry_client_id = None
        _refresh_job = None
        _spent.clear()
