import copy
import time
from typing import Any, Dict, List, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, OrderFailedEvent, SplitCompletedEvent
from services.order_slicing_service import (
    capture_runs,
    classify_reply,
    finish_multi,
    get_order_rate_limit,
    import_broker_module,
    is_uncertain_code,
    sliced_run,
    split_limits,
)
from utils.broker_backpressure import BrokerBusyError
from utils.constants import (
    REQUIRED_ORDER_FIELDS,
    VALID_ACTIONS,
    VALID_EXCHANGES,
    VALID_PRICE_TYPES,
    VALID_PRODUCT_TYPES,
)
from utils.event_bus import bus
from utils.httpx_client import UNANSWERED_ORDER_MESSAGE, watch_for_unanswered_writes
from utils.logging import get_logger

# Initialize logger
logger = get_logger(__name__)

# Maximum number of orders allowed
MAX_ORDERS = 100


def emit_analyzer_error(request_data: dict[str, Any], error_message: str) -> dict[str, Any]:
    """
    Helper function to emit analyzer error events via the event bus.

    Args:
        request_data: Original request data
        error_message: Error message to emit

    Returns:
        Error response dictionary
    """
    error_response = {"mode": "analyze", "status": "error", "message": error_message}

    # Store complete request data without apikey
    analyzer_request = request_data.copy()
    if "apikey" in analyzer_request:
        del analyzer_request["apikey"]
    analyzer_request["api_type"] = "splitorder"

    bus.publish(AnalyzerErrorEvent(
        mode="analyze",
        api_type="splitorder",
        request_data=analyzer_request,
        response_data=error_response,
        error_message=error_message,
        api_key=request_data.get("apikey", ""),
    ))

    return error_response


def _sandbox_child_failure(order_num: int, quantity: int, response: Any) -> dict[str, Any]:
    body = response if isinstance(response, dict) else {}
    partial = body.get("status") == "partial"
    return {
        "order_num": order_num,
        "quantity": quantity,
        "status": "partial" if partial else "error",
        "message": body.get("message", "Order placement failed"),
        **({"orderids": body.get("orderids", [])} if partial else {}),
        **(
            {
                "unsent_quantity": body.get("unsent_quantity", quantity),
                "uncertain_quantity": body.get("uncertain_quantity", 0),
            }
            if partial or "unsent_quantity" in body or "uncertain_quantity" in body
            else {}
        ),
    }


def _sandbox_child_unanswered(status_code: Any, response: Any) -> bool:
    return is_uncertain_code(status_code) or bool(
        isinstance(response, dict) and response.get("uncertain_quantity")
    )


def _sliced_child_row(order_num: int, quantity: int, run: Any, uncertain: bool) -> dict[str, Any]:
    return {
        "order_num": order_num,
        "quantity": quantity,
        **{k: v for k, v in run.row_keys().items() if k != "sliced"},
        **({"orderid": run.orderids[0]} if run.orderids else {}),
        **({"uncertain": True} if uncertain else {}),
    }


def place_single_order(
    order_data: dict[str, Any],
    broker_module: Any,
    auth_token: str,
    order_num: int,
    total_orders: int,
) -> dict[str, Any]:
    """
    Place a single order (no per-order event emission - summary event emitted at end)

    Args:
        order_data: Order data
        broker_module: Broker module
        auth_token: Authentication token
        order_num: Order number in the sequence
        total_orders: Total number of orders

    Returns:
        Order result dictionary
    """
    unanswered: list[str] = []
    runs: list = []

    def _error_row(message: str, is_uncertain: bool) -> dict[str, Any]:
        ids = list(dict.fromkeys(oid for r in runs for oid in r.orderids))
        return {
            "order_num": order_num,
            "quantity": int(order_data["quantity"]),
            "status": "error",
            "message": UNANSWERED_ORDER_MESSAGE if is_uncertain else message,
            **({"orderid": ids[0], "orderids": ids} if ids else {}),
            **({"uncertain": True} if is_uncertain else {}),
        }

    try:
        # Place the order using place_order_api
        with capture_runs() as runs, watch_for_unanswered_writes() as unanswered:
            res, response_data, order_id = broker_module.place_order_api(order_data, auth_token)

        run = sliced_run(runs)
        uncertain = any(r.has_uncertain for r in runs)
        if run is not None and not run.refusal and run.status != "success":
            return _sliced_child_row(order_num, int(order_data["quantity"]), run, uncertain)

        kind = "uncertain" if uncertain else classify_reply(res, response_data, order_id, unanswered)
        if kind == "placed":
            # No per-order event emission - a summary event is emitted at the end of all orders
            return {
                "order_num": order_num,
                "quantity": int(order_data["quantity"]),
                "status": "success",
                "orderid": order_id,
            }
        else:
            message = (
                response_data.get("message", "Failed to place order")
                if isinstance(response_data, dict)
                else "Failed to place order"
            )
            return _error_row(message, kind == "uncertain")

    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"Split order {order_num} not sent, broker busy: {e}")
        return _error_row(str(e), bool(unanswered) or any(r.has_uncertain for r in runs))
    except Exception as e:
        logger.exception(f"Error placing order {order_num}: {e}")
        uncertain = bool(unanswered) or any(r.has_uncertain for r in runs)
        return _error_row("Failed to place order due to internal error", uncertain)


