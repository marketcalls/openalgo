import copy
from typing import Any, Dict, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, PositionClosedEvent
from services.order_slicing_service import (
    FACADE_CLOSE_BROKERS,
    capture_runs,
    combined_close_reply,
    import_broker_module,
    interrupted_close_reply,
    record_unclosed,
)
from services.positionbook_service import get_positionbook
from utils.broker_backpressure import BrokerBusyError
from utils.event_bus import bus
from utils.logging import get_logger

# Initialize logger
logger = get_logger(__name__)

API_TYPE = "closeposition"
EXIT_PRODUCTS = frozenset({"CNC", "NRML", "MIS"})


def emit_analyzer_error(request_data: dict[str, Any], error_message: str) -> dict[str, Any]:
    """
    Helper function to emit analyzer error events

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
    analyzer_request["api_type"] = API_TYPE

    bus.publish(AnalyzerErrorEvent(
        mode="analyze", api_type=API_TYPE,
        request_data=analyzer_request, response_data=error_response,
        error_message=error_message,
    ))

    return error_response


def _exit_rows(rows: list) -> tuple[list[tuple[dict, int]], int]:
    """Extract open rows with signed quantities and record any unreadable open row."""
    exits: list[tuple[dict, int]] = []
    unclosed = 0
    for row in rows:
        item = row if isinstance(row, dict) else {}
        symbol = item.get("symbol")
        raw = item.get("quantity")
        try:
            if raw is None or raw == "":
                raise ValueError("no quantity")
            number = float(raw)
            if number != int(number):
                raise ValueError("fractional quantity")
            quantity = int(number)
        except (TypeError, ValueError, OverflowError):
            reason, quantity = "its quantity could not be read", 0
        else:
            if quantity == 0:
                continue
            if not symbol or not item.get("exchange"):
                reason = "its symbol or exchange could not be read"
            elif str(item.get("product")).upper() not in EXIT_PRODUCTS:
                reason = "its product is not one this close can send"
            else:
                exits.append((item, quantity))
                continue
        logger.error(f"Close all by position: row of {symbol} not closed, {reason}")
        record_unclosed(
            str(symbol or ""),
            abs(quantity),
            f"{symbol or 'A position'} was not closed: {reason}. Close it at your broker.",
        )
        unclosed += 1
    return exits, unclosed


def close_by_position(
    broker_module: Any, broker: str, api_key: str, auth_token: str
) -> tuple[dict[str, Any], int]:
    """Close open positions one by one via standard payloads for FACADE_CLOSE_BROKERS."""
    ok, book, code = get_positionbook(auth_token=auth_token, broker=broker)
    if not ok or not isinstance(book, dict) or not isinstance(book.get("data"), list):
        message = book.get("message") if isinstance(book, dict) else None
        logger.error(f"Close all by position: position book of {broker} was not read: {message}")
        return {
            "status": "error",
            "message": "The position book could not be read, so nothing was closed. Check your positions.",
        }, (code if isinstance(code, int) and code >= 400 else 500)

    exits, unclosed = _exit_rows(book["data"])
    if not exits and not unclosed:
        return {"message": "No Open Positions Found"}, 200

    failed = unclosed
    for row, signed in exits:
        payload = {
            "apikey": api_key,
            "strategy": "Squareoff",
            "symbol": row.get("symbol"),
            "exchange": row.get("exchange"),
            "action": "SELL" if signed > 0 else "BUY",
            "pricetype": "MARKET",
            "product": str(row.get("product")).upper(),
            "quantity": str(abs(signed)),
            "price": "0",
            "trigger_price": "0",
            "disclosed_quantity": "0",
        }
        try:
            res, _, orderid = broker_module.place_order_api(payload, auth_token)
            if not (getattr(res, "status", None) == 200 and orderid):
                failed += 1
        except BrokerBusyError:
            raise
        except Exception:
            logger.exception(f"Close all by position: exit of {row.get('symbol')} raised")
            failed += 1
    if failed:
        return {
            "status": "error",
            "message": (
                f"{failed} of {len(exits) + unclosed} positions were not closed. "
                "Check your positions."
            ),
        }, 500
    return {"status": "success", "message": "All Open Positions SquaredOff"}, 200


def close_position_with_auth(
    position_data: dict[str, Any], auth_token: str, broker: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """
    Close all positions using provided auth token.

    Args:
        position_data: Position data
        auth_token: Authentication token for the broker API
        broker: Name of the broker
        original_data: Original request data for logging

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    position_request_data = copy.deepcopy(original_data)
    if "apikey" in position_request_data:
        position_request_data.pop("apikey", None)

    # If in analyze mode, route to sandbox for real position closing
    if get_analyze_mode():
        from services.sandbox_service import sandbox_close_position

        api_key = original_data.get("apikey")
        if not api_key:
            return (
                False,
                {
                    "status": "error",
                    "message": "API key required for sandbox mode",
                    "mode": "analyze",
                },
                400,
            )

        # Convert position_data format if needed
        close_data = {
            "symbol": position_data.get("symbol"),
            "exchange": position_data.get("exchange"),
            "product": position_data.get("product_type") or position_data.get("product"),
        }

        success, response, status_code = sandbox_close_position(close_data, api_key, original_data)

        position_request_data["api_type"] = API_TYPE
        bus.publish(PositionClosedEvent(
            mode="analyze", api_type=API_TYPE,
            symbol=position_data.get("symbol", ""),
            exchange=position_data.get("exchange", ""),
            product=position_data.get("product_type", "") or position_data.get("product", ""),
            message=response.get("message", ""),
            request_data=position_request_data,
            response_data=response,
            api_key=api_key,
        ))

        return success, response, status_code

    broker_module = import_broker_module(broker)
    if broker_module is None:
        error_response = {"status": "error", "message": "Broker-specific module not found"}
        bus.publish(PositionClosedEvent(
            mode="live", api_type=API_TYPE,
            symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
            product=position_data.get("product_type", "") or position_data.get("product", ""),
            orderid="", message="Broker-specific module not found",
            request_data=position_request_data, response_data=error_response,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, 404

    runs: list = []
    interrupted = None
    try:
        # Use the dynamically imported module's function to close all positions
        api_key = position_data.get("apikey", "")
        with capture_runs() as runs:
            if broker in FACADE_CLOSE_BROKERS:
                response_code, status_code = close_by_position(
                    broker_module, broker, api_key, auth_token
                )
            else:
                response_code, status_code = broker_module.close_all_positions(api_key, auth_token)
    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"Close positions not sent, broker busy: {e}")
        interrupted = interrupted_close_reply(runs)
        if interrupted is None:
            error_response = {"status": "error", "message": str(e)}
            bus.publish(
                PositionClosedEvent(
                    mode="live",
                    api_type=API_TYPE,
                    symbol=position_data.get("symbol", ""),
                    exchange=position_data.get("exchange", ""),
                    product=position_data.get("product_type", "")
                    or position_data.get("product", ""),
                    orderid="",
                    message=str(e),
                    request_data=position_request_data,
                    response_data=error_response,
                    api_key=original_data.get("apikey", ""),
                )
            )
            return False, error_response, 429
    except Exception as e:
        logger.exception(f"Error in broker_module.close_all_positions: {e}")
        interrupted = interrupted_close_reply(runs)
        if interrupted is None:
            error_response = {
                "status": "error",
                "message": "Failed to close positions due to internal error",
            }
            bus.publish(PositionClosedEvent(
                mode="live", api_type=API_TYPE,
                symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
                product=position_data.get("product_type", "") or position_data.get("product", ""),
                orderid="", message="Failed to close positions due to internal error",
                request_data=position_request_data, response_data=error_response,
                api_key=original_data.get("apikey", ""),
            ))
            return False, error_response, 500

    sliced_close = interrupted or combined_close_reply(runs)
    if sliced_close is not None:
        ok_close, response_data, status_code = sliced_close
        bus.publish(PositionClosedEvent(
            mode="live", api_type=API_TYPE,
            symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
            product=position_data.get("product_type", "") or position_data.get("product", ""),
            orderid=str(response_data.get("orderid", "")), message=response_data["message"],
            request_data=position_request_data, response_data=response_data,
            api_key=original_data.get("apikey", ""),
        ))
        return ok_close, response_data, status_code

    if status_code == 200:
        response_data = {"status": "success", "message": "All Open Positions Squared Off"}
        bus.publish(PositionClosedEvent(
            mode="live", api_type=API_TYPE,
            symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
            product=position_data.get("product_type", "") or position_data.get("product", ""),
            orderid="", message="All Open Positions Squared Off",
            request_data=position_request_data, response_data=response_data,
            api_key=original_data.get("apikey", ""),
        ))
        return True, response_data, 200
    else:
        message = (
            response_code.get("message", "Failed to close positions")
            if isinstance(response_code, dict)
            else "Failed to close positions"
        )
        error_response = {"status": "error", "message": message}
        bus.publish(PositionClosedEvent(
            mode="live", api_type=API_TYPE,
            symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
            product=position_data.get("product_type", "") or position_data.get("product", ""),
            orderid="", message=message,
            request_data=position_request_data, response_data=error_response,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, status_code


def close_position(
    position_data: dict[str, Any] = None,
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Close all open positions.
    Supports both API-based authentication and direct internal calls.

    Args:
        position_data: Position data (optional, may contain additional parameters)
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker authentication token (for internal calls)
        broker: Direct broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    if position_data is None:
        position_data = {}

    original_data = copy.deepcopy(position_data)
    if api_key:
        original_data["apikey"] = api_key

    # Case 1: API-based authentication
    if api_key and not (auth_token and broker):
        # Check if user is in semi-auto mode (closeposition is blocked in semi-auto)
        # BUT allow execution in analyze/sandbox mode (sandbox trading should always work)
        from services.order_router_service import refuse_unless_auto

        # Check analyze mode first - if in analyze mode, allow execution
        if not get_analyze_mode():

            def publish_refusal(error_response: dict[str, Any]) -> None:
                position_request_data = copy.deepcopy(original_data)
                position_request_data.pop("apikey", None)
                bus.publish(PositionClosedEvent(
                    mode="live", api_type=API_TYPE,
                    symbol=position_data.get("symbol", ""), exchange=position_data.get("exchange", ""),
                    product=position_data.get("product_type", "") or position_data.get("product", ""),
                    orderid="", message=error_response["message"],
                    request_data=position_request_data, response_data=error_response,
                    api_key=api_key,
                ))

            refused = refuse_unless_auto(
                api_key,
                API_TYPE,
                "Close position operation is not allowed in Semi-Auto mode. Please switch to Auto mode to close positions.",
                publish_refusal,
            )
            if refused is not None:
                return refused

        # Add API key to position data
        position_data["apikey"] = api_key

        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            error_response = {"status": "error", "message": "Invalid openalgo apikey"}
            # Skip logging for invalid API keys to prevent database flooding
            return False, error_response, 403

        return close_position_with_auth(position_data, AUTH_TOKEN, broker_name, original_data)

    # Case 2: Direct internal call with auth_token and broker
    elif auth_token and broker:
        return close_position_with_auth(position_data, auth_token, broker, original_data)

    # Case 3: Invalid parameters
    else:
        error_response = {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        }
        return False, error_response, 400
