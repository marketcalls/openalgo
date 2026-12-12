"""Margin calculator: OpenAlgo positions -> Breeze ``list_of_positions``, and the reply back.

Breeze's margin calculator takes F&O legs only, and prices the whole list in one
call, so a spread or hedge is netted by the broker and never summed here.
"""

from typing import Any

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import Instrument
from broker.icicidirect.mapping.numbers import parse_number


def margin_leg(instrument: Instrument, action: str, quantity: int, price: float) -> dict[str, str]:
    """One leg of the calculator's list, in the form the documentation shows."""
    if not instrument.is_derivative:
        raise BreezeError(
            f"The margin calculator in ICICI Direct covers F&O positions. {instrument.symbol} "
            "is an equity position, so its margin is not calculated here."
        )
    return {
        "strike_price": instrument.strike_text,
        "quantity": str(quantity),
        "right": instrument.right,
        "product": instrument.product,
        "action": action.strip().lower(),
        "price": f"{price:.2f}",
        "expiry_date": expiry.to_breeze_iso(instrument.expiry),
        "stock_code": instrument.stock_code,
        "cover_order_flow": "N",
        "fresh_order_type": "N",
        "cover_limit_rate": "0",
        "cover_sltp_price": "0",
        "fresh_limit_rate": "0",
        "open_quantity": "0",
    }


def parse_margin_reply(success: Any) -> dict[str, float]:
    """The total, span and exposure margin of a calculator reply.

    The span and non-span figures come from ICICI Direct; a missing span figure
    is refused rather than reported as no margin.
    """
    if not isinstance(success, dict):
        raise BreezeError(
            "ICICI Direct sent a margin this server could not read. Try again shortly."
        )
    span = parse_number(success.get("span_margin_required"))
    exposure = parse_number(success.get("non_span_margin_required"))
    if span is None or exposure is None:
        raise BreezeError(
            "ICICI Direct did not return the margin for these positions. Try again shortly."
        )
    return {
        "total_margin_required": round(span + exposure, 2),
        "span_margin": round(span, 2),
        "exposure_margin": round(exposure, 2),
    }
