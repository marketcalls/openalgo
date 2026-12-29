"""
Shared httpx client module with connection pooling support for all broker APIs
with automatic protocol negotiation (HTTP/2 when available, HTTP/1.1 fallback)
"""

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Optional

import httpx

from utils.lazy import LazyInit
from utils.logging import get_logger

# Set up logging
logger = get_logger(__name__)

#: Seconds a request may wait for a free connection when all 100 are in use,
#: under the gthread worker only. Waiting happens before a byte is sent, so
#: giving up cannot duplicate an order; it turns pool saturation into a prompt
#: error instead of a two-minute hang on one of a fixed number of threads.
#: Under eventlet and the dev server the pool wait keeps the overall timeout.
GTHREAD_POOL_TIMEOUT_SECONDS = 10.0

REQUEST_TIMEOUT_SECONDS = 120.0

#: Shown when an order was sent but the broker's reply never arrived.
UNANSWERED_ORDER_MESSAGE = (
    "The connection to the broker dropped after the order was sent, so it may "
    "have been placed. Check the order book before placing it again."
)

# A read can simply be sent again: it changes nothing at the broker, and the
# connection that failed has been dropped, so the second try opens a new one.
# Timeouts are left out, since retrying one would double an already long wait.
_RETRYABLE_READ_ERRORS = (httpx.NetworkError, httpx.RemoteProtocolError)
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Raised when no connection to the broker was made, so it never saw the request.
# Any other error on a write means it may have arrived. LocalProtocolError is
# not one of these: httpcore 1.x also raises it for an answer it cannot read,
# such as one that shares a packet with the HTTP/2 GOAWAY before it.
_NOT_SENT_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
    httpx.ProxyError,
)

# Writes sent but never answered, for the code that is watching this thread.
# threading.local is per greenlet under eventlet and per thread otherwise,
# which is the unit a broker call runs in under every worker.
_watch = threading.local()


@contextmanager
def watch_for_unanswered_writes():
    """Collect writes made in this thread whose response was lost.

    A non-empty list after a failed order means the order may have reached the
    broker (issues #2067, #2293): on Windows a read on the shared HTTP/2
    connection can fail with WinError 10035 after the broker accepted it.
    Brokers handle that error in different ways, some returning an error
    response and some raising, so the service layer asks here instead.

    Yields:
        list[str]: "METHOD host" for each write sent and not answered.
    """
    previous = getattr(_watch, "lost", None)
    lost: list[str] = []
    _watch.lost = lost
    try:
        yield lost
    finally:
        _watch.lost = previous


@dataclass(frozen=True)
class BrokerAnswer:
    """What came back for one request to a broker.

    Attributes:
        is_write: Whether the request could change something at the broker.
        target: The path and query it was sent to.
        status: The HTTP status, or None when no whole answer arrived.
        body: The decoded body. It and the query can hold a token: never log them.
        was_sent: False when the broker cannot have received the request.
        is_price_read: Whether it was made inside :func:`price_read`.
    """

    is_write: bool
    target: str
    status: int | None
    body: bytes = b""
    was_sent: bool = True
    is_price_read: bool = False


@contextmanager
def price_read() -> Iterator[None]:
    """Mark the requests of this thread as reads of a price, whatever their method.

    Many brokers serve quotes over POST. A plugin that reads a price while it
    places an order does it inside this, so that a price that did not arrive
    is never taken for an order without an answer.
    """
    previous = getattr(_watch, "is_price_read", False)
    _watch.is_price_read = True
    try:
        yield
    finally:
        _watch.is_price_read = previous


@contextmanager
def watch_for_answers() -> Iterator[list[BrokerAnswer]]:
    """Collect what brokers answer to the requests this thread makes.

    A plugin may turn an answer it cannot read into an ordinary error, so its
    result does not say whether an order was refused or may have been placed.
    The answer does. Outside a watch no answer is read here.

    Yields:
        list[BrokerAnswer]: One entry per request. It is there from before the
            request goes out, without a status until the whole answer is.
    """
    previous = getattr(_watch, "answers", None)
    answers: list[BrokerAnswer] = []
    _watch.answers = answers
    try:
        yield answers
    finally:
        _watch.answers = previous


#: Where a request keeps its entry of :func:`watch_for_answers`.
_ENTRY = "openalgo_answer"


def _expect_answer(request: httpx.Request) -> None:
    """Record for a watch in this thread that ``request`` is about to go out."""
    answers = getattr(_watch, "answers", None)
    if answers is None:
        return
    request.extensions[_ENTRY] = (answers, len(answers))
    answers.append(
        BrokerAnswer(
            is_write=request.method not in _READ_METHODS,
            target=request.url.raw_path.decode("ascii", "replace"),
            status=None,
            is_price_read=getattr(_watch, "is_price_read", False),
        )
    )


