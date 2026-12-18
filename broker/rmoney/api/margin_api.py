# api/margin_api.py
# RMoney XTS Margin Calculator API
# Reference: XTS Interactive API - Regular Order Margin (POST /orders/margindetails)

import json
import threading
import time

from broker.rmoney.baseurl import INTERACTIVE_URL
from broker.rmoney.mapping.margin_data import parse_margin_response, transform_margin_positions
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

# RMoney's margin calculator answers HTTP 429 to a second request inside about
# a second, although the rate-limit table in its docs lists 10 per second
# (measured live: calls 0.6s apart alternate 200 and 429, 1.2s apart all pass).
# Requests are spaced out here, in every thread, and one 429 is retried.
MARGIN_MIN_INTERVAL = 1.1
_margin_lock = threading.Lock()
_next_margin_slot = [0.0]


def _wait_for_slot():
    """Book the next free slot under the lock, then wait for it outside the lock."""
    with _margin_lock:
        now = time.monotonic()
        start = max(now, _next_margin_slot[0])
        _next_margin_slot[0] = start + MARGIN_MIN_INTERVAL
    if start > now:
        time.sleep(start - now)


def _post_margin(client, url, headers, body):
    """POST to the margin calculator no faster than it accepts, retrying one 429."""
    for attempt in (1, 2):
        _wait_for_slot()
        response = client.post(url, headers=headers, content=body)
        if response.status_code != 429 or attempt == 2:
            return response
        logger.warning("RMoney margin calculator answered 429; retrying once")


def calculate_margin_api(positions, auth):
    """
    Calculate margin requirement for a basket of positions using RMoney XTS API.

    The OpenAlgo framework calls this function with a list of positions and
    an auth token.  We transform them into XTS format, POST to the
    /orders/margindetails endpoint, and return a standardised response.

    Args:
        positions: List of positions in OpenAlgo format
        auth: Authentication token for RMoney XTS

    Returns:
        Tuple of (response, response_data)
    """
    AUTH_TOKEN = auth

    # Transform positions to RMoney XTS format
    portfolio = transform_margin_positions(positions)

    if not portfolio:
        error_response = {
            "status": "error",
            "message": "No valid positions to calculate margin. Check if symbols are valid.",
        }

        class MockResponse:
            status_code = 400
            status = 400

        return MockResponse(), error_response

    # Prepare request payload
    margin_request = {
        "portfolio": portfolio,
    }

    headers = {
        "authorization": AUTH_TOKEN,
        "Content-Type": "application/json",
    }

    logger.info(f"RMoney Margin Request: {json.dumps(margin_request, indent=2)}")

    client = get_httpx_client()

    try:
        response = _post_margin(
            client,
            f"{INTERACTIVE_URL}/orders/margindetails",
            headers,
            json.dumps(margin_request),
        )

        # Add status attribute for compatibility with the existing codebase
        response.status = response.status_code

        logger.info(f"RMoney Margin Response Status: {response.status_code}")
        logger.debug(f"RMoney Margin Response: {response.text}")

        try:
            response_data = response.json()
        except json.JSONDecodeError:
            logger.error(f"Failed to parse JSON response: {response.text}")
            error_response = {"status": "error", "message": "Invalid response from broker API"}
            return response, error_response

        # Parse and standardize the response
        standardized_response = parse_margin_response(response_data)
        if response.status_code == 429:
            standardized_response = {
                "status": "error",
                "message": "RMoney's margin calculator is rate limited to about one request "
                "per second; try again shortly",
            }

        return response, standardized_response

    except Exception as e:
        logger.error(f"Error calling RMoney margin API: {e}", exc_info=True)
        error_response = {"status": "error", "message": "Failed to calculate margin"}

        class MockResponse:
            status_code = 500
            status = 500

        return MockResponse(), error_response
