"""
Place Options Order Service

This service places option orders by:
1. Resolving the option symbol using offset from ATM
2. Placing the order in either live or analyze mode
3. Optionally splitting large orders into multiple smaller orders (if splitsize is specified)

Supports both live trading and sandbox (analyze) mode, just like place_order_service.
"""

import copy
import time
from typing import Any, Dict, List, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, OptionsOrderCompletedEvent
from services.option_symbol_service import get_option_symbol
from services.order_slicing_service import (
    carry_slicing_keys,
    finish_multi,
    get_order_rate_limit,
    is_uncertain_code,
    split_limits,
)
from services.place_order_service import place_order
from utils.broker_backpressure import BrokerBusyError
from utils.event_bus import bus
from utils.logging import get_logger

# Initialize logger
logger = get_logger(__name__)

# Maximum number of split orders allowed
MAX_SPLIT_ORDERS = 100


def place_single_split_order(
    order_data: dict[str, Any],
    api_key: str,
    order_num: int,
    total_orders: int,
    auth_token: str | None = None,
    broker: str | None = None,
) -> dict[str, Any]:
    """
    Place a single split order and return result.

    Args:
        order_data: Order data with symbol, exchange, action, quantity, etc.
        api_key: OpenAlgo API key
        order_num: Order number in the sequence
        total_orders: Total number of orders
        auth_token: Direct broker auth token (optional)
        broker: Broker name (optional)

    Returns:
        Result dictionary with order status
    """
    try:
        # Pass emit_event=False to suppress per-order socket events
        # A summary event is emitted at the end of all split orders
        success, order_response, status_code = place_order(
            order_data=order_data,
            api_key=api_key,
            auth_token=auth_token,
            broker=broker,
            emit_event=False,
        )

        if success:
            return {
                "order_num": order_num,
                "quantity": int(order_data["quantity"]),
                "status": "success",
                "orderid": order_response.get("orderid"),
            }
        else:
            return {
                "order_num": order_num,
                "quantity": int(order_data["quantity"]),
                "status": "error",
                "message": order_response.get("message", "Failed to place order"),
                "status_code": status_code,
                **({"uncertain": True} if is_uncertain_code(status_code) else {}),
            }
    except Exception as e:
        logger.exception(f"Error placing split order {order_num}: {e}")
        return {
            "order_num": order_num,
            "quantity": int(order_data["quantity"]),
            "status": "error",
            "message": "Failed to place order due to internal error",
        }


