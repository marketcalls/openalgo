"""Sends the Scalping Terminal's orders straight to the pipe the caller chose.

Every order the terminal sends goes through :func:`send_order` or
:func:`send_exit`: entries, the per-row Close, Close All, and the stop-loss,
target and trailing exits fired by the server-side risk monitor.

**Action Center is bypassed.** ``place_order`` and ``split_order`` queue an
API-key order for approval when the key is in Semi-Auto mode, and answer
success with a pending id. A stop exit that waits for a human is not a stop
exit: the monitor read that success as a closed position, cleared the stop,
and left the position open with nothing watching it. These functions call the
sandbox or the broker directly, so nothing the terminal sends is queued. Every
other caller (the REST API, ChartInk, Flow, MCP, the agent) still goes through
``place_order`` and keeps queueing.

**The pipe is decided once, from the ``mode`` argument.** ``'analyze'`` sends
to the sandbox and ``'live'`` to the broker with ``force_live=True``, so the
platform-wide analyzer toggle read at send time can never move an exit to the
other pipe. Any other value is refused.

**A result counts only when it is confirmed.** :func:`is_confirmed` accepts a
success that carries an order id and no queue marker. Anything else is
reported as not sent, so a caller keeps the position managed and retries.

**Broker authorisation is resolved fresh, per order.** Indian broker tokens
expire daily around 3 AM IST; a missing session refuses the order with a
sentence the trader can act on.
"""

from __future__ import annotations

import time
from typing import Any

from events import OrderPlacedEvent
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)

OrderResult = tuple[bool, dict[str, Any], int]

SESSION_UNAVAILABLE_MESSAGE = (
    "Broker session is not available or has expired. Log in to your broker again."
)
UNKNOWN_MODE_MESSAGE = (
    "The order was not sent because the trading mode (Live or Sandbox) could not be read. "
    "Check the mode in the header and try again."
)
UNCONFIRMED_MESSAGE = (
    "The order was not confirmed with an order ID, so it is treated as not sent. "
    "Check the order book before trying again."
)


def is_confirmed(ok: bool, response: object) -> bool:
    """Whether an order result proves the order reached the sandbox or the broker.

    True only for a success carrying a non-empty order id and no Action Center
    marker (``mode == 'semi_auto'`` or a ``pending_order_id``): a queued order
    answers success too, and is not an order.
    """
    if not ok or not isinstance(response, dict):
        return False
    if response.get("status") != "success":
        return False
    if response.get("mode") == "semi_auto" or response.get("pending_order_id") is not None:
        return False
    orderid = response.get("orderid")
    return orderid is not None and str(orderid).strip() != ""


