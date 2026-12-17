"""OAuth sign-in for custom MCP connectors.

A custom connector the trader saved without a header that signs in (such as
``Authorization`` or ``X-Api-Key``) may sign in to its server: OpenAlgo finds the server's authorization server
(:mod:`~services.agent.mcp.oauth_discovery`), registers itself there (RFC
7591), sends the browser to sign in with PKCE S256, a ``state`` and the RFC
8707 ``resource``, and takes the code back on
``/agent/mcp/oauth/callback``. The tokens are kept sealed
(:mod:`~services.agent.mcp.oauth_store`) and sent as ``Authorization: Bearer``
on every request to that connector, renewed shortly before they expire and
once when the server refuses one.

The app OpenAlgo signs in as is one it registers, the trader's own OAuth
client, or OpenAlgo's published client ID metadata document
(``draft-ietf-oauth-client-id-metadata-document``), served at
:data:`CLIENT_DOCUMENT_PATH` when OpenAlgo is at a public https address.
Auto-connect needs no sign-in at all: OpenAlgo gets its own access with a
client ID and secret the trader created at the service (RFC 6749 section
4.4), and gets it again the same way when it expires.

Security invariants
-------------------

* A connector that never answers 401 is never asked anything new: no
  discovery, no registration, no header, nothing stored.
* A connector with a header of its own that signs in never signs in here,
  and a bearer token never replaces a header the trader saved.
* A sign-in belongs to the browser session that started it. Its callback is
  accepted once, only from that session, only with the flow's ``state``
  (compared in constant time), single-valued parameters and, when present, the
  issuer's own ``iss``.
* A refresh token already sent is never sent again: the mark is saved before
  the request leaves, and cleared only when the server provably did not spend
  it. A server that rotates refresh tokens revokes the whole grant when it
  sees one twice.
* Tokens, codes, verifiers and client secrets are never logged and never
  returned to the browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit

from services.agent.mcp import oauth_discovery, oauth_http, oauth_store
from services.agent.mcp.oauth_discovery import AuthMetadata
from services.agent.mcp.oauth_http import NoAnswer, NotSent
from services.agent.mcp.oauth_store import (
    CLIENT_CREDENTIALS,
    NEEDS_SIGN_IN,
    SIGNED_IN,
    Record,
    StoreUnavailable,
    Tokens,
)
from utils import real_threading
from utils.keyed_locks import KeyedLocks, LockBusy
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "CALLBACK_PATH",
    "CHECK_PATH",
    "CLIENT_DOCUMENT_PATH",
    "ClientAccess",
    "STATE_EXPIRED",
    "STATE_NEEDS_SIGN_IN",
    "STATE_NONE",
    "STATE_SIGNED_IN",
    "RenewUnavailable",
    "SignInError",
    "SignInNeeded",
    "OwnClient",
    "Pending",
    "Returned",
    "SignInState",
    "access_token",
    "auth_state",
    "callback",
    "callback_origin",
    "cancel",
    "client_document",
    "client_document_url",
    "confirm",
    "discover",
    "fetch_client_access",
    "forget",
    "needs_sign_in_after",
    "on_hub",
    "own_client",
    "pending",
    "reconnect_client",
    "renewed_token_refused",
    "replace_client",
    "require_sign_in",
    "reset",
    "reuses_client_document",
    "save_client_access",
    "sign_in_phase",
    "sign_out",
    "start",
    "status",
    "token_refused",
]

CALLBACK_PATH = "/agent/mcp/oauth/callback"
#: Where the browser is sent from the callback, with nothing in its address
#: but the sign-in's id, to confirm before the code is spent.
CHECK_PATH = "/agent/mcp/oauth/check"
#: OpenAlgo's client ID metadata document; its full address is the client ID.
CLIENT_DOCUMENT_PATH = "/agent/mcp/oauth/client.json"

#: The connector's sign-in as the settings page shows it.
STATE_NONE = "none"
STATE_NEEDS_SIGN_IN = "needs_sign_in"
#: The connector had a sign-in that stopped working: Reconnect.
STATE_EXPIRED = "expired"
STATE_SIGNED_IN = "signed_in"

WAITING = "waiting"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"

REFRESHED = "refreshed"
REJECTED = "rejected"
ENDED = "expired"
UNREACHABLE = "unreachable"

FLOW_LIFETIME_S = 300.0

#: How long a finished sign-in's outcome is kept for the page that polls it.
FINISHED_KEPT_S = 300.0
REFRESH_MARGIN_S = 120.0
REFUSED_RENEW_S = 60.0
LOCK_WAIT_S = 15.0
FLIGHT_WAIT_S = 30.0
HUB_CALL_TIMEOUT_S = 60.0
MAX_CODE_CHARS = 4096
MAX_CHALLENGE_CHARS = 4096
CLIENT_NAME = "OpenAlgo"

_TOKEN_CHARS = re.compile(r"[\x21-\x7e]{1,16384}")
_ERROR_CODE = re.compile(r"[a-z_]{1,64}")
_CLIENT_ID_CHARS = re.compile(r"[\x21-\x7e]{1,1024}")
_BASIC = "client_secret_basic"
_POST = "client_secret_post"
_NONE = "none"

NOT_OAUTH = "This server does not offer an OAuth sign-in. Add its token as a header instead."
NO_REGISTRATION = (
    "This server only signs in apps registered with it in advance. Use your own OAuth client, "
    "created at the service, or add its token as a header instead."
)
NO_REGISTRATION_CIMD = (
    "This server signs in apps by a published client ID. Choose OpenAlgo's client (CIMD), which "
    "needs OpenAlgo at a public https address, or your own OAuth client."
)
NO_CLIENT_DOCUMENT = (
    "This server does not sign in apps by a published client ID. Choose automatic registration "
    "or your own OAuth client."
)
NOT_BROWSER = (
    "This server does not offer a browser sign-in. Choose Auto-connect with a client ID and "
    "secret you created at the service."
)
NOT_OAUTH_AUTO = (
    "This server did not say where OpenAlgo gets access with a client ID and secret. Add its "
    "token as a header instead."
)
NEEDS_SECRET = "Enter the client ID and the client secret you created at the service."
NO_SAVED_CLIENT = (
    "Set up Auto-connect again with the client ID and secret you created at the service."
)
UNREACHABLE_START = "Could not reach the sign-in server. Try again."
SIGN_IN_CHANGED = (
    "The sign-in was changed while this reconnect waited for the server, so the change was "
    "kept. Reconnect again if you still need to."
)
FLOW_GONE = "This sign-in is no longer available in this browser. Start again."
INVALID_CALLBACK = "Invalid sign-in callback. Return to OpenAlgo and try again."
INVALID_OR_EXPIRED = "Invalid or expired sign-in. Return to OpenAlgo and try again."
NOT_COMPLETED = "OpenAlgo could not complete this sign-in. Start again."
SIGNED_IN_PAGE = "Connected. You can close this tab."

_STEP_DISCOVERY = "discovery"
_STEP_REGISTRATION = "registration"
_STEP_CALLBACK = "the authorize callback"
_STEP_TOKEN = "the token exchange"
_STEP_TOKEN_CHECK = "the token check"
_STEP_SAVE = "saving the sign-in"


class SignInError(Exception):
    """A sign-in step that was refused. ``str(exc)`` is a sentence for the trader.

    Attributes:
        status: The HTTP status a route answers with.
        step: The sign-in step the server refused, for the log; None when
            no server was at fault.
        detail: What the log says about it. Never a secret or the server's words.
    """

    def __init__(
        self, message: str, status: int = 409, *, step: str | None = None, detail: str = ""
    ) -> None:
        super().__init__(message)
        self.status = status
        self.step = step
        self.detail = detail


class SignInNeeded(Exception):
    """The connector's sign-in has ended, or it was never completed.

    Attributes:
        expired: A sign-in OpenAlgo held stopped working, so the trader
            reconnects rather than signs in for the first time.
    """

    def __init__(self, *, expired: bool = False) -> None:
        super().__init__("sign-in needed")
        self.expired = expired


class RenewUnavailable(Exception):
    """The token has expired and its authorization server did not renew it now."""


@dataclass(frozen=True)
class _Client:
    id: str
    method: str = _NONE
    secret: str | None = field(default=None, repr=False)
    registered: bool = False
    own: bool = False
    metadata_document: bool = False


@dataclass(frozen=True)
class OwnClient:
    """An OAuth client the trader created at the service. The secret is never returned.

    Attributes:
        id: Its client ID.
        secret: Its client secret, or None for a public client.
    """

    id: str
    secret: str | None = field(default=None, repr=False)


def own_client(raw: Any) -> OwnClient | None:
    """``{id, secret?}`` from a request as an :class:`OwnClient`; None when absent.

    Raises:
        SignInError: The ID or secret is not plain printable text (400).
    """
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SignInError("Enter your OAuth client's ID, and its secret if it has one.", 400)
    client_id = raw.get("id")
    secret = raw.get("secret") or None
    if not isinstance(client_id, str) or not _CLIENT_ID_CHARS.fullmatch(client_id.strip()):
        raise SignInError("Enter your OAuth client's ID as the service shows it.", 400)
    if secret is not None and (not isinstance(secret, str) or not _TOKEN_CHARS.fullmatch(secret)):
        raise SignInError("The client secret must be the text the service shows.", 400)
    return OwnClient(id=client_id.strip(), secret=secret)


def _own(client: OwnClient, meta: AuthMetadata) -> _Client:
    return _Client(
        id=client.id,
        method=_token_auth_method(meta.token_endpoint_auth_methods, client.secret),
        secret=client.secret,
        own=True,
    )


@dataclass(frozen=True)
class _SavedClient:
    """The trader's own client saved for a connector, and the service it was created at."""

    client: OwnClient
    issuer: str | None


