"""
Subscriber registration — wires all subscribers to the event bus at app startup.

Call register_all() once during app initialization.
"""

from subscribers import (
    log_subscriber,
    socketio_subscriber,
    telegram_subscriber,
    whatsapp_subscriber,
    wsproxy_subscriber,
)
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)


def register_all():
    """Register all subscribers to the event bus. Call once at app startup."""

    # --- order.placed ---
    bus.subscribe("order.placed", log_subscriber.on_order_placed, "log:order_placed")
    bus.subscribe("order.placed", socketio_subscriber.on_order_placed, "socketio:order_placed")
    bus.subscribe("order.placed", telegram_subscriber.on_order_placed, "telegram:order_placed")
    bus.subscribe("order.placed", whatsapp_subscriber.on_order_placed, "whatsapp:order_placed")

    # --- order.failed ---
    bus.subscribe("order.failed", log_subscriber.on_order_failed, "log:order_failed")
    bus.subscribe("order.failed", socketio_subscriber.on_order_failed, "socketio:order_failed")
    bus.subscribe("order.failed", telegram_subscriber.on_order_failed, "telegram:order_failed")
    bus.subscribe("order.failed", whatsapp_subscriber.on_order_failed, "whatsapp:order_failed")

    # --- order.no_action (smart order) ---
    bus.subscribe("order.no_action", log_subscriber.on_smart_order_no_action, "log:no_action")
    bus.subscribe("order.no_action", socketio_subscriber.on_smart_order_no_action, "socketio:no_action")
    bus.subscribe("order.no_action", telegram_subscriber.on_smart_order_no_action, "telegram:no_action")
    bus.subscribe("order.no_action", whatsapp_subscriber.on_smart_order_no_action, "whatsapp:no_action")

    # --- order.modified ---
    bus.subscribe("order.modified", log_subscriber.on_order_modified, "log:order_modified")
    bus.subscribe("order.modified", socketio_subscriber.on_order_modified, "socketio:order_modified")
    bus.subscribe("order.modified", telegram_subscriber.on_order_modified, "telegram:order_modified")
    bus.subscribe("order.modified", whatsapp_subscriber.on_order_modified, "whatsapp:order_modified")

    # --- order.modify_failed ---
    bus.subscribe("order.modify_failed", log_subscriber.on_order_modify_failed, "log:modify_failed")
    bus.subscribe("order.modify_failed", socketio_subscriber.on_order_modify_failed, "socketio:modify_failed")
    bus.subscribe("order.modify_failed", telegram_subscriber.on_order_modify_failed, "telegram:modify_failed")
    bus.subscribe("order.modify_failed", whatsapp_subscriber.on_order_modify_failed, "whatsapp:modify_failed")

    # --- order.cancelled ---
    bus.subscribe("order.cancelled", log_subscriber.on_order_cancelled, "log:order_cancelled")
    bus.subscribe("order.cancelled", socketio_subscriber.on_order_cancelled, "socketio:order_cancelled")
    bus.subscribe("order.cancelled", telegram_subscriber.on_order_cancelled, "telegram:order_cancelled")
    bus.subscribe("order.cancelled", whatsapp_subscriber.on_order_cancelled, "whatsapp:order_cancelled")

    # --- order.cancel_failed ---
    bus.subscribe("order.cancel_failed", log_subscriber.on_order_cancel_failed, "log:cancel_failed")
    bus.subscribe("order.cancel_failed", socketio_subscriber.on_order_cancel_failed, "socketio:cancel_failed")
    bus.subscribe("order.cancel_failed", telegram_subscriber.on_order_cancel_failed, "telegram:cancel_failed")
    bus.subscribe("order.cancel_failed", whatsapp_subscriber.on_order_cancel_failed, "whatsapp:cancel_failed")

    # --- orders.all_cancelled ---
    bus.subscribe("orders.all_cancelled", log_subscriber.on_all_orders_cancelled, "log:all_cancelled")
    bus.subscribe("orders.all_cancelled", socketio_subscriber.on_all_orders_cancelled, "socketio:all_cancelled")
    bus.subscribe("orders.all_cancelled", telegram_subscriber.on_all_orders_cancelled, "telegram:all_cancelled")
    bus.subscribe("orders.all_cancelled", whatsapp_subscriber.on_all_orders_cancelled, "whatsapp:all_cancelled")

    # --- order.update (async broker postback/order-WS fills+rejections, and
    # sandbox engine-internal transitions). Engine/broker-driven, not a user
    # API call — like sandbox.order_filled below, only socketio + the new
    # ZMQ relay are wired; there's no request/response pair for order_logs
    # or analyzer_logs to record, and it would be noise on Telegram.
    bus.subscribe("order.update", socketio_subscriber.on_order_update, "socketio:order_update")
    bus.subscribe("order.update", wsproxy_subscriber.on_order_update, "wsproxy:order_update")

    # --- position.closed ---
    bus.subscribe("position.closed", log_subscriber.on_position_closed, "log:position_closed")
    bus.subscribe("position.closed", socketio_subscriber.on_position_closed, "socketio:position_closed")
    bus.subscribe("position.closed", telegram_subscriber.on_position_closed, "telegram:position_closed")
    bus.subscribe("position.closed", whatsapp_subscriber.on_position_closed, "whatsapp:position_closed")

    # --- basket.completed ---
    bus.subscribe("basket.completed", log_subscriber.on_basket_completed, "log:basket_completed")
    bus.subscribe("basket.completed", socketio_subscriber.on_basket_completed, "socketio:basket_completed")
    bus.subscribe("basket.completed", telegram_subscriber.on_basket_completed, "telegram:basket_completed")
    bus.subscribe("basket.completed", whatsapp_subscriber.on_basket_completed, "whatsapp:basket_completed")

    # --- split.completed ---
    bus.subscribe("split.completed", log_subscriber.on_split_completed, "log:split_completed")
    bus.subscribe("split.completed", socketio_subscriber.on_split_completed, "socketio:split_completed")
    bus.subscribe("split.completed", telegram_subscriber.on_split_completed, "telegram:split_completed")
    bus.subscribe("split.completed", whatsapp_subscriber.on_split_completed, "whatsapp:split_completed")

    # --- options.completed ---
    bus.subscribe("options.completed", log_subscriber.on_options_completed, "log:options_completed")
    bus.subscribe("options.completed", socketio_subscriber.on_options_completed, "socketio:options_completed")
    bus.subscribe("options.completed", telegram_subscriber.on_options_completed, "telegram:options_completed")
    bus.subscribe("options.completed", whatsapp_subscriber.on_options_completed, "whatsapp:options_completed")

    # --- multiorder.completed ---
    bus.subscribe("multiorder.completed", log_subscriber.on_multiorder_completed, "log:multiorder_completed")
    bus.subscribe("multiorder.completed", socketio_subscriber.on_multiorder_completed, "socketio:multiorder_completed")
    bus.subscribe("multiorder.completed", telegram_subscriber.on_multiorder_completed, "telegram:multiorder_completed")
    bus.subscribe("multiorder.completed", whatsapp_subscriber.on_multiorder_completed, "whatsapp:multiorder_completed")

    # --- GTT ---
    # Previously unsubscribed entirely, so the whole GTT surface was invisible:
    # placements, modifications, cancellations and triggers produced no log row,
    # no UI refresh and no alert. Only failures were recorded, and only because
    # they route through analyzer.error. This applies to live and analyze alike -
    # both publish the same topics.
    for _topic, _name in (
        ("gtt.placed", "gtt_placed"),
        ("gtt.failed", "gtt_failed"),
        ("gtt.modified", "gtt_modified"),
        ("gtt.modify_failed", "gtt_modify_failed"),
        ("gtt.cancelled", "gtt_cancelled"),
        ("gtt.cancel_failed", "gtt_cancel_failed"),
        ("gtt.triggered", "gtt_triggered"),
        ("gtt.expired", "gtt_expired"),
    ):
        bus.subscribe(_topic, getattr(log_subscriber, f"on_{_name}"), f"log:{_name}")
        bus.subscribe(_topic, getattr(socketio_subscriber, f"on_{_name}"), f"socketio:{_name}")
        bus.subscribe(_topic, getattr(telegram_subscriber, f"on_{_name}"), f"telegram:{_name}")
        bus.subscribe(_topic, getattr(whatsapp_subscriber, f"on_{_name}"), f"whatsapp:{_name}")

    # --- analyzer.error ---
    bus.subscribe("analyzer.error", log_subscriber.on_analyzer_error, "log:analyzer_error")
    bus.subscribe("analyzer.error", socketio_subscriber.on_analyzer_error, "socketio:analyzer_error")
    bus.subscribe("analyzer.error", telegram_subscriber.on_analyzer_error, "telegram:analyzer_error")
    bus.subscribe("analyzer.error", whatsapp_subscriber.on_analyzer_error, "whatsapp:analyzer_error")

    # --- sandbox engine-internal events (analyze mode only, UI auto-refresh) ---
    # Only the socketio subscriber is wired — these are engine-driven state
    # changes, not user API calls, so they don't belong in analyzer_logs and
    # would be noise on telegram.
    bus.subscribe(
        "sandbox.order_filled",
        socketio_subscriber.on_sandbox_order_filled,
        "socketio:sandbox_order_filled",
    )
    bus.subscribe(
        "sandbox.auto_squareoff",
        socketio_subscriber.on_sandbox_auto_squareoff,
        "socketio:sandbox_auto_squareoff",
    )
    bus.subscribe(
        "sandbox.t1_settlement",
        socketio_subscriber.on_sandbox_t1_settlement,
        "socketio:sandbox_t1_settlement",
    )

    logger.debug("EventBus: all subscribers registered")
