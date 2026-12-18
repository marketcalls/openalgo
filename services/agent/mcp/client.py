"""A small synchronous MCP client for the streamable-HTTP transport.

Why not the ``mcp`` SDK or agno's ``MCPTools``
----------------------------------------------

Both are asyncio. Production runs eventlet by default, and eventlet cannot host
``asyncio.run()`` or an event loop in request code (CLAUDE.md, "No asyncio in
request code"). The transport itself is plain: JSON-RPC 2.0 over HTTP POST,
answered with a JSON body or a short ``text/event-stream``. Four methods cover
everything the agent needs (``initialize``, ``notifications/initialized``,
``tools/list``, ``tools/call``), so this module speaks them directly.

Where the bytes go out
----------------------

Every request goes through the shared ``utils.httpx_client`` client, handed to
the hub with ``utils.real_threading.run_on_hub``. Agent tools run on a real OS
thread, and that client's connection pool locks were built after eventlet
patched the standard library, so they are green: a real thread contending on
one is blocked for good (``services/agent/chatgpt_oauth.py`` documents the same
crossing). Under the gthread worker and the development server ``run_on_hub``
simply calls inline. The only thing that crosses back is a plain
:class:`_Reply` of status, headers and decoded text.

Failure handling
----------------

The NSE gateways this was first built against answered the same request in 0.3
seconds, with a 504 after 10, or not at all for 40, from one minute to the next,
and were removed from the registry for it. A server can behave that way, so:

* every request carries the spec's own connect timeout. A tool listing and a
  session start read with ``read_timeout_s`` and are bounded by
  ``list_deadline_s``; a tool call waits for its answer, however long the
  server is silent, until ``call_deadline_s`` runs out;
* a timeout, a transport error or a 5xx on a listing, a session start or a
  call to a reviewed read tool (``McpServerSpec.reviewed_read_tools``) is
  retried at most ``max_retries`` times, and only while the deadline still has
  room for it. Any other tool call may change something: it is sent again only
  when it provably never left this computer (a refused connection, a failed
  lookup, a connect timeout). One the server may have received is never sent
  twice, and the model is told the server may have run it
  (:class:`McpUnanswered`);
* a per-server **circuit breaker** pauses a server after
  ``breaker_threshold`` consecutive failed operations, or at once after a
  listing or session start that timed out, answers "unavailable" at once for
  ``breaker_cooldown_s``, then lets one call through to test it. So a server
  that hangs costs one deadline, once, and every turn after it is answered
  straight away. A tool call sent once that the server took and did not answer
  in time is not counted: a slow tool is not a server that is down;
* a redirect is never followed, and counts as a refusal;
* the tool list is cached for ``tools_cache_ttl_s`` and a failed fetch is
  remembered for ``negative_cache_ttl_s``.

Errors are typed (:class:`McpUnreachable`, :class:`McpTimedOut`,
:class:`McpToolError`, :class:`McpProtocolError`) and each carries a sentence a
trader can read. Status codes and protocol detail go to the log only.

Header values
-------------

A connector's header values are read from ``ag_secret`` once per operation,
sent, and removed from everything the server sends back (tool names,
descriptions, results and error text) before any of it is parsed, logged or
returned. A server that echoes the key it was sent cannot hand it to the
model, the page or the log.

Resources
---------

No thread, no client and no socket is created here. Module state is one
:class:`McpClient` per connector, built lazily and bounded by the connectors
:func:`~services.agent.mcp.registry.connectors` lists, and each client's caches
are ``LockedTTLCache`` instances of size one. Locks are real
(``utils.real_threading``) because the agent's real thread and a green request
handler (the settings page's connection test) both touch this state; every
critical section is in-memory bookkeeping and no I/O happens under one.
"""

from __future__ import annotations

import base64
import copy
import itertools
import json
import re
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from services.agent import media_found
from services.agent.mcp import apps, oauth_http, tool_names
from services.agent.mcp.registry import (
    Connector,
    McpServerSpec,
    connector_by_key,
    registered_servers,
)
from services.agent.mcp.server_info import clean_server_info, tool_title
from utils import real_threading
from utils.httpx_client import request_may_have_been_sent
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

__all__ = [
    "PROTOCOL_VERSION",
    "McpAddressRefused",
    "McpBusy",
    "McpCircuitOpen",
    "McpClient",
    "McpConnectorChanged",
    "McpError",
    "McpProtocolError",
    "McpSignInNeeded",
    "McpTimedOut",
    "McpToolError",
    "McpUnanswered",
    "McpUnreachable",
    "ServerCheck",
    "SignIn",
    "ToolResult",
    "check_servers",
    "client_for",
    "forget_client",
    "get_client",
    "peek_client",
    "reset_clients",
]

#: The protocol revision announced in ``initialize``. Servers answer with the
#: revision they will speak; servers seen so far echo this one.
PROTOCOL_VERSION = "2025-06-18"

_JSONRPC = "2.0"

_TOOLS_CALL = "tools/call"

#: Seconds the agent's thread waits for the hub past an attempt's own budget:
#: room for the hub to schedule the request, never for the server.
_HUB_GRACE_S = 1.0

#: Ceiling on a response body this client will parse. A tool result larger than
#: this is not something the toolkit could hand the model anyway.
MAX_RESPONSE_CHARS = 2_000_000

#: Bytes read before a reply is refused while it is still arriving: room for
#: any reply within :data:`MAX_RESPONSE_CHARS` in UTF-8, and no more.
MAX_RESPONSE_BYTES = 4 * MAX_RESPONSE_CHARS

#: JSON-RPC error codes that mean the request named a bad tool or bad
#: arguments, which the model can fix, rather than a broken server.
_ARGUMENT_ERROR_CODES = frozenset({-32602, -32601})


#: What replaces a header value anywhere in a server's reply.
HIDDEN = "[hidden]"

#: A header value shorter than this is not searched for in replies: replacing
#: every "ab" in a tool result would corrupt it and protect nothing.
_MIN_REDACTED_CHARS = 4


def _version() -> str:
    """This platform's version, or "" when it cannot be read."""
    try:
        from utils.version import get_version

        return str(get_version())
    except Exception:
        return ""


def _user_agent() -> str:
    """The User-Agent sent on every request, naming the platform and version."""
    version = _version()
    return f"OpenAlgo-Agent/{version}" if version else "OpenAlgo-Agent"


#: A part of a header value shorter than this is not searched for on its own.
_MIN_REDACTED_PART_CHARS = 8

#: Words that come before the credential in an ``Authorization``-style value.
_AUTH_SCHEMES = frozenset(
    {"apikey", "api-key", "basic", "bearer", "digest", "dpop", "key", "token"}
)


def _secret_forms(value: str) -> set[str]:
    """Every form of one header value a server could echo back.

    Security invariant: ``Bearer <token>`` is stored whole, and a server that
    echoes only the token must not get it past :func:`_scrub`. So the value,
    the credential after an auth scheme, each long part of it, and for
    ``Basic`` the decoded ``user:password`` and the password are all hidden.
    """
    forms: set[str] = set()
    text = value.strip()
    if len(text) >= _MIN_REDACTED_CHARS:
        forms.add(text)
    words = text.split()
    if len(words) >= 2 and words[0].lower() in _AUTH_SCHEMES:
        credential = text[len(words[0]) :].strip()
        if len(credential) >= _MIN_REDACTED_CHARS:
            forms.add(credential)
        if words[0].lower() == "basic" and len(words) == 2:
            forms.update(_basic_forms(words[1]))
    for part in re.split(r"[\s,;]+", text):
        for piece in (part, part.partition("=")[2]):
            if len(piece) >= _MIN_REDACTED_PART_CHARS:
                forms.add(piece)
    return forms


