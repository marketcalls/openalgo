from broker.coindcx.api.baseurl import (
    CoinDCXConfigError,
    build_signed_request,
    get_api_secret,
    get_url,
)
from broker.coindcx.api.rate_limiter import consume
from utils.config import get_broker_api_key
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def _has_account_id(data, depth=0):
    """True when the reply carries a coindcx_id.

    The docs show a one-item list; the live API has answered with a single
    object, so both are read, and one level of nesting (e.g. a "data" key).
    """
    if isinstance(data, list):
        return bool(data) and _has_account_id(data[0], depth)
    if isinstance(data, dict):
        if data.get("coindcx_id"):
            return True
        if depth < 2:
            return any(
                isinstance(v, (dict, list)) and _has_account_id(v, depth + 1) for v in data.values()
            )
    return False


def authenticate_broker(code=None):
    """
    Validate the CoinDCX API key and secret.

    CoinDCX has no OAuth or session token: the key and secret saved in
    Broker Configuration sign every request. This confirms they work with a
    signed POST /exchange/v1/users/info, then returns the API key as the
    stored auth token (the secret is read from configuration on each call).

    Returns:
        (api_key, None) on success, (None, error_message) on failure.
    """
    try:
        api_key = (get_broker_api_key() or "").strip()
        if not api_key:
            raise CoinDCXConfigError("BROKER_API_KEY is not set")
        api_secret = get_api_secret()

        consume("private")
        body, headers = build_signed_request({}, api_key, api_secret)
        response = get_httpx_client().post(
            get_url("/exchange/v1/users/info"), content=body, headers=headers, timeout=30.0
        )

        if response.status_code == 200:
            data = response.json()
            if _has_account_id(data):
                logger.info("CoinDCX authentication successful")
                return api_key, None
            # Account data is private: name the shape and keys, never the values.
            shape = type(data).__name__
            if isinstance(data, dict):
                shape += f" with keys {sorted(str(k) for k in data)[:12]}"
            msg = f"CoinDCX returned an unexpected account reply ({shape})"
            logger.error(msg)
            return None, msg

        if response.status_code in (400, 401, 403):
            msg = (
                "CoinDCX rejected the API key or signature. Check the API key and secret "
                "in Broker Configuration and any IP binding on the key."
            )
            logger.error(f"{msg} (HTTP {response.status_code})")
            return None, msg

        msg = f"Unexpected HTTP {response.status_code} from CoinDCX during login"
        logger.error(msg)
        return None, msg

    except CoinDCXConfigError as e:
        logger.error(str(e))
        return None, str(e)
    except Exception as e:
        logger.exception("CoinDCX authentication error")
        return None, f"CoinDCX authentication error: {e}"
