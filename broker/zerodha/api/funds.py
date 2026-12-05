# api/funds.py

import os

from utils.auth_utils import is_confirmed_auth_error, mark_broker_auth_rejected
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def _to_float(value, default=0.0):
    """Coerce a Kite numeric field, tolerating nulls and strings."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def get_margin_data(auth_token):
    """Fetch margin data from Zerodha's API using the provided auth token."""
    api_key = os.getenv("BROKER_API_KEY")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {"X-Kite-Version": "3", "Authorization": f"token {auth_token}"}

    try:
        # Make the GET request using the shared client
        response = client.get("https://api.kite.trade/user/margins", headers=headers)
        response.raise_for_status()  # Raises an exception for 4XX/5XX responses

        # Parse the response
        margin_data = response.json()
    except Exception as e:
        error_message = str(e)
        error_type = None
        status_code = getattr(getattr(e, "response", None), "status_code", None)
        try:
            if hasattr(e, "response") and e.response is not None:
                error_detail = e.response.json()
                if isinstance(error_detail, dict):
                    error_message = error_detail.get("message", str(e))
                    error_type = error_detail.get("error_type")
        except Exception:
            pass

        if is_confirmed_auth_error(
            error_message, status_code=status_code, error_type=error_type
        ):
            mark_broker_auth_rejected(error_message)
        logger.error(f"Error fetching margin data: {error_message}")
        return {}

    if margin_data.get("status") == "error":
        error_msg = margin_data.get("message") or margin_data.get("errors")
        if is_confirmed_auth_error(
            error_msg,
            status_code=response.status_code,
            error_type=margin_data.get("error_type"),
        ):
            mark_broker_auth_rejected(error_msg)
        logger.error(f"Error fetching margin data: {margin_data.get('errors')}")
        return {}

    try:
        # Calculate the sum of debits for used margin
        total_used_margin = sum(
            [
                margin_data["data"]["commodity"]["utilised"]["debits"],
                margin_data["data"]["equity"]["utilised"]["debits"],
            ]
        )

        # Calculate the sum of collateral values
        total_collateral = sum(
            [
                margin_data["data"]["commodity"]["available"]["collateral"],
                margin_data["data"]["equity"]["available"]["collateral"],
            ]
        )

        # "availablecash" is the cash free right now: Kite's
        # available.live_balance ("Current available balance"), which is what
        # the Kite Funds page shows as "Available cash". It drops as margin is
        # blocked from cash and comes back when it is released (#2137).
        #
        # It was derived as net + debits - collateral (#1582). Kite's net is
        # cash + collateral - debits, so that formula always returned
        # available.cash, the start-of-day balance plus same-day pay-in, and
        # never moved with margin use: 594.90 against Kite's 583.50 with 11.40
        # blocked. live_balance is a different field from available.cash,
        # which #1582 reported as sometimes reading 0.
        total_available_margin = sum(
            [
                margin_data["data"]["commodity"]["available"]["live_balance"],
                margin_data["data"]["equity"]["available"]["live_balance"],
            ]
        )

        # Fetch PnL from position book
        total_realised = 0
        total_unrealised = 0
        try:
            pos_response = client.get(
                "https://api.kite.trade/portfolio/positions", headers=headers
            )
            pos_response.raise_for_status()
            position_book = pos_response.json()

            if position_book.get("status") == "success" and position_book.get("data"):
                net_positions = position_book["data"].get("net", [])

                # Collect open positions to fetch live LTP
                open_positions = []
                for p in net_positions:
                    qty = p.get("quantity", 0)
                    if qty == 0:
                        # Fully closed position - PnL is realized
                        total_realised += p.get("sell_value", 0) - p.get("buy_value", 0)
                    else:
                        open_positions.append(p)

                # Fetch live LTP for open positions via quotes API
                if open_positions:
                    instruments = [
                        f"{p['exchange']}:{p['tradingsymbol']}" for p in open_positions
                    ]
                    query = "&".join(f"i={inst}" for inst in instruments)
                    quote_response = client.get(
                        f"https://api.kite.trade/quote/ltp?{query}", headers=headers
                    )
                    quote_response.raise_for_status()
                    quote_data = quote_response.json()
                    ltp_map = {}
                    if quote_data.get("status") == "success" and quote_data.get("data"):
                        for key, val in quote_data["data"].items():
                            ltp_map[key] = val.get("last_price", 0)

                    for p in open_positions:
                        # Kite's own position multiplier, NOT the physical
                        # contract size. The two diverge whenever a commodity is
                        # quoted in a different unit from the one it trades in:
                        # GOLDGUINEA is 8 grams quoted per 8 grams (multiplier 1),
                        # GOLDM is 100 grams quoted per 10 grams (multiplier 10),
                        # GOLD is 1 kg quoted per 10 grams (multiplier 100).
                        # Scaling by contract size instead would report a rupee
                        # move on GOLDGUINEA as 8 rupees and on GOLDM as 100.
                        qty = _to_float(p.get("quantity", 0))
                        multiplier = _to_float(p.get("multiplier", 1), default=1.0) or 1.0
                        avg_price = _to_float(p.get("average_price", 0))
                        inst_key = f"{p['exchange']}:{p['tradingsymbol']}"
                        live_ltp = _to_float(ltp_map.get(inst_key, p.get("last_price", 0)))
                        total_unrealised += (live_ltp - avg_price) * qty * multiplier
        except Exception as e:
            logger.error(f"Error fetching positions for PnL: {e}")

        # Construct and return the processed margin data
        processed_margin_data = {
            "availablecash": f"{total_available_margin:.2f}",
            "collateral": f"{total_collateral:.2f}",
            "m2munrealized": f"{total_unrealised:.2f}",
            "m2mrealized": f"{total_realised:.2f}",
            "utiliseddebits": f"{total_used_margin:.2f}",
        }
        return processed_margin_data
    except KeyError:
        # Return an empty dictionary in case of unexpected data structure
        return {}