def _update_answer(request: httpx.Request, **known: object) -> None:
    entry = request.extensions.get(_ENTRY)
    if entry is not None:
        answers, index = entry
        answers[index] = replace(answers[index], **known)


def _note_answer(response: httpx.Response) -> None:
    """Response hook: record the whole answer for a watch in this thread."""
    if _ENTRY in response.request.extensions:
        body = response.read()
        _update_answer(response.request, status=response.status_code, body=body)


#: Phrases brokers put in the body when they refuse a token, matched in lower
#: case. Many answer a dead token with HTTP 200 or 400 and one of these, as the
#: plugins handle them: Noren "Session Expired :  Invalid Session Key", Dhan
#: "Invalid_Authentication", the XTS brokers "Invalid Token".
_REFUSED_TOKEN_PHRASES = (
    "tokenexception",
    "invalid_token",
    "invalid token",
    "token expired",
    "session expired",
    "invalid session",
    "invalid access token",
    "invalid_authentication",
)
#: HTTP statuses that refuse a token whatever the body says.
_REFUSED_TOKEN_STATUSES = frozenset({401, 440})
_REFUSED_TOKEN_BODY_LIMIT = 64 * 1024


@contextmanager
def watch_for_refused_token() -> Iterator[list[str]]:
    """Collect broker answers in this thread that refuse the token sent.

    For a caller that must tell a token the broker refused from a check that
    failed for another reason (a timeout, a rate limit, an outage): the broker
    plugins turn both into the same empty or error result. Only an HTTP 401 or
    440, or a body naming the token or session as invalid or expired, counts.
    A 429, a 5xx and a transport error never do. Outside a watch the response
    hook reads nothing, so every other request is untouched.

    Yields:
        list[str]: "host: reason" for each refusal seen.
    """
    previous = getattr(_watch, "refused", None)
    refused: list[str] = []
    _watch.refused = refused
    try:
        yield refused
    finally:
        _watch.refused = previous


class _ReplayStream(httpx.SyncByteStream):
    """A body whose first chunks were already read: replays them, then the rest."""

    def __init__(
        self, head: list[bytes], rest: Iterator[bytes], inner: httpx.SyncByteStream
    ) -> None:
        self._head = head
        self._rest = rest
        self._inner = inner

    def __iter__(self) -> Iterator[bytes]:
        yield from self._head
        yield from self._rest

    def close(self) -> None:
        self._inner.close()


def _leading_body(response: httpx.Response) -> bytes | None:
    """The first bytes of a reply, read without taking them from its caller.

    Only the start of an unencoded body is read, up to the limit, and the
    response keeps replaying everything that was read, so memory is bounded
    whatever the length (chunked and HTTP/2 replies declare none) and the
    plugin still reads the whole body. An encoded body cannot be scanned
    without decoding all of it, so it is read only when it declares a size
    within the limit; otherwise it is left alone and is not a refusal.
    A transport error while reading propagates as it would from send().
    """
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        try:
            declared = int(response.headers.get("content-length", ""))
        except ValueError:
            return None
        return response.read() if declared <= _REFUSED_TOKEN_BODY_LIMIT else None
    stream = response.stream
    if not isinstance(stream, httpx.SyncByteStream):
        return None
    rest = iter(stream)
    head: list[bytes] = []
    size = 0
    for chunk in rest:
        head.append(chunk)
        size += len(chunk)
        if size >= _REFUSED_TOKEN_BODY_LIMIT:
            break
    response.stream = _ReplayStream(head, rest, stream)
    return b"".join(head)[:_REFUSED_TOKEN_BODY_LIMIT]


def _refused_token_reason(response: httpx.Response) -> str | None:
    """Why ``response`` refuses the token it was sent with, or None."""
    status = response.status_code
    if status in _REFUSED_TOKEN_STATUSES:
        return f"status {status}"
    if status == 429 or status >= 500:
        return None
    body = _leading_body(response)
    if body is None:
        return None
    body = body.decode("utf-8", errors="replace").lower()
    for phrase in _REFUSED_TOKEN_PHRASES:
        if phrase in body:
            return phrase
    return None


def _note_refused_token(response: httpx.Response) -> None:
    """Response hook: record a token refusal for a watch in this thread."""
    refused = getattr(_watch, "refused", None)
    if refused is None:
        return
    reason = _refused_token_reason(response)
    if reason is not None:
        refused.append(f"{response.request.url.host}: {reason}")


