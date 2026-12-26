from typing import Any

from sqlalchemy.orm.exc import NoResultFound

from database.auth_db import get_auth_token_broker
from database.symbol import SymToken, db_session
from services.continuous_futures import is_continuous, resolve_continuous
from utils.logging import get_logger

# Initialize logger
logger = get_logger(__name__)


def get_symbol_info_with_auth(
    symbol: str, exchange: str, auth_token: str, broker: str
) -> tuple[bool, dict[str, Any], int]:
    """
    Get symbol information using provided auth token.

    Args:
        symbol: Symbol to look up
        exchange: Exchange to look up the symbol in
        auth_token: Authentication token for the broker API
        broker: Name of the broker

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    try:
        extra = {}
        if is_continuous(symbol, exchange):
            resolved = resolve_continuous(symbol)
            if not resolved:
                return False, {"status": "error", "message": "Continuous future unavailable"}, 404
            result, valid_through = resolved
            extra = {"continuous_symbol": symbol.upper(), "valid_through": valid_through}
        else:
            result = (
                db_session.query(SymToken)
                .filter(SymToken.symbol == symbol, SymToken.exchange == exchange)
                .first()
            )

        if result is None:
            error_response = {
                "status": "error",
                "message": f"Symbol {symbol} not found in exchange {exchange}",
            }
            return False, error_response, 404

        # Get freeze quantity
        from database.qty_freeze_db import get_freeze_qty_for_option

        freeze_qty = get_freeze_qty_for_option(result.symbol, result.exchange)

        # Transform the SymToken object to a dictionary
        symbol_info = {
            **extra,
            "id": result.id,
            "symbol": result.symbol,
            "brsymbol": result.brsymbol,
            "name": result.name,
            "exchange": result.exchange,
            "brexchange": result.brexchange,
            "token": result.token,
            "expiry": result.expiry,
            "strike": result.strike,
            "lotsize": result.lotsize,
            "instrumenttype": result.instrumenttype,
            "tick_size": result.tick_size,
            "freeze_qty": freeze_qty,
        }

        response_data = {"data": symbol_info, "status": "success"}

        return True, response_data, 200

    except NoResultFound:
        error_response = {
            "status": "error",
            "message": f"Symbol {symbol} not found in exchange {exchange}",
        }
        return False, error_response, 404

    except Exception as e:
        logger.exception(f"Error retrieving symbol information: {e}")
        error_response = {"status": "error", "message": str(e)}
        return False, error_response, 500


def get_symbol_info(
    symbol: str,
    exchange: str,
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Get symbol information for a given symbol and exchange.
    Supports both API-based authentication and direct internal calls.

    Args:
        symbol: Symbol to look up
        exchange: Exchange to look up the symbol in
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker authentication token (for internal calls)
        broker: Direct broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    # Case 1: API-based authentication
    if api_key and not (auth_token and broker):
        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            error_response = {"status": "error", "message": "Invalid openalgo apikey"}
            return False, error_response, 403

        return get_symbol_info_with_auth(symbol, exchange, AUTH_TOKEN, broker_name)

    # Case 2: Direct internal call with auth_token and broker
    elif auth_token and broker:
        return get_symbol_info_with_auth(symbol, exchange, auth_token, broker)

    # Case 3: No authentication required for this endpoint
    # Symbol information can be accessed without authentication
    elif not api_key and not auth_token and not broker:
        # Use a dummy auth token and broker since they're not used in the actual implementation
        return get_symbol_info_with_auth(symbol, exchange, "", "")

    # Case 4: Invalid parameters
    else:
        error_response = {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        }
        return False, error_response, 400
