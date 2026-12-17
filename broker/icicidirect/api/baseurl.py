"""Breeze hosts, request signing and the one request path every module uses.

Breeze signs each request with ``X-Checksum = "token " + sha256(timestamp + body +
secret_key)``. The body string that is hashed is the exact string that is sent,
so it is serialised once here and never rebuilt by a caller. Bodies travel on GET
and DELETE too, which Breeze requires. The customer-details login call and the v2
historical call are not signed, as the Breeze SDK sends them.
"""

import hashlib
import json
import os
from datetime import UTC, datetime
from typing import Any

import httpx

from broker.icicidirect.api.errors import (
    BAD_REPLY,
    KEYS_MISSING,
    NOT_COMPLETED,
    UNREACHABLE,
    BreezeError,
    message_for_broker_error,
)
from broker.icicidirect.api.pacer import acquire_slot
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

API_V1 = "https://api.icicidirect.com/breezeapi/api/v1/"
API_V2 = "https://breezeapi.icicidirect.com/api/v2/"
REQUEST_TIMEOUT = 30.0


def app_keys() -> tuple[str, str]:
    """Return the AppKey and secret key, read now and never cached.

    Raises:
        BreezeError: either key is not saved.
    """
    key = (os.getenv("BROKER_API_KEY") or "").strip()
    secret = (os.getenv("BROKER_API_SECRET") or "").strip()
    if not key or not secret:
        raise BreezeError(KEYS_MISSING)
    return key, secret


def serialise_body(body: dict[str, Any] | None) -> str:
    """The one serialisation of a body: compact JSON, hashed and sent as-is."""
    return json.dumps(body if body is not None else {}, separators=(",", ":"))


def utc_timestamp(now: datetime | None = None) -> str:
    """ICICI Direct's timestamp form, for example ``2025-02-05T03:45:00.000Z``."""
    current = now if now is not None else datetime.now(UTC)
    return current.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def checksum(timestamp: str, body: str, secret_key: str) -> str:
    """The digest ICICI Direct checks: SHA-256 over timestamp, body and secret key."""
    return hashlib.sha256((timestamp + body + secret_key).encode("utf-8")).hexdigest()


def _send(
    method: str,
    url: str,
    headers: dict[str, str],
    content: str,
    params: dict[str, str] | None = None,
) -> httpx.Response:
    client = get_httpx_client()
    try:
        return client.request(
            method,
            url,
            headers=headers,
            content=content.encode("utf-8"),
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
    except httpx.HTTPError as exc:
        logger.exception(f"ICICI Direct {method} request failed: {type(exc).__name__}")
        raise BreezeError(UNREACHABLE) from exc


def parse_reply(response: httpx.Response) -> dict[str, Any]:
    """Return the reply's JSON object, or raise the trader sentence for its failure."""
    try:
        payload = response.json()
    except ValueError as exc:
        logger.error(f"ICICI Direct reply was not JSON (HTTP {response.status_code})")
        raise BreezeError(BAD_REPLY) from exc
    if not isinstance(payload, dict):
        logger.error("ICICI Direct reply was not a JSON object")
        raise BreezeError(BAD_REPLY)
    status = payload.get("Status")
    error = payload.get("Error")
    if error or (status is not None and status != 200):
        logger.warning(f"ICICI Direct refused a request (status {status})")
        raise BreezeError(message_for_broker_error(error if isinstance(error, str) else None))
    # A failure answer with no Breeze envelope is a failed read, never an empty
    # book: a book reads as empty only through a Success field that is present.
    if not 200 <= response.status_code < 300:
        logger.error(f"ICICI Direct answered HTTP {response.status_code}")
        raise BreezeError(NOT_COMPLETED)
    if "Success" not in payload:
        logger.error("ICICI Direct reply carried no Success field")
        raise BreezeError(BAD_REPLY)
    return payload


def signed_request(
    method: str,
    endpoint: str,
    session_token: str,
    body: dict[str, Any] | None = None,
    *,
    kind: str = "data",
) -> dict[str, Any]:
    """Send one signed request to the v1 API and return the parsed reply.

    Args:
        method: ``GET``, ``POST``, ``PUT`` or ``DELETE``.
        endpoint: Path under the v1 base, for example ``"order"``.
        session_token: The stored base64 session token (``X-SessionToken``).
        body: The request body; ``None`` sends ``{}``, as the SDK does.
        kind: ``"data"`` or ``"order"`` (the order pacer also applies).

    Raises:
        BreezeError: the keys are missing, the request did not complete, or the
            broker refused it.
        BrokerBusyError: the pacer refused the wait under gthread.
    """
    key, secret = app_keys()
    acquire_slot(kind)
    payload = serialise_body(body)
    timestamp = utc_timestamp()
    headers = {
        "Content-Type": "application/json",
        "X-Checksum": "token " + checksum(timestamp, payload, secret),
        "X-Timestamp": timestamp,
        "X-AppKey": key,
        "X-SessionToken": session_token,
    }
    response = _send(method, API_V1 + endpoint, headers, payload)
    return parse_reply(response)


def unsigned_request(
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send one request the Breeze SDK does not sign and return the parsed reply."""
    acquire_slot("data")
    payload = serialise_body(body) if body is not None else ""
    response = _send(method, url, headers, payload, params=params)
    return parse_reply(response)