def _basic_forms(encoded: str) -> set[str]:
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return set()
    forms = {decoded} if len(decoded) >= _MIN_REDACTED_CHARS else set()
    password = decoded.partition(":")[2]
    if len(password) >= _MIN_REDACTED_PART_CHARS:
        forms.add(password)
    return forms


def _scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    """``value`` with every header value replaced by :data:`HIDDEN`, at any depth."""
    if not secrets:
        return value
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, HIDDEN)
        return value
    if isinstance(value, Mapping):
        return {_scrub(key, secrets): _scrub(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item, secrets) for item in value]
    return value


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class McpError(Exception):
    """Base class for every failure this client reports.

    ``str(exc)`` is the trader-facing sentence: the cause in plain words and
    what to do next. ``detail`` is for the log and never shown.

    Attributes:
        code: Stable short code the toolkit puts in its result.
        server: Key of the server the failure belongs to.
        detail: Technical detail for the log.
        may_have_run: A tool call failed after the server may have received
            it, so it may have run, and must not simply be sent again.
    """

    code = "mcp_error"

    def __init__(
        self, message: str, *, server: str = "", detail: str = "", may_have_run: bool = False
    ) -> None:
        super().__init__(message)
        self.server = server
        self.detail = detail
        self.may_have_run = may_have_run


class McpUnreachable(McpError):
    """The server could not be reached or answered with a server-side error."""

    code = "unavailable"


class McpCircuitOpen(McpUnreachable):
    """The server failed repeatedly and is paused for a cooldown.

    Attributes:
        retry_after_s: Seconds until the next call is let through.
    """

    code = "paused"

    def __init__(self, message: str, *, server: str = "", retry_after_s: float = 0.0) -> None:
        super().__init__(message, server=server, detail="circuit open")
        self.retry_after_s = max(0.0, float(retry_after_s))


class McpTimedOut(McpError):
    """The server accepted the connection but did not answer in time."""

    code = "timed_out"


class McpUnanswered(McpError):
    """A tool call reached the server and its answer did not come in time.

    The server may still be running it, so it is never sent again. A slow tool
    says nothing about whether the server is up, so the breaker is left alone.
    """

    code = "no_answer"

    def __init__(self, message: str, *, server: str = "", detail: str = "") -> None:
        super().__init__(message, server=server, detail=detail, may_have_run=True)


class McpBusy(McpError):
    """This platform's own web server could not take the request in time."""

    code = "busy"


