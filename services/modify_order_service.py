import copy
import importlib
from typing import Any, Dict, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, OrderModifiedEvent, OrderModifyFailedEvent
from utils.broker_backpressure import BrokerBusyError
from utils.event_bus import bus
from utils.logging import get_logger
from utils.order_fields import (
    UNSUPPORTED_ORDER_FIELD_STATUS,
    UnsupportedOrderField,
    refused_order_reply,
    watch_for_refused_order_fields,
)

# Initialize logger
logger = get_logger(__name__)

API_TYPE = "modifyorder"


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


def import_broker_module(broker_name: str) -> Any | None:
    """
    Dynamically import the broker-specific order API module.

    Args:
        broker_name: Name of the broker

    Returns:
        The imported module or None if import fails
    """
    try:
        module_path = f"broker.{broker_name}.api.order_api"
        broker_module = importlib.import_module(module_path)
        return broker_module
    except ImportError as error:
        logger.error(f"Error importing broker module '{module_path}': {error}")
        return None


def _refuse_unsupported_field(
    refusal: UnsupportedOrderField,
    broker: str,
    order_data: dict[str, Any],
    order_request_data: dict[str, Any],
    api_key: str,
) -> tuple[bool, dict[str, Any], int]:
    """Answer a modification the broker plugin refused before sending it."""
    logger.warning(f"Modify not sent, {refusal.field} {refusal.value!r} not supported by {broker}")
    error_response = refused_order_reply(refusal, broker)
    bus.publish(OrderModifyFailedEvent(
        mode="live", api_type=API_TYPE,
        symbol=order_data.get("symbol", ""), orderid=order_data.get("orderid", ""),
        error_message=error_response["message"],
        request_data=order_request_data, response_data=error_response,
        api_key=api_key,
    ))
    return False, error_response, UNSUPPORTED_ORDER_FIELD_STATUS


