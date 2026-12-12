"""OpenAlgo order -> Breeze order body, including MARKET and SL-M emulation.

ICICI Direct does not accept MARKET orders through the Breeze API. A MARKET
order is sent as a LIMIT priced with the shared market-price-protection slabs
off the last traded price. An SL-M order is sent as a stop-limit whose limit
sits beyond the trigger, on the side the order fills, snapped to the tick, and
at least one tick past the trigger. A price that cannot be read or computed
refuses the order; it is never sent at zero.
"""

import math
import re
from dataclasses import dataclass
from typing import Any

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import Instrument
from broker.icicidirect.mapping.numbers import parse_number
from utils.mpp_slab import calculate_protected_price, get_mpp_percentage

_QUANTITY_MESSAGE = "The quantity must be a whole number greater than zero."
_REMARK_LIMIT = 30


@dataclass(frozen=True)
class Plan:
    """The price form the Breeze order takes."""

    order_type: str
    price: float
    trigger: float | None


def action_text(action: str) -> str:
    """Breeze's ``action``: ``buy`` or ``sell``."""
    normalised = (action or "").strip().upper()
    if normalised == "BUY":
        return "buy"
    if normalised == "SELL":
        return "sell"
    raise BreezeError("The order action must be BUY or SELL.")


def validity_text(validity: Any) -> str:
    """Breeze's ``validity``: ``day`` or ``ioc``. Other values are refused, not defaulted."""
    normalised = str(validity or "DAY").strip().upper()
    if normalised in ("DAY", ""):
        return "day"
    if normalised == "IOC":
        return "ioc"
    raise BreezeError("ICICI Direct accepts only DAY and IOC validity through this broker.")


def whole_quantity(value: Any) -> int:
    """A quantity as a whole number above zero. Anything else is refused."""
    if isinstance(value, bool):
        raise BreezeError(_QUANTITY_MESSAGE)
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and re.fullmatch(r"\s*[0-9]+\s*", value):
        number = int(value.strip())
    else:
        raise BreezeError(_QUANTITY_MESSAGE)
    if number <= 0:
        raise BreezeError(_QUANTITY_MESSAGE)
    return number


def positive_price(value: Any, field: str) -> float:
    """A price above zero, or a refusal that names the field."""
    number = parse_number(value)
    if number is None or number <= 0:
        raise BreezeError(f"The {field} must be a number greater than zero.")
    return number