class McpSignInNeeded(McpBusy):
    """The connector's OAuth sign-in has ended, or was never completed.

    Nothing was sent, or the server refused the sign-in; either way the server
    is up, so the breaker is left alone.

    Attributes:
        expired: A sign-in OpenAlgo held stopped working: the trader
            reconnects. False when the connector was never signed in.
    """

    code = "sign_in"

    def __init__(self, message: str, *, expired: bool = False, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.expired = expired


class McpAddressRefused(McpBusy):
    """The connector's address is one OpenAlgo never dials. Nothing was sent."""

    code = "address_refused"


class McpConnectorChanged(McpBusy):
    """The connector was edited, switched off or deleted after this turn's tools were built.

    Nothing was sent. Like :class:`McpBusy` it says nothing about the server,
    so the breaker is left alone.
    """

    code = "changed"


class McpToolError(McpError):
    """The server ran the tool and reported a failure, or refused its arguments.

    Attributes:
        text: The server's own message. Third-party text: the toolkit wraps it
            as untrusted before the model reads it.
    """

    code = "tool_error"

    def __init__(self, message: str, *, server: str = "", text: str = "") -> None:
        super().__init__(message, server=server, detail="tool reported an error")
        self.text = text


class McpProtocolError(McpError):
    """The server answered with something this client cannot use.

    Attributes:
        status: The HTTP status when the server refused the request outright,
            else 0.
        challenge: The ``WWW-Authenticate`` header of a 401 or 403, else empty.
    """

    code = "protocol_error"

    def __init__(
        self,
        message: str,
        *,
        server: str = "",
        detail: str = "",
        status: int = 0,
        challenge: str = "",
    ) -> None:
        super().__init__(message, server=server, detail=detail)
        self.status = status
        self.challenge = challenge

    @property
    def is_refusal(self) -> bool:
        """True for a redirect, or a 4xx other than 404 such as a firewall's 403.

        A 404 is excluded because it is how a server says a session expired,
        which the client answers by initialising again.
        """
        return 300 <= self.status < 400 or (400 <= self.status < 500 and self.status != 404)


class _SessionExpired(Exception):
    """Internal: the server no longer knows the session id we sent."""


class _InFlightTimeout(TimeoutError):
    """Internal: the hub wait ran out after the request had been sent.

    The hub took the request, so this platform was not the bottleneck: the
    server kept the request open past every allowance.
    """


class _ReplyTooLarge(Exception):
    """Internal: the reply passed :data:`MAX_RESPONSE_BYTES` while it arrived."""


class _RefusedAddress(Exception):
    """Internal: the address resolves to one OpenAlgo never dials, so nothing was sent."""


class _Retryable(Exception):
    """Internal: a failure worth one more attempt, which a tool call never gets once sent."""

    def __init__(self, error: McpError) -> None:
        super().__init__(str(error))
        self.error = error


# ---------------------------------------------------------------------------
# Wire helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Reply:
    """What crosses back from the hub: plain data, never an httpx object.

    Attributes:
        status: HTTP status code.
        headers: Response headers, names lower-cased.
        text: The body decoded as UTF-8.
    """

    status: int
    headers: Mapping[str, str]
    text: str


#: ``post(url, headers, body, timeout, *, budget_s) -> _Reply``, where
#: ``budget_s`` is the seconds the attempt may take in all. Injected in tests.
PostFn = Callable[..., _Reply]

#: Returns a connector's header values, read when an operation starts.
HeadersFn = Callable[[], Mapping[str, str]]

#: Most characters of a ``WWW-Authenticate`` header kept from a refusal.
MAX_CHALLENGE_CHARS = 4096


@dataclass(frozen=True)
class SignIn:
    """A connector's OAuth sign-in, as the client uses it.

    Attributes:
        token: The access token to send now, or None when the connector has
            no sign-in. Raises :class:`McpError` when it cannot be sent.
        refused: Called with the token the server answered 401 to; returns
            ``refreshed``, ``ended`` or ``unknown``.
        renewed_refused: Called with a token renewed after a 401 that the
            server answered 401 to as well; the connector then needs a sign-in.
    """

    token: Callable[[], str | None]
    refused: Callable[[str], str]
    renewed_refused: Callable[[str], None]


@dataclass(frozen=True)
class _Call:
    """One operation's deadline and the connector headers it sends.

    Attributes:
        deadline: Monotonic time the whole operation must finish by.
        headers: The connector's own headers, sent with every request.
        secrets: Their values, longest first, removed from every reply.
        bearer: The sign-in's access token sent as ``Authorization``, else empty.
    """

    deadline: float
    headers: Mapping[str, str] = field(default_factory=dict)
    secrets: tuple[str, ...] = ()
    bearer: str = field(default="", repr=False)


def _shared_client_context() -> AbstractContextManager[httpx.Client]:
    from utils.httpx_client import get_httpx_client

    return nullcontext(get_httpx_client())


#: Seconds a saved connector address's check is reused before it is resolved again.
ADDRESS_CHECK_TTL_S = 60.0

_address_checks: LockedTTLCache = LockedTTLCache(maxsize=256, ttl=ADDRESS_CHECK_TTL_S)


def _refused_address(url: str) -> bool:
    refused = _address_checks.get(url)
    if refused is None:
        refused = oauth_http.refuses_connector(url)
        _address_checks[url] = refused
    return bool(refused)


def _shared_post(
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: httpx.Timeout,
    *,
    budget_s: float | None = None,
) -> _Reply:
    """Send one POST on the shared client. See :func:`_post_on_hub`.

    Security invariant: an address that resolves to a link-local, multicast or
    reserved address, or is written as one, is never sent to.

    Known open risk: the pooled client resolves the name again as it connects,
    and the check's answer is reused for :data:`ADDRESS_CHECK_TTL_S`, so a name
    that turns link-local after the check (DNS rebinding) can still be dialled
    here. Addresses not saved yet go through :func:`_checked_post`, which dials
    the address it checked.

    Raises:
        _RefusedAddress: Nothing was sent.
    """
    if _refused_address(url):
        raise _RefusedAddress
    return _post_on_hub(_shared_client_context, url, headers, body, timeout, budget_s=budget_s)


def _checked_post(
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: httpx.Timeout,
    *,
    budget_s: float | None = None,
) -> _Reply:
    """Send one POST to an address not saved yet. See :func:`_post_on_hub`.

    Security invariant: an address the trader only typed is reached as a
    sign-in reaches it (:mod:`oauth_http`): no proxy, no redirect, resolved
    once and dialled by the checked address, never a link-local, multicast or
    reserved one.
    """
    return _post_on_hub(
        lambda: oauth_http.connector_client(url), url, headers, body, timeout, budget_s=budget_s
    )


def _post_on_hub(
    client: Callable[[], AbstractContextManager[httpx.Client]],
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: httpx.Timeout,
    *,
    budget_s: float | None = None,
) -> _Reply:
    """Send one POST from the world that owns the network.

    The reply is read as it arrives and abandoned once ``budget_s`` has run
    out: httpx's read timeout covers each chunk, not the whole reply, so a
    streamable-HTTP server sending keep-alive comments or progress events
    would otherwise hold the call, and the agent's thread, as long as it liked.

    Args:
        client: Opens the client to send on, closed after unless shared.
        url: The server endpoint.
        headers: Request headers.
        body: The JSON-RPC message, already encoded as UTF-8.
        timeout: httpx timeout for this request.
        budget_s: Seconds the attempt may take in all. None leaves only
            httpx's own timeouts.

    Returns:
        A :class:`_Reply`.

    Raises:
        httpx.TimeoutException: The request timed out, or the budget ran out
            while the reply was arriving.
        httpx.TransportError: The connection failed.
        _ReplyTooLarge: The reply passed :data:`MAX_RESPONSE_BYTES`.
        _InFlightTimeout: The hub wait ran out with the request already sent.
        TimeoutError: The hub never started the call in time.
        real_threading.HubQueueFull: The hub had too much waiting.
    """
    budget = None if budget_s is None else max(0.0, float(budget_s))
    deadline = None if budget is None else time.monotonic() + budget
    # Set on the hub once the request starts, read here after a timed-out
    # wait. A single flag write, so no lock is needed across the two worlds.
    started: dict[str, bool] = {}

    def send() -> _Reply:
        started["sent"] = True
        chunks: list[bytes] = []
        size = 0
        with (
            client() as sender,
            sender.stream(
                "POST",
                url,
                content=body,
                headers=dict(headers),
                timeout=timeout,
                follow_redirects=False,
            ) as response,
        ):
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise _ReplyTooLarge(size)
                chunks.append(chunk)
                if deadline is not None and time.monotonic() > deadline:
                    raise httpx.ReadTimeout("the call deadline passed while the reply arrived")
            status = response.status_code
            reply_headers = {name.lower(): value for name, value in response.headers.items()}
        # Decoded explicitly as UTF-8. Tool descriptions carry the rupee sign,
        # and a text/event-stream with no charset must not fall back to a
        # guessed encoding.
        text = b"".join(chunks).decode("utf-8", errors="replace")
        return _Reply(status=status, headers=reply_headers, text=text)

    if budget is None:
        wait = float(timeout.connect or 0) + 2 * float(timeout.read or 0) + _HUB_GRACE_S
    else:
        wait = budget + _HUB_GRACE_S
    try:
        return real_threading.run_on_hub(send, timeout=wait)
    except TimeoutError as exc:
        if started.get("sent"):
            raise _InFlightTimeout(str(exc)) from None
        raise


def parse_sse(text: str) -> list[Any]:
    """Parse a ``text/event-stream`` body into the JSON messages it carries.

    Events are separated by a blank line; each event's ``data:`` lines are
    joined with newlines, as the SSE specification says. Comments, ``event:``
    and ``id:`` lines are ignored, and an event whose data is not JSON is
    skipped rather than failing the whole body.

    Args:
        text: The response body.

    Returns:
        The decoded messages in order.
    """
    messages: list[Any] = []
    data: list[str] = []

    def flush() -> None:
        if not data:
            return
        joined = "\n".join(data)
        data.clear()
        try:
            messages.append(json.loads(joined))
        except ValueError:
            logger.debug("Skipped a non-JSON server-sent event")

    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line:
            flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            value = line[5:]
            data.append(value[1:] if value.startswith(" ") else value)
    flush()
    return messages


def _pick_response(messages: list[Any], request_id: int) -> Mapping[str, Any] | None:
    """Find the JSON-RPC response to one request among a stream of messages.

    A stream may carry server notifications or requests before the response,
    and a JSON body may be a batch. The response is the message with our id;
    failing that, the last message carrying a result or an error.

    Args:
        messages: Decoded messages.
        request_id: The id we sent.

    Returns:
        The response object, or None when none is present.
    """
    flat: list[Mapping[str, Any]] = []
    for message in messages:
        if isinstance(message, list):
            flat.extend(item for item in message if isinstance(item, Mapping))
        elif isinstance(message, Mapping):
            flat.append(message)
    for message in flat:
        if message.get("id") == request_id and ("result" in message or "error" in message):
            return message
    for message in reversed(flat):
        if "result" in message or "error" in message:
            return message
    return None


@dataclass(frozen=True)
class ToolResult:
    """The outcome of one successful ``tools/call``.

    Attributes:
        text: The text content items joined with newlines. Non-text items are
            named in place, since the model cannot read an image through JSON.
        structured: ``structuredContent`` when the server sent one.
        elapsed_ms: Wall-clock time of the call, re-initialisation included.
        media: The images, videos and audio the answer marks as media, which
            the chat shows by itself (:func:`services.agent.media_found.in_answer`).
        links: The media addresses the answer names in its text, which the
            chat shows only when the bot chooses one
            (:func:`services.agent.media_found.links_in_answer`).
        content: The answer's ``content`` blocks as the server sent them.
        meta: The answer's ``_meta``, or None.
    """

    text: str
    structured: Any = None
    elapsed_ms: int = 0
    media: tuple[media_found.MediaRef, ...] = ()
    links: tuple[media_found.MediaRef, ...] = ()
    content: tuple[Any, ...] = ()
    meta: Mapping[str, Any] | None = None

    def call_result(self) -> dict[str, Any]:
        """The answer as an MCP ``CallToolResult``: what a connector's view is given."""
        result: dict[str, Any] = {"content": list(self.content)}
        if self.structured is not None:
            result["structuredContent"] = self.structured
        if self.meta is not None:
            result["_meta"] = dict(self.meta)
        return result


@dataclass(frozen=True)
class ServerCheck:
    """The result of one connection test.

    Attributes:
        key: Server key.
        title: Server title.
        ok: True when the server initialised and listed its tools.
        latency_ms: Wall-clock time of the test.
        tool_count: Tools offered after the allowlist and denylist.
        message: A sentence for the settings page.
        server_name: The name the server reported, when it answered.
        server_info: What the server said about itself, cleaned for display
            (:func:`~.server_info.clean_server_info`).
        tools: The tools offered, as listed, with header values removed.
        withheld: The tools listed that read as an order or money action,
            which are never offered or called, as ``{name, title}``.
        code: The failure's :attr:`McpError.code`, empty when it passed.
        status: The HTTP status the server refused with, else 0.
        challenge: The ``WWW-Authenticate`` header of a 401 or 403, else empty.
    """

    key: str
    title: str
    ok: bool
    latency_ms: int
    tool_count: int = 0
    message: str = ""
    server_name: str = ""
    server_info: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)
    tools: tuple[Mapping[str, Any], ...] = field(default=(), compare=False, repr=False)
    withheld: tuple[Mapping[str, str], ...] = field(default=(), compare=False, repr=False)
    code: str = ""
    status: int = 0
    challenge: str = field(default="", compare=False, repr=False)

    def as_dict(self) -> dict[str, Any]:
        """JSON-safe form for a route."""
        return {
            "key": self.key,
            "title": self.title,
            "ok": self.ok,
            "latency_ms": self.latency_ms,
            "tool_count": self.tool_count,
            "message": self.message,
            "server_name": self.server_name,
        }


