"""One place that talks HTTP to CoinDCX: signed private calls and public reads."""

import time

import httpx

from broker.coindcx.api.baseurl import (
    build_signed_request,
    get_api_secret,
    get_public_url,
    get_url,
)
from broker.coindcx.api.rate_limiter import (
    LIMITED_MESSAGE,
    MAX_COOLDOWN_WAIT,
    MAX_RETRIES,
    consume,
    penalize,
    reset_strikes,
)
from utils.broker_backpressure import cap_server_delay
from utils.httpx_client import get_httpx_client, request_may_have_been_sent
from utils.logging import get_logger

logger = get_logger(__name__)


UNCONFIRMED_WRITE_MESSAGE = (
    "CoinDCX did not confirm this request, so the order may have been placed, changed or "
    "cancelled already. Check the order book before sending it again."
)


class CoinDCXError(Exception):
    """The broker refused a request or returned something unusable."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def error_message(data, status_code: int | None = None, text: str = "") -> str:
    """The broker's own words for a failure; a rate-limit or a Cloudflare page is
    reported as a sentence a trader can act on, never as the page's HTML."""
    if status_code == 429 or _is_html(text or ""):
        return LIMITED_MESSAGE
    if isinstance(data, dict):
        for key in ("message", "error", "msg"):
            value = data.get(key)
            if value:
                return str(value)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return error_message(data[0], status_code, text)
    if text:
        return text[:200]
    return f"HTTP {status_code}" if status_code else "Unknown CoinDCX error"


def _is_limited(response) -> bool:
    """HTTP 429, or the Cloudflare block page CoinDCX's public host answers with."""
    if response.status_code == 429:
        return True
    return response.status_code in (403, 503) and _is_html(response.text or "")


def _is_unclear(response: httpx.Response, data: object) -> bool:
    """Whether an answer leaves open what became of an order write."""
    return data is None or response.status_code == 408 or response.status_code >= 500


def _is_html(text: str) -> bool:
    return text.lstrip()[:15].lower().startswith(("<!doctype", "<html"))


def _send(method, url, clock, build, is_order_write=False):
    """Run one request. A 429 cools the whole host down (rate_limiter.penalize);
    a short cooldown is waited out once or twice, a long one stops the retries so
    the block is not fed. `build` returns the kwargs afresh per attempt so a
    signed body always carries a current timestamp.

    An order write is sent again only after a 429. A web page with a 403 or 503
    does not prove that the order did not reach CoinDCX."""
    client = get_httpx_client()
    response = None
    for attempt in range(MAX_RETRIES + 1):
        consume(clock)  # may raise BrokerBusyError: never swallow it
        response = client.request(method, url, **build())
        if not _is_limited(response):
            reset_strikes(clock)
            break
        delay = penalize(clock)
        if attempt >= MAX_RETRIES or (is_order_write and response.status_code != 429):
            break
        delay = cap_server_delay(delay, "order" if clock == "order" else "data")
        if delay is None or delay > MAX_COOLDOWN_WAIT:
            break
        logger.warning(f"CoinDCX limited {url.split('?')[0]}; retrying in {delay:.0f}s")
        time.sleep(delay)
    return response


def _parse(response):
    text = response.text or ""
    if not text.strip():
        return None, text
    try:
        return response.json(), text
    except ValueError:
        return None, text


def private_request(
    method: str,
    endpoint: str,
    auth: str,
    body: dict | None = None,
    clock: str = "private",
    timeout: float = 30.0,
    is_order_write: bool = False,
):
    """Signed call. Returns (status_code, parsed_json_or_None, raw_text).

    Pass `is_order_write` for a call that places, changes or cancels an order:
    it is then never sent twice without a clear refusal.

    The signature covers the JSON body, so GET calls also carry one (the docs
    send `timestamp` in a GET body for the futures wallet endpoints).
    """
    secret = get_api_secret()
    url = get_url(endpoint)

    def build():
        json_body, headers = build_signed_request(body or {}, auth, secret)
        return {"content": json_body, "headers": headers, "timeout": timeout}

    try:
        response = _send(method.upper(), url, clock, build, is_order_write)
    except httpx.TransportError as e:
        if not (is_order_write and request_may_have_been_sent(e)):
            raise
        logger.error(f"CoinDCX {method.upper()} {endpoint} got no answer: {e}")
        return 504, {"status": "error", "message": UNCONFIRMED_WRITE_MESSAGE}, ""
    data, text = _parse(response)
    if response.status_code != 200:
        logger.error(
            f"CoinDCX {method.upper()} {endpoint} -> HTTP {response.status_code}: "
            f"{error_message(data, response.status_code, text)}"
        )
    if is_order_write and response.status_code != 429 and _is_unclear(response, data):
        status = response.status_code if response.status_code >= 400 else 502
        return status, {"status": "error", "message": UNCONFIRMED_WRITE_MESSAGE}, ""
    return response.status_code, data, text


def public_get(url: str, params: dict | None = None, host: str = "api", timeout: float = 20.0):
    """Unsigned GET. `url` may be a path (joined to the chosen host) or a full URL.

    Returns (status_code, parsed_json_or_None, raw_text).
    """
    if url.startswith("http"):
        full = url
    else:
        full = get_url(url) if host == "api" else get_public_url(url)
    clock = "public" if host == "public" or "public.coindcx.com" in full else "private"

    def build():
        kwargs = {"timeout": timeout}
        if params:
            kwargs["params"] = params
        return kwargs

    response = _send("GET", full, clock, build)
    data, text = _parse(response)
    return response.status_code, data, text
