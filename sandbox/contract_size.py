"""How much of its underlying one contract is, which scales a position's margin and profit.

An Indian contract is 1. A crypto one is often a small part of a coin, and a broker lists only the
contracts that still trade, so its size is kept with the position for the day it expires.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol

from database.sandbox_db import SandboxPositions, add_contract_value_column, db_session, engine
from database.token_db import get_symbol_info
from utils.constants import CRYPTO_EXCHANGES
from utils.logging import get_logger
from utils.symbol_utils import normalize_contract_value

logger = get_logger(__name__)

SIZE_UNKNOWN_MESSAGE = (
    "The size of this contract is not known: the broker no longer lists it, and the position was "
    "opened before sizes were kept. Its profit cannot be worked out, so it stays open until the "
    "broker lists the contract again or the sandbox is reset"
)


class SizedPosition(Protocol):
    """What these functions read of a ``SandboxPositions`` row."""

    symbol: str
    exchange: str
    contract_value: float | None


def listed_size(symbol: str, exchange: str) -> Decimal | None:
    """The size in the broker's list, or None for a crypto contract that is not in it."""
    listed = get_symbol_info(symbol, exchange)
    if listed is None and exchange in CRYPTO_EXCHANGES:
        return None
    return normalize_contract_value(listed.contract_value if listed else None)


def contract_size(position: SizedPosition) -> Decimal | None:
    """The size kept with a position, else the listed one, else None: it is never guessed."""
    if position.exchange in CRYPTO_EXCHANGES and position.contract_value is not None:
        return normalize_contract_value(position.contract_value)
    return listed_size(position.symbol, position.exchange)


def keep_contract_sizes() -> None:
    """Give each open crypto position that has no size the listed one, while there is one.

    It runs at every start and after every contract download, for positions from before sizes were
    kept. It never raises.
    """
    try:
        add_contract_value_column(engine)
        without = (
            SandboxPositions.exchange.in_(CRYPTO_EXCHANGES),
            SandboxPositions.quantity != 0,
            SandboxPositions.contract_value.is_(None),
        )
        contracts = db_session.query(SandboxPositions.symbol, SandboxPositions.exchange)
        for symbol, exchange in contracts.filter(*without).distinct().all():
            size = listed_size(symbol, exchange)
            if size is None:
                logger.warning(f"Position in {symbol} on {exchange}: {SIZE_UNKNOWN_MESSAGE}")
                continue
            SandboxPositions.query.filter_by(symbol=symbol, exchange=exchange).filter(
                *without
            ).update(
                # The position's own time decides whether it is from an earlier session.
                {"contract_value": float(size), "updated_at": SandboxPositions.updated_at},
                synchronize_session=False,
            )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep the contract sizes of the open sandbox positions")