def _saved_own_client(key: str, url: str) -> _SavedClient | None:
    """The trader's own client saved for this connector, which a new sign-in uses again."""
    try:
        record = oauth_store.load(key, url)
    except StoreUnavailable:
        return None
    if record is None or not record.own_client or not record.client_id:
        return None
    return _SavedClient(OwnClient(id=record.client_id, secret=record.client_secret), record.issuer)


def _host_of(url: str | None) -> str:
    try:
        return urlsplit(url or "").hostname or ""
    except ValueError:
        return ""


def _same_issuer(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and str(a).rstrip("/") == str(b).rstrip("/")


def _refuse_moved_client(
    saved: _SavedClient, meta: AuthMetadata, *, then: str = "sign in again"
) -> None:
    """Security invariant: a saved client's secret goes only to the service it was created at."""
    if _same_issuer(saved.issuer, meta.issuer):
        return
    now = _host_of(meta.issuer)
    if saved.issuer:
        raise SignInError(
            f"Your OAuth client was created at {_host_of(saved.issuer)}, but this connector now "
            f"signs in at {now}. Enter your OAuth client for {now} on its Configuration tab, then "
            f"{then}."
        )
    raise SignInError(
        f"This connector signs in at {now}. Enter your OAuth client again on its Configuration "
        f"tab, then {then}."
    )


@dataclass
class _Flow:
    key: str
    url: str
    owner: str = field(repr=False)
    flow_id: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    redirect_uri: str
    client: _Client
    meta: AuthMetadata
    expires_at: float
    authorization_url: str | None = field(default=None, repr=False)
    phase: str = WAITING
    message: str | None = None
    consumed: bool = False
    title: str = ""
    returned: Mapping[str, Sequence[str]] | None = field(default=None, repr=False)
    finished_at: float | None = None

    def status(self) -> dict[str, Any]:
        return {
            "flow_id": self.flow_id,
            "state": self.phase,
            "authorization_url": self.authorization_url if self.phase == WAITING else None,
            "expires_at": datetime.fromtimestamp(self.expires_at, UTC).isoformat(),
            "message": self.message,
        }


@dataclass
class _Starting:
    owner: str = field(repr=False)
    url: str
    cancelled: bool = False


@dataclass
class _Flight:
    done: Any = field(default_factory=real_threading.Event)
    result: tuple[str | None, str | None] = (None, None)


@dataclass(frozen=True)
class _Renewal:
    """A renewal a refusal forced: a digest of the access token it issued, and when."""

    issued: str
    at: float


_lock = real_threading.Lock()
_flows: dict[str, _Flow] = {}
_starting: dict[str, _Starting] = {}
_flights: dict[tuple[str, Record], _Flight] = {}
_renewed_after_refusal: dict[str, _Renewal] = {}
_write_locks = KeyedLocks(name="mcp-oauth")


def _now() -> float:
    return time.time()


def _same(actual: str | None, expected: str | None) -> bool:
    if not actual or not expected:
        return False
    return hmac.compare_digest(actual.encode("utf-8"), expected.encode("utf-8"))


def reset() -> None:
    """Forget every flow in memory. For tests."""
    with _lock:
        _flows.clear()
        _starting.clear()
        _flights.clear()
        _renewed_after_refusal.clear()


def _qualifying_origin(value: str | None) -> str | None:
    """``value`` when it is an origin a sign-in may return to: https, or http to this computer."""
    if not value:
        return None
    origin = oauth_discovery.origin_of(value)
    if origin is None or value.rstrip("/").lower() != origin.lower():
        return None
    return origin if oauth_discovery.is_allowed_auth_url(origin) else None


def callback_origin(browser_origin: str | None, configured: str | None) -> str | None:
    """The origin a sign-in returns to.

    Security invariant: the browser's own origin wins only when it is the
    configured one or none is configured; a ``Host`` nobody vouched for never
    names it.

    Args:
        browser_origin: The ``Origin`` the browser sent with its request, when
            it names the host the request reached.
        configured: ``HOST_SERVER``.

    Returns:
        ``scheme://host[:port]``, or None when there is no usable origin.
    """
    known = _qualifying_origin(configured)
    proven = _qualifying_origin(browser_origin)
    if proven is not None and (known is None or proven == known):
        return proven
    return known


def _token_auth_method(methods: tuple[str, ...] | None, secret: str | None) -> str:
    """RFC 8414 section 2: an absent list means ``client_secret_basic``."""
    if not secret:
        return _NONE
    if methods is None or _BASIC in methods or _POST not in methods:
        return _BASIC
    return _POST


def _registration_auth_method(methods: tuple[str, ...] | None) -> str:
    """RFC 7591 section 2: a server whose list leaves out ``none`` cannot sign in a public client.

    The secret is asked for in the form wherever the server takes it there,
    as the MCP Python SDK's own client does.
    """
    if methods is None or _NONE in methods:
        return _NONE
    return _POST if _POST in methods else _BASIC


def _post_token(
    url: str, fields: Mapping[str, str], client: _Client, connector_url: str
) -> oauth_http.Answer:
    """POST to a token, revocation or other client-authenticated endpoint.

    ``client_id`` is in the form under every method: servers built on the MCP
    Python SDK (``mcp.server.auth`` 1.x) read it only from there, and RFC 6749
    section 3.2.1 lets a client authenticated by Basic send it too.
    """
    form = {**fields, "client_id": client.id}
    authorization = None
    if client.method == _BASIC and client.secret:
        # RFC 6749 section 2.3.1: the id and secret are form-encoded before Basic encoding.
        pair = f"{quote_plus(client.id, safe='*')}:{quote_plus(client.secret, safe='*')}"
        authorization = "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")
    elif client.method == _POST and client.secret:
        form["client_secret"] = client.secret
    return oauth_http.post_form(url, form, connector_url=connector_url, authorization=authorization)