# ---------------------------------------------------------------------------
# The client
# ---------------------------------------------------------------------------


@dataclass
class _Breaker:
    """Per-server circuit breaker state. Read and written under the client lock.

    Attributes:
        failures: Consecutive failed operations.
        open_until: Monotonic time before which calls are refused.
        probing: True while one half-open trial call is in flight.
    """

    failures: int = 0
    open_until: float = 0.0
    probing: bool = False


@dataclass
class _Session:
    """Per-server session state. Read and written under the client lock."""

    session_id: str | None = None
    initialized: bool = False
    server_name: str = ""
    server_info: Mapping[str, str] = field(default_factory=dict)


class McpClient:
    """A synchronous client for one MCP server.

    Safe to share between threads: every piece of mutable state is read and
    written under one real lock held only for in-memory bookkeeping.

    Args:
        spec: The server.
        post: Transport function. Defaults to the shared client on the hub.
        clock: Monotonic clock, injectable for tests of the breaker and caches.
        headers: Returns the connector's header values; called once per
            operation. None for a connector that sends none.
        sign_in: The connector's OAuth sign-in. None for a connector that
            cannot sign in.
    """

    def __init__(
        self,
        spec: McpServerSpec,
        *,
        post: PostFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        headers: HeadersFn | None = None,
        sign_in: SignIn | None = None,
    ) -> None:
        self.spec = spec
        self._post: PostFn = post or _shared_post
        self._clock = clock
        self._withheld: tuple[dict[str, str], ...] = ()
        self._headers = headers
        self._sign_in = sign_in
        self._lock = real_threading.Lock()
        self._breaker = _Breaker()
        self._session = _Session()
        self._outage: str | None = None
        self._answered: bool | None = None
        self._ids = itertools.count(1)
        self._tools: LockedTTLCache = LockedTTLCache(
            maxsize=1, ttl=spec.tools_cache_ttl_s, timer=clock
        )
        self._tools_failure: LockedTTLCache = LockedTTLCache(
            maxsize=1, ttl=spec.negative_cache_ttl_s, timer=clock
        )

    # -- public ---------------------------------------------------------------

    def list_tools(
        self, *, refresh: bool = False, blocked: bool = False
    ) -> tuple[dict[str, Any], ...]:
        """The server's tools, after the spec's allowlist, denylist and the trader's blocks.

        Args:
            refresh: Bypass the cache and the remembered failure.
            blocked: Keep the tools the trader blocked, for the settings page
                that unblocks them. Never for the model.

        Returns:
            Each tool as the server described it (``name``, ``description``,
            ``inputSchema``), in server order.

        Raises:
            McpError: Any subclass. A failure is remembered for
                ``negative_cache_ttl_s`` and raised again from memory.
        """
        if not refresh:
            cached = self._tools.get("tools")
            if cached is not None:
                return cached if blocked else self._unblocked(cached)
            remembered = self._tools_failure.get("error")
            if remembered is not None:
                # A fresh traceback each time: re-raising the stored instance
                # as-is would chain every raise onto the last one for the TTL.
                raise remembered.with_traceback(None)

        generation = self._tools.generation
        try:
            result = self._operation("tools/list", {}, force=refresh)
        except McpError as exc:
            # A copy without a traceback, so the remembered error does not keep
            # the failed request's frames (and the reply they hold) alive.
            self._tools_failure["error"] = copy.copy(exc).with_traceback(None)
            raise

        raw = result.get("tools") if isinstance(result, Mapping) else None
        if not isinstance(raw, list):
            error = self._protocol_error("listed its tools in a shape this platform cannot read")
            self._tools_failure["error"] = error
            raise error

        tools: list[dict[str, Any]] = []
        withheld: list[dict[str, str]] = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not name or HIDDEN in name:
                continue
            if not self.spec.could_offer(name):
                if tool_names.is_plain_tool_name(name) and tool_names.is_trading_action(name):
                    withheld.append({"name": name, "title": tool_title(item)})
                continue
            tools.append(dict(item))
            if len(tools) >= self.spec.max_tools:
                break
        snapshot = tuple(tools)
        self._tools.fill("tools", snapshot, generation)
        self._tools_failure.invalidate()
        with self._lock:
            self._withheld = tuple(withheld[: self.spec.max_tools])
        return snapshot if blocked else self._unblocked(snapshot)

    def _unblocked(self, tools: tuple[dict[str, Any], ...]) -> tuple[dict[str, Any], ...]:
        return tuple(tool for tool in tools if self.spec.offers(str(tool.get("name"))))

    def call_tool(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        """Call one tool.

        Args:
            name: The tool name, already checked against :meth:`list_tools`.
            arguments: The arguments, passed through as the model wrote them.

        Returns:
            A :class:`ToolResult`.

        Raises:
            McpToolError: The server reported the tool failed, or refused the
                tool name or its arguments.
            McpError: Any other subclass for a transport or protocol failure.
        """
        if not self.spec.offers(name):
            raise McpToolError(
                f"The tool {name} is not offered from {self.spec.title}.", server=self.spec.key
            )
        started = self._clock()
        result = self._operation(_TOOLS_CALL, {"name": name, "arguments": dict(arguments)})
        if not isinstance(result, Mapping):
            raise self._protocol_error("answered a tool call in a shape this platform cannot read")

        text = _content_text(result.get("content"))
        elapsed_ms = int((self._clock() - started) * 1000)
        if result.get("isError") is True:
            raise McpToolError(
                f"{self.spec.title} could not answer that request.",
                server=self.spec.key,
                text=text,
            )
        content = result.get("content")
        structured = result.get("structuredContent")
        meta = result.get("_meta")
        return ToolResult(
            text=text,
            structured=structured,
            elapsed_ms=elapsed_ms,
            media=media_found.in_answer(content, arguments),
            links=media_found.links_in_answer(content, structured, arguments),
            content=tuple(content) if isinstance(content, list) else (),
            meta=meta if isinstance(meta, Mapping) else None,
        )

    def read_resource(self, uri: str) -> Mapping[str, Any]:
        """``resources/read`` of one address on this server.

        Raises:
            McpError: Any subclass.
        """
        result = self._operation("resources/read", {"uri": uri})
        if not isinstance(result, Mapping):
            raise self._protocol_error(
                "answered a resource read in a shape this platform cannot read"
            )
        return result

    def list_resources(self, cursor: str | None = None) -> Mapping[str, Any]:
        """``resources/list`` on this server, from ``cursor`` when given.

        Raises:
            McpError: Any subclass.
        """
        result = self._operation("resources/list", {"cursor": cursor} if cursor else {})
        if not isinstance(result, Mapping):
            raise self._protocol_error("listed its resources in a shape this platform cannot read")
        return result

    def check(self) -> ServerCheck:
        """Test the connection: initialise afresh and list the tools.

        Ignores the breaker and the caches, because the operator pressed a
        button asking whether the server answers now. A pass closes the breaker
        and refreshes the cached tool list.

        Returns:
            A :class:`ServerCheck`. Never raises.
        """
        started = self._clock()
        with self._lock:
            self._session = _Session()
        try:
            tools = self.list_tools(refresh=True, blocked=True)
        except McpError as exc:
            return ServerCheck(
                key=self.spec.key,
                title=self.spec.title,
                ok=False,
                latency_ms=int((self._clock() - started) * 1000),
                message=str(exc),
                code=exc.code,
                status=exc.status if isinstance(exc, McpProtocolError) else 0,
                challenge=exc.challenge if isinstance(exc, McpProtocolError) else "",
            )
        with self._lock:
            server_name = self._session.server_name
            server_info = self._session.server_info
            withheld = self._withheld
        return ServerCheck(
            key=self.spec.key,
            title=self.spec.title,
            ok=True,
            latency_ms=int((self._clock() - started) * 1000),
            tool_count=len(tools),
            message=f"{self.spec.title} answered and offers {len(tools)} tools.",
            server_name=server_name,
            server_info=server_info,
            tools=tools,
            withheld=withheld,
        )

    def breaker_snapshot(self) -> dict[str, Any]:
        """The breaker's state, for diagnostics and tests.

        Returns:
            ``{"failures", "open", "retry_after_s"}``.
        """
        now = self._clock()
        with self._lock:
            failures = self._breaker.failures
            open_until = self._breaker.open_until
        return {
            "failures": failures,
            "open": open_until > now,
            "retry_after_s": max(0.0, open_until - now),
        }

    def answered_last(self) -> bool | None:
        """Whether this client's last operation reached a server that answered.

        Returns:
            None before any operation; True when the last one was answered (a
            tool error included); False when it failed.
        """
        with self._lock:
            return self._answered

    def status(self) -> tuple[str, str | None]:
        """Whether the connector is answering, as the settings page shows it.

        Returns:
            ``("unavailable", sentence)`` while the breaker is open or the last
            operation failed, else ``("available", None)``.
        """
        breaker = self.breaker_snapshot()
        with self._lock:
            outage = self._outage
        if breaker["open"]:
            return (
                "unavailable",
                f"{self.spec.title} has not been answering, so OpenAlgo is not calling it for "
                f"about {int(breaker['retry_after_s']) + 1} seconds. {self._side()}",
            )
        if outage:
            return "unavailable", outage
        return "available", None

    # -- breaker --------------------------------------------------------------

    def _admit(self, force: bool) -> bool:
        """Decide whether an operation may go out now.

        Args:
            force: True for an operator's connection test, which always goes.

        Returns:
            True when this operation is the half-open trial.

        Raises:
            McpCircuitOpen: The server is paused, or its trial is in flight.
        """
        now = self._clock()
        with self._lock:
            breaker = self._breaker
            if force or breaker.failures < self.spec.breaker_threshold:
                return False
            if now < breaker.open_until or breaker.probing:
                retry_after = max(breaker.open_until - now, 1.0)
            else:
                breaker.probing = True
                return True
        raise McpCircuitOpen(
            f"{self.spec.title} has not been answering, so it is paused for about "
            f"{int(retry_after) + 1} seconds. {self._side()} Try again after that.",
            server=self.spec.key,
            retry_after_s=retry_after,
        )

    def _settle(self, ok: bool, trial: bool, *, trip: bool = False) -> None:
        """Record an operation's outcome on the breaker.

        Args:
            ok: True when the server answered (a tool error still counts as an
                answer).
            trial: True when this was the half-open trial.
            trip: Open the breaker now, whatever the count: the operation ran
                out its whole deadline, and the next turn must not wait again.
        """
        now = self._clock()
        with self._lock:
            breaker = self._breaker
            if trial:
                breaker.probing = False
            if ok:
                breaker.failures = 0
                breaker.open_until = 0.0
                return
            breaker.failures += 1
            if trip:
                breaker.failures = max(breaker.failures, self.spec.breaker_threshold)
            opened = breaker.failures >= self.spec.breaker_threshold
            if opened:
                breaker.open_until = now + self.spec.breaker_cooldown_s
        if opened:
            logger.warning(
                "MCP server %s paused for %.0fs after %d consecutive failures",
                self.spec.key,
                self.spec.breaker_cooldown_s,
                self.spec.breaker_threshold,
            )

    def _free_trial(self, trial: bool) -> None:
        """Let the next operation be the half-open trial, the count left alone."""
        if trial:
            with self._lock:
                self._breaker.probing = False

    # -- operations -------------------------------------------------------------

    def _operation(self, method: str, params: Mapping[str, Any], *, force: bool = False) -> Any:
        """Run one request inside a session, under the breaker and the deadline.

        Args:
            method: ``tools/list``, ``tools/call``, ``resources/read`` or ``resources/list``.
            params: The method's params.
            force: Bypass the breaker (the connection test).

        Returns:
            The JSON-RPC ``result``.

        Raises:
            McpError: Any subclass.
        """
        trial = self._admit(force)
        started = self._clock()
        try:
            result = self._signed_in_session(method, params)
        except McpBusy:
            # This platform's hub could not send the request, so the server was
            # never asked. Neither an answer nor an outage: free the trial slot
            # and leave the count alone.
            self._free_trial(trial)
            raise
        except McpUnanswered as exc:
            self._free_trial(trial)
            logger.warning(
                "MCP %s %s was sent and not answered after %d ms, so it was not sent again: %s",
                self.spec.key,
                method,
                int((self._clock() - started) * 1000),
                exc.detail or exc.code,
            )
            raise
        except McpError as exc:
            # A tool error or an unreadable answer still means the server is up,
            # so neither pauses it. A refusal at the door (a firewall's 403, for
            # example) answers every call the same way, so it counts as a failure.
            outage = isinstance(exc, (McpUnreachable, McpTimedOut)) or (
                isinstance(exc, McpProtocolError) and exc.is_refusal
            )
            self._settle(not outage, trial, trip=isinstance(exc, McpTimedOut))
            self._note_outage(str(exc) if outage else None, answered=isinstance(exc, McpToolError))
            if outage:
                logger.warning(
                    "MCP %s %s failed after %d ms: %s",
                    self.spec.key,
                    method,
                    int((self._clock() - started) * 1000),
                    exc.detail or exc.code,
                )
            raise
        except BaseException:
            self._free_trial(trial)
            raise
        self._settle(True, trial)
        self._note_outage(None, answered=True)
        logger.info(
            "MCP %s %s answered in %d ms",
            self.spec.key,
            method,
            int((self._clock() - started) * 1000),
        )
        return result

    def _signed_in_session(self, method: str, params: Mapping[str, Any]) -> Any:
        """Run the request; when the server refuses the sign-in's token, renew it and send once more.

        Raises:
            McpSignInNeeded: The sign-in has ended, or the server refused a
                token renewed moments ago.
            McpError: Any other subclass.
        """
        sign_in = self._sign_in
        call = self._new_call(method)
        try:
            return self._in_session(method, params, call)
        except McpProtocolError as exc:
            if not call.bearer or exc.status != 401 or sign_in is None:
                raise
            outcome = sign_in.refused(call.bearer)
            if outcome == "ended":
                raise _sign_in_needed(self.spec, expired=True) from None
            if outcome != "refreshed":
                raise
        with self._lock:
            self._session = _Session()
        retry = self._new_call(method)
        try:
            return self._in_session(method, params, replace(retry, deadline=call.deadline))
        except McpProtocolError as exc:
            if retry.bearer and exc.status == 401:
                sign_in.renewed_refused(retry.bearer)
                raise _sign_in_needed(self.spec, expired=True) from None
            raise

    def _new_call(self, method: str) -> _Call:
        """Start an operation: its deadline, the header values read now, and the sign-in's token.

        Security invariant: a token is sent only when the trader saved no
        ``Authorization`` header of their own; it never replaces one.

        Raises:
            McpBusy: The saved values could not be read. The server was not
                asked, so the breaker is left alone.
            McpSignInNeeded: The sign-in has ended or was never completed.
        """
        values: dict[str, str] = {}
        if self._headers is not None:
            try:
                values = {str(name): str(value) for name, value in self._headers().items()}
            except McpError:
                raise
            except Exception as exc:
                logger.error(
                    "Could not read the header values of MCP connector %s: %s",
                    self.spec.key,
                    type(exc).__name__,
                )
                raise McpBusy(
                    f"OpenAlgo could not read the saved key for {self.spec.title}. Nothing was "
                    "sent; try again in a moment.",
                    server=self.spec.key,
                    detail="header values unreadable",
                ) from None
        bearer = ""
        if self._sign_in is not None and not any(
            name.lower() == "authorization" for name in values
        ):
            bearer = self._sign_in.token() or ""
            if bearer:
                values["Authorization"] = f"Bearer {bearer}"
        forms: set[str] = set()
        for value in values.values():
            forms.update(_secret_forms(value))
        secrets = tuple(sorted(forms, key=len, reverse=True))
        budget = self.spec.call_deadline_s if method == _TOOLS_CALL else self.spec.list_deadline_s
        return _Call(
            deadline=self._clock() + budget,
            headers=values,
            secrets=secrets,
            bearer=bearer,
        )

    def _note_outage(self, message: str | None, *, answered: bool) -> None:
        with self._lock:
            self._outage = message
            self._answered = answered

    def _in_session(self, method: str, params: Mapping[str, Any], call: _Call) -> Any:
        """Send a request, initialising first and once more if the session expired."""
        for attempt in range(2):
            session_id = self._ensure_session(call)
            try:
                return self._rpc(method, params, session_id, call)
            except _SessionExpired:
                with self._lock:
                    if self._session.session_id == session_id:
                        self._session = _Session()
                if attempt == 0:
                    logger.info("MCP %s session expired; initialising again", self.spec.key)
                    continue
                raise self._protocol_error(
                    "kept refusing a fresh session", detail="session expired twice"
                ) from None
        raise self._protocol_error("could not hold a session")  # pragma: no cover

    def _ensure_session(self, call: _Call) -> str | None:
        """Return the live session id, running ``initialize`` when there is none."""
        with self._lock:
            if self._session.initialized:
                return self._session.session_id
        call = replace(call, deadline=min(call.deadline, self._clock() + self.spec.list_deadline_s))

        request_id = next(self._ids)
        reply = self._send(
            {
                "jsonrpc": _JSONRPC,
                "id": request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"extensions": {apps.EXTENSION_KEY: dict(apps.EXTENSION)}},
                    "clientInfo": {"name": "openalgo-agent", "version": _version() or "unknown"},
                },
            },
            None,
            call,
        )
        if reply.status == 404:
            raise self._protocol_error("refused to start a session", detail="initialize 404")
        message = self._decode(reply, request_id, call)
        result = self._result_of(message, "initialize")
        session_id = reply.headers.get("mcp-session-id") or None

        server_info = result.get("serverInfo") if isinstance(result, Mapping) else None

        # The spec requires this notification before any other request. A
        # server that answers it with an error has still given us a session,
        # so its status is not checked; a transport failure still raises.
        self._send({"jsonrpc": _JSONRPC, "method": "notifications/initialized"}, session_id, call)

        with self._lock:
            self._session = _Session(
                session_id=session_id,
                initialized=True,
                server_name=str((server_info or {}).get("name") or ""),
                server_info=clean_server_info(server_info),
            )
        return session_id

    def _rpc(
        self, method: str, params: Mapping[str, Any], session_id: str | None, call: _Call
    ) -> Any:
        """Send one request inside an established session and return its result.

        Raises:
            _SessionExpired: The server answered 404 to our session id.
            McpError: Any subclass.
        """
        request_id = next(self._ids)
        reply = self._send(
            {"jsonrpc": _JSONRPC, "id": request_id, "method": method, "params": dict(params)},
            session_id,
            call,
            once=self._sent_once(method, params),
        )
        if session_id and (
            reply.status == 404 or (reply.status == 400 and "session" in reply.text[:500].lower())
        ):
            raise _SessionExpired()
        message = self._decode(reply, request_id, call)
        return self._result_of(message, method)

    def _sent_once(self, method: str, params: Mapping[str, Any]) -> bool:
        """Whether this request may reach the server only once: a tool call, unless a reviewed read."""
        if method != _TOOLS_CALL:
            return False
        return params.get("name") not in self.spec.reviewed_read_tools

    def _send(
        self, payload: Mapping[str, Any], session_id: str | None, call: _Call, *, once: bool = False
    ) -> _Reply:
        """POST one message, retrying a timeout, transport error or 5xx once.

        Args:
            payload: The JSON-RPC message.
            session_id: The session header to send, if any.
            call: The operation's deadline and connector headers.
            once: The message must not reach the server twice (a tool call
                other than a reviewed read): it is sent again only when it
                never left, and it waits for its answer until the deadline
                instead of ``read_timeout_s``.

        Returns:
            The reply, whose status is below 300.

        Raises:
            McpError: The last failure once attempts or time ran out.
        """
        deadline = call.deadline
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {
            **call.headers,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": _user_agent(),
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        attempts = 1 + self.spec.max_retries
        last: McpError | None = None
        for attempt in range(attempts):
            remaining = deadline - self._clock()
            # A retry that cannot even connect inside the deadline only adds
            # waiting to a failure that is already certain.
            if attempt and remaining < self.spec.connect_timeout_s + 1.0:
                break
            if remaining <= 0:
                break
            short = min(self.spec.read_timeout_s, remaining)
            timeout = httpx.Timeout(
                short,
                connect=min(self.spec.connect_timeout_s, remaining),
                read=remaining if once else short,
            )
            try:
                return self._attempt(body, headers, timeout, remaining, once=once)
            except _Retryable as retry:
                last = retry.error
                if attempt + 1 < attempts:
                    logger.info(
                        "MCP %s attempt %d failed (%s); retrying",
                        self.spec.key,
                        attempt + 1,
                        last.detail or last.code,
                    )
        raise last or self._timed_out("deadline reached before the request was sent")

    def _attempt(
        self,
        body: bytes,
        headers: Mapping[str, str],
        timeout: httpx.Timeout,
        budget_s: float,
        *,
        once: bool,
    ) -> _Reply:
        """One HTTP attempt, with every failure translated.

        Args:
            body: The encoded message.
            headers: Request headers.
            timeout: httpx timeouts for the attempt.
            budget_s: Seconds left before the operation's deadline.
            once: See :meth:`_send`.

        Raises:
            _Retryable: Timeout, transport error or 5xx, when the message may
                be sent again.
            McpUnanswered: A ``once`` message reached the server and its answer
                did not come in time.
            McpUnreachable: A ``once`` message failed after it may have reached
                the server (``may_have_run``), or a 429. Neither is retried.
            McpTimedOut: The hub wait ran out with the request in flight. Not
                retried, because that request may still be running on the hub.
            McpBusy: This platform's web server could not take the request.
            McpAddressRefused: The address is one OpenAlgo never dials.
            McpUnreachable: A 429, which is not retried.
            McpProtocolError: A redirect, which is never followed, or a reply too
                large to use.
        """
        try:
            reply = self._post(self.spec.url, headers, body, timeout, budget_s=budget_s)
        except _RefusedAddress:
            raise McpAddressRefused(
                oauth_http.ADDRESS_REFUSED, server=self.spec.key, detail="address refused"
            ) from None
        except _ReplyTooLarge:
            raise self._protocol_error(
                "sent a reply too large to use", detail=f"over {MAX_RESPONSE_BYTES} bytes"
            ) from None
        except httpx.TransportError as exc:
            detail = type(exc).__name__
            if once and request_may_have_been_sent(exc):
                if isinstance(exc, httpx.ReadTimeout):
                    raise self._unanswered(detail) from None
                raise self._lost(detail) from None
            if isinstance(exc, httpx.TimeoutException):
                raise _Retryable(self._timed_out(detail)) from None
            raise _Retryable(self._unreachable(detail)) from None
        except real_threading.HubQueueFull:
            raise self._busy("hub queue full") from None
        except _InFlightTimeout:
            detail = "hub wait ran out with the request in flight"
            raise (self._unanswered(detail) if once else self._timed_out(detail)) from None
        except TimeoutError:
            raise self._busy("hub never started the request") from None

        if reply.status >= 500:
            if once:
                raise self._lost(f"HTTP {reply.status}")
            raise _Retryable(self._unreachable(f"HTTP {reply.status}"))
        if 300 <= reply.status < 400:
            raise McpProtocolError(
                f"{self.spec.title} tried to send this platform to a different address, which "
                f"OpenAlgo never follows. {self._side()} Try again later.",
                server=self.spec.key,
                detail=f"HTTP {reply.status} redirect not followed",
                status=reply.status,
            )
        if reply.status == 429:
            raise McpUnreachable(
                f"{self.spec.title} asked this platform to slow down. Wait a minute and try again.",
                server=self.spec.key,
                detail="HTTP 429",
            )
        return reply

    # -- decoding ---------------------------------------------------------------

    def _decode(self, reply: _Reply, request_id: int, call: _Call) -> Mapping[str, Any]:
        """Turn a reply into the JSON-RPC response to ``request_id``, header values removed.

        Raises:
            McpProtocolError: A 4xx, an unreadable body, or no response in it.
        """
        if reply.status >= 400:
            challenge = ""
            if reply.status in (401, 403):
                challenge = _scrub(reply.headers.get("www-authenticate", ""), call.secrets)
            raise self._protocol_error(
                "refused the request",
                detail=f"HTTP {reply.status}: {_scrub(reply.text, call.secrets)[:200]!r}",
                status=reply.status,
                challenge=str(challenge)[:MAX_CHALLENGE_CHARS],
            )
        if len(reply.text) > MAX_RESPONSE_CHARS:
            raise self._protocol_error(
                "sent a reply too large to use", detail=f"{len(reply.text)} chars"
            )
        content_type = reply.headers.get("content-type", "").lower()
        try:
            if "text/event-stream" in content_type:
                messages = parse_sse(reply.text)
            else:
                messages = [json.loads(reply.text)] if reply.text.strip() else []
        except ValueError:
            raise self._protocol_error(
                "sent a reply that is not readable data", detail=f"bad JSON ({content_type})"
            ) from None
        message = _pick_response(messages, request_id)
        if message is None:
            raise self._protocol_error("sent no answer to the request", detail="no response")
        return _scrub(message, call.secrets)

    def _result_of(self, message: Mapping[str, Any], method: str) -> Any:
        """Return a response's ``result``, or raise its ``error`` as a typed one.

        Raises:
            McpToolError: A ``tools/call`` error the model can fix.
            McpProtocolError: Any other JSON-RPC error.
        """
        error = message.get("error")
        if error is None:
            return message.get("result")
        code = error.get("code") if isinstance(error, Mapping) else None
        text = str(error.get("message") if isinstance(error, Mapping) else error or "")[:1000]
        if method == _TOOLS_CALL and code in _ARGUMENT_ERROR_CODES:
            raise McpToolError(
                f"{self.spec.title} refused that tool name or its arguments.",
                server=self.spec.key,
                text=text,
            )
        raise self._protocol_error(
            "returned an error", detail=f"{method} JSON-RPC error {code}: {text[:200]!r}"
        )

    # -- error construction ---------------------------------------------------

    def _side(self) -> str:
        """The sentence that places an outage with whoever runs the server."""
        owner = f"{self.spec.provider}'s" if self.spec.provider else "the service's"
        return f"The fault is on {owner} side, not in your setup."

    def _unreachable(self, detail: str) -> McpUnreachable:
        return McpUnreachable(
            f"{self.spec.title} is not answering right now. {self._side()} Try again in a "
            "minute or two.",
            server=self.spec.key,
            detail=detail,
        )

    def _timed_out(self, detail: str) -> McpTimedOut:
        return McpTimedOut(
            f"{self.spec.title} took too long to answer. {self._side()} Try again in a "
            "minute or two.",
            server=self.spec.key,
            detail=detail,
        )

    def _unanswered(self, detail: str) -> McpUnanswered:
        return McpUnanswered(
            f"{self.spec.title} took the request and did not answer within "
            f"{int(self.spec.call_deadline_s)} seconds. It may still be running it, so OpenAlgo "
            "did not send it again.",
            server=self.spec.key,
            detail=detail,
        )

    def _lost(self, detail: str) -> McpUnreachable:
        return McpUnreachable(
            f"{self.spec.title} failed after it received the request, so it may have run it "
            f"anyway. OpenAlgo did not send it again. {self._side()}",
            server=self.spec.key,
            detail=detail,
            may_have_run=True,
        )

    def _busy(self, detail: str) -> McpBusy:
        return McpBusy(
            "This platform's web server was too busy to send the request. Nothing was "
            "changed; try again in a moment.",
            server=self.spec.key,
            detail=detail,
        )

    def _protocol_error(
        self, what: str, *, detail: str = "", status: int = 0, challenge: str = ""
    ) -> McpProtocolError:
        return McpProtocolError(
            f"{self.spec.title} {what}. The service may have changed; if this keeps "
            "happening, report it so the integration can be updated.",
            server=self.spec.key,
            detail=detail or what,
            status=status,
            challenge=challenge,
        )


def _content_text(content: Any) -> str:
    """Join a ``tools/call`` result's content items into text.

    Args:
        content: ``result.content``, a list of typed items.

    Returns:
        The text items joined with newlines; other item types named in place.
    """
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, Mapping):
            continue
        kind = item.get("type")
        if kind == "text":
            parts.append(str(item.get("text") or ""))
        elif kind == "resource":
            resource = item.get("resource")
            if isinstance(resource, Mapping) and isinstance(resource.get("text"), str):
                parts.append(resource["text"])
            else:
                parts.append("[a binary resource was omitted]")
        elif kind:
            parts.append(f"[{kind} content was omitted]")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Module state: one client per registered server
