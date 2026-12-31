"""OpenAlgo GTT requests in the shape of Firstock's OCO endpoints.

Firstock has a two-leg OCO and no single trigger. Leg 1 is the stop-loss and
carries its limit as ``price``; leg 2 is the target and carries it as
``targetPrice``.
"""

from __future__ import annotations

from typing import Any

from broker.firstock.mapping.transform_data import map_product_type
from database.token_db import get_br_symbol, get_symbol_info
from utils.logging import get_logger
from utils.mpp_slab import calculate_protected_price, get_instrument_type_from_symbol

logger = get_logger(__name__)

SINGLE_NOT_SUPPORTED = (
    "Firstock supports only OCO triggers, a stop-loss and a target together. "
    "Choose OCO and set both, or place a stop-loss order."
)


class GttRefused(ValueError):
    """A GTT refused before anything is sent; the message names the fix."""


def _limit_prices(data: dict[str, Any]) -> tuple[float, float]:
    """The (stop-loss, target) limit prices.

    Firstock's legs are limit orders only, so MARKET is sent as a limit moved
    past each leg's own trigger by OpenAlgo's market price protection.
    """
    if str(data.get("pricetype") or "LIMIT").upper() != "MARKET":
        return float(data["stoploss"]), float(data["target"])

    symbol, exchange = data["symbol"], data["exchange"]
    info = get_symbol_info(symbol, exchange)
    tick_size = getattr(info, "tick_size", None)
    if not tick_size:
        # An off-tick limit is only rejected once the trigger fires, which
        # would leave the position without its stop.
        raise GttRefused(
            f"The tick size of {symbol} is not known, so a market OCO cannot be priced. "
            "Download the master contract again, or use LIMIT prices."
        )

    def protected(trigger: float) -> float:
        return calculate_protected_price(
            price=float(trigger),
            action=data["action"],
            symbol=symbol,
            instrument_type=get_instrument_type_from_symbol(symbol),
            tick_size=float(tick_size),
        )

    return protected(data["triggerprice_sl"]), protected(data["triggerprice_tg"])


def build_oco_order(data: dict[str, Any]) -> dict[str, Any]:
    """The body /placeOcoOrder and /modifyOcoOrder share, without credentials.

    Raises:
        GttRefused: The request is one Firstock cannot take.
    """
    if str(data.get("trigger_type") or "").upper() != "OCO":
        raise GttRefused(SINGLE_NOT_SUPPORTED)

    symbol, exchange = data["symbol"], data["exchange"]
    br_symbol = get_br_symbol(symbol, exchange)
    if not br_symbol:
        raise GttRefused(
            f"{symbol} was not found on {exchange}. Check the symbol, or download the "
            "master contract again."
        )

    stoploss, target = _limit_prices(data)
    leg = {
        "transactionType": "B" if data["action"].upper() == "BUY" else "S",
        "priceType": "LMT",
        "product": map_product_type(data["product"]),
        "retention": "DAY",
        "quantity": str(data["quantity"]),
    }
    return {
        "exchange": exchange,
        "tradingSymbol": br_symbol.replace("&", "%26"),
        "validity": "GTT",
        "OrderParamsLeg1": {
            **leg,
            "triggerPrice": str(data["triggerprice_sl"]),
            "price": str(stoploss),
        },
        "OrderParamsLeg2": {
            **leg,
            "triggerPrice": str(data["triggerprice_tg"]),
            "targetPrice": str(target),
        },
    }