def split_order_with_auth(
    split_data: dict[str, Any], auth_token: str, broker: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """
    Split a large order into multiple orders of specified size using provided auth token.

    Args:
        split_data: Split order data
        auth_token: Authentication token for the broker API
        broker: Name of the broker
        original_data: Original request data for logging

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    split_request_data = copy.deepcopy(original_data)
    if "apikey" in split_request_data:
        split_request_data.pop("apikey", None)

    # Validate quantities
    try:
        split_size = int(split_data["splitsize"])
        total_quantity = int(split_data["quantity"])
        if split_size <= 0:
            error_message = "Split size must be greater than 0"
        elif total_quantity <= 0:
            error_message = "Quantity must be greater than 0"
        else:
            error_message = None
        if error_message is not None:
            if get_analyze_mode():
                return False, emit_analyzer_error(original_data, error_message), 400
            error_response = {"status": "error", "message": error_message}
            bus.publish(OrderFailedEvent(
                mode="live",
                api_type="splitorder",
                request_data=split_request_data,
                response_data=error_response,
                error_message=error_message,
                api_key=original_data.get("apikey", ""),
            ))
            return False, error_response, 400

        # Cap split size at the whole-lot freeze limit and require whole lots on derivatives.
        split_size, split_size_requested, split_refusal = split_limits(
            split_data.get("symbol", ""),
            str(split_data.get("exchange", "")).upper(),
            total_quantity,
            split_size,
        )
        if split_refusal:
            if get_analyze_mode():
                return False, emit_analyzer_error(original_data, split_refusal), 400
            error_response = {"status": "error", "message": split_refusal}
            bus.publish(OrderFailedEvent(
                mode="live",
                api_type="splitorder",
                request_data=split_request_data,
                response_data=error_response,
                error_message=split_refusal,
                api_key=original_data.get("apikey", ""),
            ))
            return False, error_response, 400

        # Calculate number of full-size orders and remaining quantity
        num_full_orders = total_quantity // split_size
        remaining_qty = total_quantity % split_size

        # Check if total number of orders exceeds limit
        total_orders = num_full_orders + (1 if remaining_qty > 0 else 0)
        if total_orders > MAX_ORDERS:
            error_message = f"Total number of orders would exceed maximum limit of {MAX_ORDERS}"
            if get_analyze_mode():
                return False, emit_analyzer_error(original_data, error_message), 400
            error_response = {"status": "error", "message": error_message}
            bus.publish(OrderFailedEvent(
                mode="live",
                api_type="splitorder",
                request_data=split_request_data,
                response_data=error_response,
                error_message=error_message,
                api_key=original_data.get("apikey", ""),
            ))
            return False, error_response, 400

    except ValueError:
        error_message = "Invalid quantity or split size"
        if get_analyze_mode():
            return False, emit_analyzer_error(original_data, error_message), 400
        error_response = {"status": "error", "message": error_message}
        bus.publish(OrderFailedEvent(
            mode="live",
            api_type="splitorder",
            request_data=split_request_data,
            response_data=error_response,
            error_message=error_message,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, 400

    # If in analyze mode, route to sandbox for sandbox trading
    if get_analyze_mode():
        from services.sandbox_service import sandbox_place_order

        api_key = original_data.get("apikey")
        if not api_key:
            return (
                False,
                emit_analyzer_error(original_data, "API key required for sandbox mode"),
                400,
            )

        analyze_results = []

        # Pre-fetch quote once for the symbol — all split orders share the
        # same symbol, so N individual REST calls are redundant.
        prefetched_quote = None
        try:
            from services.quotes_service import get_quotes
            success_q, q_response, _ = get_quotes(
                symbol=split_data.get("symbol"),
                exchange=split_data.get("exchange"),
                api_key=api_key,
            )
            if success_q and "data" in q_response:
                prefetched_quote = q_response["data"]
                logger.info(
                    f"Pre-fetched quote for split order: {split_data.get('symbol')} "
                    f"LTP={prefetched_quote.get('ltp')}"
                )
        except Exception as e:
            logger.debug(f"Quote pre-fetch failed for split order, falling back to per-order fetch: {e}")

        chunks = [split_size] * num_full_orders + ([remaining_qty] if remaining_qty > 0 else [])
        held_after = None
        for i, chunk in enumerate(chunks):
            if held_after is not None:
                analyze_results.append(
                    {
                        "order_num": i + 1,
                        "quantity": chunk,
                        "status": "error",
                        "message": f"Not sent: chunk {held_after} has no definite answer",
                    }
                )
                continue
            order_data = copy.deepcopy(split_data)
            order_data["quantity"] = str(chunk)
            order_data["apikey"] = api_key

            # Place order in sandbox with pre-fetched quote
            success, response, status_code = sandbox_place_order(
                order_data, api_key, {"apikey": api_key, "order_type": "split"},
                prefetched_quote=prefetched_quote,
            )

            if success:
                analyze_results.append(
                    {
                        "order_num": i + 1,
                        "quantity": chunk,
                        "status": "success",
                        "orderid": response.get("orderid"),
                    }
                )
            else:
                row = _sandbox_child_failure(i + 1, chunk, response)
                if _sandbox_child_unanswered(status_code, response):
                    held_after = i + 1
                    if row["status"] == "error":
                        row["uncertain"] = True
                analyze_results.append(row)

        response_data = {
            "mode": "analyze",
            "status": "success",
            "total_quantity": total_quantity,
            "split_size": split_size,
            **({"split_size_requested": split_size_requested} if split_size_requested else {}),
            "results": analyze_results,
        }
        ok, response_data, status_code = finish_multi(response_data, analyze_results, "orders")

        # Store complete request data without apikey
        analyzer_request = split_request_data.copy()
        analyzer_request["api_type"] = "splitorder"

        successful_orders = sum(1 for r in analyze_results if r.get("status") == "success")
        bus.publish(SplitCompletedEvent(
            mode="analyze",
            api_type="splitorder",
            strategy=split_data.get("strategy", ""),
            symbol=split_data.get("symbol", ""),
            exchange=split_data.get("exchange", ""),
            action=split_data.get("action", ""),
            pricetype=split_data.get("pricetype", ""),
            product=split_data.get("product", ""),
            total_quantity=total_quantity,
            split_size=split_size,
            results=analyze_results,
            successful=successful_orders,
            total=len(analyze_results),
            request_data=analyzer_request,
            response_data=response_data,
            api_key=split_data.get("apikey", ""),
        ))

        return ok, response_data, status_code

    # Live mode - process actual orders
    broker_module = import_broker_module(broker)
    if broker_module is None:
        error_response = {"status": "error", "message": "Broker-specific module not found"}
        bus.publish(OrderFailedEvent(
            mode="live",
            api_type="splitorder",
            request_data=split_request_data,
            response_data=error_response,
            error_message="Broker-specific module not found",
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, 404

    # Process orders sequentially with rate limiting
    results = []
    order_delay = get_order_rate_limit()
    chunks = [split_size] * num_full_orders + ([remaining_qty] if remaining_qty > 0 else [])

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
        order_data = copy.deepcopy(split_data)
        order_data["quantity"] = str(chunk)
        results.append(place_single_order(order_data, broker_module, auth_token, i + 1, total_orders))

    # Log the split order results
    response_data = {
        "status": "success",
        "total_quantity": total_quantity,
        "split_size": split_size,
        **({"split_size_requested": split_size_requested} if split_size_requested else {}),
        "results": results,
    }
    ok, response_data, status_code = finish_multi(response_data, results, "orders")

    successful_orders = sum(1 for r in results if r.get("status") == "success")
    bus.publish(SplitCompletedEvent(
        mode="live",
        api_type="splitorder",
        strategy=split_data.get("strategy", ""),
        symbol=split_data.get("symbol", ""),
        exchange=split_data.get("exchange", ""),
        action=split_data.get("action", ""),
        pricetype=split_data.get("pricetype", ""),
        product=split_data.get("product", ""),
        total_quantity=total_quantity,
        split_size=split_size,
        results=results,
        successful=successful_orders,
        total=len(results),
        request_data=split_request_data,
        response_data=response_data,
        api_key=original_data.get("apikey", ""),
    ))

    return ok, response_data, status_code


def split_order(
    split_data: dict[str, Any],
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Split a large order into multiple orders of specified size.
    Supports both API-based authentication and direct internal calls.

    Args:
        split_data: Split order data
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker authentication token (for internal calls)
        broker: Direct broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    original_data = copy.deepcopy(split_data)
    if api_key:
        original_data["apikey"] = api_key

    # Add API key to split data if provided (needed for validation)
    if api_key:
        split_data["apikey"] = api_key

    # Case 1: API-based authentication
    if api_key and not (auth_token and broker):
        # Check if order should be routed to Action Center (semi-auto mode)
        from services.order_router_service import hold_for_approval

        held = hold_for_approval(api_key, original_data, "splitorder")
        if held is not None:
            return held

        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            error_response = {"status": "error", "message": "Invalid openalgo apikey"}
            # Skip logging for invalid API keys to prevent database flooding
            return False, error_response, 403

        return split_order_with_auth(split_data, AUTH_TOKEN, broker_name, original_data)

    # Case 2: Direct internal call with auth_token and broker
    elif auth_token and broker:
        return split_order_with_auth(split_data, auth_token, broker, original_data)

    # Case 3: Invalid parameters
    else:
        error_response = {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        }
        return False, error_response, 400
