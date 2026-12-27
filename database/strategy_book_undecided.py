"""The legs a strategy held before the book kept Live and Sandbox apart.

`database/strategy_book_migration.py` decides what it can. The rest are
undecided: they count in both modes, as every leg did before, until the trader
says which one they were.
"""

from __future__ import annotations

from typing import Any

import database.strategy_book_db as book
from utils.logging import get_logger

logger = get_logger(__name__)


def take_back_mixed_legs() -> None:
    """Take back the mode of a leg that 2.0.4.4 or earlier has booked into since.

    Those versions know no mode: they book Live and Sandbox fills alike into the
    one leg a contract has, and leave the order's tag undecided. Here such a tag
    only ever belongs to an undecided leg. Where a contract has several legs
    they book nothing, so there is no leg to take back.
    """
    try:
        written = (
            book.db_session.query(book.StrategyOrderTag)
            .filter(
                book.StrategyOrderTag.mode == book.UNDECIDED,
                book.StrategyOrderTag.applied_quantity > 0,
            )
            .all()
        )
        for contract in {book.contract_of(tag) for tag in written}:
            held = book.db_session.query(book.StrategyPosition).filter_by(**dict(contract))
            legs: list[Any] = held.all()
            if len(legs) == 1:
                legs[0].mode = book.UNDECIDED
                legs[0].traded_on = legs[0].session_start_quantity = None
        book.db_session.commit()
    finally:
        book.db_session.remove()


def name_undecided_strategies() -> None:
    try:
        rows = (
            book.db_session.query(book.StrategyPosition.strategy)
            .filter_by(mode=book.UNDECIDED)
            .distinct()
        )
        names = sorted(row.strategy for row in rows)
    finally:
        book.db_session.remove()
    if names:
        logger.warning(
            f"Strategy book: {', '.join(names)}: positions from before Live and Sandbox were "
            f"kept apart count in both, as they did before. {how_to_settle('NAME')}"
        )


def how_to_settle(strategy: str) -> str:
    """What a trader does to say which mode a strategy's undecided legs were in."""
    return (
        "To say which one they were, stop OpenAlgo and run this in the upgrade folder: "
        f'uv run migrate_strategy_book_modes.py --strategy "{strategy}" --mode live '
        "(or --mode sandbox)"
    )


def settle_undecided(strategy: str, mode: book.BookMode, user_id: str | None) -> int:
    """Give a strategy's undecided legs to the mode the trader says they belong to.

    That mode's figures stay what they were. The other mode keeps only the
    trades known to be its own.

    Args:
        user_id: Whose legs, a leg with no owner included, or None for every user's.

    Returns:
        How many legs were settled.
    """
    owners = None if user_id is None else book.owners_of(user_id)
    with book._fill_lock:
        book.db_session.expire_all()
        try:
            undecided = [
                (leg, figures)
                for leg, figures in book.counted_rows(mode, owners, strategy)
                if leg.mode == book.UNDECIDED
            ]
            for leg, figures in undecided:
                contract = dict(book.contract_of(leg))
                _settle_tags(contract, mode)
                book.copy_figures(figures, leg)
                book.db_session.query(book.StrategyCarriedLeg).filter_by(leg_id=leg.id).delete(
                    synchronize_session=False
                )
                book.db_session.query(book.StrategyPosition).filter_by(
                    **contract, mode=mode
                ).delete(synchronize_session=False)
                leg.mode = mode
            book.db_session.commit()
            return len(undecided)
        except Exception:
            book.db_session.rollback()
            raise
        finally:
            book.db_session.remove()


def _settle_tags(contract: dict[str, str], mode: book.BookMode) -> None:
    """Give the orders booked into an undecided leg the mode it is settled in.

    One without a fill stays undecided: its fill says which mode it was in. An
    order the mode already has a tag for keeps that one.
    """
    booked = book.db_session.query(book.StrategyOrderTag).filter(
        book.StrategyOrderTag.applied_quantity > 0,
        book.StrategyOrderTag.mode == book.UNDECIDED,
        *(getattr(book.StrategyOrderTag, name) == value for name, value in contract.items()),
    )
    known = book.db_session.query(book.StrategyOrderTag.orderid).filter_by(mode=mode)
    booked.filter(book.StrategyOrderTag.orderid.in_(known)).delete(synchronize_session=False)
    booked.update({"mode": mode}, synchronize_session=False)
