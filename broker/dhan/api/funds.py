# api/funds.py

import json
import os

import httpx

from broker.dhan.api.baseurl import get_url
from broker.dhan.api.order_api import get_positions
from broker.dhan.mapping.order_data import map_position_data
from utils.auth_utils import (
    is_confirmed_auth_error,
    mark_broker_auth_rejected,
    maybe_mark_http_auth_rejection,
)
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def test_auth_token(auth_token):
    """Test if the auth token is valid by making a simple API call to funds endpoint."""
    api_key = os.getenv("BROKER_API_KEY")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "access-token": auth_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        url = get_url("/v2/fundlimit")
        res = client.get(url, headers=headers)
        res.status = res.status_code
        if res.status_code in (401, 403):
            try:
                parsed = json.loads(res.text)
            except Exception:
                parsed = None
            reason = maybe_mark_http_auth_rejection(res, parsed, broker_label="Dhan")
            if reason:
                return False, reason
            response_data = parsed if isinstance(parsed, dict) else {}
            error_msg = (
                response_data.get("errorMessage")
                or response_data.get("errors")
                or f"Dhan API error (HTTP {res.status_code})"
            )
            return False, str(error_msg)
        response_data = json.loads(res.text)
        if not isinstance(response_data, dict):
            response_data = {}

        # Check for authentication errors
        if response_data.get("errorType") == "Invalid_Authentication":
            error_msg = response_data.get("errorMessage", "Invalid authentication token")
            mark_broker_auth_rejected(error_msg)
            return False, error_msg

        # Check for other error types
        if response_data.get("status") == "error":
            error_msg = response_data.get("errors", "Unknown error occurred")
            if is_confirmed_auth_error(
                error_msg,
                status_code=res.status_code,
                error_type=response_data.get("errorType"),
                error_code=response_data.get("errorCode"),
            ):
                mark_broker_auth_rejected(error_msg)
            return False, str(error_msg)

        # If we get here, authentication is valid
        return True, None

    except Exception as e:
        logger.error(f"Error testing auth token: {str(e)}")
        return False, f"Error validating authentication: {str(e)}"


def get_client_id(auth_token):
    """The Dhan client id a token belongs to, as Dhan reports it, or None.

    Read from the fund limits, which name the account. Used at login to check
    the token is for the account whose client id is configured.
    """
    headers = {
        "access-token": auth_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        res = get_httpx_client().get(get_url("/v2/fundlimit"), headers=headers)
        data = json.loads(res.text)
    except Exception:
        logger.exception("Could not read the Dhan account of a token")
        return None
    client_id = data.get("dhanClientId") if isinstance(data, dict) else None
    return str(client_id) if client_id else None


def get_margin_data(auth_token):
    """Fetch margin data from Dhan API using the provided auth token."""
    api_key = os.getenv("BROKER_API_KEY")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "access-token": auth_token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    url = get_url("/v2/fundlimit")
    res = client.get(url, headers=headers)
    # Add status attribute for compatibility with existing codebase
    res.status = res.status_code
    try:
        margin_data = json.loads(res.text)
    except Exception:
        maybe_mark_http_auth_rejection(res, broker_label="Dhan")
        return {
            "availablecash": "0.00",
            "collateral": "0.00",
            "m2munrealized": "0.00",
            "m2mrealized": "0.00",
            "utiliseddebits": "0.00",
        }
    if not isinstance(margin_data, dict):
        maybe_mark_http_auth_rejection(res, margin_data, broker_label="Dhan")
        return {
            "availablecash": "0.00",
            "collateral": "0.00",
            "m2munrealized": "0.00",
            "m2mrealized": "0.00",
            "utiliseddebits": "0.00",
        }

    logger.info(f"Funds Details: {margin_data}")

    # Check for authentication errors first
    if res.status_code == 401 or margin_data.get("errorType") == "Invalid_Authentication":
        error_msg = margin_data.get("errorMessage") or f"Dhan HTTP {res.status_code}"
        mark_broker_auth_rejected(error_msg)
        logger.error(f"Authentication error: {margin_data.get('errorMessage')}")
        return {
            "availablecash": "0.00",
            "collateral": "0.00",
            "m2munrealized": "0.00",
            "m2mrealized": "0.00",
            "utiliseddebits": "0.00",
        }

    if margin_data.get("status") == "error":
        # Log the error or return an empty dictionary to indicate failure
        if is_confirmed_auth_error(
            margin_data.get("errors") or margin_data.get("errorMessage"),
            status_code=res.status_code,
            error_type=margin_data.get("errorType"),
            error_code=margin_data.get("errorCode"),
        ):
            mark_broker_auth_rejected(margin_data.get("errors") or margin_data.get("errorMessage"))
        logger.error(f"Error fetching margin data: {margin_data.get('errors')}")
        return {
            "availablecash": "0.00",
            "collateral": "0.00",
            "m2munrealized": "0.00",
            "m2mrealized": "0.00",
            "utiliseddebits": "0.00",
        }

    try:
        position_book = get_positions(auth_token)

        logger.info(f"Positionbook: {position_book}")

        # Check if position_book is an error response
        if isinstance(position_book, dict) and position_book.get("errorType"):
            logger.error(
                f"Error getting positions: {position_book.get('errorMessage', 'Unknown error')}"
            )
            total_realised = 0
            total_unrealised = 0
        else:
            # If successful, process the positions
            # position_book = map_position_data(position_book)

            def sum_realised_unrealised(position_book):
                total_realised = 0
                total_unrealised = 0
                if isinstance(position_book, list):
                    total_realised = sum(
                        position.get("realizedProfit", 0) for position in position_book
                    )
                    total_unrealised = sum(
                        position.get("unrealizedProfit", 0) for position in position_book
                    )
                return total_realised, total_unrealised

            total_realised, total_unrealised = sum_realised_unrealised(position_book)

        # Dhan's "availabelBalance" (their spelling) includes pledged
        # collateral, confirmed against a live account -- double-counting
        # against the separately reported "collateral" field below, same
        # class of bug as GitHub issue #1582. Subtract collateralAmount to
        # get the actual cash-only balance.
        available_cash = (margin_data.get("availabelBalance") or 0) - (
            margin_data.get("collateralAmount") or 0
        )

        # Construct and return the processed margin data with null checks
        processed_margin_data = {
            "availablecash": f"{available_cash:.2f}",
            "collateral": "{:.2f}".format(margin_data.get("collateralAmount") or 0),
            "m2munrealized": f"{total_unrealised or 0:.2f}",
            "m2mrealized": f"{total_realised or 0:.2f}",
            "utiliseddebits": "{:.2f}".format(margin_data.get("utilizedAmount") or 0),
        }
        return processed_margin_data
    except KeyError:
        # Return an empty dictionary in case of unexpected data structure
        return {}