def _record_client(record: Record) -> _Client | None:
    if not record.client_id:
        return None
    if not record.token_auth:
        return _Client(id=record.client_id)
    if record.client_secret:
        return _Client(id=record.client_id, method=record.token_auth, secret=record.client_secret)
    return None


def _resource(issuer: str | None, resource: str) -> dict[str, str]:
    """RFC 8707 audience binding, left out where the authorization server refuses it."""
    return {} if oauth_discovery.is_microsoft_identity_issuer(issuer) else {"resource": resource}


def _tokens_from(
    body: Mapping[str, Any], previous: Tokens | None = None, *, requested: str | None = None
) -> Tokens | None:
    """The tokens in a token reply, or None when it holds no usable access token.

    A reply without ``scope`` granted the scope ``requested``, or on a refresh
    the scope held before (RFC 6749 sections 5.1 and 6).
    """
    access = body.get("access_token")
    if not isinstance(access, str) or not _TOKEN_CHARS.fullmatch(access):
        return None
    refresh = body.get("refresh_token")
    if not isinstance(refresh, str) or not _TOKEN_CHARS.fullmatch(refresh):
        refresh = previous.refresh if previous else None
    expires_in = body.get("expires_in")
    expires_at = None
    if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0:
        expires_at = _now() + float(expires_in)
    scope = body.get("scope")
    if not isinstance(scope, str) or len(scope) > 4096:
        scope = requested if requested is not None else (previous.scope if previous else None)
    return Tokens(access=access, refresh=refresh, expires_at=expires_at, scope=scope)


def _revoke(
    endpoint: str | None, token: str | None, client: _Client | None, connector_url: str
) -> None:
    """RFC 7009, best effort: a sign-in that is being forgotten is forgotten whatever the answer."""
    if not endpoint or not token or client is None:
        return
    try:
        _post_token(endpoint, {"token": token}, client, connector_url)
    except (NotSent, NoAnswer):
        logger.info("An MCP sign-in token could not be revoked; it was forgotten here")


def _error_code(value: Any) -> str:
    """An OAuth ``error`` code, or "" when it is not a plain code that is safe to repeat."""
    return value if isinstance(value, str) and _ERROR_CODE.fullmatch(value) else ""


_STATUS_HINTS = {
    400: "the request was not valid",
    401: "OpenAlgo's client was not accepted",
    403: "it was forbidden",
    404: "the token endpoint was not found",
    429: "too many requests",
}


def _refusal_said(answer: oauth_http.Answer) -> str:
    """The refusal for the trader: its status, and its OAuth code or else what the status means."""
    code = _error_code(answer.body.get("error"))
    hint = (
        code
        or _STATUS_HINTS.get(answer.status)
        or ("a server error" if answer.status >= 500 else "")
    )
    return f"HTTP {answer.status}, {hint}" if hint else f"HTTP {answer.status}"


def _answer_detail(answer: oauth_http.Answer) -> str:
    code = _error_code(answer.body.get("error"))
    return f"HTTP {answer.status}, error {code}" if code else f"HTTP {answer.status}"


def _log_failure(key: str, step: str, detail: str = "") -> None:
    logger.info("MCP sign-in for %s failed at %s%s", key, step, f": {detail}" if detail else "")


@contextmanager
def _failures_logged(name: str) -> Iterator[None]:
    """Log the step of a :class:`SignInError` a server caused, as it leaves."""
    try:
        yield
    except SignInError as exc:
        if exc.step is not None:
            _log_failure(name, exc.step, exc.detail)
        raise


def _registration_refusal(answer: oauth_http.Answer) -> str:
    description = answer.body.get("error_description")
    reason = " ".join(description.split())[:300] if isinstance(description, str) else ""
    retry_after = (answer.headers.get("retry-after") or "").strip()[:40]
    wait = ""
    if retry_after:
        shown = f"{retry_after} seconds" if retry_after.isdigit() else retry_after
        wait = f" It asked to wait: Retry-After {shown}."
    if not reason and not wait:
        return "This server would not register OpenAlgo for sign-in. Try again later."
    said = f": {reason}" if reason else "."
    return (
        f"This server would not register OpenAlgo for sign-in (HTTP {answer.status}){said}{wait} "
        "Try again later."
    )


def _register(meta: AuthMetadata, redirect_uri: str) -> _Client:
    """A fresh client for each sign-in: authorization servers prune idle clients."""
    if not meta.registration_endpoint:
        raise SignInError(
            NO_REGISTRATION_CIMD if meta.client_id_metadata_document else NO_REGISTRATION,
            step=_STEP_REGISTRATION,
            detail="no registration endpoint",
        )
    asked = _registration_auth_method(meta.token_endpoint_auth_methods)
    try:
        answer = oauth_http.post_json(
            meta.registration_endpoint,
            {
                "client_name": CLIENT_NAME,
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": asked,
            },
            connector_url=meta.resource,
        )
    except (NotSent, NoAnswer) as exc:
        raise SignInError(
            UNREACHABLE_START, 502, step=_STEP_REGISTRATION, detail=type(exc).__name__
        ) from None
    client_id = answer.body.get("client_id")
    if not answer.ok or not isinstance(client_id, str) or not _CLIENT_ID_CHARS.fullmatch(client_id):
        detail = _answer_detail(answer) if not answer.ok else "no usable client_id"
        raise SignInError(_registration_refusal(answer), step=_STEP_REGISTRATION, detail=detail)
    secret = answer.body.get("client_secret")
    if not isinstance(secret, str) or not _TOKEN_CHARS.fullmatch(secret):
        return _Client(id=client_id)
    return _Client(
        id=client_id,
        method=_issued_auth_method(answer.body.get("token_endpoint_auth_method"), asked, meta),
        secret=secret,
        registered=True,
    )


def _issued_auth_method(issued: Any, asked: str, meta: AuthMetadata) -> str:
    """How a registered client with a secret proves it: as the server said, else as OpenAlgo asked.

    RFC 7591 section 3.2.1: a registration answer holds the metadata the
    server registered, and one that leaves a field out registered it as asked.
    """
    for method in (issued, asked):
        if method in (_BASIC, _POST):
            return str(method)
    return _token_auth_method(meta.token_endpoint_auth_methods, "issued")


def _challenge(url: str) -> str | None:
    """The ``WWW-Authenticate`` of a 401 to an ``initialize`` sent with no credentials."""
    try:
        answer = oauth_http.post_json(
            url,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "openalgo-agent", "version": "1"},
                },
            },
            connector_url=url,
            accept="application/json, text/event-stream",
        )
    except (NotSent, NoAnswer):
        return None
    if answer.status != 401:
        return None
    return (answer.headers.get("www-authenticate") or "")[:MAX_CHALLENGE_CHARS] or None