# ---------------------------------------------------------------------------

_clients_lock = real_threading.Lock()
_clients: dict[str, McpClient] = {}


def _stored_headers(spec: McpServerSpec) -> HeadersFn:
    """Read a connector's header values from ``ag_secret`` when an operation starts.

    Security invariant: the values are sent only while the row is still at the
    revision this client was built for, so a key saved for a new address never
    goes to the old one.
    """

    def read() -> Mapping[str, str]:
        from services.agent.mcp import store

        try:
            return store.header_values(spec.key, spec.header_names, revision=spec.revision)
        except store.ConnectorChanged:
            raise _changed(spec) from None

    return read


def _sign_in_needed(spec: McpServerSpec, *, expired: bool = False) -> McpSignInNeeded:
    if expired:
        message = (
            f"OpenAlgo lost access to {spec.title}: its sign-in stopped working, so nothing "
            f"was sent. Reconnect {spec.title} on its page in Agent settings, Connectors."
        )
    else:
        message = (
            f"{spec.title} needs a sign-in before the agent can use it, so nothing was sent. "
            f"Sign in to {spec.title} on its page in Agent settings, Connectors."
        )
    return McpSignInNeeded(message, expired=expired, server=spec.key, detail="sign-in needed")


def _oauth_sign_in(spec: McpServerSpec) -> SignIn:
    """A custom connector's OAuth sign-in, read through the hub when the caller is the agent's thread."""
    from services.agent.mcp import oauth

    def token() -> str | None:
        try:
            return oauth.on_hub(oauth.access_token, spec.key, spec.url)
        except oauth.SignInNeeded as exc:
            raise _sign_in_needed(spec, expired=exc.expired) from None
        except oauth.RenewUnavailable:
            raise McpBusy(
                f"The sign-in for {spec.title} has expired and its sign-in server did not renew "
                "it just now. Nothing was sent; try again in a minute.",
                server=spec.key,
                detail="token renewal unavailable",
            ) from None
        except Exception as exc:
            logger.error(
                "Could not read the sign-in of MCP connector %s: %s", spec.key, type(exc).__name__
            )
            raise McpBusy(
                f"OpenAlgo could not read the saved sign-in for {spec.title}. Nothing was sent; "
                "try again in a moment.",
                server=spec.key,
                detail="sign-in unreadable",
            ) from None

    def refused(sent: str) -> str:
        try:
            return str(oauth.on_hub(oauth.token_refused, spec.key, spec.url, sent))
        except Exception as exc:
            logger.error(
                "Could not renew the sign-in of MCP connector %s: %s", spec.key, type(exc).__name__
            )
            return "unknown"

    def renewed_refused(sent: str) -> None:
        try:
            oauth.on_hub(oauth.renewed_token_refused, spec.key, spec.url, sent)
        except Exception as exc:
            logger.error(
                "Could not end the refused sign-in of MCP connector %s: %s",
                spec.key,
                type(exc).__name__,
            )

    return SignIn(token=token, refused=refused, renewed_refused=renewed_refused)


