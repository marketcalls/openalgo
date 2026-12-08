"""The HTTP requests of an MCP sign-in: metadata, registration, tokens.

Every request goes out on the shared ``utils.httpx_client`` client from the
world that owns it (``utils.real_threading.run_on_hub``), never follows a
redirect, and reads at most :data:`MAX_BODY_BYTES` of the answer. Only plain
data crosses back. Nothing here logs a URL's query, a form field or a body.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "MAX_BODY_BYTES",
    "Answer",
    "NoAnswer",
    "NotSent",
    "get_json",
    "post_form",
    "post_json",
]

MAX_BODY_BYTES = 65_536
DISCOVERY_TIMEOUT_S = 5.0
REQUEST_TIMEOUT_S = 10.0
_HUB_GRACE_S = 2.0


class NotSent(Exception):
    """The request never left this computer, so the server saw nothing."""


class NoAnswer(Exception):
    """The request may have reached the server, but no answer came back."""


@dataclass(frozen=True)
class Answer:
    """One answer, as plain data.

    Attributes:
        status: HTTP status.
        body: The JSON object it carried, or empty when it carried none.
        headers: Response headers, names lower-cased.
    """

    status: int
    body: Mapping[str, Any] = field(default_factory=dict, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class _Raw:
    status: int
    headers: dict[str, str]
    data: bytes | None


def _exchange(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    content: bytes | None,
    timeout_s: float,
) -> _Raw:
    started: dict[str, bool] = {}

    def send() -> _Raw:
        from utils.httpx_client import get_httpx_client

        started["sent"] = True
        chunks: list[bytes] = []
        size = 0
        with get_httpx_client().stream(
            method,
            url,
            content=content,
            headers=dict(headers),
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=False,
        ) as response:
            data: bytes | None = None
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BODY_BYTES:
                    break
                chunks.append(chunk)
            else:
                data = b"".join(chunks)
            return _Raw(
                status=response.status_code,
                headers={name.lower(): value for name, value in response.headers.items()},
                data=data,
            )

    try:
        return real_threading.run_on_hub(send, timeout=timeout_s * 2 + _HUB_GRACE_S)
    except httpx.TransportError as exc:
        from utils.httpx_client import request_may_have_been_sent

        if request_may_have_been_sent(exc):
            raise NoAnswer(type(exc).__name__) from None
        raise NotSent(type(exc).__name__) from None
    except real_threading.HubQueueFull:
        raise NotSent("hub queue full") from None
    except TimeoutError:
        if started.get("sent"):
            raise NoAnswer("hub wait ran out") from None
        raise NotSent("hub never started the request") from None


def _json_object(data: bytes | None) -> dict[str, Any]:
    if not data:
        return {}
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def get_json(url: str) -> dict[str, Any] | None:
    """One metadata document: a JSON object from a 200, or None for anything else.

    The caller checks ``url`` is allowed before calling.
    """
    try:
        raw = _exchange(
            "GET",
            url,
            headers={"Accept": "application/json"},
            content=None,
            timeout_s=DISCOVERY_TIMEOUT_S,
        )
    except (NotSent, NoAnswer) as exc:
        logger.info("MCP sign-in metadata could not be fetched: %s", exc)
        return None
    if raw.status != 200 or raw.data is None:
        return None
    parsed = _json_object(raw.data)
    return parsed or None


def post_form(
    url: str,
    fields: Mapping[str, str],
    *,
    authorization: str | None = None,
) -> Answer:
    """POST an ``application/x-www-form-urlencoded`` body, as a token endpoint takes it.

    Args:
        url: The endpoint.
        fields: The form fields.
        authorization: An ``Authorization`` header value, for HTTP Basic
            client authentication.

    Raises:
        NotSent: The request never left.
        NoAnswer: It may have been sent, and no answer came back.
    """
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    if authorization:
        headers["Authorization"] = authorization
    raw = _exchange(
        "POST",
        url,
        headers=headers,
        content=urlencode(dict(fields)).encode("ascii"),
        timeout_s=REQUEST_TIMEOUT_S,
    )
    return Answer(status=raw.status, body=_json_object(raw.data), headers=raw.headers)


def post_json(url: str, body: Mapping[str, Any], *, accept: str = "application/json") -> Answer:
    """POST a JSON body.

    Raises:
        NotSent: The request never left.
        NoAnswer: It may have been sent, and no answer came back.
    """
    raw = _exchange(
        "POST",
        url,
        headers={"Content-Type": "application/json", "Accept": accept},
        content=json.dumps(dict(body), separators=(",", ":")).encode("utf-8"),
        timeout_s=REQUEST_TIMEOUT_S,
    )
    return Answer(status=raw.status, body=_json_object(raw.data), headers=raw.headers)
