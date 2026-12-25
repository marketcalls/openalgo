"""Detect broker error envelopes on order, trade, position and holdings responses."""

from __future__ import annotations

from typing import Any

# Phrases brokers use in a "Not_Ok" envelope when a book simply has no rows
# (e.g. Kotak and Noren-family brokers). Only dedicated message fields are
# inspected so an unrelated error body cannot match accidentally.
_EMPTY_BOOK_MARKERS = (
    "no data",
    "nodata",
    "no_data",
    "no-data",
    "no order",
    "no trade",
    "no position",
    "no open position",
    "no holding",
    "no record",
    "have any order",
    "have any trade",
    "have any position",
    "have any open position",
    "have any holding",
    "data not found",
    "record not found",
    "orders not found",
    "trades not found",
    "positions not found",
    "holdings not found",
    "order book is empty",
    "trade book is empty",
)

_EMPTY_BOOK_MAX_CHARS = 2000

_EMPTY_BOOK_MESSAGE_FIELDS = ("emsg", "errMsg", "message", "msg", "statusMessage")

_ERROR_MESSAGE_FIELDS = (
    "message",
    "emsg",
    "errMsg",
    "errorMessage",
    "statusMessage",
    "description",
    "msg",
)

_ERROR_STATUS_VALUES = frozenset({"error", "false", "fail", "failed"})


def _says_empty_book(response: dict[str, Any]) -> bool:
    """Return True when a Not_Ok response's message reports an empty book."""
    for field in _EMPTY_BOOK_MESSAGE_FIELDS:
        value = response.get(field)
        if not isinstance(value, str) or len(value) > _EMPTY_BOOK_MAX_CHARS:
            continue
        text = value.lower()
        if any(marker in text for marker in _EMPTY_BOOK_MARKERS):
            return True
    return False


def _extract_errors_list_message(errors: Any) -> str | None:
    """Extract a readable message from an Upstox-style ``errors`` list."""
    if not isinstance(errors, list):
        return None
    parts: list[str] = []
    for item in errors:
        if isinstance(item, dict):
            msg = item.get("message") or item.get("msg") or item.get("errorCode")
            if isinstance(msg, str) and msg.strip():
                parts.append(msg.strip())
        elif isinstance(item, str) and item.strip():
            parts.append(item.strip())
    return "; ".join(parts) if parts else None


def _extract_nested_message(container: Any, keys: tuple[str, ...]) -> str | None:
    """Extract the first non-empty string field from a nested error dict."""
    if isinstance(container, str) and container.strip():
        return container.strip()
    if isinstance(container, dict):
        for key in keys:
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def extract_broker_error_message(response: dict[str, Any], default_message: str) -> str:
    """Return the broker's own error text from a failed response dict."""
    for field in _ERROR_MESSAGE_FIELDS:
        value = response.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()

    list_msg = _extract_errors_list_message(response.get("errors"))
    if list_msg:
        return list_msg

    nested_err = _extract_nested_message(response.get("error"), ("message", "msg", "description"))
    if nested_err:
        return nested_err

    fault_msg = _extract_nested_message(response.get("fault"), ("description", "message"))
    if fault_msg:
        return fault_msg

    return default_message


def broker_error_message(response: Any, default_message: str) -> str | None:
    """Return an error message if ``response`` is a broker failure, else ``None``.

    Handles standard ``{"status": "error"}`` responses as well as boolean
    ``{"status": False}`` (Angel One, mStock), ``{"stat": "Not_Ok"}`` (Kotak
    and Noren-family brokers, preserving empty-book ``Not_Ok`` answers),
    Upstox ``{"status": "error", "errors": [...]}``, and Kotak API gateway
    ``{"fault": {...}}`` responses.
    """
    if response is None:
        return default_message
    if not isinstance(response, dict):
        return None

    status = response.get("status")
    if status is False or (
        isinstance(status, str) and status.strip().lower() in _ERROR_STATUS_VALUES
    ):
        return extract_broker_error_message(response, default_message)

    stat = response.get("stat")
    if isinstance(stat, str) and stat.strip().lower() == "not_ok":
        if _says_empty_book(response):
            return None
        return extract_broker_error_message(response, default_message)

    if (
        isinstance(response.get("fault"), dict)
        and "data" not in response
        and "stat" not in response
    ):
        return extract_broker_error_message(response, default_message)

    return None
