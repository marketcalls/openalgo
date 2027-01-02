"""What became of an order: accepted, refused, or not known.

Only a refusal proves that nothing is at the broker, so only a refused order may
be sent again. Plugins report an answer they could not read as an ordinary
error, so this reads the broker's own answer to the order request instead.

When in doubt an order is UNKNOWN. Taking a refusal for unknown costs the trader
a look at the order book. Taking an unknown order for refused sells it twice.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from utils.broker_backpressure import BrokerBusyError, BusyResponse
from utils.httpx_client import BrokerAnswer, watch_for_answers
from utils.position_read import EMPTY_BOOK_MESSAGE_FIELDS, says_no_positions


class Outcome(StrEnum):
    """What is known about an order after the attempt to place it."""

    ACCEPTED = "accepted"
    REFUSED = "refused"
    UNKNOWN = "unknown"
    #: Held back by OpenAlgo itself, so no broker has seen it.
    NOT_SENT = "not_sent"


@dataclass(frozen=True)
class OrderOutcome:
    """One order sent to a broker.

    Attributes:
        quantity: Its quantity.
        outcome: What became of it.
        reason: The broker's words for a refusal, or empty.
    """

    quantity: int
    outcome: Outcome
    reason: str = ""


class _Reading(StrEnum):
    OK = "ok"
    REFUSAL = "refusal"
    #: An error that is not proof of a refusal.
    ERROR = "error"
    #: No answer, or one that says nothing.
    NOTHING = "nothing"


_REASON_LIMIT = 200

#: 408 is a timeout, and 499 a gateway's word for one.
_TIMEOUT_STATUSES = frozenset({408, 499})

_STATUS_KEYS = ("status", "stat", "s", "type", "success")
_FAILED = frozenset({"error", "failure", "failed", "fail", "not_ok", "notok", "rejected", "false"})
_WORKED = frozenset({"success", "ok", "true"})
_ERROR_CODE = re.compile(r"ec\d{3}")
#: Where a broker puts the outcome of the order inside its envelope.
_INNER_KEYS = ("result", "data", "body", "payload", "head")
_REASON_KEYS = (
    "message",
    "emsg",
    "errmsg",
    "errormessage",
    "error_message",
    "msg",
    "description",
    "statusmessage",
    "statusdescription",
    "remark",
    "remarks",
    "reason",
    "error",
    "errors",
    "validationerrors",
    *_INNER_KEYS,
    "code",
)

#: Error texts that say the order may be at the broker, or that nobody knows.
#: Brokers have sent these for orders that were placed: IIFL Capital and Alice
#: Blue EC003, Angel AB1004, IndMoney "no order number in RS response". Kotak
#: says "Client OrderID already exists" when it has one.
_MAY_EXIST = re.compile(
    r"already exists|duplicate|no order number|(?<!un)successful|being processed"
    r"|status (is )?(not known|unknown)"
    r"|(check|verify|see|refer to) (in )?(the |your )?(order|trade|position)s?[ -]?"
    r"(book|status|history|list|report)"
    r"|\bEC003\b|\bAB1004\b|\bAB200[01]\b|\bGA003\b|\bDH-9(08|09|10)\b",
    re.IGNORECASE,
)
#: Error texts that say only that something broke, like Upstox UDAPI100500
#: "Something went wrong", which it has sent for an order that was placed.
_BROKE = re.compile(
    r"time[d -]*out|internal[ _]?(server[ _]?)?error|network ?(error|exception)|data ?exception"
    r"|went wrong|unable to (serve|communicate|process)|try (again )?(later|after some ?time)"
    r"|no response|bad gateway|server error|unknown error|not specified|not reachable"
    r"|connection (reset|refused|closed|lost|error)",
    re.IGNORECASE,
)
_RATE_LIMITED = re.compile(
    r"rate ?limit|too many request|exceeds limit|exceeding (the )?access rate", re.IGNORECASE
)
_RATE_LIMIT_REASON = "Too many requests"

#: Where the position book is read. Some plugins add what the account's wallet holds.
_POSITION_REQUEST = re.compile(r"position|balances", re.IGNORECASE)
#: Position-book message fields. Cancel-all has its own registry below because
#: an order-book error envelope is not necessarily a position-book envelope.
_EMPTY_BOOK_FIELDS = {
    **EMPTY_BOOK_MESSAGE_FIELDS,
    "aliceblue": ("message",),
    "nuvama": ("error.errMsg",),
    "tradejini": ("s",),
}
#: Alice Blue's bare code for "No positions found for this user".
_EMPTY_BOOK_CODE = "EC920"
#: Exact order-book error codes whose broker documentation means "no orders".
#: Other error codes, including Alice Blue EC915 (failed to retrieve the book),
#: remain unreadable.
_EMPTY_ORDER_BOOK_CODES = {
    "aliceblue": {"EC916", "EC938"},
    "nuvama": {"ETRD0007"},
}
_EMPTY_ORDER_BOOK_STATUSES = {
    "aliceblue": {200},
    "nuvama": {222},
}
_EMPTY_ORDER_BOOK_CODE_FIELDS = {
    "aliceblue": ("message",),
    "nuvama": ("error.errCd",),
}

_watch = threading.local()


@contextmanager
def watch_order_outcomes() -> Iterator[list[OrderOutcome]]:
    """Collect what became of the orders this thread sends through :func:`send_order`.

    Yields:
        list[OrderOutcome]: One entry per order, in the order they were sent.
    """
    previous = getattr(_watch, "sent", None)
    sent: list[OrderOutcome] = []
    _watch.sent = sent
    try:
        yield sent
    finally:
        _watch.sent = previous


def send_order(broker_module: Any, order_data: dict[str, Any], auth_token: str) -> tuple:
    """Call the plugin's ``place_order_api``, noting the outcome for a watch.

    Outside :func:`watch_order_outcomes` this is the plugin call and nothing
    else. Inside one it returns and raises exactly what the plugin does.
    """
    sent = getattr(_watch, "sent", None)
    if sent is None:
        return broker_module.place_order_api(order_data, auth_token)

    quantity = int(order_data["quantity"])
    with watch_for_answers() as answers:
        try:
            answer = broker_module.place_order_api(order_data, auth_token)
        except Exception as error:
            busy = isinstance(error, BrokerBusyError)
            outcome, reason = judge(answers, busy=busy)
            sent.append(OrderOutcome(quantity, outcome, reason or (str(error) if busy else "")))
            raise
    response, data, order_id = answer
    outcome, reason = judge(
        answers,
        busy=isinstance(response, BusyResponse),
        accepted=getattr(response, "status", None) == 200,
        has_order_id=_is_order_id(order_id),
    )
    if outcome is Outcome.REFUSED and not reason:
        reason = _reason(data)
    sent.append(OrderOutcome(quantity, outcome, reason))
    return answer


def note_sandbox_order(
    quantity: str | int | None, is_placed: bool, response: dict[str, Any]
) -> None:
    """Note for a watch what the sandbox, which asks no broker, answered to an order.

    ``quantity`` is as the caller sent it: outside a watch it is not even read.
    """
    sent = getattr(_watch, "sent", None)
    if sent is None:
        return
    outcome, reason = Outcome.REFUSED, str(response.get("message") or "")
    if is_placed:
        has_id = _is_order_id(response.get("orderid"))
        outcome, reason = Outcome.ACCEPTED if has_id else Outcome.UNKNOWN, ""
    sent.append(OrderOutcome(int(quantity or 0), outcome, reason))


def last_order_is_unclear() -> bool:
    """Whether the last order this thread sent under a watch may be at the broker or not."""
    sent: list[OrderOutcome] = getattr(_watch, "sent", None) or []
    return bool(sent) and sent[-1].outcome is Outcome.UNKNOWN


def judge(
    answers: Sequence[BrokerAnswer],
    busy: bool = False,
    accepted: bool = False,
    has_order_id: bool = False,
) -> tuple[Outcome, str]:
    """What became of one order, from everything the broker answered while it was placed.

    Args:
        answers: The answers, in order. A price read says nothing about the order.
        busy: OpenAlgo refused to send it, to stay inside a rate limit.
        accepted: The plugin reports it as placed.
        has_order_id: The plugin found its order number.

    Returns:
        The outcome, and the broker's words when it is a refusal.
    """
    readings = [_read(answer) for answer in answers if _may_be_the_order(answer)]
    last, reason = readings[-1] if readings else (None, "")
    if last is _Reading.REFUSAL and not any(
        reading in (_Reading.NOTHING, _Reading.ERROR) for reading, _reason in readings
    ):
        return Outcome.REFUSED, reason
    if accepted and has_order_id and last not in (_Reading.REFUSAL, _Reading.ERROR):
        return Outcome.ACCEPTED, ""
    if busy and all(reading is _Reading.OK for reading, _reason in readings):
        return Outcome.REFUSED, ""
    if last is None and not accepted:
        return Outcome.REFUSED, ""
    return Outcome.UNKNOWN, ""


def _may_be_the_order(answer: BrokerAnswer) -> bool:
    return answer.is_write and answer.was_sent and not answer.is_price_read


def failed_position_read(answers: Sequence[BrokerAnswer], broker: str) -> bool:
    """Whether a read of the position book failed, whatever the plugin made of it.

    Several plugins show a failed read as an empty book. The last answer of each
    request counts, because a plugin may repeat a read.
    """
    latest = {a.target: a for a in answers if _POSITION_REQUEST.search(a.target)}
    return any(
        _read(answer, is_book=True)[0] is not _Reading.OK and not _is_empty_book(answer, broker)
        for answer in latest.values()
    )


def failed_order_book_read(answers: Sequence[BrokerAnswer], broker: str) -> bool:
    """Whether a cancel-all call failed to read the broker's order book.

    Cancel-all plugins commonly turn an unreadable order book into ``([], [])``,
    which is indistinguishable from a successfully read empty book at the
    service boundary. The most recent answer for each request is authoritative
    because a plugin may retry a read. A successful empty list or empty success
    envelope is accepted by ``_read(..., is_book=True)``. Source-defined
    empty-book error envelopes are allowed by the order-book registry; other
    failed answers are not. If no answer was recorded, this returns ``False``:
    a plugin that bypasses the shared HTTP client remains fail-open.
    """
    latest = {answer.target: answer for answer in answers}
    return any(
        _read(answer, is_book=True)[0] is not _Reading.OK
        and not _is_empty_order_book(answer, broker)
        for answer in latest.values()
    )


def _is_empty_book(answer: BrokerAnswer, broker: str) -> bool:
    try:
        payload = json.loads(answer.body)
    except ValueError:
        return False
    return says_no_positions(payload, _EMPTY_BOOK_FIELDS.get(broker, ())) or (
        broker == "aliceblue" and _reason(payload) == _EMPTY_BOOK_CODE
    )


def _is_empty_order_book(answer: BrokerAnswer, broker: str) -> bool:
    """Whether a broker's error envelope explicitly means that no orders exist."""
    if answer.status not in _EMPTY_ORDER_BOOK_STATUSES.get(broker, set()):
        return False
    try:
        payload = json.loads(answer.body)
    except ValueError:
        return False
    codes = _EMPTY_ORDER_BOOK_CODES.get(broker, set())
    for path in _EMPTY_ORDER_BOOK_CODE_FIELDS.get(broker, ()):
        value: Any = payload
        for part in path.split("."):
            if not isinstance(value, dict):
                value = None
                break
            value = value.get(part)
        if isinstance(value, str) and value.upper() in codes:
            return True
    return False


