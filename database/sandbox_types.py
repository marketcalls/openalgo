"""How the sandbox stores a price, and at what precision it is read back.

A price on an Indian exchange is read at two places, as in every release so
far. A price on a crypto exchange is read in full, because its tick can be far
smaller: a stop at 0.0849 read as 0.08 fires at the wrong price.

Only SQLite keeps the full number whatever the column declares. Another
database rounds to the declared scale as it saves, so there a finer crypto
price has to be refused (:func:`refuse_what_is_not_kept`).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import DECIMAL, ColumnElement, Dialect, Float, String, case, cast, type_coerce
from sqlalchemy.types import TypeDecorator

from utils.constants import CRYPTO_EXCHANGES

_TWO_PLACES = Decimal("0.01")


def keeps_full_numbers() -> bool:
    """Whether the sandbox database stores a number as given, whatever its column declares."""
    return "sqlite" in os.getenv("SANDBOX_DATABASE_URL", "sqlite")


def is_read_in_full(exchange: str) -> bool:
    """Whether this exchange's prices are read back exactly as they were given."""
    return keeps_full_numbers() and exchange in CRYPTO_EXCHANGES


def as_read_back(price: Decimal, exchange: str) -> Decimal:
    """What a price given for this exchange is read back as once it is stored."""
    if is_read_in_full(exchange):
        return price
    return price.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def refuse_what_is_not_kept(exchange: str, *prices: Decimal | None) -> str | None:
    """Why this database cannot hold one of an order's prices, or None when it can."""
    if keeps_full_numbers() or exchange not in CRYPTO_EXCHANGES:
        return None
    for price in prices:
        if price is not None and price != as_read_back(price, exchange):
            return (
                f"This sandbox database keeps two decimals, so it cannot hold the price {price}. "
                "Set SANDBOX_DATABASE_URL to an SQLite file to trade it in Analyzer mode"
            )
    return None


def _own_exchange(table: Any) -> ColumnElement[str]:
    exchange: ColumnElement[str] = table.c.exchange
    return exchange


class SandboxPrice(TypeDecorator[Decimal]):
    """A price column that is read at the precision of its row's exchange.

    The database applies the rule inside the SELECT, so it holds for a whole
    row and for this column on its own alike. It changes no stored value and
    not the table: the DDL is DECIMAL(10, 2), as it was.

    Args:
        exchange_of: Gives the exchange for a row of the column's table, when
            the table has no ``exchange`` column of its own.
    """

    impl = DECIMAL(10, 2)
    cache_ok = True

    def __init__(self, exchange_of: Callable[[Any], ColumnElement[str]] = _own_exchange) -> None:
        super().__init__()
        self.exchange_of = exchange_of

    def column_expression(self, column: Any) -> ColumnElement[Any]:
        """A crypto price as text, which :meth:`result_processor` tells from the others."""
        if not keeps_full_numbers():
            return column
        while getattr(column, "table", None) is None:
            column = column.element
        crypto = self.exchange_of(column.table).in_(sorted(CRYPTO_EXCHANGES))
        read = case((crypto, cast(column, String)), else_=type_coerce(column, Float))
        return type_coerce(read, self)

    def result_processor(self, dialect: Dialect, coltype: object) -> Callable[[Any], Any]:
        """Text in full, but never with fewer than two places; a number as DECIMAL(10, 2)."""
        rounded = super().result_processor(dialect, coltype)

        def read(value: Any) -> Any:
            if not isinstance(value, str):
                return rounded(value) if rounded else value
            price = Decimal(value)
            whole = price == price.quantize(_TWO_PLACES)
            return price.quantize(_TWO_PLACES) if whole else price

        return read
