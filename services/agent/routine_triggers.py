"""What starts a routine besides its schedule: a call to its webhook, or an event in OpenAlgo.

A webhook routine's address carries a token that is the credential, because
TradingView and most alert senders cannot set a header. The token is shown to
the trader once and only its SHA-256 is stored. What the caller sent reaches
the bot inside an ``<outside_event>`` block, cut to size and with anything that
looks like a credential taken out; the routine's task is always the trader's.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl

from services.agent.journal import DAY_ZONE as IST
from services.agent.prompts import wrap_outside_event
from utils.config import build_external_url

TOKEN_PREFIX = "oaar_"
#: The largest body a webhook call may send.
MAX_BODY_BYTES = 16384
#: How much of a body the bot reads.
SHOWN_CHARS = 8000
SYMBOL_CHARS = 40
REDACTED = "[redacted]"
DELIVERY_HEADERS = ("Idempotency-Key", "X-Webhook-Id", "Webhook-Id", "X-GitHub-Delivery")
#: How long the same body sent again counts as the same call.
SAME_BODY_SECONDS = 60
_BODY = "body:"

_TOKEN_BODY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&_.:-]*$")
_PLAIN = re.compile(r"[^A-Za-z0-9 &_.:/+-]")
_CREDENTIAL_KEYS = (
    "token",
    "secret",
    "password",
    "passwd",
    "apikey",
    "api_key",
    "auth",
    "signature",
)
_DEPTH = 6
_ITEMS = 100


class TriggerRefusal(ValueError):
    """The trigger cannot be stored as asked; the message says why."""


@dataclass(frozen=True)
class RoutineEvent:
    """One thing in OpenAlgo a routine can wait for.

    Attributes:
        on: Its stable name, stored with the routine.
        label: What the trader reads, as the end of "When ...".
        topic: The event-bus topic it comes on.
        status: For ``order.update``, the order status it means.
    """

    on: str
    label: str
    topic: str
    status: str = ""


EVENTS: tuple[RoutineEvent, ...] = (
    RoutineEvent("order_placed", "an order of yours is placed", "order.placed"),
    RoutineEvent("order_filled", "an order of yours fills", "order.update", "complete"),
    RoutineEvent("order_rejected", "an order of yours is rejected", "order.update", "rejected"),
    RoutineEvent("order_cancelled", "an order of yours is cancelled", "order.update", "cancelled"),
    RoutineEvent(
        "position_closed",
        "an order to close a position of yours is placed (filled or not)",
        "position.closed",
    ),
)
EVENTS_BY_NAME: dict[str, RoutineEvent] = {event.on: event for event in EVENTS}
TOPICS: tuple[str, ...] = tuple(dict.fromkeys(event.topic for event in EVENTS))


def checked_event(raw: Any) -> dict[str, str]:
    """An event routine's ``{"on", "symbol"}``, checked."""
    if not isinstance(raw, Mapping):
        raise TriggerRefusal("An event routine needs the event it waits for.")
    on = str(raw.get("on") or "").strip().lower()
    if on not in EVENTS_BY_NAME:
        raise TriggerRefusal(f"The event is one of {', '.join(EVENTS_BY_NAME)}.")
    symbol = str(raw.get("symbol") or "").strip().upper()
    if symbol and (len(symbol) > SYMBOL_CHARS or not _SYMBOL.match(symbol)):
        raise TriggerRefusal("The symbol is an OpenAlgo symbol such as SBIN or NIFTY24DECFUT.")
    return {"on": on, "symbol": symbol}


def describe(trigger: str, event: Mapping[str, Any] | None) -> str:
    """A webhook or event routine's trigger in words."""
    if trigger == "webhook":
        return "When its webhook is called"
    found = EVENTS_BY_NAME.get(str((event or {}).get("on") or ""))
    if found is None:
        return "When an event it no longer knows happens"
    symbol = str((event or {}).get("symbol") or "")
    return f"When {found.label}{f', {symbol} only' if symbol else ''}"


def new_token() -> str:
    return f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def digest(token: str) -> str:
    """SHA-256 hex of an address token: 256 random bits need no slow hash, and the index needs a fixed one."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def looks_like_token(token: Any) -> bool:
    """Whether a URL segment is shaped like an address token, before any lookup."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
        return False
    return bool(_TOKEN_BODY.match(token[len(TOKEN_PREFIX) :]))


def address(token: str) -> str:
    """The full address a caller posts to, rooted at ``HOST_SERVER``, never at the request's host."""
    return build_external_url(f"/agent/webhook/{token}")


def _credential_key(key: str) -> bool:
    lowered = key.lower()
    return any(hint in lowered for hint in _CREDENTIAL_KEYS)


def _scrubbed_text(text: str) -> str:
    return re.sub(rf"{re.escape(TOKEN_PREFIX)}[A-Za-z0-9_-]+", REDACTED, text)


