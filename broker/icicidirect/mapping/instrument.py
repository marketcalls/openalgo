"""The instrument an OpenAlgo symbol names, in the terms the Breeze API takes.

The master contract stores the Breeze ``stock_code`` in ``brsymbol`` (the
ShortName column) and the OpenAlgo base in ``symbol``. Equity uses ``cash``.
Index futures and options are not traded here: the Breeze plugin offers
NSE equity and NFO stock and index derivatives only.
"""

from dataclasses import dataclass
from decimal import Decimal

from broker.icicidirect.api.errors import BreezeError

SUPPORTED_EXCHANGES: tuple[str, ...] = ("NSE", "NFO")
EQUITY_TYPE = "EQ"
FUTURE_TYPE = "FUT"
OPTION_TYPES: tuple[str, ...] = ("CE", "PE")


@dataclass(frozen=True)
class Instrument:
    """One tradable contract, resolved from its OpenAlgo symbol."""

    symbol: str
    exchange: str
    stock_code: str
    instrument_type: str
    expiry: str
    strike: float | None
    tick_size: float | None
    lotsize: int | None

    @property
    def product(self) -> str:
        """Breeze's ``product`` (and ``product_type``): cash, futures or options."""
        if self.instrument_type == FUTURE_TYPE:
            return "futures"
        if self.instrument_type in OPTION_TYPES:
            return "options"
        return "cash"

    @property
    def right(self) -> str:
        """Breeze's ``right``: call, put, or others for cash and futures."""
        if self.instrument_type == "CE":
            return "call"
        if self.instrument_type == "PE":
            return "put"
        return "others"

    @property
    def strike_text(self) -> str:
        """Breeze's ``strike_price`` as text: ``0`` for cash and futures."""
        if self.instrument_type not in OPTION_TYPES or self.strike is None:
            return "0"
        return format_strike(self.strike)

    @property
    def is_derivative(self) -> bool:
        return self.exchange == "NFO"


def format_strike(value: float) -> str:
    """Render a strike the way OpenAlgo symbols carry it: ``24800``, ``187.5``."""
    return format(Decimal(str(value)).normalize(), "f")


def derivative_symbol(
    base: str, expiry_suffix: str, strike: float | None, instrument_type: str
) -> str:
    """Build an OpenAlgo derivative symbol, ``NIFTY27FEB2524800CE`` or ``NIFTY27FEB25FUT``."""
    if instrument_type == FUTURE_TYPE:
        return f"{base}{expiry_suffix}FUT"
    if strike is None:
        raise BreezeError("An option without a strike price cannot be named.")
    return f"{base}{expiry_suffix}{format_strike(strike)}{instrument_type}"


def build_instrument(  # noqa: PLR0913 (keyword-only, one argument per master column the contract is built from)
    *,
    symbol: str,
    exchange: str,
    stock_code: str,
    instrument_type: str,
    expiry: str,
    strike: float | None,
    tick_size: float | None,
    lotsize: int | None,
) -> Instrument:
    """Validate a master row for trading and return its instrument.

    Raises:
        BreezeError: the exchange is not offered here, or the row is not a contract
            the Breeze API can place (a derivative without an expiry, an option
            without a strike).
    """
    if exchange not in SUPPORTED_EXCHANGES:
        raise BreezeError(
            "ICICI Direct trades NSE equity and NFO derivatives through this broker. "
            f"{exchange} is not available here."
        )
    if exchange == "NSE":
        if instrument_type != EQUITY_TYPE:
            raise BreezeError(f"{symbol} is not an NSE equity this broker can trade.")
    else:
        if instrument_type not in (FUTURE_TYPE, *OPTION_TYPES):
            raise BreezeError(f"{symbol} is not an NFO contract this broker can trade.")
        if not expiry:
            raise BreezeError(
                f"{symbol} has no expiry date in the symbol list. Refresh the symbol list."
            )
        if instrument_type in OPTION_TYPES and (strike is None or strike <= 0):
            raise BreezeError(
                f"{symbol} has no strike price in the symbol list. Refresh the symbol list."
            )
    if not stock_code:
        raise BreezeError(
            f"{symbol} has no ICICI Direct code in the symbol list. Refresh the symbol list."
        )
    return Instrument(
        symbol=symbol,
        exchange=exchange,
        stock_code=stock_code,
        instrument_type=instrument_type,
        expiry=expiry if exchange == "NFO" else "",
        strike=strike if instrument_type in OPTION_TYPES else None,
        tick_size=tick_size,
        lotsize=lotsize,
    )
