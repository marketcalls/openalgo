"""Publish placement notifications independently of the broker acknowledgement."""

from events.order_events import OrderPlacedEvent, event_quantity
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)


def publish_live_placement(
    order: dict, *, api_type: str, request_data: dict, response_data: dict, api_key: str
) -> None:
    """Once accepted, an order must never look retryable because notification failed."""
    try:
        exchange = order.get("exchange", "")
        bus.publish(
            OrderPlacedEvent(
                mode="live",
                api_type=api_type,
                strategy=order.get("strategy", ""),
                symbol=order.get("symbol", ""),
                exchange=exchange,
                action=order.get("action", ""),
                quantity=event_quantity(exchange, order.get("quantity")),
                pricetype=order.get("pricetype", ""),
                product=order.get("product", ""),
                orderid=str(response_data.get("orderid", "")),
                request_data=request_data,
                response_data=response_data.copy(),
                api_key=api_key,
            )
        )
    except Exception:
        logger.exception("Could not publish %s live placement event", api_type)