def scrubbed(value: Any, depth: int = 0) -> Any:
    """A copy of a parsed body without values under credential-like keys or address tokens."""
    if depth > _DEPTH:
        return "[cut]"
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if _credential_key(str(key)) else scrubbed(item, depth + 1)
            for key, item in list(value.items())[:_ITEMS]
        }
    if isinstance(value, list | tuple):
        return [scrubbed(item, depth + 1) for item in list(value)[:_ITEMS]]
    if isinstance(value, str):
        return _scrubbed_text(value)
    return value


def _cut(text: str) -> str:
    if len(text) <= SHOWN_CHARS:
        return text
    return f"{text[:SHOWN_CHARS]}\n[cut at {SHOWN_CHARS:,} characters]"


def read_payload(raw: bytes, content_type: str) -> tuple[str | None, str | None]:
    """A call's body as the bot reads it: JSON and forms laid out, credentials taken out.

    Returns:
        ``(text, refusal)``. Exactly one of the two is not None.
    """
    if len(raw) > MAX_BODY_BYTES:
        return None, f"The body is larger than {MAX_BODY_BYTES} bytes."
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None, "The body is not UTF-8 text."
    if not text:
        return "(The call sent no body.)", None
    kind = content_type.split(";", 1)[0].strip().lower()
    parsed: Any = None
    if kind == "application/x-www-form-urlencoded":
        parsed = dict(parse_qsl(text, keep_blank_values=True))
    elif kind == "application/json" or kind.endswith("+json") or text[0] in "{[":
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
    if parsed is None:
        return _cut(_scrubbed_text(text)), None
    return _cut(json.dumps(scrubbed(parsed), indent=2, ensure_ascii=False)), None


def delivery_of(headers: Mapping[str, str], raw: bytes, now_utc: datetime) -> str:
    """What makes a call the same call when it comes again.

    The sender's own delivery id when it sends one; otherwise the body and the
    second it came, which :func:`same_body_prefix` and :func:`repeats` read,
    because TradingView sends an alert again when it thinks the first did not
    arrive.
    """
    for name in DELIVERY_HEADERS:
        value = str(headers.get(name) or "").strip()
        if value:
            return f"id:{hashlib.sha256(value.encode('utf-8')).hexdigest()[:40]}"
    sent = int(now_utc.replace(tzinfo=UTC).timestamp())
    return f"{_BODY}{hashlib.sha256(raw).hexdigest()[:40]}@{sent}"


def same_body_prefix(delivery: str) -> str | None:
    """What every delivery of the same body starts with; None for one known by its id."""
    if not delivery.startswith(_BODY):
        return None
    return delivery.rpartition("@")[0] + "@"


def repeats(delivery: str, earlier: str) -> bool:
    """Whether ``delivery`` is ``earlier`` sent again within :data:`SAME_BODY_SECONDS`."""
    prefix = same_body_prefix(delivery)
    if prefix is None or not earlier.startswith(prefix):
        return False
    try:
        gap = int(delivery[len(prefix) :]) - int(earlier[len(prefix) :])
    except ValueError:
        return False
    return 0 <= gap < SAME_BODY_SECONDS


def plain(value: Any, limit: int) -> str:
    """A field an event carries, safe for the first line of an opening."""
    return _PLAIN.sub("", " ".join(str(value or "").split()))[:limit]


def _ist_label(when_utc: datetime) -> str:
    local = when_utc.replace(tzinfo=UTC).astimezone(IST)
    return f"{local:%H:%M} IST on {local:%a} {local.day} {local:%b}"


def webhook_opening(name: str, task: str, called_at: datetime, payload: str) -> str:
    """The first message of a run a webhook call started."""
    return (
        f"[Routine] {name}, called by its webhook at {_ist_label(called_at)}. Task: {task}\n\n"
        + wrap_outside_event("webhook", payload, routine=name)
    )


def event_opening(
    name: str, task: str, happened: str, at: datetime, details: Mapping[str, Any]
) -> str:
    """The first message of a run an event started; ``happened`` is already plain."""
    lines = "\n".join(
        f"{key}: {value}" for key, value in details.items() if value not in ("", None)
    )
    return (
        f"[Routine] {name}, started because {happened} at {_ist_label(at)}. Task: {task}\n\n"
        + wrap_outside_event("event", lines or "(no more details)", routine=name)
    )


def trial_opening(name: str, task: str, trigger: str) -> str:
    """The first message of a Run now of a webhook or event routine."""
    what = "no webhook was called" if trigger == "webhook" else "no event happened"
    return (
        f"[Routine] {name}, a test run from the Automations page. Task: {task}\n\n"
        f"This is a test: {what}. Do not place, change or cancel any order. Say what you "
        "would look at and what you would do when it comes for real."
    )
