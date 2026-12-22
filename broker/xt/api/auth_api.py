import os
from typing import Any

from broker.xt.api.baseurl import get_url, sign_request
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def _has_balance_data(data: Any) -> bool:
    """True when the XT balance reply carries account data."""
    if not isinstance(data, dict):
        return False
    if data.get("rc") != 0:
        return False
    result = data.get("result")
    if isinstance(result, dict):
        return "totalBtcAmount" in result or "assets" in result
    return isinstance(result, list)


def authenticate_broker(code: str | None = None) -> tuple[str | None, str | None]:
    """
    Validate XT.com API key and secret.

    XT.com uses key+secret signing (no OAuth/session token). This confirms the
    credentials with a signed GET /v4/balances and returns the API key as the
    stored auth token (the secret is read from configuration on each call).

    Returns:
        (api_key, None) on success, (None, error_message) on failure.
    """
    try:
        api_key = (os.getenv("BROKER_API_KEY") or "").strip()
        api_secret = (os.getenv("BROKER_API_SECRET") or "").strip()
        if not api_key:
            return None, "BROKER_API_KEY is not set"
        if not api_secret:
            return None, "BROKER_API_SECRET is not set"

        path = "/v4/balances"
        headers = sign_request(path, "GET", api_key, api_secret)
        headers["Accept"] = "application/json"
        response = get_httpx_client().get(get_url(path), headers=headers, timeout=30.0)

        if response.status_code == 200:
            data = response.json()
            if _has_balance_data(data):
                logger.info("XT.com authentication successful")
                return api_key, None
            msg = f"XT.com returned an unexpected account reply (rc={data.get('rc')}, mc={data.get('mc')})"
            logger.error(msg)
            return None, msg

        if response.status_code in (400, 401, 403):
            msg = (
                "XT.com rejected the API key or signature. Check the API key and secret "
                "in Broker Configuration and any IP binding on the key."
            )
            logger.error(f"{msg} (HTTP {response.status_code})")
            return None, msg

        msg = f"Unexpected HTTP {response.status_code} from XT.com during login"
        logger.error(msg)
        return None, msg

    except Exception as e:
        logger.exception("XT.com authentication error")
        return None, f"XT.com authentication error: {e}"