def _with_query(endpoint: str, params: Sequence[tuple[str, str]]) -> str:
    parts = urlsplit(endpoint)
    names = {name for name, _ in params}
    kept = [(n, v) for n, v in parse_qsl(parts.query, keep_blank_values=True) if n not in names]
    return urlunsplit(parts._replace(query=urlencode([*kept, *params]), fragment=""))


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _expire_locked(now: float) -> None:
    for flow in _flows.values():
        if flow.phase == WAITING and not flow.consumed and now >= flow.expires_at:
            _finish_locked(flow, EXPIRED, "Sign-in expired. Start again.")
    done = [
        key
        for key, flow in _flows.items()
        if flow.finished_at is not None and now >= flow.finished_at + FINISHED_KEPT_S
    ]
    for key in done:
        del _flows[key]


def _finish_locked(flow: _Flow, phase: str, message: str | None = None) -> None:
    if flow.phase != WAITING:
        return
    flow.phase = phase
    flow.authorization_url = None
    flow.message = message
    flow.returned = None
    flow.verifier = ""
    flow.finished_at = _now()


def start(
    key: str,
    url: str,
    *,
    owner: str,
    origin: str,
    client: OwnClient | None = None,
    title: str = "",
    client_document: str | None = None,
) -> dict[str, Any]:
    """Start signing connector ``key`` in, for the browser session ``owner``.

    Args:
        key: The connector key.
        url: Its saved address.
        owner: The browser session's sign-in owner token.
        origin: Where the browser comes back, from :func:`callback_origin`.
        client: The trader's own OAuth client. Without one or
            ``client_document``, the own client saved for this connector is
            used again, else OpenAlgo registers.
        title: The connector's name, for the page that confirms the sign-in.
        client_document: OpenAlgo's client ID metadata document address
            (:func:`client_document_url`), to sign in as that client. Its
            redirect address must be ``origin``'s callback.

    Returns:
        The flow's status: ``{flow_id, state, authorization_url, expires_at, message}``.

    Raises:
        SignInError: The server cannot be signed in to, or a sign-in is
            already running elsewhere.
    """
    with _lock:
        _expire_locked(_now())
        current = _flows.get(key)
        if current is not None and current.phase == WAITING:
            if not _same(current.owner, owner):
                raise SignInError("A sign-in is already in progress in another browser.")
            if current.url == url:
                return current.status()
        if key in _starting:
            raise SignInError("A sign-in is still starting. Try again shortly.")
        starting = _Starting(owner=owner, url=url)
        _starting[key] = starting
        if current is not None:
            _finish_locked(current, CANCELLED, "Sign-in cancelled.")
    saved = None if client is not None or client_document else _saved_own_client(key, url)
    try:
        with _failures_logged(key):
            return _begin(key, url, starting, origin, client, saved, client_document, title or key)
    finally:
        with _lock:
            if _starting.get(key) is starting:
                del _starting[key]


def _client_for(
    meta: AuthMetadata, own: OwnClient | None, client_document: str | None, redirect_uri: str
) -> _Client:
    if own is not None:
        return _own(own, meta)
    if client_document:
        if not meta.client_id_metadata_document:
            raise SignInError(
                NO_CLIENT_DOCUMENT, step=_STEP_REGISTRATION, detail="no client ID metadata document"
            )
        return _Client(id=client_document, metadata_document=True)
    return _register(meta, redirect_uri)


def _begin(
    key: str,
    url: str,
    starting: _Starting,
    origin: str,
    given: OwnClient | None,
    saved: _SavedClient | None,
    client_document: str | None,
    title: str,
) -> dict[str, Any]:
    meta = oauth_discovery.discover(url, _challenge(url))
    if meta is None:
        raise SignInError(NOT_OAUTH, step=_STEP_DISCOVERY)
    if not meta.browser:
        raise SignInError(NOT_BROWSER, step=_STEP_DISCOVERY, detail="no browser sign-in")
    if saved is not None:
        _refuse_moved_client(saved, meta)
    own = given if given is not None else (saved.client if saved is not None else None)
    redirect_uri = f"{origin}{CALLBACK_PATH}"
    client = _client_for(meta, own, client_document, redirect_uri)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(32)
    params = [
        ("response_type", "code"),
        ("client_id", client.id),
        ("redirect_uri", redirect_uri),
        ("state", state),
        ("code_challenge", _pkce_challenge(verifier)),
        ("code_challenge_method", "S256"),
        *_resource(meta.issuer, meta.resource).items(),
        *([("scope", " ".join(meta.scopes))] if meta.scopes else []),
    ]
    flow = _Flow(
        key=key,
        url=url,
        owner=starting.owner,
        flow_id=secrets.token_urlsafe(16),
        state=state,
        verifier=verifier,
        redirect_uri=redirect_uri,
        client=client,
        meta=meta,
        expires_at=_now() + FLOW_LIFETIME_S,
        authorization_url=_with_query(meta.authorization_endpoint, params),
        title=title,
    )
    with _lock:
        if starting.cancelled:
            raise SignInError("Sign-in cancelled because the connector changed.")
        _flows[key] = flow
        status = flow.status()
    logger.info("MCP sign-in for %s started (%s)", key, meta.source)
    return status


def _owned_flow_locked(key: str, flow_id: str, owner: str) -> _Flow:
    _expire_locked(_now())
    flow = _flows.get(key)
    if flow is None or not _same(flow.owner, owner) or not _same(flow.flow_id, flow_id):
        raise SignInError(FLOW_GONE, 404)
    return flow


def status(key: str, flow_id: str, owner: str) -> dict[str, Any]:
    """A flow's status, for the session that started it.

    Raises:
        SignInError: No such flow for this session (404).
    """
    with _lock:
        return _owned_flow_locked(key, flow_id, owner).status()


def sign_in_phase(key: str, flow_id: str) -> str | None:
    """Where sign-in ``flow_id`` of connector ``key`` stands, whoever started it; None once gone."""
    with _lock:
        _expire_locked(_now())
        flow = _flows.get(key)
        return flow.phase if flow is not None and _same(flow.flow_id, flow_id) else None


def cancel(key: str, flow_id: str, owner: str) -> dict[str, Any]:
    """Cancel a flow this session started.

    Raises:
        SignInError: No such flow for this session (404).
    """
    with _lock:
        flow = _owned_flow_locked(key, flow_id, owner)
        _finish_locked(flow, CANCELLED, "Sign-in cancelled.")
        return flow.status()


def _cancel_key_locked(key: str) -> None:
    pending = _starting.get(key)
    if pending is not None:
        pending.cancelled = True
    flow = _flows.get(key)
    if flow is not None:
        _finish_locked(flow, CANCELLED, "Sign-in cancelled.")
    _renewed_after_refusal.pop(key, None)