def modify_order_with_auth(
    order_data: dict[str, Any], auth_token: str, broker: str, original_data: dict[str, Any]
) -> tuple[bool, dict[str, Any], int]:
    """
    Modify an order using provided auth token.

    Args:
        order_data: Order data containing the modifications
        auth_token: Authentication token for the broker API
        broker: Name of the broker
        original_data: Original request data for logging

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    order_request_data = copy.deepcopy(original_data)
    if "apikey" in order_request_data:
        order_request_data.pop("apikey", None)

    # If in analyze mode, route to sandbox for sandbox trading
    if get_analyze_mode():
        from services.sandbox_service import sandbox_modify_order

        # Get API key from original data
        api_key = original_data.get("apikey")
        if not api_key:
            error_response = {
                "status": "error",
                "message": "API key required for sandbox mode",
                "mode": "analyze",
            }
            return False, error_response, 400

        # Route to sandbox
        success, response, status_code = sandbox_modify_order(order_data, api_key, original_data)

        order_request_data["api_type"] = API_TYPE
        if success:
            bus.publish(OrderModifiedEvent(
                mode="analyze", api_type=API_TYPE,
                symbol=order_data.get("symbol", ""),
                exchange=order_data.get("exchange", ""),
                orderid=order_data.get("orderid", ""),
                request_data=order_request_data, response_data=response,
                api_key=api_key,
            ))
        else:
            bus.publish(OrderModifyFailedEvent(
                mode="analyze", api_type=API_TYPE,
                symbol=order_data.get("symbol", ""),
                orderid=order_data.get("orderid", ""),
                error_message=response.get("message", ""),
                request_data=order_request_data, response_data=response,
                api_key=api_key,
            ))

        return success, response, status_code

    broker_module = import_broker_module(broker)
    if broker_module is None:
        error_response = {"status": "error", "message": "Broker-specific module not found"}
        bus.publish(OrderModifyFailedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), orderid=order_data.get("orderid", ""),
            error_message="Broker-specific module not found",
            request_data=order_request_data, response_data=error_response,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, 404

    refused: list[UnsupportedOrderField] = []
    try:
        with watch_for_refused_order_fields() as refused:
            response_message, status_code = broker_module.modify_order(order_data, auth_token)
    except UnsupportedOrderField as e:
        return _refuse_unsupported_field(
            e, broker, order_data, order_request_data, original_data.get("apikey", "")
        )
    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"Modify not sent, broker busy: {e}")
        error_response = {"status": "error", "message": str(e)}
        bus.publish(
            OrderModifyFailedEvent(
                mode="live",
                api_type=API_TYPE,
                symbol=order_data.get("symbol", ""),
                orderid=order_data.get("orderid", ""),
                error_message=str(e),
                request_data=order_request_data,
                response_data=error_response,
                api_key=original_data.get("apikey", ""),
            )
        )
        return False, error_response, 429
    except Exception as e:
        logger.exception(f"Error in broker_module.modify_order: {e}")
        error_response = {
            "status": "error",
            "message": "Failed to modify order due to internal error",
        }
        bus.publish(OrderModifyFailedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), orderid=order_data.get("orderid", ""),
            error_message="Failed to modify order due to internal error",
            request_data=order_request_data, response_data=error_response,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, 500

    if status_code == 200:
        response_data = {"status": "success", "orderid": order_data["orderid"]}
        bus.publish(OrderModifiedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), exchange=order_data.get("exchange", ""),
            orderid=order_data["orderid"],
            request_data=order_request_data, response_data=response_data,
            api_key=original_data.get("apikey", ""),
        ))
        return True, response_data, 200
    else:
        if refused:
            return _refuse_unsupported_field(
                refused[0], broker, order_data, order_request_data, original_data.get("apikey", "")
            )
        message = (
            response_message.get("message", "Failed to modify order")
            if isinstance(response_message, dict)
            else "Failed to modify order"
        )
        error_response = {"status": "error", "message": message}
        bus.publish(OrderModifyFailedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), orderid=order_data.get("orderid", ""),
            error_message=message,
            request_data=order_request_data, response_data=error_response,
            api_key=original_data.get("apikey", ""),
        ))
        return False, error_response, status_code


def modify_order(
    order_data: dict[str, Any],
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Modify an existing order.
    Supports both API-based authentication and direct internal calls.

    Args:
        order_data: Order data containing the modifications
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker authentication token (for internal calls)
        broker: Direct broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    original_data = copy.deepcopy(order_data)
    if api_key:
        original_data["apikey"] = api_key

    # Case 1: API-based authentication
    if api_key and not (auth_token and broker):
        # Check if user is in semi-auto mode (modifyorder is blocked in semi-auto)
        # BUT allow execution in analyze/sandbox mode (sandbox trading should always work)
        from database.auth_db import get_order_mode, verify_api_key
        from database.settings_db import get_analyze_mode

        # Check analyze mode first - if in analyze mode, allow execution
        if not get_analyze_mode():
            user_id = verify_api_key(api_key)
            if user_id:
                order_mode = get_order_mode(user_id)
                if order_mode == "semi_auto":
                    error_response = {
                        "status": "error",
                        "message": "Modify order operation is not allowed in Semi-Auto mode. Please switch to Auto mode to modify orders.",
                    }
                    logger.warning(f"Modify order blocked for user {user_id} (semi-auto mode)")
                    order_request_data = copy.deepcopy(original_data)
                    if "apikey" in order_request_data:
                        order_request_data.pop("apikey", None)
                    bus.publish(OrderModifyFailedEvent(
                        mode="live", api_type=API_TYPE,
                        symbol=order_data.get("symbol", ""), orderid=order_data.get("orderid", ""),
                        error_message=error_response["message"],
                        request_data=order_request_data, response_data=error_response,
                        api_key=api_key,
                    ))
                    return False, error_response, 403

        # Add API key to order data
        order_data["apikey"] = api_key

        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            error_response = {"status": "error", "message": "Invalid openalgo apikey"}
            # Skip logging for invalid API keys to prevent database flooding
            return False, error_response, 403

        return modify_order_with_auth(order_data, AUTH_TOKEN, broker_name, original_data)

    # Case 2: Direct internal call with auth_token and broker
    elif auth_token and broker:
        return modify_order_with_auth(order_data, auth_token, broker, original_data)

    # Case 3: Invalid parameters
    else:
        error_response = {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        }
        return False, error_response, 400
