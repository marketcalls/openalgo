# services/sandbox_service.py
"""
Sandbox Service - Routes analyzer mode requests to sandbox implementation

This service acts as a bridge between existing services and the sandbox mode.
When analyzer mode is enabled, all trading operations are routed to the sandbox
sandbox trading environment instead of the live broker.
"""

from typing import Any

from database.auth_db import verify_api_key
from database.settings_db import get_analyze_mode
from sandbox.fund_manager import FundManager, get_user_funds
from sandbox.holdings_manager import HoldingsManager

# Import sandbox managers
from sandbox.order_manager import OrderManager
from sandbox.position_locks import position_busy_response, position_lock
from sandbox.position_manager import PositionManager
from utils.keyed_locks import LockBusy
from utils.logging import get_logger

logger = get_logger(__name__)


def is_sandbox_mode() -> bool:
    """Check if sandbox/analyzer mode is enabled"""
    return get_analyze_mode()


def get_user_id_from_apikey(api_key: str) -> str | None:
    """Get user ID from API key"""
    try:
        user_id = verify_api_key(api_key)
        return user_id
    except Exception as e:
        logger.exception(f"Error getting user ID from API key: {e}")
        return None


def sandbox_place_order(
    order_data: dict[str, Any],
    api_key: str,
    original_data: dict[str, Any],
    prefetched_quote: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Place order in sandbox mode.

    Side-effects (logging, socketio, telegram) are handled by the calling service
    via the event bus. This function only performs the sandbox DB operations.

    Args:
        order_data: Validated order data
        api_key: OpenAlgo API key
        original_data: Original request data for logging
        prefetched_quote: Pre-fetched quote from multiquotes batch call (optional).
            When provided, skips per-order REST API quote fetch.

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        # Get user ID from API key
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        # Initialize order manager for user
        order_manager = OrderManager(user_id)

        # Convert order_data to sandbox format
        # API uses 'pricetype' and 'product', sandbox uses 'price_type' and 'product'
        sandbox_order_data = {
            "symbol": order_data.get("symbol"),
            "exchange": order_data.get("exchange"),
            "action": order_data.get("action"),
            "quantity": order_data.get("quantity"),
            "price": order_data.get("price", 0),
            "trigger_price": order_data.get("trigger_price", 0),
            "price_type": order_data.get("pricetype") or order_data.get("price_type", "MARKET"),
            "product": order_data.get("product") or order_data.get("product_type", "MIS"),
            "strategy": order_data.get("strategy", ""),
        }

        # Place order in sandbox
        success, response, status_code = order_manager.place_order(
            sandbox_order_data, prefetched_quote=prefetched_quote
        )

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_place_order: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Sandbox order placement error: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_modify_order(
    order_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Modify order in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        order_manager = OrderManager(user_id)

        # Extract orderid and new data
        orderid = order_data.get("orderid") or order_data.get("order_id")
        new_data = {}
        if "quantity" in order_data:
            new_data["quantity"] = order_data["quantity"]
        if "price" in order_data:
            new_data["price"] = order_data["price"]
        if "trigger_price" in order_data:
            new_data["trigger_price"] = order_data["trigger_price"]

        success, response, status_code = order_manager.modify_order(orderid, new_data)

        # Side-effects (logging, socketio, telegram) handled by calling service via event bus
        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_modify_order: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Sandbox order modification error: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_cancel_order(
    order_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Cancel order in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        order_manager = OrderManager(user_id)

        orderid = order_data.get("orderid") or order_data.get("order_id")
        success, response, status_code = order_manager.cancel_order(orderid)

        # Side-effects (logging, socketio, telegram) handled by calling service via event bus
        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_cancel_order: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Sandbox order cancellation error: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_get_orderbook(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get orderbook in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        order_manager = OrderManager(user_id)
        success, response, status_code = order_manager.get_orderbook()

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_get_orderbook: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting orderbook: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_get_order_status(
    order_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get order status in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        order_manager = OrderManager(user_id)

        orderid = order_data.get("orderid") or order_data.get("order_id")
        success, response, status_code = order_manager.get_order_status(orderid)

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_get_order_status: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Error getting order status: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_get_positions(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get open positions in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        position_manager = PositionManager(user_id)
        success, response, status_code = position_manager.get_open_positions(update_mtm=True)

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_get_positions: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting positions: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_get_holdings(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get holdings in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        holdings_manager = HoldingsManager(user_id)
        success, response, status_code = holdings_manager.get_holdings(update_mtm=True)

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_get_holdings: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting holdings: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_get_tradebook(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get tradebook in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        position_manager = PositionManager(user_id)
        success, response, status_code = position_manager.get_tradebook()

        return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_get_tradebook: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting tradebook: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_get_funds(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Get funds/margins in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        funds = get_user_funds(user_id)

        if funds:
            return True, {"status": "success", "data": funds, "mode": "analyze"}, 200
        else:
            return (
                False,
                {"status": "error", "message": "Error getting funds", "mode": "analyze"},
                500,
            )

    except Exception as e:
        logger.exception(f"Error in sandbox_get_funds: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting funds: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_close_position(
    position_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Close position in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        position_manager = PositionManager(user_id)

        symbol = position_data.get("symbol")
        exchange = position_data.get("exchange")
        product = position_data.get("product_type") or position_data.get("product")

        # If no specific position specified, close all positions
        if not symbol and not exchange:
            # Get all open positions
            success, positions_response, status_code = position_manager.get_open_positions()
            if not success:
                return False, positions_response, status_code

            positions = positions_response.get("data", [])

            if not positions:
                return (
                    True,
                    {
                        "status": "success",
                        "message": "No open positions to close",
                        "mode": "analyze",
                    },
                    200,
                )

            from services.order_slicing_service import is_uncertain_code

            closed_count = 0
            placed_ids: list = []
            refused: list = []

            # Close each position
            for pos in positions:
                pos_symbol = pos.get("symbol")
                pos_exchange = pos.get("exchange")
                pos_product = pos.get("product")
                qty = abs(int(float(pos.get("quantity", 0) or 0)))

                if qty != 0:
                    ok, close_response, close_code = position_manager.close_position(
                        pos_symbol, pos_exchange, pos_product
                    )
                    close_response = close_response if isinstance(close_response, dict) else {}
                    placed_ids.extend(
                        close_response.get("orderids")
                        or ([close_response["orderid"]] if close_response.get("orderid") else [])
                    )
                    if ok:
                        closed_count += 1
                    else:
                        uncertain_qty = close_response.get("uncertain_quantity", 0)
                        if not uncertain_qty and is_uncertain_code(close_code):
                            uncertain_qty = qty
                        refused.append(
                            {
                                "symbol": pos_symbol,
                                "exchange": pos_exchange,
                                "message": close_response.get("message", "Close order not placed"),
                                "unsent_quantity": close_response.get(
                                    "unsent_quantity", 0 if uncertain_qty else qty
                                ),
                                "uncertain_quantity": uncertain_qty,
                            }
                        )

            failed_count = len(refused)
            message = f"Closed {closed_count} positions"
            if failed_count > 0:
                message += f" (Failed to close {failed_count} positions)"

            body: dict[str, Any] = {
                "status": "success",
                "message": message,
                "closed_positions": closed_count,
                "failed_closures": failed_count,
                "mode": "analyze",
            }
            if failed_count == 0:
                return True, body, 200

            body["status"] = "partial" if (closed_count or placed_ids) else "error"
            body["orderids"] = placed_ids
            body["refused"] = refused
            body["unsent_quantity"] = sum(r["unsent_quantity"] for r in refused)
            uncertain = sum(r["uncertain_quantity"] for r in refused)
            if uncertain:
                body["uncertain_quantity"] = uncertain
            status_out = 207 if body["status"] == "partial" else (500 if uncertain else 400)
            return False, body, status_out
        else:
            # Close specific position
            success, response, status_code = position_manager.close_position(
                symbol, exchange, product
            )
            return success, response, status_code

    except Exception as e:
        logger.exception(f"Error in sandbox_close_position: {e}")
        return (
            False,
            {"status": "error", "message": f"Error closing position: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_place_smart_order(
    order_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """
    Place smart order in sandbox mode.
    Smart orders adjust positions to match a target position size.
    """
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        position_manager = PositionManager(user_id)
        order_manager = OrderManager(user_id)

        symbol = order_data.get("symbol")
        exchange = order_data.get("exchange")
        product = order_data.get("product") or order_data.get("product_type", "MIS")
        target_quantity = int(order_data.get("position_size", 0))
        original_quantity = int(order_data.get("quantity", 0))

        # The position is read and the order placed under the position's lock:
        # two smart orders deciding from the same read (two exit alerts for
        # position size 0, say) would otherwise both sell the whole position
        # and leave it reversed.
        try:
            with position_lock(user_id, exchange, symbol, product):
                return _place_smart_order_locked(
                    position_manager,
                    order_manager,
                    order_data,
                    symbol,
                    exchange,
                    product,
                    target_quantity,
                    original_quantity,
                )
        except LockBusy:
            logger.warning(
                f"Sandbox smart order for {symbol} refused: another order on the same "
                "position is still being processed"
            )
            return position_busy_response(symbol)

    except Exception as e:
        logger.exception(f"Error in sandbox_place_smart_order: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Error placing smart order: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def _place_smart_order_locked(
    position_manager,
    order_manager,
    order_data,
    symbol,
    exchange,
    product,
    target_quantity,
    original_quantity,
):
    """The body of sandbox_place_smart_order, run holding the position's lock."""
    original_action = order_data.get("action")

    # Get current position
    success, positions_response, status_code = position_manager.get_open_positions()
    if not success:
        return False, positions_response, status_code

    positions = positions_response.get("data", [])
    current_quantity = 0

    for pos in positions:
        if (
            pos.get("symbol") == symbol
            and pos.get("exchange") == exchange
            and pos.get("product") == product
        ):
            current_quantity = pos.get("quantity", 0)
            break

    # Special case: position_size=0 with quantity!=0 means fresh trade
    if target_quantity == 0 and current_quantity == 0 and original_quantity != 0:
        # Use the original action and quantity for fresh trade
        action = original_action
        quantity = original_quantity
    elif target_quantity == current_quantity:
        # Position already matches
        if original_quantity == 0:
            message = "No OpenPosition Found. Not placing Exit order."
        else:
            message = "Positions Already Matched. No Action needed."
        return True, {"status": "success", "message": message, "mode": "analyze"}, 200
    elif target_quantity == 0 and current_quantity > 0:
        # Close long position
        action = "SELL"
        quantity = abs(current_quantity)
    elif target_quantity == 0 and current_quantity < 0:
        # Close short position
        action = "BUY"
        quantity = abs(current_quantity)
    elif current_quantity == 0:
        # Open new position
        action = "BUY" if target_quantity > 0 else "SELL"
        quantity = abs(target_quantity)
    else:
        # Adjust existing position
        quantity_diff = target_quantity - current_quantity
        if quantity_diff > 0:
            action = "BUY"
            quantity = abs(quantity_diff)
        else:
            action = "SELL"
            quantity = abs(quantity_diff)

    # Place the order to reach target position
    sandbox_order_data = {
        "symbol": symbol,
        "exchange": exchange,
        "action": action,
        "quantity": quantity,
        "price": order_data.get("price", 0),
        "trigger_price": order_data.get("trigger_price", 0),
        "price_type": order_data.get("price_type", "MARKET"),
        "product": product,
        "strategy": order_data.get("strategy", ""),
    }

    success, response, status_code = order_manager.place_order(sandbox_order_data)

    return success, response, status_code


def sandbox_cancel_all_orders(
    order_data: dict[str, Any], api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """Cancel all open orders in sandbox mode"""
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        order_manager = OrderManager(user_id)

        # Get all open orders from orderbook
        success, orderbook_response, status_code = order_manager.get_orderbook()
        if not success:
            return False, orderbook_response, status_code

        orders = orderbook_response.get("data", {}).get("orders", [])
        # Every working order, including an SL or SL-M order waiting for its
        # trigger. The order book reports that one as "open"; "trigger
        # pending" (with a space) is how the sandbox holds it, listed in case
        # the book ever reports it. The underscore spelling once listed here
        # matched no sandbox order, so Cancel All left stop-loss orders working.
        open_orders = [
            order for order in orders if order.get("order_status") in ("open", "trigger pending")
        ]

        if not open_orders:
            return (
                True,
                {
                    "status": "success",
                    "message": "No open orders to cancel",
                    "canceled_orders": [],
                    "failed_cancellations": [],
                    "mode": "analyze",
                },
                200,
            )

        canceled_orders = []
        failed_cancellations = []

        # Cancel each open order
        for order in open_orders:
            orderid = order.get("orderid")
            success, response, status_code = order_manager.cancel_order(orderid)

            if success:
                canceled_orders.append(orderid)
            else:
                failed_cancellations.append(
                    {"orderid": orderid, "message": response.get("message", "Failed to cancel")}
                )

        message = f"Canceled {len(canceled_orders)} orders. Failed to cancel {len(failed_cancellations)} orders."

        return (
            True,
            {
                "status": "success",
                "message": message,
                "canceled_orders": canceled_orders,
                "failed_cancellations": failed_cancellations,
                "mode": "analyze",
            },
            200,
        )

    except Exception as e:
        logger.exception(f"Error in sandbox_cancel_all_orders: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Error canceling all orders: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_reload_squareoff_schedule() -> tuple[bool, dict[str, Any], int]:
    """
    Reload square-off schedule from config without restarting the app
    Useful when square-off times are changed in sandbox settings

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        from sandbox.squareoff_thread import (
            get_squareoff_scheduler_status,
            reload_squareoff_schedule,
        )

        # Reload the schedule from config
        success, message = reload_squareoff_schedule()

        if success:
            # Get updated status
            status = get_squareoff_scheduler_status()

            return (
                True,
                {
                    "status": "success",
                    "message": message,
                    "scheduler_status": status,
                    "mode": "analyze",
                },
                200,
            )
        else:
            return False, {"status": "error", "message": message, "mode": "analyze"}, 500

    except Exception as e:
        logger.exception(f"Error reloading square-off schedule: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Error reloading schedule: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_get_squareoff_status() -> tuple[bool, dict[str, Any], int]:
    """
    Get current square-off scheduler status and job details

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        from sandbox.squareoff_thread import get_squareoff_scheduler_status

        status = get_squareoff_scheduler_status()

        return True, {"status": "success", "data": status, "mode": "analyze"}, 200

    except Exception as e:
        logger.exception(f"Error getting square-off status: {e}")
        return (
            False,
            {"status": "error", "message": f"Error getting status: {str(e)}", "mode": "analyze"},
            500,
        )


def sandbox_get_pnl_symbols(
    api_key: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """
    Get day P&L breakdown by symbol in sandbox mode.
    Returns unrealized P&L, today's realized P&L, and total P&L for today per symbol.

    Args:
        api_key: OpenAlgo API key
        original_data: Original request data

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        user_id = get_user_id_from_apikey(api_key)
        if not user_id:
            return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

        position_manager = PositionManager(user_id)
        success, positions_response, status_code = position_manager.get_open_positions()

        if not success:
            return False, positions_response, status_code

        positions = positions_response.get("data", [])

        pnl_symbols = []
        for pos in positions:
            pnl_symbols.append(
                {
                    "symbol": pos["symbol"],
                    "exchange": pos["exchange"],
                    "product": pos["product"],
                    "quantity": pos["quantity"],
                    "pnl": pos.get("pnl", 0),  # Today's total (realized + unrealized)
                    "unrealized_pnl": pos.get("unrealized_pnl", 0),
                    "today_realized_pnl": pos.get("today_realized_pnl", 0),
                    "total_pnl_today": pos.get("total_pnl_today", 0),
                }
            )

        return (
            True,
            {
                "status": "success",
                "data": pnl_symbols,
                "total_pnl": positions_response.get("total_pnl", 0),  # Today's total
                "total_unrealized_pnl": positions_response.get("total_unrealized_pnl", 0),
                "total_today_realized_pnl": positions_response.get("total_today_realized_pnl", 0),
                "total_pnl_today": positions_response.get("total_pnl_today", 0),
                "mode": "analyze",
            },
            200,
        )

    except Exception as e:
        logger.exception(f"Error in sandbox_get_pnl_symbols: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"Error getting PnL by symbols: {str(e)}",
                "mode": "analyze",
            },
            500,
        )


def sandbox_place_gtt_order(
    gtt_data: dict[str, Any], api_key: str, last_price: float = 0
) -> tuple[bool, dict[str, Any], int]:
    """Place a GTT in sandbox mode.

    Args:
        gtt_data: Validated flat GTT payload.
        api_key: OpenAlgo API key, resolved to the sandbox user.
        last_price: LTP snapshot at placement, echoed back for broker parity.
    """
    user_id = get_user_id_from_apikey(api_key)
    if not user_id:
        return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

    from sandbox.gtt_manager import GTTManager

    return GTTManager(user_id).place_gtt(gtt_data, last_price)


def sandbox_modify_gtt_order(
    trigger_id: str, gtt_data: dict[str, Any], api_key: str
) -> tuple[bool, dict[str, Any], int]:
    """Modify an active sandbox GTT."""
    user_id = get_user_id_from_apikey(api_key)
    if not user_id:
        return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

    from sandbox.gtt_manager import GTTManager

    return GTTManager(user_id).modify_gtt(trigger_id, gtt_data)


def sandbox_cancel_gtt_order(trigger_id: str, api_key: str) -> tuple[bool, dict[str, Any], int]:
    """Cancel an active sandbox GTT and release its margin."""
    user_id = get_user_id_from_apikey(api_key)
    if not user_id:
        return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

    from sandbox.gtt_manager import GTTManager

    return GTTManager(user_id).cancel_gtt(trigger_id)


def sandbox_gtt_orderbook(
    api_key: str, status_filter: str | None = "active"
) -> tuple[bool, dict[str, Any], int]:
    """List the sandbox user's GTTs, active-only by default.

    The default is repeated here rather than left to the manager because this
    function passes the value on explicitly: defaulting to None would override
    the manager's own default and put cancelled and expired triggers back in
    the orderbook. Pass status_filter=None deliberately for full history.
    """
    user_id = get_user_id_from_apikey(api_key)
    if not user_id:
        return False, {"status": "error", "message": "Invalid API key", "mode": "analyze"}, 403

    from sandbox.gtt_manager import GTTManager

    return GTTManager(user_id).list_gtts(status_filter)
