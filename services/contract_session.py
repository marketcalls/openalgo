"""When a contract's trading session ends on a given day.

The market calendar answers for an exchange: its hours, its holidays and its
special sessions. From 7 December 2026 one rule depends on the contract as well
(SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026, NSE
circular NSE/FAOP/77356 of 6 November 2026, BSE notice 20261125-25 of
25 November 2026): an index future or option stops trading at 15:30 on its own
expiry day, while the same index's later expiries, and stock futures and options
on their expiry day too, trade to the NFO or BFO close.

What a contract is comes from the symbol master: its underlying, its instrument
type and its expiry. Elsewhere than NFO and BFO, and for a contract the master
does not hold, the answer is the exchange's own session, so it is never earlier
than the calendar's.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, TypedDict

from database.market_calendar_db import IST, get_effective_session_window
from database.token_db import get_symbol_info
from utils.constants import EXCHANGE_BFO, EXCHANGE_NFO, INDEX_DERIVATIVE_UNDERLYINGS

#: The exchanges whose index contracts close early on their expiry day.
EXPIRY_DAY_RULE_EXCHANGES = frozenset({EXCHANGE_NFO, EXCHANGE_BFO})

#: When an index future or option stops trading on its own expiry day.
EXPIRING_INDEX_CLOSE = time(15, 30)

# The master's expiry spellings: "09-DEC-26", and "09-DEC-2026" from some brokers.
_EXPIRY_FORMATS = ("%d-%b-%y", "%d-%b-%Y")


class SessionWindow(TypedDict):
    """A trading window in epoch milliseconds, both ends inside it.

    The shape of ``database.market_calendar_db.get_effective_session_window``.
    ``is_special`` is true on a day whose hours differ from the exchange's
    regular ones: a special session, a holiday window, or an index contract's
    expiry day.
    """

    start_ms: int
    end_ms: int
    is_special: bool


@dataclass(frozen=True)
class ContractTerms:
    """What the symbol master says about a contract.

    Attributes:
        underlying: The underlying, such as NIFTY or RELIANCE, in capitals.
        instrument_type: The master's code in capitals: FUT, CE or PE, or a
            broker's own FUTIDX, OPTIDX, FUTSTK or OPTSTK. Empty when unstated.
        expiry: The expiry date, or None when the master states none it can read.
    """

    underlying: str
    instrument_type: str
    expiry: date | None

    @classmethod
    def from_master(cls, underlying: Any, instrument_type: Any, expiry: Any) -> ContractTerms:
        """Read the terms from a master contract row's own fields.

        Args:
            underlying: The row's underlying (``name`` on a derivative row).
            instrument_type: The row's ``instrumenttype``.
            expiry: The row's ``expiry``, as the master spells it.

        Returns:
            The terms; a field the row does not carry is left empty.
        """
        return cls(
            underlying=_capitals(underlying),
            instrument_type=_capitals(instrument_type),
            expiry=_expiry_date(expiry),
        )

    @property
    def is_index_derivative(self) -> bool:
        """Whether this is an index future or option rather than a stock one.

        A broker that keeps the exchange's own codes says so in the code
        (FUTIDX and OPTIDX against FUTSTK and OPTSTK). The codes OpenAlgo
        normalises to (FUT, CE, PE) do not, and then the underlying decides.
        """
        if self.instrument_type.endswith("IDX"):
            return True
        if self.instrument_type.endswith("STK"):
            return False
        return self.underlying in INDEX_DERIVATIVE_UNDERLYINGS


def _capitals(value: Any) -> str:
    return value.strip().upper() if isinstance(value, str) else ""


def _expiry_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _capitals(value)
    for spelling in _EXPIRY_FORMATS:
        try:
            return datetime.strptime(text, spelling).date()
        except ValueError:
            continue
    return None


def _epoch_ms(on_date: date, clock: time) -> int:
    return int(IST.localize(datetime.combine(on_date, clock)).timestamp() * 1000)


def contract_terms(symbol: str, exchange: str) -> ContractTerms | None:
    """The terms of a contract, from the symbol master.

    Args:
        symbol: The OpenAlgo symbol.
        exchange: The exchange code.

    Returns:
        The terms, or None when the master holds no row for the pair (a failed
        lookup reads the same way, and is logged by the lookup itself).
    """
    info = get_symbol_info(symbol, exchange)
    if info is None:
        return None
    return ContractTerms.from_master(info.underlying or info.name, info.instrumenttype, info.expiry)


def terms_session_window(
    exchange: str, terms: ContractTerms | None, on_date: date
) -> SessionWindow | None:
    """The window a contract with these terms trades in on a date.

    For a caller that already holds the master row; ``contract_session_window``
    reads it.

    Args:
        exchange: The contract's exchange code.
        terms: The contract's terms, or None when they are not known, which
            answers with the exchange's session.
        on_date: The trading date.

    Returns:
        The window, or None when the contract does not trade that day: the
        exchange is closed, or an index contract's expiry day has no session
        before 15:30.
    """
    exchange = exchange.upper()
    window = get_effective_session_window(on_date, exchange)
    if window is None:
        return None
    start_ms = int(window["start_ms"])
    end_ms = int(window["end_ms"])
    is_special = bool(window.get("is_special"))
    if (
        exchange in EXPIRY_DAY_RULE_EXCHANGES
        and terms is not None
        and terms.expiry == on_date
        and terms.is_index_derivative
    ):
        cutoff = _epoch_ms(on_date, EXPIRING_INDEX_CLOSE)
        if cutoff <= start_ms:
            return None
        if cutoff < end_ms:
            end_ms = cutoff
            is_special = True
    return SessionWindow(start_ms=start_ms, end_ms=end_ms, is_special=is_special)


def contract_session_window(symbol: str, exchange: str, on_date: date) -> SessionWindow | None:
    """The window one contract trades in on a date.

    The exchange's session from the market calendar (its timings, holidays and
    special sessions), ended at 15:30 for an NFO or BFO index future or option
    on its own expiry day. The contract is read from the symbol master.

    Args:
        symbol: The OpenAlgo symbol, such as NIFTY08DEC2624500CE.
        exchange: The exchange code.
        on_date: The trading date.

    Returns:
        The window, or None when the contract does not trade that day.
    """
    exchange = exchange.upper()
    terms = contract_terms(symbol, exchange) if exchange in EXPIRY_DAY_RULE_EXCHANGES else None
    return terms_session_window(exchange, terms, on_date)