def forget(key: str) -> None:
    """Cancel connector ``key``'s sign-in in flight, for a connector edited or deleted.

    The caller deletes the rows. Taking the write lock first means a sign-in
    completing now either saved before this or is discarded after it.

    Raises:
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    with _write_locks.hold(key, timeout=LOCK_WAIT_S), _lock:
        _cancel_key_locked(key)
        _flows.pop(key, None)


def _single(args: Mapping[str, Sequence[str]], name: str) -> str | None:
    values = args.get(name)
    return values[0] if values else None


def _valid_callback(flow: _Flow, args: Mapping[str, Sequence[str]]) -> bool:
    if any(len(values) != 1 for values in args.values()):
        return False
    if not _same(_single(args, "state"), flow.state):
        return False
    if "iss" in args and _single(args, "iss") != flow.meta.issuer:
        return False
    code = _single(args, "code")
    error = _single(args, "error")
    if code and "error" not in args:
        return len(code) <= MAX_CODE_CHARS
    return bool(error) and "code" not in args


@dataclass(frozen=True)
class Returned:
    """Where the callback sends the browser.

    Attributes:
        status: The HTTP status of the plain page, when there is one.
        text: The plain page's sentence; "" when the browser goes on to the check.
        flow_id: The sign-in to confirm at :data:`CHECK_PATH`, else "".
    """

    status: int
    text: str = ""
    flow_id: str = ""


def callback(owner: str | None, args: Mapping[str, Sequence[str]]) -> Returned:
    """Take the browser back from the authorization server, and keep its answer.

    The code is not spent here: it is kept with the sign-in, in this process,
    until the trader confirms on the check page that the sign-in is theirs
    (:func:`confirm`). A refusal from the server ends the sign-in at once.

    Args:
        owner: The sign-in owner token of the session the browser came back with.
        args: The query parameters, every value of each.

    Returns:
        A :class:`Returned`. Never the code, a token or the server's own words.
    """
    with _lock:
        _expire_locked(_now())
        state = _single(args, "state")
        match = next(
            (
                flow
                for flow in _flows.values()
                if _same(flow.owner, owner) and _same(state, flow.state)
            ),
            None,
        )
        if match is None:
            return Returned(400, INVALID_CALLBACK)
        if match.consumed or match.phase != WAITING or match.returned is not None:
            return Returned(409, INVALID_OR_EXPIRED)
        if not _valid_callback(match, args):
            return Returned(400, INVALID_OR_EXPIRED)
        if "error" not in args:
            match.returned = {name: list(values) for name, values in args.items()}
            return Returned(303, flow_id=match.flow_id)
    try:
        failure = _accept(match, args)
    except SignInError as exc:
        return Returned(exc.status, INVALID_OR_EXPIRED)
    return Returned(400, f"{failure or NOT_COMPLETED} You can close this tab.")


@dataclass(frozen=True)
class Pending:
    """A sign-in that came back and waits for the trader's confirmation. Never a secret.

    Attributes:
        key: The connector key.
        title: The connector's name.
        provider: The host of the authorization server that signed the trader in.
    """

    key: str
    title: str
    provider: str


def _returned_flow_locked(owner: str | None, flow_id: str) -> _Flow:
    _expire_locked(_now())
    flow = next(
        (
            item
            for item in _flows.values()
            if _same(item.owner, owner) and _same(flow_id, item.flow_id)
        ),
        None,
    )
    if flow is None or flow.returned is None or flow.phase != WAITING or flow.consumed:
        raise SignInError(INVALID_OR_EXPIRED, 404)
    return flow


def pending(owner: str | None, flow_id: str) -> Pending:
    """The sign-in this session's browser came back with, for the check page.

    Raises:
        SignInError: There is none for this session, or it ended (404).
    """
    with _lock:
        flow = _returned_flow_locked(owner, flow_id)
        meta = flow.meta
        provider = urlsplit(meta.issuer or meta.authorization_endpoint).hostname or ""
        return Pending(key=flow.key, title=flow.title or flow.key, provider=provider)


def confirm(owner: str | None, flow_id: str) -> tuple[int, str]:
    """The trader confirmed the sign-in is theirs: spend the code.

    Returns:
        ``(status, text)`` for a plain page. Never the code, a token or the
        server's own words.

    Raises:
        SignInError: There is no such sign-in for this session, or it ended
            or was spent before this confirmation took it (404).
    """
    with _lock:
        flow = _returned_flow_locked(owner, flow_id)
        args = flow.returned or {}
    try:
        failure = _accept(flow, args)
    except SignInError:
        raise SignInError(INVALID_OR_EXPIRED, 404) from None
    if failure:
        return 400, f"{failure} You can close this tab."
    return 200, SIGNED_IN_PAGE


def _accept(flow: _Flow, args: Mapping[str, Sequence[str]]) -> str | None:
    with _lock:
        _expire_locked(_now())
        if flow.consumed or flow.phase != WAITING or _flows.get(flow.key) is not flow:
            raise SignInError(
                "This sign-in has ended or is already being completed. Start again if needed."
            )
        if not _valid_callback(flow, args):
            raise SignInError(
                "This sign-in answer does not belong to the current sign-in. Start again.", 400
            )
        flow.consumed = True
        flow.returned = None
    failure: str | None = NOT_COMPLETED
    discarded = False
    try:
        failure, discarded = _complete(flow, args)
    finally:
        if not discarded:
            with _lock:
                _finish_locked(flow, FAILED if failure else SUCCEEDED, failure)
    if discarded:
        raise SignInError("This sign-in was cancelled. Start again.")
    logger.info("MCP sign-in for %s %s", flow.key, "failed" if failure else "succeeded")
    if not failure:
        from services.agent import inbox
        from services.agent.tools.mcp import connector_page

        inbox.connector_signed_in(connector_page(flow.key))
    return failure


def _complete(flow: _Flow, args: Mapping[str, Sequence[str]]) -> tuple[str | None, bool]:
    """Spend the code. Returns ``(failure sentence or None, discarded)``."""
    if "error" in args:
        refused = _error_code(_single(args, "error"))
        _log_failure(flow.key, _STEP_CALLBACK, f"error {refused}" if refused else "")
        return "Sign-in was not approved.", False
    code = _single(args, "code") or ""
    try:
        answer = _post_token(
            flow.meta.token_endpoint,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": flow.redirect_uri,
                "code_verifier": flow.verifier,
                **_resource(flow.meta.issuer, flow.meta.resource),
            },
            flow.client,
            flow.url,
        )
    except (NotSent, NoAnswer) as exc:
        _log_failure(flow.key, _STEP_TOKEN, type(exc).__name__)
        return f"Could not reach {flow.title} for the token request. Start again.", False
    if not answer.ok:
        _log_failure(flow.key, _STEP_TOKEN, _answer_detail(answer))
        said = _refusal_said(answer)
        return f"{flow.title} refused the token request ({said}). Start again.", False
    requested = " ".join(flow.meta.scopes) or None
    tokens = _tokens_from(answer.body, requested=requested)
    if tokens is None:
        _log_failure(flow.key, _STEP_TOKEN_CHECK, f"HTTP {answer.status}, no usable access token")
        return (
            f"{flow.title} answered the token request without an access token OpenAlgo can use. "
            "Start again."
        ), False
    record = Record(
        url=flow.url,
        state=SIGNED_IN,
        issuer=flow.meta.issuer,
        client_id=flow.client.id,
        client_secret=flow.client.secret if flow.client.registered or flow.client.own else None,
        token_auth=None if flow.client.method == _NONE else flow.client.method,
        own_client=flow.client.own,
        metadata_document=flow.client.metadata_document,
        redirect_uri=flow.redirect_uri,
        token_endpoint=flow.meta.token_endpoint,
        revocation_endpoint=flow.meta.revocation_endpoint,
        tokens=tokens,
    )
    saved = False
    try:
        with _write_locks.hold(flow.key, timeout=LOCK_WAIT_S):
            with _lock:
                current = _flows.get(flow.key) is flow and flow.phase == WAITING
            if current:
                oauth_store.put(flow.key, record, fresh=True)
                saved = True
    except (StoreUnavailable, LockBusy) as exc:
        _log_failure(flow.key, _STEP_SAVE, type(exc).__name__)
        _revoke(
            flow.meta.revocation_endpoint, tokens.refresh or tokens.access, flow.client, flow.url
        )
        return "OpenAlgo could not save this sign-in. Start again.", False
    if not saved:
        _revoke(
            flow.meta.revocation_endpoint, tokens.refresh or tokens.access, flow.client, flow.url
        )
        return None, True
    with _lock:
        _renewed_after_refusal.pop(flow.key, None)
    return None, False


@dataclass(frozen=True)
class SignInState:
    """A connector's sign-in as the settings page shows it. Never a token.

    Attributes:
        state: One of :data:`STATE_NONE`, :data:`STATE_NEEDS_SIGN_IN`,
            :data:`STATE_SIGNED_IN` or :data:`STATE_EXPIRED`.
        ended_at: ISO 8601 time a sign-in OpenAlgo held stopped working, for
            :data:`STATE_EXPIRED`; else None.
        reason: Its short code, from ``oauth_store.ENDED_REASONS``.
    """

    state: str
    ended_at: str | None = None
    reason: str | None = None


def sign_in_state(key: str, url: str) -> SignInState:
    """Connector ``key``'s sign-in at ``url``.

    Raises:
        StoreUnavailable: The sign-in could not be read now.
    """
    record = oauth_store.load(key, url)
    if record is None:
        return SignInState(STATE_NONE)
    if record.state == SIGNED_IN and record.tokens is not None:
        return SignInState(STATE_SIGNED_IN)
    if record.ended_at is not None:
        ended = datetime.fromtimestamp(record.ended_at, UTC).isoformat()
        return SignInState(STATE_EXPIRED, ended, record.ended_reason)
    return SignInState(STATE_NEEDS_SIGN_IN)


def auth_state(key: str, url: str) -> str:
    """:data:`STATE_NONE`, :data:`STATE_NEEDS_SIGN_IN`, :data:`STATE_SIGNED_IN` or :data:`STATE_EXPIRED`.

    Raises:
        StoreUnavailable: The sign-in could not be read now.
    """
    return sign_in_state(key, url).state


def require_sign_in(
    key: str,
    url: str,
    client: OwnClient | None = None,
    *,
    client_document: bool = False,
    issuer: str | None = None,
    token_endpoint: str | None = None,
) -> None:
    """Note that the server wants a sign-in this connector does not hold. Never touches one it holds.

    Args:
        key: The connector key.
        url: Its saved address.
        client: The trader's own OAuth client, kept for the sign-in.
        client_document: Sign in as OpenAlgo's published client.
        issuer: The authorization server ``client`` was created at, as
            discovery named it now; a sign-in uses the client only there.
        token_endpoint: That server's token endpoint.

    Raises:
        StoreUnavailable: Nothing was saved.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    chosen = client is not None or client_document
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        current = oauth_store.load(key, url)
        if (
            not chosen
            and current is not None
            and (current.state == NEEDS_SIGN_IN or current.tokens is not None)
        ):
            return
        if current is not None and current.tokens is not None:
            return
        record = replace(current, state=NEEDS_SIGN_IN) if current else Record(url, NEEDS_SIGN_IN)
        if client is not None:
            record = replace(
                record,
                client_id=client.id,
                client_secret=client.secret,
                own_client=True,
                issuer=issuer,
                token_endpoint=token_endpoint,
                metadata_document=False,
                grant=None,
            )
        elif client_document:
            record = replace(
                record,
                client_id=None,
                client_secret=None,
                token_auth=None,
                own_client=False,
                metadata_document=True,
                grant=None,
            )
        oauth_store.put(key, record)
    logger.info("MCP connector %s needs a sign-in", key)


