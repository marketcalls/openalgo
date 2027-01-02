"""Short timeout and fixed-label logging for selected Zerodha reads."""

import math
import os
import time
from typing import Any

import httpx

from utils.httpx_client import get_read_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

DEFAULT_READ_TIMEOUT_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 5.0
SLOW_READ_WARNING_SECONDS = 3.0


def read_timeout_seconds() -> float:
    """Return the configured read timeout, defaulting safely on bad values."""
    try:
        seconds = float(
            os.environ.get("ZERODHA_READ_TIMEOUT_SECONDS", DEFAULT_READ_TIMEOUT_SECONDS)
        )
    except (TypeError, ValueError):
        return DEFAULT_READ_TIMEOUT_SECONDS
    return seconds if math.isfinite(seconds) and seconds > 0 else DEFAULT_READ_TIMEOUT_SECONDS


def get_read(
    url: str, headers: dict[str, str], label: str, *, client: Any = None
) -> httpx.Response:
    """Make one GET in the isolated read pool with a short socket-read timeout."""
    client = client or get_read_httpx_client()
    existing = getattr(client, "timeout", None) or httpx.Timeout(120.0)
    timeout = httpx.Timeout(
        read_timeout_seconds(),
        connect=CONNECT_TIMEOUT_SECONDS,
        write=existing.write,
        pool=existing.pool,
    )
    started = time.monotonic()
    try:
        response = client.get(url, headers=headers, timeout=timeout)
    except (httpx.TimeoutException, httpx.TransportError):
        logger.warning("Zerodha read failed label=%s", label)
        raise

    elapsed = time.monotonic() - started
    if elapsed >= SLOW_READ_WARNING_SECONDS:
        logger.warning("Zerodha read slow label=%s elapsed_seconds=%.2f", label, elapsed)
    return response
