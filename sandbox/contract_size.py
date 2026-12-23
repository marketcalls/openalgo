"""How much of its underlying one contract is, which scales a position's margin and profit.

An Indian contract is 1. A crypto one is often a small part of a coin, and a broker lists only the
contracts that still trade, so its size is kept with the position for the day it expires, and with
each trade for the cost report.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import ColumnElement

from database.sandbox_db import (
    SandboxPositions,
    SandboxTrades,
    add_contract_value_columns,
    db_session,
    engine,
)
from database.token_db import get_symbol_info
from utils.constants import CRYPTO_EXCHANGES
from utils.logging import get_logger
from utils.symbol_utils import normalize_contract_value

logger = get_logger(__name__)

SIZE_UNKNOWN_MESSAGE = (
    "The size of this contract is not known: the broker no longer lists it, and the position was "
    "opened before sizes were kept. Its profit cannot be worked out, so it stays open and keeps "
    "its margin until the broker lists the contract again. A sandbox reset closes it and frees "
    "the margin"
)


class Sized(Protocol):
    """What these functions read of a ``SandboxPositions`` or ``SandboxTrades`` row."""

    symbol: str
    exchange: str
    contract_value: float | None


def listed_size(symbol: str, exchange: str) -> Decimal | None:
    """The size in the broker's list, or None for a crypto contract that is not in it."""
    listed = get_symbol_info(symbol, exchange)
    if listed is None and exchange in CRYPTO_EXCHANGES:
        return None
    return normalize_contract_value(listed.contract_value if listed else None)


def size_to_keep(symbol: str, exchange: str) -> Decimal | None:
    """What a new trade or position keeps as its size: nothing on an Indian exchange."""
    return listed_size(symbol, exchange) if exchange in CRYPTO_EXCHANGES else None


def traded_size(trade: Sized) -> Decimal | None:
    """The size a trade was made at, or None for a crypto trade that kept none."""
    if trade.exchange not in CRYPTO_EXCHANGES:
        return Decimal(1)
    return None if trade.contract_value is None else Decimal(str(trade.contract_value))


def contract_size(position: Sized) -> Decimal | None:
    """The size kept with a position, else the listed one, else None: it is never guessed."""
    if position.exchange in CRYPTO_EXCHANGES and position.contract_value is not None:
        return normalize_contract_value(position.contract_value)
    return listed_size(position.symbol, position.exchange)


def keep_contract_sizes() -> None:
    """Give each open crypto position and each crypto trade without a size the listed one.

    It runs at every start and after every contract download, for rows from before sizes were
    kept. It never raises.
    """
    try:
        add_contract_value_columns(engine)
        # The position's own time decides whether it is from an earlier session.
        same_time = {"updated_at": SandboxPositions.updated_at}
        for contract in _fill_sizes(SandboxPositions, SandboxPositions.quantity != 0, **same_time):
            logger.warning(f"Position in {contract}: {SIZE_UNKNOWN_MESSAGE}")
        _fill_sizes(SandboxTrades)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep the contract sizes of the sandbox")


def _fill_sizes(
    table: type[SandboxPositions | SandboxTrades], *which: ColumnElement[bool], **also: Any
) -> list[str]:
    """Fill the empty sizes of a table from the broker's list; return the contracts not in it."""
    without = (table.exchange.in_(CRYPTO_EXCHANGES), table.contract_value.is_(None), *which)
    unknown = []
    for symbol, exchange in (
        db_session.query(table.symbol, table.exchange).filter(*without).distinct().all()
    ):
        size = listed_size(symbol, exchange)
        if size is None:
            unknown.append(f"{symbol} on {exchange}")
            continue
        table.query.filter_by(symbol=symbol, exchange=exchange).filter(*without).update(
            {"contract_value": float(size), **also}, synchronize_session=False
        )
    return unknown