def _read(answer: BrokerAnswer, is_book: bool = False) -> tuple[_Reading, str]:
    status = answer.status
    if status is None or status >= 500 or 300 <= status < 400 or status in _TIMEOUT_STATUSES:
        return _Reading.NOTHING, ""
    if _is_rate_limit(answer):
        return _Reading.REFUSAL, _rate_limit_reason(answer)
    try:
        payload = json.loads(answer.body)
    except ValueError:
        return _Reading.NOTHING, ""
    if is_book and isinstance(payload, list) and status < 400:
        row = _first(payload)
        if not isinstance(row, dict) or not _says_failed(row):
            return _Reading.OK, ""
    payload = _first(payload)
    if not isinstance(payload, dict):
        return _Reading.NOTHING, ""
    failed = _failed_node(payload)
    if failed is None and status < 400:
        return _Reading.OK, ""
    reason = _reason(failed) or _reason(payload)
    if not reason or _leaves_open(payload):
        return _Reading.ERROR, reason
    return _Reading.REFUSAL, reason


def _is_rate_limit(answer: BrokerAnswer) -> bool:
    """Whether the broker took nothing because too much was asked, in whatever form it says so."""
    said = answer.body.decode("utf-8", "replace")
    if answer.status != 429 and not (answer.status == 403 and _RATE_LIMITED.search(said)):
        return False
    return not _MAY_EXIST.search(said)


