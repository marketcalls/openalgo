# services/order_router_service.py

from collections.abc import Callable
from typing import Any

from database.action_center_db import create_pending_order
from database.auth_db import get_order_mode, verify_api_key
from database.order_mode import OrderMode
from extensions import emit_from_any_thread
from utils.logging import get_logger
from utils.strategy_execution import execution_mode

# Initialize logger
logger = get_logger(__name__)

ORDER_MODE_UNREADABLE_MESSAGE = (
    "OpenAlgo could not read whether this account needs your approval for orders, "
    "so nothing was sent. Try again in a moment."
)
INVALID_API_KEY_MESSAGE = "Invalid openalgo apikey"

OrderResponse = tuple[bool, dict[str, Any], int]


def order_mode_for_api_key(api_key: str) -> OrderMode | None:
    """The order mode of the account an API key belongs to.

    Every order path reads the mode through this function, by way of
    ``hold_for_approval`` or ``refuse_unless_auto``, so none can take a
    failed read for Auto.

    Args:
        api_key: The request's OpenAlgo API key.

    Returns:
        The account's mode, UNKNOWN when it could not be read, or None when
        the key belongs to no account. ``verify_api_key`` also answers None
        when it could not check the key, so None is refused like an invalid
        key rather than let through to a broker token read that may succeed.
    """
    user_id = verify_api_key(api_key)
    if not user_id:
        return None
    return get_order_mode(user_id)


def _invalid_api_key() -> OrderResponse:
    return False, {"status": "error", "message": INVALID_API_KEY_MESSAGE}, 403


def hold_for_approval(
    api_key: str, order_data: dict[str, Any], api_type: str
) -> OrderResponse | None:
    """Queue an order that needs the trader's approval, or refuse one that cannot be checked.

    For the orders the Action Center can execute after approval: place,
    smart, basket, split, options, options multi-leg and place GTT.

    Args:
        api_key: The request's OpenAlgo API key.
        order_data: The order as received, queued as is in Semi-Auto mode.
        api_type: The Action Center order type.

    Returns:
        None when the account sends its orders at once and the caller goes
        on to send this one; otherwise the response to return instead: the
        queued order in Semi-Auto mode, or a refusal when the mode or the key
        could not be read. Nothing is queued when the mode is unknown: the
        queue needs the same database.
    """
    mode = order_mode_for_api_key(api_key)
    if mode is OrderMode.AUTO:
        return None
    if mode is OrderMode.SEMI_AUTO:
        if execution_mode.get() is not None:
            return (
                False,
                {
                    "status": "error",
                    "message": "Explicit strategy modes do not support queued approvals.",
                },
                403,
            )
        logger.debug(f"{api_type} routed to the Action Center (semi_auto mode)")
        return queue_order(api_key, order_data, api_type)
    if mode is None:
        return _invalid_api_key()
    logger.warning(f"{api_type} refused: the order mode could not be read")
    return False, {"status": "error", "message": ORDER_MODE_UNREADABLE_MESSAGE}, 503


def refuse_unless_auto(
    api_key: str,
    api_type: str,
    semi_auto_message: str,
    publish_refusal: Callable[[dict[str, Any]], None],
    unreadable_message: str = ORDER_MODE_UNREADABLE_MESSAGE,
) -> OrderResponse | None:
    """Refuse an action Semi-Auto mode blocks unless the account runs in Auto mode.

    For modify, cancel, cancel all, close, modify GTT and cancel GTT, which
    Semi-Auto mode refuses rather than queues, and for the analyzer switch,
    which only the trader may make in Semi-Auto mode.

    Args:
        api_key: The request's OpenAlgo API key.
        api_type: The action, for the log.
        semi_auto_message: What the trader reads when Semi-Auto mode blocks it.
        publish_refusal: Publishes the action's failure event with the
            refusal. A key that belongs to no account is refused without it,
            as every route refuses an invalid key without a log entry.
        unreadable_message: What the trader reads when the mode is unknown.

    Returns:
        None when the action may go ahead, otherwise the refusal to return.
    """
    mode = order_mode_for_api_key(api_key)
    if mode is OrderMode.AUTO:
        return None
    if mode is None:
        return _invalid_api_key()
    if mode is OrderMode.SEMI_AUTO:
        logger.warning(f"{api_type} blocked (semi_auto mode)")
        refusal, status = {"status": "error", "message": semi_auto_message}, 403
    else:
        logger.warning(f"{api_type} refused: the order mode could not be read")
        refusal, status = {"status": "error", "message": unreadable_message}, 503
    publish_refusal(refusal)
    return False, refusal, status


def queue_order(
    api_key: str, order_data: dict[str, Any], api_type: str
) -> tuple[bool, dict[str, Any], int]:
    """
    Queue an order to the Action Center (pending_orders table)

    Args:
        api_key: OpenAlgo API key
        order_data: Order data dictionary
        api_type: Type of order ('placeorder', 'smartorder', 'basketorder', 'splitorder')

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        # Verify API key and get user ID
        user_id = verify_api_key(api_key)
        if not user_id:
            logger.warning("Invalid API key for queuing order")
            return False, {"status": "error", "message": "Invalid API key"}, 403

        # Create a copy of order data without apikey for storage
        order_data_clean = order_data.copy()
        if "apikey" in order_data_clean:
            del order_data_clean["apikey"]

        # Create pending order
        pending_order_id = create_pending_order(user_id, api_type, order_data_clean)

        if pending_order_id:
            logger.info(
                f"Order queued successfully: pending_order_id={pending_order_id}, user={user_id}, type={api_type}"
            )

            # The database row is authoritative. A notification failure must
            # not turn a committed queue operation into a false 500 response.
            # Emitted on this thread, not on a new one per event: the Socket.IO
            # server serialises emits itself, and emit_from_any_thread hands
            # the emit to the hub when a real OS thread calls under eventlet.
            try:
                emit_from_any_thread(
                    "pending_order_created",
                    {
                        "pending_order_id": pending_order_id,
                        "user_id": user_id,
                        "api_type": api_type,
                        "message": f"New {api_type} order queued for approval",
                    },
                )
            except Exception:
                logger.exception(
                    f"Pending order {pending_order_id} was queued, but its Socket.IO notification failed"
                )

            return (
                True,
                {
                    "status": "success",
                    "message": "Order queued for approval in Action Center",
                    "mode": "semi_auto",
                    "pending_order_id": pending_order_id,
                },
                200,
            )
        else:
            logger.error("Failed to create pending order")
            return False, {"status": "error", "message": "Failed to queue order"}, 500

    except Exception as e:
        logger.exception(f"Error queuing order: {e}")
        return False, {"status": "error", "message": f"Failed to queue order: {str(e)}"}, 500
