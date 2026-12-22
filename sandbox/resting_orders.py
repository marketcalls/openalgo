"""What a resting sandbox order waits for, and what margin each reservation holds.

Placing, modifying, cancelling and filling an order, and reconciling the funds
row, all ask these functions, so an order never releases an amount the
reconciliation did not count or the position did not receive.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Protocol

from sqlalchemy import Float, and_, literal, or_, select, type_coerce

from database.sandbox_db import (
    SandboxGTT,
    SandboxGTTLeg,
    SandboxOrders,
    SandboxPositions,
    db_session,
)
from utils.logging import get_logger
from utils.symbol_utils import is_future, is_option

if TYPE_CHECKING:
    from datetime import datetime

    from sandbox.fund_manager import FundManager

logger = get_logger(__name__)

#: Order statuses in which an order still rests and can be filled, cancelled
#: or modified. Every transition out of them is a conditional UPDATE on this
#: set, so exactly one of a fill, a cancel and a trigger release wins an order.
PENDING_ORDER_STATUSES = ("open", "trigger pending")

_PAISA = Decimal("0.01")


class PlacedOrder(Protocol):
    """What these functions read of a ``SandboxOrders`` row."""

    orderid: str
    user_id: str
    symbol: str
    exchange: str
    product: str
    action: str
    quantity: int
    price_type: str
    order_status: str
    margin_blocked: Decimal | None
    order_timestamp: datetime
    update_timestamp: datetime


def to_paisa(amount: Decimal) -> Decimal:
    """Round to the two places every money column is read back with."""
    return Decimal(amount).quantize(_PAISA, rounding=ROUND_HALF_UP)


def awaits_trigger(order: PlacedOrder) -> bool:
    """Whether a pending stop order's trigger has yet to be touched.

    An open SL order is a limit order whose trigger fired. The exception is a
    row from an earlier release: before the "trigger pending" status existed a
    stop rested as open from the start, and one placed on a stale quote was
    opened without its trigger being met. Placement and the trigger release
    both write ``update_timestamp`` in IST; those rows still carry the
    database default, which is UTC and so reads earlier than the IST
    ``order_timestamp``.
    """
    if order.order_status == "trigger pending":
        return True
    return order.price_type == "SL" and order.update_timestamp < order.order_timestamp


def opening_quantity(position_quantity: int, action: str, quantity: int) -> int:
    """How much of an order opens exposure, once it has closed what it can.

    Args:
        position_quantity: The signed quantity held now.
        action: BUY or SELL.
        quantity: The order's quantity.
    """
    closable = position_quantity if action == "SELL" else -position_quantity
    return quantity - min(quantity, max(closable, 0))


def takes_margin(symbol: str, exchange: str, product: str, action: str) -> bool:
    """Whether opening this exposure blocks margin: all but a delivery sale of owned shares."""
    return (
        action == "BUY"
        or product in ("MIS", "NRML")
        or is_option(symbol, exchange)
        or is_future(symbol, exchange)
    )


def position_quantity(order: PlacedOrder) -> int:
    """The signed quantity held now in the position an order acts on."""
    quantity = db_session.execute(
        select(SandboxPositions.quantity).where(
            SandboxPositions.user_id == order.user_id,
            SandboxPositions.symbol == order.symbol,
            SandboxPositions.exchange == order.exchange,
            SandboxPositions.product == order.product,
        )
    ).scalar()
    return quantity or 0


def _margin_price(order: PlacedOrder) -> Decimal | None:
    """The price an order's margin is worked out at: the trigger for a stop, else its price.

    Read as stored. The column type rounds to two places on the way out, and a
    currency or crypto price has more, so the rounded one would give a margin
    that differs from the one placement reserved.
    """
    row = db_session.execute(
        select(
            type_coerce(SandboxOrders.price, Float),
            type_coerce(SandboxOrders.trigger_price, Float),
        ).where(SandboxOrders.orderid == order.orderid)
    ).first()
    if row is None:
        return None
    price = row[1] if order.price_type in ("SL", "SL-M") else row[0]
    return Decimal(str(price)) if price else None


def required_margin(funds: FundManager, order: PlacedOrder, held_quantity: int) -> Decimal | None:
    """The margin for the part of a placed order that opens exposure.

    Args:
        funds: The owner's fund manager, for the leverage rules.
        order: The order, as stored.
        held_quantity: The signed quantity its position holds now.

    Returns:
        The margin, zero for an order that only closes, or None when the order
        cannot be priced (no stored price, or an unknown symbol).
    """
    opening = opening_quantity(held_quantity, order.action, order.quantity)
    if opening == 0 or not takes_margin(order.symbol, order.exchange, order.product, order.action):
        return Decimal("0.00")
    price = _margin_price(order)
    if price is None:
        return None
    margin, _reason = funds.calculate_margin_required(
        order.symbol, order.exchange, order.product, opening, price, order.action
    )
    return margin


def reserved_margin(funds: FundManager, order: PlacedOrder, held_quantity: int) -> Decimal:
    """The margin a resting order holds in used margin.

    NULL records that nothing was reserved. Zero is what the migration that
    added the column gave every order already resting, so the reservation is
    worked out from the order instead. The sandbox fills an order whole or not
    at all, so the reservation is never split.
    """
    recorded = order.margin_blocked
    if recorded is None:
        return Decimal("0.00")
    if recorded > 0:
        return recorded
    return required_margin(funds, order, held_quantity) or Decimal("0.00")


def total_reserved_margin(funds: FundManager) -> Decimal | None:
    """Everything that holds margin for one account, each reservation once.

    Open positions, resting orders and GTTs are read in one statement, so in
    one snapshot. A fill moves margin from its order to the position without
    changing the funds row, and read separately it could be seen on both, or
    on neither.

    Returns:
        The total, or None when an order left the book while its unrecorded
        reservation was being worked out, and the caller must read again.
    """
    user_id = funds.user_id
    positions = (
        SandboxPositions.query.filter_by(user_id=user_id)
        .filter(SandboxPositions.quantity != 0)
        .with_entities(
            literal("position").label("holder"),
            SandboxPositions.id.label("holder_id"),
            SandboxPositions.margin_blocked.label("margin"),
        )
    )
    orders = (
        SandboxOrders.query.filter_by(user_id=user_id)
        .filter(
            SandboxOrders.order_status.in_(PENDING_ORDER_STATUSES),
            SandboxOrders.margin_blocked.is_not(None),
        )
        .with_entities(literal("order"), SandboxOrders.id, SandboxOrders.margin_blocked)
    )
    # A firing GTT is marked triggered in one commit and gives its margin up in
    # the next; until then its leg is still "triggering".
    firing = (
        select(SandboxGTTLeg.id)
        .where(SandboxGTTLeg.gtt_id == SandboxGTT.gtt_id, SandboxGTTLeg.leg_status == "triggering")
        .exists()
    )
    gtts = (
        SandboxGTT.query.filter_by(user_id=user_id)
        .filter(
            or_(
                SandboxGTT.gtt_status == "active",
                and_(SandboxGTT.gtt_status == "triggered", firing),
            )
        )
        .with_entities(literal("gtt"), SandboxGTT.id, SandboxGTT.margin_blocked)
    )

    total = Decimal("0.00")
    unrecorded = []
    for holder, holder_id, margin in positions.union_all(orders, gtts).all():
        if holder == "order" and margin == 0:
            unrecorded.append(holder_id)
        total += margin or Decimal("0.00")

    for order_id in unrecorded:
        order = SandboxOrders.query.filter_by(id=order_id).populate_existing().first()
        if order is None or order.order_status not in PENDING_ORDER_STATUSES:
            return None
        total += reserved_margin(funds, order, position_quantity(order))
    return total