def sanitise_remark(text: Any) -> str:
    """ICICI Direct takes no spaces or special characters in the remark: keep letters and digits."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", str(text or ""))
    return cleaned[:_REMARK_LIMIT]


def _tick(instrument: Instrument) -> float:
    tick = instrument.tick_size
    if tick is None or not math.isfinite(tick) or tick <= 0:
        raise BreezeError(
            f"The tick size for {instrument.symbol} is missing from the symbol list. "
            "Refresh the symbol list, then try again."
        )
    return tick


def _snap(value: float, tick: float, mode: str) -> float:
    steps = value / tick
    count = math.floor(steps + 1e-9) if mode == "floor" else math.ceil(steps - 1e-9)
    return round(count * tick, 2)


def protected_stop_limit(trigger: float, action: str, instrument: Instrument) -> float:
    """The limit for an SL-M order: beyond the trigger on the fill side, on the tick.

    A sell stop's limit sits below the trigger and snaps down; a buy stop's sits
    above and snaps up. Both are at least one tick past the trigger.
    """
    tick = _tick(instrument)
    percentage = get_mpp_percentage(trigger, instrument.instrument_type) / 100.0
    if action_text(action) == "sell":
        raw = min(trigger * (1 - percentage), trigger - tick)
        limit = _snap(raw, tick, "floor")
        if limit <= 0:
            raise BreezeError(
                f"The stop price for {instrument.symbol} is too low to protect with a limit. "
                "Use a higher trigger price."
            )
        return limit
    raw = max(trigger * (1 + percentage), trigger + tick)
    return _snap(raw, tick, "ceil")


def market_limit(ltp: float | None, action: str, instrument: Instrument) -> float:
    """The protected LIMIT that stands in for a MARKET order, from the last price."""
    if ltp is None or not math.isfinite(ltp) or ltp <= 0:
        raise BreezeError(
            f"The price of {instrument.symbol} could not be read right now, so a market order "
            "was not sent. Try again shortly, or place a limit order."
        )
    tick = _tick(instrument)
    price = calculate_protected_price(
        ltp,
        action.strip().upper(),
        instrument_type=instrument.instrument_type,
        tick_size=tick,
    )
    if price is None or not math.isfinite(price) or price <= 0:
        raise BreezeError(
            f"A protected price for {instrument.symbol} could not be worked out, so the order "
            "was not sent. Place a limit order instead."
        )
    return float(price)


def plan_order(
    pricetype: str,
    action: str,
    price: Any,
    trigger_price: Any,
    instrument: Instrument,
    ltp: float | None,
) -> Plan:
    """Decide the Breeze order type, price and trigger for an OpenAlgo price type.

    Args:
        pricetype: ``LIMIT``, ``MARKET``, ``SL`` or ``SL-M``.
        action: ``BUY`` or ``SELL``.
        price: The limit price (LIMIT and SL).
        trigger_price: The trigger (SL and SL-M).
        instrument: The contract being ordered.
        ltp: The last traded price, read for MARKET only.

    Raises:
        BreezeError: the price type is not offered, or a price needed for it is missing.
    """
    kind = (pricetype or "").strip().upper()
    if kind == "LIMIT":
        return Plan("limit", positive_price(price, "price"), None)
    if kind == "MARKET":
        return Plan("limit", market_limit(ltp, action, instrument), None)
    if kind == "SL":
        trigger = positive_price(trigger_price, "trigger price")
        return Plan("stoploss", positive_price(price, "price"), trigger)
    if kind == "SL-M":
        trigger = positive_price(trigger_price, "trigger price")
        return Plan("stoploss", protected_stop_limit(trigger, action, instrument), trigger)
    raise BreezeError(
        f"ICICI Direct does not offer the {pricetype} price type through this broker."
    )


def _price_text(value: float) -> str:
    return f"{value:.2f}"


def _derivative_fields(instrument: Instrument) -> dict[str, str]:
    if not instrument.is_derivative:
        return {}
    return {
        "expiry_date": expiry.to_breeze_iso(instrument.expiry),
        "right": instrument.right,
        "strike_price": instrument.strike_text,
    }


def build_place_body(
    instrument: Instrument,
    action: str,
    quantity: int,
    plan: Plan,
    validity: str,
    remark: str,
) -> dict[str, str]:
    """The body of ``POST order``. Derivative fields and the remark are sent only when set."""
    body: dict[str, str] = {
        "stock_code": instrument.stock_code,
        "exchange_code": instrument.exchange,
        "product": instrument.product,
        "action": action_text(action),
        "order_type": plan.order_type,
        "quantity": str(quantity),
        "price": _price_text(plan.price),
        "validity": validity,
    }
    if plan.trigger is not None:
        body["stoploss"] = _price_text(plan.trigger)
    body.update(_derivative_fields(instrument))
    if remark:
        body["user_remark"] = remark
    return body


def build_modify_body(
    order_id: str,
    instrument: Instrument,
    quantity: int,
    plan: Plan,
    validity: str,
) -> dict[str, str]:
    """The body of ``PUT order``: only the fields Breeze's modify call takes."""
    body: dict[str, str] = {
        "order_id": order_id,
        "exchange_code": instrument.exchange,
        "order_type": plan.order_type,
        "quantity": str(quantity),
        "price": _price_text(plan.price),
        "validity": validity,
    }
    if plan.trigger is not None:
        body["stoploss"] = _price_text(plan.trigger)
    body.update(_derivative_fields(instrument))
    return body
