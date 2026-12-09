import copy
import importlib
from typing import Any, Dict, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, GTTModifiedEvent, GTTModifyFailedEvent
from utils.broker_backpressure import BrokerBusyError
from utils.event_bus import bus
from utils.logging import get_logger
from utils.order_fields import (
    UNSUPPORTED_ORDER_FIELD_STATUS,
    UnsupportedOrderField,
    refused_order_reply,
    watch_for_refused_order_fields,
)

logger = get_logger(__name__)

API_TYPE = "modifygttorder"


def emit_analyzer_error(request_data: dict[str, Any], error_message: str) -> dict[str, Any]:
    error_response = {"mode": "analyze", "status": "error", "message": error_message}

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


def import_broker_gtt_module(broker_name: str) -> Any | None:
    try:
        return importlib.import_module(f"broker.{broker_name}.api.gtt_api")
    except ImportError as error:
        logger.error(f"Error importing GTT module for broker '{broker_name}': {error}")
        return None


def _refuse_unsupported_field(
    refusal: UnsupportedOrderField,
    broker: str,
    order_data: dict[str, Any],
    order_request_data: dict[str, Any],
    api_key: str,
) -> tuple[bool, dict[str, Any], int]:
    """Answer a GTT modification the broker plugin refused before sending it."""
    logger.warning(f"GTT modify not sent, {refusal.field} {refusal.value!r} not supported by {broker}")
    error_response = refused_order_reply(refusal, broker)
    bus.publish(GTTModifyFailedEvent(
        mode="live", api_type=API_TYPE,
        symbol=order_data.get("symbol", ""), trigger_id=order_data.get("trigger_id", ""),
        error_message=error_response["message"],
        request_data=order_request_data, response_data=error_response, api_key=api_key,
    ))
    return False, error_response, UNSUPPORTED_ORDER_FIELD_STATUS


def modify_gtt_order_with_auth(
    order_data: dict[str, Any],
    auth_token: str,
    broker: str,
    original_data: dict[str, Any],
) -> tuple[bool, dict[str, Any], int]:
    order_request_data = copy.deepcopy(original_data)
    order_request_data.pop("apikey", None)
    api_key = original_data.get("apikey", "")
    trigger_id = order_data.get("trigger_id", "")

    if get_analyze_mode():
        from services.sandbox_service import sandbox_modify_gtt_order

        success, response, status_code = sandbox_modify_gtt_order(
            trigger_id, order_data, api_key
        )
        if success:
            bus.publish(GTTModifiedEvent(
                mode="analyze", api_type=API_TYPE,
                symbol=order_data.get("symbol", ""), exchange=order_data.get("exchange", ""),
                trigger_id=trigger_id,
                request_data=order_request_data, response_data=response, api_key=api_key,
            ))
        else:
            bus.publish(GTTModifyFailedEvent(
                mode="analyze", api_type=API_TYPE,
                symbol=order_data.get("symbol", ""), exchange=order_data.get("exchange", ""),
                trigger_id=trigger_id,
                error_message=response.get("message", "GTT modify failed"),
                request_data=order_request_data, response_data=response, api_key=api_key,
            ))
        return success, response, status_code

    broker_module = import_broker_gtt_module(broker)
    if broker_module is None:
        message = f"GTT orders are not supported for broker '{broker}' yet"
        error_response = {"status": "error", "message": message}
        bus.publish(GTTModifyFailedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), trigger_id=trigger_id,
            error_message=message,
            request_data=order_request_data, response_data=error_response, api_key=api_key,
        ))
        return False, error_response, 501

    refused: list[UnsupportedOrderField] = []
    try:
        with watch_for_refused_order_fields() as refused:
            response_message, status_code = broker_module.modify_gtt_order(order_data, auth_token)
    except UnsupportedOrderField as e:
        return _refuse_unsupported_field(e, broker, order_data, order_request_data, api_key)
    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"GTT modify not sent, broker busy: {e}")
        error_response = {"status": "error", "message": str(e)}
        bus.publish(
            GTTModifyFailedEvent(
                mode="live",
                api_type=API_TYPE,
                symbol=order_data.get("symbol", ""),
                trigger_id=trigger_id,
                error_message=str(e),
                request_data=order_request_data,
                response_data=error_response,
                api_key=api_key,
            )
        )
        return False, error_response, 429
    except Exception as e:
        logger.exception(f"Error in broker_module.modify_gtt_order: {e}")
        error_response = {"status": "error", "message": "Failed to modify GTT due to internal error"}
        bus.publish(GTTModifyFailedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), trigger_id=trigger_id,
            error_message=str(e),
            request_data=order_request_data, response_data=error_response, api_key=api_key,
        ))
        return False, error_response, 500

    if status_code == 200:
        success_response = {
            "status": "success",
            "trigger_id": response_message.get("trigger_id", trigger_id)
            if isinstance(response_message, dict)
            else trigger_id,
        }
        bus.publish(GTTModifiedEvent(
            mode="live", api_type=API_TYPE,
            symbol=order_data.get("symbol", ""), exchange=order_data.get("exchange", ""),
            trigger_id=str(success_response["trigger_id"]),
            request_data=order_request_data, response_data=success_response, api_key=api_key,
        ))
        return True, success_response, 200

    if refused:
        return _refuse_unsupported_field(
            refused[0], broker, order_data, order_request_data, api_key
        )
    message = (
        response_message.get("message", "Failed to modify GTT")
        if isinstance(response_message, dict)
        else "Failed to modify GTT"
    )
    error_response = {"status": "error", "message": message}
    bus.publish(GTTModifyFailedEvent(
        mode="live", api_type=API_TYPE,
        symbol=order_data.get("symbol", ""), trigger_id=trigger_id,
        error_message=message,
        request_data=order_request_data, response_data=error_response, api_key=api_key,
    ))
    return False, error_response, status_code


def modify_gtt_order(
    order_data: dict[str, Any],
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    original_data = copy.deepcopy(order_data)
    if api_key:
        original_data["apikey"] = api_key

    # API-based auth
    if api_key and not (auth_token and broker):
        # Semi-auto mode blocks GTT modify (parity with modify_order — stale queued
        # actions against a triggered GTT are unsafe). Analyze mode would be handled
        # here if sandbox was wired.
        from database.auth_db import get_order_mode, verify_api_key

        if not get_analyze_mode():
            user_id = verify_api_key(api_key)
            if user_id:
                order_mode = get_order_mode(user_id)
                if order_mode == "semi_auto":
                    error_response = {
                        "status": "error",
                        "message": "Modify GTT order is not allowed in Semi-Auto mode. Switch to Auto mode.",
                    }
                    logger.warning(f"Modify GTT blocked for user {user_id} (semi-auto mode)")
                    order_request_data = copy.deepcopy(original_data)
                    order_request_data.pop("apikey", None)
                    bus.publish(GTTModifyFailedEvent(
                        mode="live", api_type=API_TYPE,
                        symbol=order_data.get("symbol", ""),
                        trigger_id=order_data.get("trigger_id", ""),
                        error_message=error_response["message"],
                        request_data=order_request_data, response_data=error_response,
                        api_key=api_key,
                    ))
                    return False, error_response, 403

        order_data["apikey"] = api_key
        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            return False, {"status": "error", "message": "Invalid openalgo apikey"}, 403
        return modify_gtt_order_with_auth(order_data, AUTH_TOKEN, broker_name, original_data)

    # Direct internal call
    if auth_token and broker:
        return modify_gtt_order_with_auth(order_data, auth_token, broker, original_data)

    return (
        False,
        {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        },
        400,
    )