def needs_sign_in_after(status: int, challenge: str) -> bool:
    """Whether a refusal from the connector's own server may mean it wants a sign-in.

    A 401, or a 403 that offers the Bearer scheme. A firewall's plain 403 does not.
    """
    return status == 401 or (status == 403 and oauth_discovery.is_bearer_challenge(challenge))


def discover(url: str, challenge: str | None) -> AuthMetadata | None:
    """The server's sign-in, found from its own refusal."""
    return oauth_discovery.discover(url, challenge)


def sign_out(key: str, url: str) -> None:
    """Forget connector ``key``'s tokens, and revoke them where the server offers that.

    The connector is left needing a sign-in. The trader's own OAuth client, or
    the choice of OpenAlgo's published client, is kept for the next sign-in; a
    client OpenAlgo registered is not.

    Raises:
        StoreUnavailable: Nothing was changed.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    _end_sign_in(key, url, lambda held: _kept_for_next_sign_in(url, held))
    logger.info("MCP connector %s signed out", key)


def replace_client(
    key: str,
    url: str,
    client: OwnClient | None,
    *,
    client_document: bool = False,
    issuer: str | None,
    token_endpoint: str | None,
) -> None:
    """Sign connector ``key`` out, and sign in with ``client`` from now on.

    Security invariant: the tokens held are revoked with the client that got
    them, at the service that issued them. ``client`` is sent nowhere here,
    and a sign-in later sends it only to ``issuer``.

    Args:
        key: The connector key.
        url: Its saved address.
        client: The trader's new OAuth client, or None for OpenAlgo to
            register itself at the next sign-in.
        client_document: Without ``client``, sign in as OpenAlgo's published
            client instead of registering.
        issuer: The authorization server ``client`` was created at, as
            discovery named it now.
        token_endpoint: That server's token endpoint.

    Raises:
        StoreUnavailable: Nothing was changed.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    after = Record(url, NEEDS_SIGN_IN)
    if client is not None:
        after = replace(
            after,
            client_id=client.id,
            client_secret=client.secret,
            own_client=True,
            issuer=issuer,
            token_endpoint=token_endpoint,
        )
    elif client_document:
        after = replace(after, metadata_document=True)
    _end_sign_in(key, url, lambda _held: after)
    logger.info("MCP connector %s has a new OAuth client", key)


def _kept_for_next_sign_in(url: str, held: Record | None) -> Record:
    """A sign-in still to make, keeping the trader's own client or OpenAlgo's published one."""
    kept = Record(url, NEEDS_SIGN_IN)
    if held is not None and held.own_client:
        return replace(
            kept,
            client_id=held.client_id,
            client_secret=held.client_secret,
            own_client=True,
            grant=held.grant,
            issuer=held.issuer,
            token_endpoint=held.token_endpoint,
        )
    if held is not None and held.metadata_document:
        return replace(kept, metadata_document=True)
    return kept


def _end_sign_in(key: str, url: str, after: Callable[[Record | None], Record]) -> None:
    """Save ``after(held)`` over the sign-in held, then revoke the tokens it held."""
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        with _lock:
            _cancel_key_locked(key)
        held = oauth_store.load(key, url)
        oauth_store.put(key, after(held), fresh=True)
    if held is not None and held.tokens is not None:
        _revoke(
            held.revocation_endpoint,
            held.tokens.refresh or held.tokens.access,
            _record_client(held),
            held.url,
        )


def _mark_ended_locked(key: str, record: Record, reason: str) -> None:
    """The sign-in stopped working: keep its client, drop its tokens, and say when and why."""
    oauth_store.put(
        key,
        replace(record, state=NEEDS_SIGN_IN, tokens=None, ended_at=_now(), ended_reason=reason),
    )


def _current_is(key: str, record: Record) -> bool:
    return oauth_store.load(key, record.url) == record


def _without_refresh(key: str, record: Record, kept: str | None) -> tuple[str | None, str | None]:
    if kept is not None:
        return kept, None
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        if not _current_is(key, record):
            return None, None
        _mark_ended_locked(key, record, "no_renewal")
    return None, ENDED


