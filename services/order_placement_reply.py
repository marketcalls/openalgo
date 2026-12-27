"""Interpret the broker plugin's placement result once for all live order paths."""

from typing import Any

from utils.httpx_client import UNANSWERED_ORDER_MESSAGE

_UNKNOWN = "Order placement could not be confirmed. Check the order book before placing it again."


def placement_error(
    response: Any, data: Any, order_id: Any, unanswered: bool
) -> tuple[int, str] | None:
    """Return the HTTP error and message, or None for a confirmed placement."""
    status = getattr(response, "status", None)
    body = data if isinstance(data, dict) else {}
    refused = (
        body.get("success") is False
        or body.get("status") is False
        or any(
            str(body.get(key, "")).strip().lower()
            in {"not_ok", "error", "failed", "failure", "rejected"}
            for key in ("stat", "status")
        )
    )
    if status == 200 and not refused and order_id and str(order_id).strip():
        return None
    if unanswered:
        return 502, UNANSWERED_ORDER_MESSAGE

    reason = next(
        (
            text.strip()
            for key in ("message", "emsg", "error")
            if isinstance(text := body.get(key), str) and text.strip()
        ),
        None,
    )
    if status and status != 200:
        return status, reason or "Failed to place order"

    # A 200 without an ID can still represent an accepted order. Only a
    # definite refusal is safe to describe as rejected.
    accepted = body.get("success") is True or any(
        str(body.get(key, "")).strip().lower() in {"success", "ok", "accepted", "true"}
        for key in ("stat", "status")
    )
    if refused or (not accepted and (body.get("emsg") or body.get("error"))):
        return 400, reason or "Broker rejected the order"
    return 502, f"{reason}. {_UNKNOWN}" if reason else _UNKNOWN