def _changed(spec: McpServerSpec) -> McpConnectorChanged:
    return McpConnectorChanged(
        f"{spec.title} was changed or switched off in settings while this message was "
        "running, so nothing was sent to it. It is used again from the next message.",
        server=spec.key,
        detail="connector changed during the turn",
    )


def get_client(key: str) -> McpClient | None:
    """The shared client for one connector, enabled or not, built on first use.

    Bounded by the registry: a key that names no connector builds nothing. A
    client is kept while its connector's spec is unchanged, so the registry's
    periodic rebuild keeps its session, breaker and caches; a changed address,
    header or limit builds a new one.

    Args:
        key: The connector key.

    Returns:
        The client, or None for an unknown key.
    """
    connector = connector_by_key(key)
    if connector is None:
        return None
    return _shared_client(connector.spec)


def _shared_client(spec: McpServerSpec) -> McpClient:
    with _clients_lock:
        client = _clients.get(spec.key)
        if client is None or client.spec != spec:
            client = McpClient(
                spec,
                headers=_stored_headers(spec) if spec.header_names else None,
                sign_in=_oauth_sign_in(spec) if spec.oauth else None,
            )
            _clients[spec.key] = client
        return client


def trial_client(spec: McpServerSpec, headers: Mapping[str, str] | None = None) -> McpClient:
    """A client nobody keeps, for a connector not saved yet or about to be saved differently.

    Args:
        spec: The connector as it would be saved.
        headers: The header values to send, as the trader typed them.
    """
    values = dict(headers or {})
    return McpClient(
        spec,
        headers=(lambda: values) if values else None,
        sign_in=_oauth_sign_in(spec) if spec.oauth else None,
        post=_checked_post,
    )