def _left_unspent(answer: oauth_http.Answer) -> bool:
    """A refusal that leaves the refresh token unspent: the server was busy (429) or failing (5xx)."""
    return answer.status == 429 or answer.status >= 500


def _settle_refresh_locked(
    key: str, record: Record, sent: str, kept: str | None, answer: oauth_http.Answer
) -> tuple[str | None, str | None]:
    fresh = _tokens_from(answer.body, record.tokens) if answer.ok else None
    if fresh is None:
        if _left_unspent(answer):
            oauth_store.clear_spent(key, sent)
            return kept, UNREACHABLE
        # Any other answer, a success that could not be read included, may
        # have spent the token, so its spent mark stays.
        _mark_ended_locked(key, record, "no_renewal" if answer.ok else "renewal_refused")
        return None, ENDED if answer.ok else REJECTED
    # RFC 6749 section 6: a server that answers with the same refresh
    # token has not spent it.
    if fresh.refresh == sent:
        oauth_store.clear_spent(key, sent)
    oauth_store.put(key, replace(record, state=SIGNED_IN, tokens=fresh))
    return fresh.access, REFRESHED


def _refresh(key: str, record: Record, forced: bool) -> tuple[str | None, str | None]:
    tokens = record.tokens
    if tokens is None:
        return None, None
    still_valid = not forced and tokens.expires_at is not None and tokens.expires_at > _now()
    kept = tokens.access if still_valid else None
    if record.grant == CLIENT_CREDENTIALS:
        return _fetch_again(key, record, kept)
    client = _record_client(record)
    if not tokens.refresh or not record.token_endpoint or client is None:
        return _without_refresh(key, record, kept)
    sent = tokens.refresh
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        if not _current_is(key, record):
            return None, None
        if oauth_store.is_spent(key, sent):
            _mark_ended_locked(key, record, "no_renewal")
            return None, ENDED
        # Saved before the request leaves: if the answer is lost the server
        # may have rotated the token, and no later attempt may present it.
        oauth_store.mark_spent(key, sent)
    try:
        answer = _post_token(
            record.token_endpoint,
            {
                "grant_type": "refresh_token",
                "refresh_token": sent,
                **_resource(record.issuer, record.url),
            },
            client,
            record.url,
        )
    except (NotSent, NoAnswer) as exc:
        with _write_locks.hold(key, timeout=LOCK_WAIT_S):
            if isinstance(exc, NotSent):
                oauth_store.clear_spent(key, sent)
            if not _current_is(key, record):
                return None, None
        return kept, UNREACHABLE
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        if not _current_is(key, record):
            return None, None
        return _settle_refresh_locked(key, record, sent, kept, answer)


def _fetch_again(key: str, record: Record, kept: str | None) -> tuple[str | None, str | None]:
    """Get new access with the saved client ID and secret; there is no refresh token to spend."""
    client = _record_client(record)
    if not record.token_endpoint or client is None or not client.secret:
        return _without_refresh(key, record, kept)
    scope = record.tokens.scope if record.tokens else None
    try:
        answer = _grant_client_credentials(
            record.token_endpoint, client, record.issuer, record.url, scope, record.url
        )
    except (NotSent, NoAnswer):
        return kept, UNREACHABLE
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        if not _current_is(key, record):
            return None, None
        fresh = _tokens_from(answer.body, requested=scope) if answer.ok else None
        if fresh is None:
            if _left_unspent(answer):
                return kept, UNREACHABLE
            _mark_ended_locked(key, record, "no_renewal" if answer.ok else "renewal_refused")
            return None, ENDED if answer.ok else REJECTED
        oauth_store.put(key, replace(record, state=SIGNED_IN, tokens=replace(fresh, refresh=None)))
    return fresh.access, REFRESHED


def _renew(key: str, record: Record, forced: bool) -> tuple[str | None, str | None]:
    """One refresh at a time per connector and record; later callers share its answer."""
    flight_key = (key, record)
    with _lock:
        flight = _flights.get(flight_key)
        mine = flight is None
        if flight is None:
            flight = _Flight()
            _flights[flight_key] = flight
    if not mine:
        if not real_threading.wait_for(flight.done, FLIGHT_WAIT_S):
            return None, UNREACHABLE
        return flight.result
    try:
        flight.result = _refresh(key, record, forced)
    except (StoreUnavailable, LockBusy):
        logger.warning("The MCP sign-in of %s could not be renewed: its store was busy", key)
        tokens = record.tokens
        valid = not forced and tokens is not None and (tokens.expires_at or 0) > _now()
        flight.result = (tokens.access if valid and tokens else None, UNREACHABLE)
    finally:
        with _lock:
            _flights.pop(flight_key, None)
        flight.done.set()
    outcome = flight.result[1]
    if outcome is not None:
        logger.info("MCP sign-in of %s renewal: %s", key, outcome)
    return flight.result


def access_token(key: str, url: str) -> str | None:
    """The token to send to connector ``key`` at ``url`` now, renewed when it is about to expire.

    Returns:
        The access token, or None when the connector has no sign-in at all.

    Raises:
        SignInNeeded: The sign-in has ended or was never completed.
        RenewUnavailable: The token expired and could not be renewed now.
        StoreUnavailable: The sign-in could not be read now.
    """
    for _ in range(3):
        record = oauth_store.load(key, url)
        if record is None:
            return None
        tokens = record.tokens
        if record.state != SIGNED_IN or tokens is None:
            raise SignInNeeded(expired=record.ended_at is not None)
        if tokens.expires_at is None or tokens.expires_at > _now() + REFRESH_MARGIN_S:
            return tokens.access
        token, outcome = _renew(key, record, forced=False)
        if token:
            return token
        if outcome in (ENDED, REJECTED):
            raise SignInNeeded(expired=True)
        if outcome == UNREACHABLE:
            raise RenewUnavailable()
    raise RenewUnavailable()


