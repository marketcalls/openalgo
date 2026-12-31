"""Which resting SL orders have had their trigger touched.

Nothing here commits: a touch is recorded in the transaction that opens the
order, and forgotten in the one that ends it or moves its trigger.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import pytz
from sqlalchemy import delete, exists, insert, inspect, literal, or_, select

from database.sandbox_db import (
    STOPS_REQUEUED_KEY,
    SandboxConfig,
    SandboxOrders,
    SandboxStopTrigger,
    db_session,
)

if TYPE_CHECKING:
    from sandbox.resting_orders import PlacedOrder

_table_seen = False


def _table_exists() -> bool:
    """Whether the table is there. A database that was busy at the first start may lack it."""
    global _table_seen

    if not _table_seen:
        _table_seen = inspect(db_session.connection()).has_table(SandboxStopTrigger.__tablename__)
    return _table_seen


def trigger_touched(order: PlacedOrder) -> bool:
    """Whether an open SL order's trigger, as it stands in the database, has been touched."""
    every_open_stop_fired = exists().where(SandboxConfig.config_key == STOPS_REQUEUED_KEY)
    if not _table_exists():
        return bool(db_session.execute(select(every_open_stop_fired)).scalar())
    recorded = exists().where(
        SandboxStopTrigger.orderid == order.orderid,
        SandboxOrders.orderid == order.orderid,
        SandboxOrders.trigger_price == SandboxStopTrigger.trigger_price,
    )
    return bool(db_session.execute(select(or_(every_open_stop_fired, recorded))).scalar())


def record_touch(order: PlacedOrder) -> None:
    """Record that an SL order's trigger was touched, WITHOUT committing."""
    if order.price_type != "SL":
        return
    if not _table_exists():
        SandboxStopTrigger.__table__.create(db_session.connection(), checkfirst=True)
    forget_touch(order)
    # Copied inside the database, so it equals the order's own trigger to the last digit.
    trigger = select(
        SandboxOrders.orderid,
        SandboxOrders.trigger_price,
        literal(datetime.now(pytz.timezone("Asia/Kolkata"))),
    ).where(SandboxOrders.orderid == order.orderid)
    db_session.execute(
        insert(SandboxStopTrigger).from_select(["orderid", "trigger_price", "touched_at"], trigger)
    )


def forget_touch(order: PlacedOrder) -> None:
    """Drop an SL order's record, WITHOUT committing: it ended, or its trigger moves."""
    if order.price_type == "SL" and _table_exists():
        db_session.execute(
            delete(SandboxStopTrigger).where(SandboxStopTrigger.orderid == order.orderid)
        )
