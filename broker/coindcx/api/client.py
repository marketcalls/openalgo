"""One place that talks HTTP to CoinDCX: signed private calls and public reads."""

import time

from broker.coindcx.api.baseurl import (
    build_signed_request,
    get_api_secret,
    get_public_url,
    get_url,
)
from broker.coindcx.api.rate_limiter import MAX_RETRIES, consume, retry_delay
from utils.broker_backpressure import cap_server_delay
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


class CoinDCXError(Exception):
    """The broker refused a request or returned something unusable."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def error_message(data, status_code: int | None = None, text: str = "") -> str:
    """The broker's own words for a failure."""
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


def _send(method, url, clock, build):
    """Run one request with 429 retry. `build` returns (kwargs) afresh per attempt
    so a signed body always carries a current timestamp."""
    client = get_httpx_client()
    response = None
    for attempt in range(MAX_RETRIES + 1):
        consume(clock)  # may raise BrokerBusyError: never swallow it
        response = client.request(method, url, **build())
        if response.status_code != 429:
            break
        if attempt >= MAX_RETRIES:
            break
        delay = cap_server_delay(retry_delay(attempt), "order" if clock == "order" else "data")
        if delay is None:
            break
        logger.warning(f"CoinDCX HTTP 429 on {url.split('?')[0]}; retrying in {delay:.0f}s")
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
):
    """Signed call. Returns (status_code, parsed_json_or_None, raw_text).

    The signature covers the JSON body, so GET calls also carry one (the docs
    send `timestamp` in a GET body for the futures wallet endpoints).
    """
    secret = get_api_secret()
    url = get_url(endpoint)

    def build():
        json_body, headers = build_signed_request(body or {}, auth, secret)
        return {"content": json_body, "headers": headers, "timeout": timeout}

    response = _send(method.upper(), url, clock, build)
    data, text = _parse(response)
    if response.status_code != 200:
        logger.error(
            f"CoinDCX {method.upper()} {endpoint} -> HTTP {response.status_code}: "
            f"{error_message(data, response.status_code, text)}"
        )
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