def request_may_have_been_sent(error: httpx.TransportError) -> bool:
    """Whether a failed write may have reached its remote endpoint."""
    return not isinstance(error, _NOT_SENT_ERRORS)


class _BrokerTransport(httpx.HTTPTransport):
    """Retries a broken read once, and records a broken write instead."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        _expect_answer(request)
        try:
            return self._answer(request)
        except _NOT_SENT_ERRORS:
            _update_answer(request, was_sent=False)
            raise

    def _answer(self, request: httpx.Request) -> httpx.Response:
        try:
            return super().handle_request(request)
        except _RETRYABLE_READ_ERRORS as e:
            if request.method not in _READ_METHODS:
                self._record_unanswered(request, e)
                raise
            logger.warning(f"{request.method} to {request.url.host} failed ({e}), retrying once")
            return super().handle_request(request)
        except httpx.TransportError as e:
            if request.method not in _READ_METHODS:
                self._record_unanswered(request, e)
            raise

    @staticmethod
    def _record_unanswered(request: httpx.Request, error: Exception) -> None:
        if isinstance(error, httpx.TransportError) and not request_may_have_been_sent(error):
            return
        logger.error(f"{request.method} to {request.url.host} sent but not answered: {error}")
        lost = getattr(_watch, "lost", None)
        if lost is not None:
            lost.append(f"{request.method} {request.url.host}")


class StaticProxyUnreachableError(httpx.ProxyError):
    """Raised when OPENALGO_STATIC_PROXY is configured but unreachable."""


_EGRESS_IP_CHECK_URL_DEFAULT = "https://api.ipify.org"


def _get_static_proxy_url() -> str:
    return os.getenv("OPENALGO_STATIC_PROXY", "").strip()


def should_use_static_proxy(url: str) -> bool:
    proxy = _get_static_proxy_url()
    if not proxy:
        return False
    if os.getenv("OPENALGO_STATIC_PROXY_ALL", "FALSE").strip().upper() == "TRUE":
        return True
    raw_patterns = os.getenv(
        "OPENALGO_STATIC_PROXY_MATCH",
        "PlaceOrder,ModifyOrder,CancelOrder,ExitSNOOrder,Login,QuickAuth",
    )
    patterns = [p.strip().lower() for p in raw_patterns.split(",") if p.strip()]
    url_lower = url.lower()
    return any(p in url_lower for p in patterns)


def log_static_proxy_egress_ip(timeout: float = 3.0) -> Optional[str]:
    """Best-effort log of the egress IP seen through OPENALGO_STATIC_PROXY.

    Creates a short-lived proxied client so the check always traverses the
    static proxy regardless of OPENALGO_STATIC_PROXY_MATCH patterns, and
    never raises so an IP-echo outage cannot block broker login.
    """
    static_proxy = _get_static_proxy_url()
    if not static_proxy:
        return None
    check_url = os.getenv("OPENALGO_EGRESS_IP_URL", _EGRESS_IP_CHECK_URL_DEFAULT).strip()
    try:
        with httpx.Client(
            proxy=static_proxy,
            trust_env=False,
            timeout=timeout,
            verify=True,
        ) as probe:
            resp = probe.get(check_url)
            resp.raise_for_status()
            egress_ip = resp.text.strip()
            if egress_ip:
                logger.info("Static proxy egress IP confirmed: %s", egress_ip)
                return egress_ip
    except Exception as exc:
        logger.warning(
            "Could not verify static proxy egress IP via %s (%s); continuing.",
            check_url,
            type(exc).__name__,
        )
    return None


class _SelectiveProxyTransport(httpx.BaseTransport):
    """Routes matching URLs through OPENALGO_STATIC_PROXY and sends others direct.

    Fails closed with :class:`StaticProxyUnreachableError` (a subclass of
    :class:`httpx.ProxyError`, which is in ``_NOT_SENT_ERRORS``) whenever the
    configured proxy cannot be reached, so orders never fall back to direct egress.
    """

    def __init__(self, direct_transport: _BrokerTransport, proxy_transport: _BrokerTransport):
        self._direct = direct_transport
        self._proxy = proxy_transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if should_use_static_proxy(str(request.url)):
            try:
                return self._proxy.handle_request(request)
            except (httpx.ProxyError, httpx.ConnectError, httpx.ConnectTimeout) as exc:
                logger.error(
                    "Static proxy unreachable (%s) for %s %s — failing closed (no direct fallback).",
                    type(exc).__name__,
                    request.method,
                    request.url.host,
                )
                raise StaticProxyUnreachableError(
                    "Static proxy configured via OPENALGO_STATIC_PROXY is unreachable. "
                    "Verify the proxy service is running before retrying; no direct connection was attempted."
                ) from exc
        return self._direct.handle_request(request)

    def close(self) -> None:
        self._direct.close()
        self._proxy.close()


class _BrokerClient(httpx.Client):
    """HTTPX client using the broker transport while retaining env proxy mounts."""

    def _init_transport(
        self,
        verify=True,
        cert=None,
        trust_env=True,
        http1=True,
        http2=False,
        limits=httpx.Limits(),
        transport=None,
    ):
        if transport is not None:
            return transport
        static_proxy = _get_static_proxy_url()
        if static_proxy:
            direct = _BrokerTransport(
                verify=verify,
                cert=cert,
                trust_env=False,
                http1=http1,
                http2=http2,
                limits=limits,
            )
            proxied = _BrokerTransport(
                verify=verify,
                cert=cert,
                trust_env=False,
                http1=http1,
                http2=http2,
                limits=limits,
                proxy=static_proxy,
            )
            return _SelectiveProxyTransport(direct, proxied)
        return _BrokerTransport(
            verify=verify,
            cert=cert,
            trust_env=trust_env,
            http1=http1,
            http2=http2,
            limits=limits,
        )

    def _init_proxy_transport(
        self,
        proxy,
        verify=True,
        cert=None,
        trust_env=True,
        http1=True,
        http2=False,
        limits=httpx.Limits(),
    ):
        return _BrokerTransport(
            verify=verify,
            cert=cert,
            trust_env=trust_env,
            http1=http1,
            http2=http2,
            limits=limits,
            proxy=proxy,
        )


def _build_client() -> httpx.Client:
    client = _create_http_client()
    logger.debug(
        "Created HTTP client with automatic protocol negotiation (HTTP/2 preferred, HTTP/1.1 fallback)"
    )
    return client


# Global httpx client for connection pooling, built once by exactly one caller.
# Two cold threads used to be able to build one each, and the loser's pool was
# discarded without being closed.
_client = LazyInit(_build_client, name="httpx-client")


def get_httpx_client() -> httpx.Client:
    """
    Returns an HTTP client with automatic protocol negotiation.
    The client will use HTTP/2 when the server supports it,
    otherwise automatically falls back to HTTP/1.1.

    Returns:
        httpx.Client: A configured HTTP client with protocol auto-negotiation
    """
    return _client.get()


def get_pool_stats() -> dict | None:
    """Best-effort view of the shared connection pool, for diagnostics.

    Reads httpx's private transport attributes, each guarded, so a release
    that renames one costs that figure and nothing else.

    Returns:
        ``{"connections", "idle", "max_connections"}``, or None before the
        client exists.
    """
    client = _client.peek()
    if client is None:
        return None
    stats: dict = {"connections": None, "idle": None, "max_connections": 100}
    try:
        pool = client._transport._pool
        connections = list(pool.connections)
        stats["connections"] = len(connections)
        stats["idle"] = sum(1 for c in connections if c.is_idle())
    except Exception:
        pass
    return stats


def request(method: str, url: str, **kwargs) -> httpx.Response:
    """
    Make an HTTP request using the shared client with automatic protocol negotiation.

    Args:
        method: HTTP method (GET, POST, etc.)
        url: URL to request
        **kwargs: Additional arguments to pass to the request

    Returns:
        httpx.Response: The HTTP response

    Raises:
        httpx.HTTPError: If the request fails
    """
    import time

    from flask import g

    client = get_httpx_client()

    # Track actual broker API call time for latency monitoring
    broker_api_start = time.time()
    response = client.request(method, url, **kwargs)
    broker_api_end = time.time()

    # Store broker API time in Flask's g object for latency tracking
    if hasattr(g, "latency_tracker"):
        broker_api_time_ms = (broker_api_end - broker_api_start) * 1000
        g.broker_api_time = broker_api_time_ms
        logger.debug(f"Broker API call took {broker_api_time_ms:.2f}ms")

    # Log the actual HTTP version used (info level for visibility)
    if response.http_version:
        logger.info(f"Request used {response.http_version} - URL: {url[:50]}...")

    return response


# Shortcut methods for common HTTP methods
def get(url: str, **kwargs) -> httpx.Response:
    """
    Send a GET request.

    Args:
        url (str): The URL to send the GET request to.
        **kwargs: Additional arguments passed to the underlying request method.

    Returns:
        httpx.Response: The HTTP response from the server.
    """
    return request("GET", url, **kwargs)


def post(url: str, **kwargs) -> httpx.Response:
    """
    Send a POST request.

    Args:
        url (str): The URL to send the POST request to.
        **kwargs: Additional arguments passed to the underlying request method.

    Returns:
        httpx.Response: The HTTP response from the server.
    """
    return request("POST", url, **kwargs)


def put(url: str, **kwargs) -> httpx.Response:
    """
    Send a PUT request.

    Args:
        url (str): The URL to send the PUT request to.
        **kwargs: Additional arguments passed to the underlying request method.

    Returns:
        httpx.Response: The HTTP response from the server.
    """
    return request("PUT", url, **kwargs)


def delete(url: str, **kwargs) -> httpx.Response:
    """
    Send a DELETE request.

    Args:
        url (str): The URL to send the DELETE request to.
        **kwargs: Additional arguments passed to the underlying request method.

    Returns:
        httpx.Response: The HTTP response from the server.
    """
    return request("DELETE", url, **kwargs)


def _create_http_client() -> httpx.Client:
    """
    Create a new HTTP client with automatic protocol negotiation and latency tracking.
    Enables both HTTP/2 and HTTP/1.1, letting httpx choose the best protocol.

    Returns:
        httpx.Client: A configured HTTP client with protocol auto-negotiation and timing hooks
    """
    import os
    import time

    from flask import g

    # Event hooks for tracking broker API timing
    def log_request(request):
        """Hook called before request is sent"""
        request.extensions["start_time"] = time.time()
        from utils.url_redaction import redact_url_credentials

        logger.debug(f"Starting request to {redact_url_credentials(request.url)}")

    def log_response(response):
        """Hook called after response is received"""
        try:
            start_time = response.request.extensions.get("start_time")
            if start_time:
                duration_ms = (time.time() - start_time) * 1000

                # Store broker API time in Flask's g object for latency tracking
                try:
                    from flask import has_request_context

                    if has_request_context() and hasattr(g, "latency_tracker"):
                        g.broker_api_time = duration_ms
                        logger.debug(f"Broker API call took {duration_ms:.2f}ms")
                except (RuntimeError, AttributeError):
                    # Not in Flask request context or g not available
                    pass

                logger.debug(f"Request completed in {duration_ms:.2f}ms")
        except Exception as e:
            logger.exception(f"Error in response hook: {e}")

    try:
        # Detect if running in standalone mode (Docker/production) vs integrated mode (local dev)
        # In standalone mode, disable HTTP/2 to avoid protocol negotiation issues
        app_mode = os.environ.get("APP_MODE", "integrated").strip().strip("'\"")
        is_standalone = app_mode == "standalone"

        # Disable HTTP/2 in standalone/Docker environments to avoid protocol negotiation issues
        http2_enabled = not is_standalone

        from utils.runtime import gthread_active

        # Increased timeout for large historical data requests. The pool wait
        # is bounded separately under gthread; see GTHREAD_POOL_TIMEOUT_SECONDS.
        if gthread_active():
            timeout = httpx.Timeout(REQUEST_TIMEOUT_SECONDS, pool=GTHREAD_POOL_TIMEOUT_SECONDS)
        else:
            timeout = REQUEST_TIMEOUT_SECONDS

        limits = httpx.Limits(
            max_keepalive_connections=40,  # Increased from 20 for multi-strategy environments
            max_connections=100,  # Increased from 50 for 10+ concurrent strategies
            keepalive_expiry=30.0,  # Reduced from 120s to recycle stale connections faster
        )

        client = _BrokerClient(
            http2=http2_enabled,  # Disable HTTP/2 in standalone mode, enable in integrated mode
            http1=True,  # Always enable HTTP/1.1 for compatibility
            timeout=timeout,
            limits=limits,
            # Add verify parameter to handle SSL/TLS issues in standalone mode
            verify=True,  # Can be set to False for debugging SSL issues (not recommended for production)
            # Add event hooks for latency tracking
            event_hooks={
                "request": [log_request],
                "response": [log_response, _note_refused_token, _note_answer],
            },
        )

        if is_standalone:
            logger.debug("Running in standalone mode - HTTP/2 disabled for compatibility")
        else:
            logger.debug("Running in integrated mode - HTTP/2 enabled for optimal performance")

        return client

    except Exception as e:
        logger.exception(f"Failed to create HTTP client: {e}")
        raise


def cleanup_httpx_client() -> None:
    """
    Closes the global httpx client and releases its resources.

    Should be called when the application is shutting down to prevent
    resource leaks.

    Returns:
        None
    """
    closed = []

    def _close(client: httpx.Client) -> None:
        client.close()
        closed.append(True)

    # Under the same lock as creation, so no caller is handed the client while
    # it is being closed.
    _client.reset(close=_close)
    if closed:
        logger.info("Closed HTTP client")
