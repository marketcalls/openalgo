# api/funds.py
import json

import httpx

from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def get_margin_data(auth_token):
    """
    Fetch margin data from the broker's API using the provided auth token.

    Auth token format: trading_token:::trading_sid:::base_url:::access_token
    """
    try:
        # Parse auth token components
        access_token_parts = auth_token.split(":::")
        if len(access_token_parts) < 4:
            logger.error(
                f"Invalid auth token format. Expected 4 parts, got {len(access_token_parts)}"
            )
            return {}

        trading_token = access_token_parts[0]
        trading_sid = access_token_parts[1]
        base_url = access_token_parts[2]
        access_token = access_token_parts[3]

        if not base_url:
            logger.error("Base URL not found in auth token")
            return {}

        logger.debug(f"Fetching margin data from {base_url}")

        # Get the shared httpx client with connection pooling
        client = get_httpx_client()

        # Prepare payload as per Kotak API docs: jData with seg, exch, prod
        payload = (
            "jData=%7B%22seg%22%3A%22ALL%22%2C%22exch%22%3A%22ALL%22%2C%22prod%22%3A%22ALL%22%7D"
        )

        headers = {
            "accept": "application/json",
            "Sid": trading_sid,
            "Auth": trading_token,
            "neo-fin-key": "neotradeapi",
            "Content-Type": "application/x-www-form-urlencoded",
        }

        # Construct full URL
        url = f"{base_url}/quick/user/limits"

        logger.debug(f"Making POST request to {url}")

        response = client.post(url, headers=headers, content=payload)

        logger.debug(f"Kotak Limits API Response Status: {response.status_code}")
        logger.debug(f"Kotak Limits API Response: {response.text}")

        margin_data = json.loads(response.text)

        # Check for API errors
        if margin_data.get("stat") != "Ok":
            error_msg = margin_data.get("emsg", "Unknown error")
            logger.error(f"Kotak Limits API error: {error_msg}")
            return {}

        # Process and return the margin data.
        #
        # "availablecash" is the cash free for new orders: it drops when an order
        # blocks margin and comes back when the margin is released
        # (docs/api/account-services/funds.md, QA check FN-03). It is cash only:
        # collateral is reported as its own field (#1582, #1955).
        #
        # Kotak's "Net" is the Kotak app's "Available" / "Available margin":
        #   Net = CollateralValue + RmsPayInAmt - RmsPayOutAmt + Collateral - MarginUsed
        # "CollateralValue" is the cash balance (despite its name it does not
        # move when holdings are pledged), "RmsPayInAmt" / "RmsPayOutAmt" are
        # the day's deposits and withdrawals until they settle, and "Collateral"
        # is the margin from pledged shares. Measured replies:
        #   pledged account: 179542.8 + 0 - 0 + 222565.5 - 0.2 = 402108.1
        #   same-day deposit (#2224): 1040 + 300000 - 0 + 0 - 0 = 301040
        #   margin in use: 141 + 0 - 0 + 0 - 4.756 = 136.244
        # So Net - Collateral is the cash after the margin in use, with the
        # day's deposits and withdrawals counted. CollateralValue alone left a
        # same-day deposit out (#2224, #2424: 74.58 where the app showed over
        # 10,000) and never dropped with margin.
        collateral = float(margin_data.get("Collateral", 0))
        cash = float(margin_data.get("Net", 0)) - collateral

        processed_margin_data = {
            "availablecash": f"{cash:.2f}",
            "collateral": f"{collateral:.2f}",
            "m2munrealized": f"{float(margin_data.get('UnrealizedMtomPrsnt', 0)):.2f}",
            "m2mrealized": f"{float(margin_data.get('RealizedMtomPrsnt', 0)):.2f}",
            "utiliseddebits": f"{float(margin_data.get('MarginUsed', 0)):.2f}",
        }

        logger.info(f"Successfully fetched margin data: {processed_margin_data}")
        return processed_margin_data

    except KeyError as e:
        logger.error(f"Missing expected field in margin data: {e}")
        return {}
    except httpx.HTTPError as e:
        logger.error(f"HTTP request failed while fetching margin data: {e}")
        return {}
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse margin data JSON: {e}")
        return {}
    except Exception as e:
        logger.error(f"Error fetching margin data: {e}")
        return {}