def place_options_order(
    options_data: dict[str, Any],
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Place an options order by first resolving the symbol, then placing the order.
    Works in both live and analyze mode.

    Args:
        options_data: Options order data containing:
            - underlying: Underlying symbol
            - exchange: Exchange
            - expiry_date: Expiry date (optional if embedded in underlying)
            - strike_int: Strike interval (OPTIONAL - if not provided, uses actual strikes from database)
            - offset: Strike offset (ATM, ITM1-ITM50, OTM1-OTM50)
            - option_type: CE or PE
            - action: BUY or SELL
            - quantity: Order quantity
            - pricetype: MARKET, LIMIT, SL, SL-M
            - product: MIS or NRML
            - price: Limit price (if applicable)
            - trigger_price: Trigger price (if applicable)
            - disclosed_quantity: Disclosed quantity
            - strategy: Strategy name
            - apikey: API key
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker authentication token (for internal calls)
        broker: Direct broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        # Store original data for potential queuing
        original_data = copy.deepcopy(options_data)
        if api_key:
            original_data["apikey"] = api_key

        # Add API key to options data if provided (needed for validation and symbol resolution)
        if api_key:
            options_data["apikey"] = api_key

        # Check if order should be routed to Action Center (semi-auto mode)
        if api_key and not (auth_token and broker):
            from services.order_router_service import hold_for_approval

            held = hold_for_approval(api_key, original_data, "optionsorder")
            if held is not None:
                return held

        # Extract option-specific parameters
        underlying = options_data.get("underlying")
        exchange = options_data.get("exchange")
        expiry_date = options_data.get("expiry_date")
        strike_int = options_data.get(
            "strike_int"
        )  # Optional - if not provided, actual strikes from database will be used
        offset = options_data.get("offset")
        option_type = options_data.get("option_type")

        # Validate required option parameters (strike_int is now optional)
        if not all([underlying, exchange, offset, option_type]):
            return (
                False,
                {
                    "status": "error",
                    "message": "Missing required option parameters: underlying, exchange, offset, option_type",
                },
                400,
            )

        # Log the option order request
        logger.info(
            f"Options order request: underlying={underlying}, exchange={exchange}, "
            f"expiry={expiry_date}, strike_int={strike_int}, offset={offset}, type={option_type}"
        )

        # Step 1: Get the option symbol using option_symbol_service
        # Pass api_key or use the one from options_data
        symbol_api_key = api_key or options_data.get("apikey")
        if not symbol_api_key:
            return (
                False,
                {"status": "error", "message": "API key required for option symbol resolution"},
                400,
            )

        success, symbol_response, status_code = get_option_symbol(
            underlying=underlying,
            exchange=exchange,
            expiry_date=expiry_date,
            strike_int=strike_int,
            offset=offset,
            option_type=option_type,
            api_key=symbol_api_key,
        )

        if not success:
            # Option symbol not found or error occurred
            logger.error(f"Failed to get option symbol: {symbol_response.get('message')}")
            return False, symbol_response, status_code

        # Extract the resolved symbol and exchange
        resolved_symbol = symbol_response.get("symbol")
        resolved_exchange = symbol_response.get("exchange")
        underlying_ltp = symbol_response.get("underlying_ltp")

        if not resolved_symbol or not resolved_exchange:
            return (
                False,
                {
                    "status": "error",
                    "message": "Failed to extract symbol from option_symbol response",
                },
                500,
            )

        logger.info(
            f"Resolved option symbol: {resolved_symbol} on {resolved_exchange}, "
            f"Underlying LTP: {underlying_ltp}"
        )

        # Check if split order is requested
        splitsize = options_data.get("splitsize", 0) or 0
        total_quantity = int(options_data.get("quantity", 0))

        # Step 2: Handle split orders if splitsize > 0
        if splitsize > 0:
            splitsize, splitsize_requested, split_refusal = split_limits(
                resolved_symbol, str(resolved_exchange).upper(), total_quantity, splitsize
            )
            if split_refusal:
                return False, {"status": "error", "message": split_refusal}, 400

            # Validate split parameters
            num_full_orders = total_quantity // splitsize
            remaining_qty = total_quantity % splitsize
            total_orders = num_full_orders + (1 if remaining_qty > 0 else 0)

            if total_orders > MAX_SPLIT_ORDERS:
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Total number of orders would exceed maximum limit of {MAX_SPLIT_ORDERS}",
                    },
                    400,
                )

            logger.info(
                f"Split order requested: total_qty={total_quantity}, splitsize={splitsize}, "
                f"orders={total_orders}"
            )

            # Base order data template - include underlying_ltp for execution reference
            base_order_data = {
                "apikey": options_data.get("apikey"),
                "strategy": options_data.get("strategy"),
                "exchange": resolved_exchange,
                "symbol": resolved_symbol,
                "action": options_data.get("action"),
                "pricetype": options_data.get("pricetype", "MARKET"),
                "product": options_data.get("product", "MIS"),
                "price": options_data.get("price", 0.0),
                "trigger_price": options_data.get("trigger_price", 0.0),
                "disclosed_quantity": options_data.get("disclosed_quantity", 0),
                "underlying_ltp": underlying_ltp,  # Pass LTP for execution reference
            }

            # Process split orders sequentially with rate limiting
            results = []
            order_delay = get_order_rate_limit()
            chunks = [splitsize] * num_full_orders + ([remaining_qty] if remaining_qty > 0 else [])

            for i, chunk in enumerate(chunks):
                first_uncertain = next((r["order_num"] for r in results if r.get("uncertain")), None)
                if first_uncertain is not None:
                    results.append(
                        {
                            "order_num": i + 1,
                            "quantity": chunk,
                            "status": "error",
                            "message": f"Not sent: chunk {first_uncertain} has no definite answer from the broker",
                        }
                    )
                    continue
                if i > 0:
                    time.sleep(order_delay)  # Rate limit delay between orders
                order_data = copy.deepcopy(base_order_data)
                order_data["quantity"] = chunk
                results.append(
                    place_single_split_order(
                        order_data, api_key, i + 1, total_orders, auth_token, broker
                    )
                )

            # Build split order response
            response_data = {
                "status": "success",
                "symbol": resolved_symbol,
                "exchange": resolved_exchange,
                "underlying": underlying,
                "underlying_ltp": underlying_ltp,
                "offset": offset,
                "option_type": option_type.upper(),
                "total_quantity": total_quantity,
                "split_size": splitsize,
                **({"split_size_requested": splitsize_requested} if splitsize_requested else {}),
                "results": results,
            }
            ok, response_data, status_code = finish_multi(response_data, results, "orders")

            # Add mode if in analyze mode
            mode = "analyze" if get_analyze_mode() else "live"
            if get_analyze_mode():
                response_data["mode"] = "analyze"

            # Prepare request data for logging (without apikey)
            request_log = original_data.copy()
            if "apikey" in request_log:
                del request_log["apikey"]
            request_log["api_type"] = "optionsorder"

            successful_orders = sum(1 for r in results if r.get("status") == "success")
            bus.publish(OptionsOrderCompletedEvent(
                mode=mode,
                api_type="optionsorder",
                strategy=options_data.get("strategy", ""),
                symbol=resolved_symbol,
                exchange=resolved_exchange,
                action=options_data.get("action", ""),
                pricetype=options_data.get("pricetype", "MARKET"),
                product=options_data.get("product", "MIS"),
                results=results,
                successful=successful_orders,
                total=len(results),
                request_data=request_log,
                response_data=response_data,
                api_key=api_key or "",
            ))

            logger.info(
                f"Split options order completed: {successful_orders}/{len(results)} successful"
            )
            return ok, response_data, status_code

        # Step 2 (non-split): Construct regular order data with the resolved symbol
        # Include underlying_ltp for execution reference
        order_data = {
            "apikey": options_data.get("apikey"),
            "strategy": options_data.get("strategy"),
            "exchange": resolved_exchange,  # Use resolved exchange (NFO/BFO)
            "symbol": resolved_symbol,  # Use resolved option symbol
            "action": options_data.get("action"),
            "quantity": options_data.get("quantity"),
            "pricetype": options_data.get("pricetype", "MARKET"),
            "product": options_data.get("product", "MIS"),
            "price": options_data.get("price", 0.0),
            "trigger_price": options_data.get("trigger_price", 0.0),
            "disclosed_quantity": options_data.get("disclosed_quantity", 0),
            "underlying_ltp": underlying_ltp,  # Pass LTP for execution reference
        }

        # Step 3: Place the order using the standard place_order service
        # This automatically handles live vs analyze mode
        success, order_response, status_code = place_order(
            order_data=order_data, api_key=api_key, auth_token=auth_token, broker=broker
        )

        if success:
            # Enhance response with option details
            enhanced_response = {
                "status": "success",
                "orderid": order_response.get("orderid"),
                "symbol": resolved_symbol,
                "exchange": resolved_exchange,
                "underlying": underlying,
                "underlying_ltp": underlying_ltp,
                "offset": offset,
                "option_type": option_type.upper(),
            }

            # Add mode if present (analyze or live)
            if "mode" in order_response:
                enhanced_response["mode"] = order_response["mode"]

            carry_slicing_keys(enhanced_response, order_response)

            logger.info(f"Options order placed successfully: {enhanced_response.get('orderid')}")
            return True, enhanced_response, status_code
        else:
            # Order placement failed, return the error
            logger.error(f"Failed to place options order: {order_response.get('message')}")
            return False, order_response, status_code

    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"Options order not sent, broker busy: {e}")
        return False, {"status": "error", "message": str(e)}, 429
    except Exception as e:
        logger.exception(f"Error in place_options_order: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"An error occurred while processing options order: {str(e)}",
            },
            500,
        )
