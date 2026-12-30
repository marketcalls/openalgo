"""Short-option margin estimate for Sandbox mode.

A short option blocks margin on the underlying notional, not on the premium.
The exchange requirement is SPAN plus exposure, which depends on volatility,
expiry and the rest of the basket. Sandbox uses a deterministic estimate here:
``option_sell_margin_percent`` of the underlying notional. The default 11.5%
is about the 9.5% SPAN and 2% exposure a live index option short blocked when
this was measured.

The calculation is pure: callers supply the reference price and the config
value, so it is testable without a database, broker or clock.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

OPTION_SELL_MARGIN_PERCENT_KEY = "option_sell_margin_percent"
DEFAULT_OPTION_SELL_MARGIN_PERCENT = "11.5"
MIN_OPTION_SELL_MARGIN_PERCENT = Decimal("0.1")
MAX_OPTION_SELL_MARGIN_PERCENT = Decimal("100")
OPTION_SELL_MARGIN_PERCENT_DESCRIPTION = (
    "SPAN and exposure margin for selling options as % of underlying notional "
    "(default 11.5 = about 9.5 SPAN + 2 exposure) - Range: 0.1-100"
)


def default_config_rows() -> list[dict[str, str]]:
    """The short-option margin setting in the shape sandbox_config holds."""
    return [
        {
            "config_key": OPTION_SELL_MARGIN_PERCENT_KEY,
            "config_value": DEFAULT_OPTION_SELL_MARGIN_PERCENT,
            "description": OPTION_SELL_MARGIN_PERCENT_DESCRIPTION,
        }
    ]


def parse_margin_percent(value: object) -> Decimal | None:
    """Parse a stored or submitted percentage, or None when it is unusable."""
    try:
        percent = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None
    if not percent.is_finite():
        return None
    if percent < MIN_OPTION_SELL_MARGIN_PERCENT or percent > MAX_OPTION_SELL_MARGIN_PERCENT:
        return None
    return percent


def validate_margin_percent(value: object) -> str | None:
    """Return a trader-facing error for an invalid percentage, or None."""
    try:
        percent = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return "Option sell margin percent must be a valid number"
    if not percent.is_finite():
        return "Option sell margin percent must be a valid number"
    if percent < MIN_OPTION_SELL_MARGIN_PERCENT:
        return f"Option sell margin percent must be at least {MIN_OPTION_SELL_MARGIN_PERCENT}"
    if percent > MAX_OPTION_SELL_MARGIN_PERCENT:
        return f"Option sell margin percent cannot exceed {MAX_OPTION_SELL_MARGIN_PERCENT}"
    return None


def _positive_decimal(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, AttributeError):
        return None
    if not number.is_finite() or number <= 0:
        return None
    return number


def reference_price(underlying_price: object, strike: object) -> Decimal | None:
    """The underlying price for the notional, falling back to the strike.

    Callers that know the underlying LTP pass it; a direct placeorder call
    usually does not, and the strike is a close and stable proxy for the
    underlying notional on near-the-money options.
    """
    return _positive_decimal(underlying_price) or _positive_decimal(strike)


def short_option_margin(
    quantity: int,
    reference: Decimal,
    margin_percent: Decimal,
    contract_value: Decimal = Decimal("1"),
) -> Decimal:
    """SPAN-style margin for a short option, rounded to the paisa.

    Args:
        quantity: Option units (lots times lot size), always positive.
        reference: Underlying price, or the strike when the underlying is unknown.
        margin_percent: Percentage of notional to block.
        contract_value: Exchange contract multiplier; 1 for Indian F&O options.

    Returns:
        The margin to block in rupees.
    """
    if quantity < 0:
        raise ValueError("quantity must not be negative")
    if reference <= 0:
        raise ValueError("reference price must be positive")
    if margin_percent <= 0:
        raise ValueError("margin percent must be positive")
    if contract_value <= 0:
        raise ValueError("contract value must be positive")
    margin = Decimal(quantity) * reference * contract_value * margin_percent / Decimal("100")
    return margin.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
