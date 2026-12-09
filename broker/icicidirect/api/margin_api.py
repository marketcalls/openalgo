"""Margin for a basket of F&O positions, from Breeze's margin calculator.

The calculator prices the whole basket in one call, so a hedge is netted by
the broker. Each leg needs a price: a leg without one is refused, because a
margin computed on a guessed price is worse than none.
"""

from typing import Any

from broker.icicidirect.api.baseurl import signed_request
from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.api.instruments import resolve_instrument
from broker.icicidirect.mapping.margin_data import margin_leg, parse_margin_reply
from broker.icicidirect.mapping.order_data import reply_rows
from broker.icicidirect.mapping.transform_data import action_text, positive_price, whole_quantity
from utils.broker_backpressure import BrokerBusyError
from utils.logging import get_logger

logger = get_logger(__name__)

_BASKET_UNREADABLE = (
    "ICICI Direct did not return the margin for these positions. Try again shortly."
)


class MarginReply:
    """The status the margin service reads from the response: ``status_code`` or ``status``."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.status = status_code


def _leg(position: Any) -> dict[str, str]:
    if not isinstance(position, dict):
        raise BreezeError("Each position needs a symbol, exchange, action, quantity and price.")
    symbol = str(position.get("symbol") or "").strip()
    exchange = str(position.get("exchange") or "").strip().upper()
    instrument = resolve_instrument(symbol, exchange)
    action = action_text(str(position.get("action") or ""))
    quantity = whole_quantity(position.get("quantity"))
    price = positive_price(position.get("price"), f"price of {symbol}")
    return margin_leg(instrument, action, quantity, price)


def calculate_margin_api(positions: list[Any], auth: str) -> tuple[MarginReply, dict[str, Any]]:
    """The total, span and exposure margin for a basket of positions.

    Returns:
        ``(reply, data)``: the reply carries the status the margin service reads;
        the data is ``{"status", "data"}`` on success or ``{"status", "message"}``
        with the trader's sentence on a refusal.
    """
    try:
        if not positions:
            raise BreezeError("Add at least one F&O position to calculate its margin.")
        legs = [_leg(position) for position in positions]
        reply = signed_request("POST", "margincalculator", auth, {"list_of_positions": legs})
        rows = reply_rows(reply.get("Success"))
        if not rows:
            raise BreezeError(_BASKET_UNREADABLE)
        return MarginReply(200), {"status": "success", "data": parse_margin_reply(rows[0])}
    except BrokerBusyError as exc:
        return MarginReply(429), {"status": "error", "message": str(exc)}
    except BreezeError as exc:
        return MarginReply(400), {"status": "error", "message": str(exc)}
    except Exception:
        logger.exception("Unexpected error calculating ICICI Direct margin")
        return MarginReply(500), {"status": "error", "message": _BASKET_UNREADABLE}