def client_for(connector: Connector) -> McpClient:
    """The shared client for exactly this connector, as a turn's toolkit was built with it.

    Security invariant: a turn keeps the connectors and trust it started with,
    so it may call a connector only while that is still what is saved. An
    edit (a new address or key), a change of trust, switching it off or
    deleting it ends the turn's use of it.

    Args:
        connector: The connector from the toolkit.

    Returns:
        The client.

    Raises:
        McpConnectorChanged: The connector saved now is not this one, or is off.
    """
    live = connector_by_key(connector.key)
    if live is None or not live.enabled or live != connector:
        raise _changed(connector.spec)
    return _shared_client(connector.spec)


def peek_client(key: str) -> McpClient | None:
    """The client already built for ``key``, or None. Never builds one."""
    with _clients_lock:
        return _clients.get(str(key))


def forget_client(key: str) -> None:
    """Drop one connector's client, for a connector that was deleted."""
    with _clients_lock:
        _clients.pop(str(key), None)


def reset_clients() -> None:
    """Drop every client, and with it every session, breaker and cache. For tests."""
    with _clients_lock:
        _clients.clear()
    _address_checks.clear()


def check_servers(keys: list[str] | tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """Test the connection to registered servers, one after another.

    Each test initialises a fresh session and lists the tools, bypassing the
    breaker and the caches. Sequential on purpose: two requests to the same
    gateway at once prove nothing more than one.

    Args:
        keys: Servers to test. None tests every registered server.

    Returns:
        One :meth:`ServerCheck.as_dict` per server, in registry order. Never
        raises.
    """
    wanted = None if keys is None else {str(key).strip().lower() for key in keys}
    results: list[dict[str, Any]] = []
    for spec in registered_servers():
        if wanted is not None and spec.key not in wanted:
            continue
        client = get_client(spec.key)
        if client is None:  # pragma: no cover - the spec came from the registry
            continue
        try:
            check = client.check()
        except Exception:
            logger.exception("MCP connection test for %s raised", spec.key)
            check = ServerCheck(
                key=spec.key,
                title=spec.title,
                ok=False,
                latency_ms=0,
                message=f"The test for {spec.title} could not be run. Try again in a moment.",
            )
        level = logger.info if check.ok else logger.warning
        level(
            "MCP connection test %s: ok=%s latency_ms=%d tools=%d",
            spec.key,
            check.ok,
            check.latency_ms,
            check.tool_count,
        )
        results.append(check.as_dict())
    return results
