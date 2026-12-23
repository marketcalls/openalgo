"""How the sandbox stores a price or a quantity, and what is read back.

A price on an Indian exchange is read at two places, as in every release so
far. A price on a crypto exchange is read in full, because its tick can be far
smaller: a stop at 0.0849 read as 0.08 fires at the wrong price.

A quantity is a whole number on an Indian exchange. On a crypto exchange it can
be a fraction, held as an exact Decimal so that 0.06 less 0.05 less 0.01 is
zero. A whole quantity is always an int.

Only SQLite keeps the full number whatever the column declares. Another
database rounds as it saves, so there a finer crypto price or a fraction has to
be refused (:func:`refuse_what_is_not_kept`).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import (
    DECIMAL,
    ColumnElement,
    Dialect,
    Float,
    Integer,
    String,
    case,
    cast,
    type_coerce,
)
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


def as_quantity(value: object) -> int | Decimal:
    """A number as an exact quantity: an int when it is whole, else a Decimal.

    Raises:
        ValueError: It is not a finite number.
    """
    try:
        # A float is good to 15 digits: 57 lots of 0.01 arrive as 0.5700000000000001.
        number = Decimal(f"{value:.15g}" if isinstance(value, float) else str(value))
    except InvalidOperation as error:
        raise ValueError(f"Not a quantity: {value}") from error
    if not number.is_finite():
        raise ValueError(f"Not a quantity: {value}")
    return int(number) if number == number.to_integral_value() else number


def quantity_asked(value: Any, exchange: str) -> int | Decimal:
    """The quantity an order asks for, which only a crypto exchange takes in fractions.

    Raises:
        ValueError: It is not a number.
        TypeError: It is not a number.
    """
    return as_quantity(value) if exchange in CRYPTO_EXCHANGES else int(value)


def is_whole_lots(quantity: int | Decimal, lot_size: float) -> bool:
    """Whether a quantity is a multiple of the lot. In floats, 3 % 0.01 is not zero."""
    return Decimal(quantity) % Decimal(str(lot_size)) == 0


def as_number(quantity: int | Decimal) -> int | float:
    """A quantity as JSON, a CSV and an event carry it: never text, as a Decimal would be."""
    return quantity if isinstance(quantity, int) else float(quantity)


def quantity_read(value: Any, mode: object) -> int | float:
    """A quantity from an order or a position, for code that also reads live ones.

    Args:
        value: The quantity as the service or the event gave it.
        mode: Its ``mode``. A sandbox ("analyze") quantity keeps its fraction;
            a live one is cut to a whole number.
    """
    return as_number(as_quantity(value)) if mode == "analyze" else int(value)


def refuse_what_is_not_kept(
    exchange: str, *prices: Decimal | None, quantity: int | Decimal = 0
) -> str | None:
    """Why this database cannot hold an order's quantity or a price, or None when it can."""
    if keeps_full_numbers() or exchange not in CRYPTO_EXCHANGES:
        return None
    if not isinstance(quantity, int):
        return (
            f"This sandbox database keeps whole quantities, so it cannot hold {quantity}. "
            "Set SANDBOX_DATABASE_URL to an SQLite file to trade it in Analyzer mode"
        )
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


class SandboxQuantity(TypeDecorator[Any]):
    """A quantity column: an int when whole, an exact Decimal when not.

    The DDL is INTEGER, as it was. SQLite keeps a fraction in such a column as
    the double it is given, which holds 15 digits exactly.
    """

    impl = Integer
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> int | float | None:
        """The number to store, refused rather than rounded when it cannot be kept.

        Raises:
            ValueError: This database would change the quantity.
        """
        if value is None:
            return None
        quantity = as_quantity(value)
        if isinstance(quantity, int):
            return quantity
        stored = float(quantity)
        if not keeps_full_numbers() or Decimal(str(stored)) != quantity:
            raise ValueError(f"The sandbox database cannot hold the quantity {quantity} exactly")
        return stored

    def process_result_value(self, value: Any, dialect: Dialect) -> int | Decimal | None:
        """The stored number, with its type telling a fraction from a whole quantity."""
        return value if value is None or isinstance(value, int) else as_quantity(value)
