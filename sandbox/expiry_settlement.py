"""Closing one expired contract: its P&L, its margin and its row, in one commit."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from database.sandbox_db import db_session
from database.token_db import get_symbol_info
from sandbox.fund_manager import FundManager
from sandbox.position_manager import (
    claim_position_for_settlement,
    get_contract_expiry,
    get_expiry_settlement_price,
    release_position_feed,
)
from sandbox.resting_orders import to_paisa
from utils.logging import get_logger
from utils.symbol_utils import normalize_contract_value

logger = get_logger(__name__)


class HeldPosition(Protocol):
    """What a settlement reads and writes of a ``SandboxPositions`` row."""

    user_id: str
    symbol: str
    exchange: str
    quantity: int | Decimal
    average_price: Decimal
    ltp: Decimal | None
    pnl: Decimal | None
    accumulated_realized_pnl: Decimal | None
    margin_blocked: Decimal | None
    updated_at: datetime


def settle_expired_position(position: HeldPosition) -> bool:
    """Close an expired position at its settlement price.

    Returns:
        True when it was closed. False when another settlement or a fill got
        there first, or its margin could not be released: the position then
        stays as it was and the next pass tries again.
    """
    symbol, exchange, user_id = position.symbol, position.exchange, position.user_id
    try:
        if not claim_position_for_settlement(position, position.quantity):
            db_session.rollback()
            logger.info(f"Expired {symbol} was settled or changed elsewhere; skipping")
            return False

        price = get_expiry_settlement_price(position)
        info = get_symbol_info(symbol, exchange)
        close_pnl = to_paisa(
            (price - position.average_price)
            * position.quantity
            * normalize_contract_value(info.contract_value if info else None)
        )
        margin = position.margin_blocked or Decimal("0.00")

        released, reason = FundManager(user_id).stage_release_margin(
            margin, close_pnl, f"Expired contract settlement: {symbol}"
        )
        if not released:
            db_session.rollback()
            logger.error(f"Expired {symbol} stays open until its margin can be released: {reason}")
            return False

        logger.info(
            f"Settling expired {symbol}: qty={position.quantity}, price={price}, "
            f"P&L={close_pnl}, margin released={margin}"
        )
        position.accumulated_realized_pnl = (
            position.accumulated_realized_pnl or Decimal("0.00")
        ) + close_pnl
        position.pnl = position.accumulated_realized_pnl
        position.quantity = 0
        position.ltp = price
        position.margin_blocked = Decimal("0.00")
        expiry = get_contract_expiry(symbol, exchange)
        if expiry:
            # Dates the row to its expiry day, which keeps it out of today's position book.
            position.updated_at = datetime.combine(expiry, datetime.min.time())
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(f"Could not settle expired {symbol} for user {user_id}")
        return False

    release_position_feed(user_id, symbol, exchange)
    return True