def _with_apikey(order: dict[str, Any], api_key: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The order and its logging copy, both carrying the API key as place_order builds them."""
    order_with_apikey = dict(order)
    order_with_apikey["apikey"] = api_key
    return order_with_apikey, dict(order_with_apikey)


def _send_sandbox(
    order_with_apikey: dict[str, Any],
    api_key: str,
    original: dict[str, Any],
    prefetched_quote: dict[str, Any] | None,
) -> OrderResult:
    from services.sandbox_service import sandbox_place_order

    ok, response, status = sandbox_place_order(
        order_with_apikey, api_key, original, prefetched_quote=prefetched_quote
    )
    # The terminal's books and toasts refresh from this event, exactly as they
    # do for a sandbox order sent through place_order.
    request_data = {k: v for k, v in original.items() if k != "apikey"}
    bus.publish(
        OrderPlacedEvent(
            mode="analyze",
            api_type="placeorder",
            strategy=order_with_apikey.get("strategy", ""),
            symbol=order_with_apikey.get("symbol", ""),
            exchange=order_with_apikey.get("exchange", ""),
            action=order_with_apikey.get("action", ""),
            quantity=int(order_with_apikey.get("quantity", 0)),
            pricetype=order_with_apikey.get("pricetype", ""),
            product=order_with_apikey.get("product", ""),
            orderid=response.get("orderid", "") if isinstance(response, dict) else "",
            request_data=request_data,
            response_data=response,
            api_key=api_key,
        )
    )
    return ok, response, status


def _send_live(
    order_with_apikey: dict[str, Any], api_key: str, original: dict[str, Any]
) -> OrderResult:
    from database.auth_db import get_auth_token_broker
    from services.place_order_service import place_order_with_auth

    auth_token, broker = get_auth_token_broker(api_key)
    if auth_token is None or broker is None:
        return False, {"status": "error", "message": SESSION_UNAVAILABLE_MESSAGE}, 503
    # force_live: the caller already chose Live; the analyzer toggle read
    # inside place_order_with_auth must not send this to the sandbox.
    return place_order_with_auth(
        order_with_apikey, auth_token, broker, original, prefetched_quote=None, force_live=True
    )


def send_order(
    order: dict[str, Any],
    api_key: str,
    mode: str | None,
    prefetched_quote: dict[str, Any] | None = None,
) -> OrderResult:
    """Send one order to the sandbox (``mode='analyze'``) or the broker (``mode='live'``).

    Args:
        order: The order fields (strategy, symbol, exchange, action, pricetype,
            product, quantity), without the API key.
        api_key: The trader's OpenAlgo API key.
        mode: ``'analyze'`` or ``'live'``, decided by the caller. Anything else
            is refused without sending.
        prefetched_quote: The live LTP for the sandbox to price the fill with.
            Ignored in Live.

    Returns:
        ``(ok, response, status_code)``. ``ok`` is True only for a confirmed
        order (see :func:`is_confirmed`).
    """
    if mode not in ("analyze", "live"):
        logger.error("Scalping order for %s refused: unknown mode %r", order.get("symbol"), mode)
        return False, {"status": "error", "message": UNKNOWN_MODE_MESSAGE}, 500

    from services.place_order_service import validate_order_data

    order_with_apikey, original = _with_apikey(order, api_key)
    is_valid, _validated, error_message = validate_order_data(order_with_apikey)
    if not is_valid:
        return False, {"status": "error", "message": error_message, "mode": mode}, 400

    if mode == "analyze":
        ok, response, status = _send_sandbox(order_with_apikey, api_key, original, prefetched_quote)
    else:
        ok, response, status = _send_live(order_with_apikey, api_key, original)

    if ok and not is_confirmed(ok, response):
        logger.error(
            "Scalping order for %s answered without a confirmed order id: %s",
            order.get("symbol"),
            response,
        )
        return False, {"status": "error", "message": UNCONFIRMED_MESSAGE}, 502
    return ok, response, status


def _chunk_sizes(quantity: int, chunk: int) -> list[int]:
    """Split ``quantity`` into orders of ``chunk``, the remainder last."""
    full, remainder = divmod(quantity, chunk)
    return [chunk] * full + ([remainder] if remainder else [])


def _partial_failure(
    order: dict[str, Any], sent: int, quantity: int, failed: dict[str, Any]
) -> dict[str, Any]:
    reason = failed.get("message") if isinstance(failed, dict) else None
    unsent = quantity - sent
    return {
        "status": "error",
        "message": (
            f"Exit for {order.get('symbol')} sent {sent} of {quantity}; "
            f"{unsent} is still open. {reason or 'The order was not sent.'}"
        ),
        "sent_quantity": sent,
        "unsent_quantity": unsent,
    }


def send_exit(order: dict[str, Any], api_key: str, mode: str | None, chunk: int) -> OrderResult:
    """Send a risk-reducing exit, in orders of at most ``chunk`` when it is larger.

    Each order goes through :func:`send_order`. The exit succeeds only when
    every order is confirmed; on the first that is not, the rest are not sent
    and the answer is a failure naming how much was sent and how much is still
    open. A caller that retries re-reads the position, so it sends only what is
    left.

    Args:
        order: The exit order fields, ``quantity`` the whole size to close.
        api_key: The trader's OpenAlgo API key.
        mode: ``'analyze'`` or ``'live'``, decided by the caller.
        chunk: The largest quantity one order may carry (whole lots under the
            exchange freeze limit); 0 sends the exit as one order.

    Returns:
        ``(ok, response, status_code)``. On success ``orderid`` is the first
        order's id and ``orderids`` lists every one.
    """
    quantity = int(order["quantity"])
    if chunk <= 0 or quantity <= chunk:
        return send_order(order, api_key, mode)

    from services.split_order_service import MAX_ORDERS, get_order_rate_limit

    sizes = _chunk_sizes(quantity, chunk)
    if len(sizes) > MAX_ORDERS:
        message = (
            f"Exit for {order.get('symbol')} would need {len(sizes)} orders, more than the "
            f"{MAX_ORDERS} allowed at once. Close part of the position from the position book."
        )
        return False, {"status": "error", "message": message}, 400

    # The same pacing split orders use, so a large live exit stays inside the
    # broker's order rate limit. The sandbox has no such limit.
    delay = get_order_rate_limit() if mode == "live" else 0.0
    sent = 0
    orderids: list[str] = []
    for index, size in enumerate(sizes):
        if index and delay > 0:
            time.sleep(delay)
        ok, response, status = send_order({**order, "quantity": size}, api_key, mode)
        if not ok:
            logger.error(
                "Scalping exit for %s stopped after %d of %d: %s",
                order.get("symbol"),
                sent,
                quantity,
                response,
            )
            return False, _partial_failure(order, sent, quantity, response), status
        sent += size
        orderids.append(str(response["orderid"]))

    return (
        True,
        {
            "status": "success",
            "orderid": orderids[0],
            "orderids": orderids,
            "message": f"Exit for {order.get('symbol')} sent in {len(orderids)} orders",
        },
        200,
    )
