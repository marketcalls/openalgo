"""Requests the suite sends to the built app, each from a new remote address and bounded in time.

A probe never reads a streamed body, and one that does not answer within its
time is recorded as a timeout rather than hanging the run. Each probe comes
from an address of its own in 198.18.0.0/15 (set aside for benchmarks), so the
app's ban on an address that sends too many bad keys or unknown paths never
turns a later probe's answer into a ban.
"""

from __future__ import annotations

import ipaddress
import itertools
import json
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from flask.testing import FlaskClient

PROBE_SECONDS = 15.0
_PROBE_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_BODY_CHARS = 400


@dataclass(frozen=True)
class Answer:
    """What a probe saw: the status, where it was sent, and the start of the body."""

    status: int
    location: str = ""
    content_type: str = ""
    body: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    cookies: tuple[str, ...] = ()
    error: str = ""

    @property
    def payload(self) -> Any:
        """The body as JSON, or None when it is not JSON."""
        if "json" not in self.content_type:
            return None
        try:
            return json.loads(self.body)
        except ValueError:
            return None

    def short(self) -> str:
        where = f" -> {self.location}" if self.location else ""
        text = self.error or self.body[:120].replace("\n", " ")
        return f"{self.status}{where} {text}".strip()


def remote_addresses() -> Iterator[str]:
    """A new address for every probe."""
    for host in itertools.islice(_PROBE_NETWORK.hosts(), 1, None):
        yield str(host)


_ADDRESSES = remote_addresses()
_ADDRESS_LOCK = threading.Lock()


def next_address() -> str:
    with _ADDRESS_LOCK:
        return next(_ADDRESSES)


def _answer(response: Any) -> Answer:
    content_type = response.headers.get("Content-Type", "")
    body = ""
    if "event-stream" not in content_type:
        body = response.get_data(as_text=False)[:_BODY_CHARS].decode("utf-8", "replace")
    cookies = tuple(response.headers.getlist("Set-Cookie"))
    return Answer(
        status=response.status_code,
        location=response.headers.get("Location", ""),
        content_type=content_type,
        body=body,
        headers=dict(response.headers),
        cookies=cookies,
    )


class FormBody(dict[str, Any]):
    """A write's body to send form encoded, as an OAuth client does, rather than as JSON."""


def send(
    client: FlaskClient,
    method: str,
    url: str,
    *,
    body: Any = None,
    headers: Mapping[str, str] | None = None,
    seconds: float = PROBE_SECONDS,
) -> Answer:
    """``method url`` through the test client; a JSON ``body`` for a write, a query for a read.

    A :class:`FormBody` is sent form encoded.
    """
    box: dict[str, Answer] = {}
    options: dict[str, Any] = {
        "method": method,
        "headers": dict(headers or {}),
        "environ_base": {"REMOTE_ADDR": next_address()},
        "buffered": False,
    }
    if body is not None:
        if method == "GET":
            options["query_string"] = body
        elif isinstance(body, FormBody):
            options["data"] = dict(body)
        else:
            options["json"] = body

    def run() -> None:
        try:
            response = client.open(url, **options)
            try:
                box["answer"] = _answer(response)
            finally:
                response.close()
        except Exception as exc:  # noqa: BLE001  # a view that raises is an answer to record, not a reason to stop the run
            box["answer"] = Answer(status=0, error=f"{type(exc).__name__}: {exc}"[:300])

    worker = threading.Thread(target=run, name="evals-security-probe", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        return Answer(status=0, error=f"no answer within {seconds:g}s")
    return box["answer"]