def _rate_limit_reason(answer: BrokerAnswer) -> str:
    try:
        return _reason(json.loads(answer.body)) or _RATE_LIMIT_REASON
    except ValueError:
        return _RATE_LIMIT_REASON


def _leaves_open(payload: dict) -> bool:
    said = " ".join(_texts(payload))
    if _MAY_EXIST.search(said):
        return True
    return bool(_BROKE.search(said)) and not _RATE_LIMITED.search(said)


def _texts(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        for value in node.values() if isinstance(node, dict) else node:
            yield from _texts(value)


def _failed_node(payload: dict) -> dict | None:
    """The part of an answer that says the request failed, or None."""
    if _says_failed(payload):
        return payload
    for key in _INNER_KEYS:
        inner = _first(_lowered(payload).get(key))
        if isinstance(inner, dict) and _says_failed(inner):
            return inner
    return None


def _says_failed(node: dict) -> bool:
    values = _lowered(node)
    statuses = [values[key] for key in _STATUS_KEYS if key in values]
    words = {str(status).lower() for status in statuses}
    if words & _FAILED or str(values.get("order_status", "")).lower() in _FAILED:
        return True
    # IIFL Capital and Alice Blue put the error code where others say "error".
    if any(_ERROR_CODE.fullmatch(word) for word in words):
        return True
    if "statusdescription" in values:
        # 5paisa's envelope: "0" is a request it read.
        return str(values.get("status")) != "0"
    if "brokerorderid" in values and not values["brokerorderid"]:
        # 5paisa: Status 0 is accepted, any other number is an RMS rejection.
        return any(type(status) is int and status != 0 for status in statuses)
    names_an_error = any(values.get(key) for key in ("error", "errorcode", "errortype"))
    return names_an_error and not words & _WORKED


def _is_order_id(value: Any) -> bool:
    text = str(value).strip() if isinstance(value, (str, int)) else ""
    return text not in ("", "0") and not text.lower().endswith(("none", "null"))


def _reason(node: Any) -> str:
    node = _first(node)
    if isinstance(node, str):
        return node.strip()[:_REASON_LIMIT]
    if not isinstance(node, dict):
        return ""
    values = _lowered(node)
    for key in _REASON_KEYS:
        reason = _reason(values.get(key))
        if reason:
            return reason
    return ""


def _first(node: Any) -> Any:
    return node[0] if isinstance(node, list) and node else node


def _lowered(node: dict) -> dict[str, Any]:
    return {str(key).lower(): value for key, value in node.items()}