def renewed_token_refused(key: str, url: str, sent: str) -> None:
    """The server refused ``sent``, a token renewed moments ago: the connector needs a sign-in.

    Does nothing when the saved sign-in no longer holds ``sent``.

    Raises:
        StoreUnavailable: Nothing was changed.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        record = oauth_store.load(key, url)
        if (
            record is None
            or record.state != SIGNED_IN
            or record.tokens is None
            or not _same(record.tokens.access, sent)
        ):
            return
        _mark_ended_locked(key, record, "token_refused")
    logger.info("MCP connector %s refused a renewed sign-in; it needs a sign-in", key)
    _revoke(
        record.revocation_endpoint,
        record.tokens.refresh or record.tokens.access,
        _record_client(record),
        record.url,
    )


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _just_issued(key: str, token: str) -> bool:
    """Whether a renewal a refusal forced issued ``token`` within :data:`REFUSED_RENEW_S`."""
    with _lock:
        renewal = _renewed_after_refusal.get(key)
    return (
        renewal is not None
        and _now() - renewal.at < REFUSED_RENEW_S
        and hmac.compare_digest(renewal.issued, _digest(token))
    )


def token_refused(key: str, url: str, sent: str) -> str:
    """The server refused ``sent`` on a real call (HTTP 401): renew it now.

    Refusals of one token while its renewal runs share that renewal. Only a
    refusal of the token such a renewal issued within :data:`REFUSED_RENEW_S`
    ends the sign-in; a renewal that failed for now leaves the next refusal
    free to renew again.

    Returns:
        ``refreshed`` (send again), ``ended`` (sign in again) or ``unknown``.
    """
    record = oauth_store.load(key, url)
    if record is None or record.state != SIGNED_IN or record.tokens is None:
        return "ended" if record is not None and record.state == NEEDS_SIGN_IN else "unknown"
    if record.tokens.access != sent:
        return "refreshed"
    if _just_issued(key, sent):
        renewed_token_refused(key, url, sent)
        return "ended"
    token, outcome = _renew(key, record, forced=True)
    if outcome == REFRESHED and token:
        with _lock:
            _renewed_after_refusal[key] = _Renewal(issued=_digest(token), at=_now())
        return "refreshed"
    if outcome in (ENDED, REJECTED):
        return "ended"
    if outcome is None:
        current = oauth_store.load(key, url)
        if current is not None and current.tokens is not None and current.tokens.access != sent:
            return "refreshed"
    return "unknown"


def _grant_client_credentials(
    token_endpoint: str,
    client: _Client,
    issuer: str | None,
    resource: str,
    scope: str | None,
    connector_url: str,
) -> oauth_http.Answer:
    fields = {"grant_type": CLIENT_CREDENTIALS, **_resource(issuer, resource)}
    if scope:
        fields["scope"] = scope
    return _post_token(token_endpoint, fields, client, connector_url)


def _client_credentials_refusal(answer: oauth_http.Answer) -> str:
    error = answer.body.get("error")
    description = answer.body.get("error_description")
    said = " ".join(description.split())[:300] if isinstance(description, str) else ""
    code = error if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,40}", error) else ""
    reason = ": ".join(part for part in (code, said) if part)
    return (
        f"The service refused OpenAlgo's client ID and secret (HTTP {answer.status})"
        f"{': ' + reason if reason else ''}. Check them, and that the service lets this client "
        "get access on its own (the client credentials grant)."
    )


@dataclass(frozen=True)
class ClientAccess:
    """Access OpenAlgo got with the trader's own client ID and secret, not saved yet.

    Attributes:
        url: The connector address it is for.
    """

    url: str
    meta: AuthMetadata = field(repr=False)
    client: _Client = field(repr=False)
    tokens: Tokens = field(repr=False)

    @property
    def authorization(self) -> str:
        """The ``Authorization`` value that sends it, for a test before it is saved."""
        return f"Bearer {self.tokens.access}"


def fetch_client_access(url: str, client: OwnClient) -> ClientAccess:
    """Get access to the server at ``url`` with the trader's client ID and secret. Saves nothing.

    Raises:
        SignInError: The client has no secret (400), the server does not say
            where to get access, or it refused the client.
    """
    with _failures_logged(_host_of(url)):
        return _fetch_client_access(url, client, None)


def _fetch_client_access(url: str, client: OwnClient, saved: _SavedClient | None) -> ClientAccess:
    if not client.secret:
        raise SignInError(NEEDS_SECRET, 400)
    meta = oauth_discovery.discover(url, _challenge(url))
    if meta is None:
        raise SignInError(NOT_OAUTH_AUTO, step=_STEP_DISCOVERY)
    if saved is not None:
        _refuse_moved_client(saved, meta, then="press Reconnect")
    own = _own(client, meta)
    scope = " ".join(meta.scopes) or None
    try:
        answer = _grant_client_credentials(
            meta.token_endpoint, own, meta.issuer, meta.resource, scope, url
        )
    except (NotSent, NoAnswer) as exc:
        raise SignInError(
            UNREACHABLE_START, 502, step=_STEP_TOKEN, detail=type(exc).__name__
        ) from None
    tokens = _tokens_from(answer.body, requested=scope) if answer.ok else None
    if tokens is None:
        step, detail = (
            (_STEP_TOKEN, _answer_detail(answer))
            if not answer.ok
            else (_STEP_TOKEN_CHECK, f"HTTP {answer.status}, no usable access token")
        )
        raise SignInError(_client_credentials_refusal(answer), 422, step=step, detail=detail)
    return ClientAccess(url=url, meta=meta, client=own, tokens=replace(tokens, refresh=None))


def save_client_access(key: str, access: ClientAccess) -> None:
    """Keep ``access`` as connector ``key``'s, replacing any sign-in it had.

    Raises:
        StoreUnavailable: Nothing was saved.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    record = _client_record(access)
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        _put_client_record_locked(key, record)


def _client_record(access: ClientAccess) -> Record:
    client = access.client
    return Record(
        url=access.url,
        state=SIGNED_IN,
        issuer=access.meta.issuer,
        client_id=client.id,
        client_secret=client.secret,
        token_auth=None if client.method == _NONE else client.method,
        own_client=True,
        grant=CLIENT_CREDENTIALS,
        token_endpoint=access.meta.token_endpoint,
        revocation_endpoint=access.meta.revocation_endpoint,
        tokens=access.tokens,
    )


def _put_client_record_locked(key: str, record: Record) -> None:
    with _lock:
        _cancel_key_locked(key)
        _flows.pop(key, None)
    oauth_store.put(key, record, fresh=True)
    logger.info("MCP connector %s connected with its own client", key)


def reconnect_client(key: str, url: str) -> None:
    """Get connector ``key`` new access with the client ID and secret saved for it.

    Raises:
        SignInError: No client is saved for it, the server refused it, or the
            sign-in changed while the server answered (nothing is saved then).
        StoreUnavailable: The sign-in could not be read or saved.
        LockBusy: The sign-in is being saved and did not finish in time.
    """
    record = oauth_store.load(key, url)
    if (
        record is None
        or record.grant != CLIENT_CREDENTIALS
        or not record.client_id
        or not record.client_secret
    ):
        raise SignInError(NO_SAVED_CLIENT)
    client = OwnClient(id=record.client_id, secret=record.client_secret)
    with _failures_logged(key):
        access = _fetch_client_access(url, client, _SavedClient(client, record.issuer))
    fresh = _client_record(access)
    with _write_locks.hold(key, timeout=LOCK_WAIT_S):
        if not _current_is(key, record):
            raise SignInError(SIGN_IN_CHANGED)
        _put_client_record_locked(key, fresh)


def reuses_client_document(key: str, url: str) -> bool:
    """Whether connector ``key`` signs in as OpenAlgo's published client.

    Raises:
        StoreUnavailable: The sign-in could not be read now.
    """
    record = oauth_store.load(key, url)
    return record is not None and record.metadata_document


def client_document_url(origin: str) -> str:
    """The client ID of OpenAlgo at ``origin``: the address of its metadata document."""
    return f"{origin}{CLIENT_DOCUMENT_PATH}"


def client_document(origin: str) -> dict[str, Any]:
    """OpenAlgo's client ID metadata document at ``origin``, a public https origin.

    It names no secret: OpenAlgo signs in as a public client with PKCE, and an
    authorization server sends the browser back only to the callback listed
    here.
    """
    return {
        "client_id": client_document_url(origin),
        "client_name": CLIENT_NAME,
        "client_uri": origin,
        "redirect_uris": [f"{origin}{CALLBACK_PATH}"],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": _NONE,
    }


def _released[T](fn: Callable[..., T], *args: Any) -> T:
    try:
        return fn(*args)
    finally:
        from database import agent_db

        agent_db.db_session.remove()


def on_hub[T](fn: Callable[..., T], *args: Any) -> T:
    """Run ``fn`` where its locks and the shared HTTP client may be used.

    The per-connector write locks are green under eventlet, so a real OS
    thread (the agent's) reaches this code through the hub.
    """
    if real_threading.on_hub_thread():
        return fn(*args)
    return real_threading.run_on_hub(_released, fn, *args, timeout=HUB_CALL_TIMEOUT_S)
