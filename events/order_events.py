"""Events for single order operations: place, smart-order, modify, cancel."""

from dataclasses import dataclass, field

from events.base import OrderEvent
from utils.constants import CRYPTO_EXCHANGES


def event_quantity(exchange: str, value) -> int | float:
    """Preserve fractional crypto units and the integer contract for other venues."""
    return float(value or 0) if exchange in CRYPTO_EXCHANGES else int(value or 0)


@dataclass
class OrderPlacedEvent(OrderEvent):
    """Fired when a single order is successfully placed (live or analyze)."""

    topic: str = "order.placed"
    strategy: str = ""
    symbol: str = ""
    exchange: str = ""
    action: str = ""
    quantity: float = 0
    pricetype: str = ""
    product: str = ""
    orderid: str = ""


@dataclass
class OrderFailedEvent(OrderEvent):
    """Fired when a single order fails (broker rejection, validation, module not found)."""

    topic: str = "order.failed"
    symbol: str = ""
    exchange: str = ""
    error_message: str = ""


@dataclass
class SmartOrderNoActionEvent(OrderEvent):
    """Fired when a smart order determines no action is needed."""

    topic: str = "order.no_action"
    symbol: str = ""
    exchange: str = ""
    message: str = ""


@dataclass
class OrderModifiedEvent(OrderEvent):
    """Fired when an order is successfully modified."""

    topic: str = "order.modified"
    symbol: str = ""
    exchange: str = ""
    orderid: str = ""


@dataclass
class OrderModifyFailedEvent(OrderEvent):
    """Fired when an order modification fails."""

    topic: str = "order.modify_failed"
    symbol: str = ""
    orderid: str = ""
    error_message: str = ""


@dataclass
class OrderCancelledEvent(OrderEvent):
    """Fired when a single order is successfully cancelled."""

    topic: str = "order.cancelled"
    orderid: str = ""
    status: str = ""


@dataclass
class OrderCancelFailedEvent(OrderEvent):
    """Fired when a single order cancellation fails."""

    topic: str = "order.cancel_failed"
    orderid: str = ""
    error_message: str = ""


@dataclass
class OrderUpdateEvent(OrderEvent):
    """Fired for asynchronous order status changes that happen after the
    original placing HTTP call returns — broker-side fills/rejections/status
    changes (live, via postback or a dedicated order-update WebSocket) or
    sandbox engine-internal transitions (analyze).

    Unlike OrderPlacedEvent/OrderModifiedEvent/OrderCancelledEvent, this event
    is not tied to a user-driven API call — it is a push notification about
    order state observed after the fact. mode="live" or "analyze" (inherited
    from OrderEvent) distinguishes broker-sourced from sandbox-sourced updates.
    """

    topic: str = "order.update"
    orderid: str = ""
    symbol: str = ""
    exchange: str = ""
    action: str = ""
    quantity: float = 0
    price: float = 0.0
    trigger_price: float = 0.0
    pricetype: str = ""
    product: str = ""
    order_status: str = ""
    filled_quantity: float = 0
    pending_quantity: float = 0
    average_price: float = 0.0
    rejection_reason: str = ""
    broker: str = ""
    # True when the broker's message describes one fill, sized as that fill, and
    # not the order: its "complete" does not say the order is.
    fill_only: bool = False


# -----------------------------------------------------------------------------
# GTT (Good Till Triggered) events
# -----------------------------------------------------------------------------


@dataclass
class GTTPlacedEvent(OrderEvent):
    """Fired when a GTT trigger is successfully placed (live or analyze)."""

    topic: str = "gtt.placed"
    strategy: str = ""
    symbol: str = ""
    exchange: str = ""
    trigger_type: str = ""  # "single" or "two-leg"
    trigger_id: str = ""
    trigger_prices: list = field(default_factory=list)


@dataclass
class GTTFailedEvent(OrderEvent):
    """Fired when GTT placement fails (broker rejection, validation, module missing)."""

    topic: str = "gtt.failed"
    symbol: str = ""
    exchange: str = ""
    trigger_type: str = ""
    error_message: str = ""


@dataclass
class GTTModifiedEvent(OrderEvent):
    """Fired when an active GTT is successfully modified."""

    topic: str = "gtt.modified"
    symbol: str = ""
    exchange: str = ""
    trigger_id: str = ""


@dataclass
class GTTModifyFailedEvent(OrderEvent):
    """Fired when a GTT modification fails."""

    topic: str = "gtt.modify_failed"
    symbol: str = ""
    trigger_id: str = ""
    error_message: str = ""


@dataclass
class GTTCancelledEvent(OrderEvent):
    """Fired when an active GTT is successfully cancelled."""

    topic: str = "gtt.cancelled"
    trigger_id: str = ""
    status: str = ""


@dataclass
class GTTCancelFailedEvent(OrderEvent):
    """Fired when a GTT cancellation fails."""

    topic: str = "gtt.cancel_failed"
    trigger_id: str = ""
    error_message: str = ""


@dataclass
class GTTTriggeredEvent(OrderEvent):
    """Fired when a GTT trigger condition is met and the underlying order is placed."""

    topic: str = "gtt.triggered"
    strategy: str = ""
    symbol: str = ""
    exchange: str = ""
    product: str = ""
    trigger_id: str = ""
    triggered_order_id: str = ""


@dataclass
class GTTExpiredEvent(OrderEvent):
    """Fired when a GTT expires without firing (beyond expires_at)."""

    topic: str = "gtt.expired"
    symbol: str = ""
    exchange: str = ""
    trigger_id: str = ""
