import os

from broker.rmoney.baseurl import HOSTLOOKUP_URL, INTERACTIVE_URL, MARKET_DATA_URL
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def get_host_lookup():
    """Call HostLookup API to get UniqueKey and ConnectionString."""
    try:
        client = get_httpx_client()
        payload = {
            "AccessPassword": "2021HostLookUpAccess",
            "version": "interactive_1.0.1",
        }
        headers = {"Content-Type": "application/json"}
        response = client.post(HOSTLOOKUP_URL, json=payload, headers=headers)

        if response.status_code == 200:
            result = response.json()
            if result.get("type") == "success":
                unique_key = result["result"]["UniqueKey"]
                connection_string = result["result"].get("connectionString")
                return unique_key, connection_string, None
            else:
                desc = result.get("description", "Unknown error")
                return None, None, f"HostLookup failed: {desc}"
        else:
            return None, None, f"HostLookup error: HTTP {response.status_code}"
    except Exception as e:
        return None, None, f"HostLookup exception: {str(e)}"


def session_account(auth_token):
    """The account an interactive session token belongs to, as RMoney reports it.

    The third-party login posts the session back from RMoney's site, and a
    ``userID`` beside the token in that post is only a label. The token is
    asked for its own profile (XTS ``/user/profile``, authorised by the token
    itself), which both checks the token with RMoney and names its account.

    Returns:
        str | None: The account id, or None when RMoney refused the token or
        did not name the account.
    """
    try:
        response = get_httpx_client().get(
            f"{INTERACTIVE_URL}/user/profile",
            headers={"authorization": auth_token, "Content-Type": "application/json"},
        )
        data = response.json() if response.status_code == 200 else {}
    except Exception:
        logger.exception("Could not read the account of an RMoney session token")
        return None
    if not isinstance(data, dict) or data.get("type") != "success":
        return None
    result = data.get("result")
    if not isinstance(result, dict):
        return None
    for key in ("ClientId", "ClientID", "clientId", "clientID"):
        value = str(result.get(key) or "").strip()
        if value:
            return value
    return None


def authenticate_broker(request_token=None):
    """Sign in to RMoney XTS with the Interactive API key and secret.

    RMoney no longer uses the third-party (OAuth) sign-in: the user saves the
    Interactive app key and secret and OpenAlgo posts them to
    ``/interactive/user/session`` itself. ``request_token`` is unused and kept
    so the plugin system can still call this with one argument.

    Returns:
        tuple: (auth_token, feed_token, user_id, error_message). ``user_id`` is
        the account RMoney names in the session. The feed token is None when the
        Market Data keys are missing or refused (they are optional).
    """
    try:
        api_key = os.getenv("BROKER_API_KEY")
        api_secret = os.getenv("BROKER_API_SECRET")
        if not api_key or not api_secret:
            return None, None, None, "RMoney Interactive app key and secret are not configured"

        payload = {"appKey": api_key, "secretKey": api_secret, "source": "WebAPI"}
        response = get_httpx_client().post(
            f"{INTERACTIVE_URL}/user/session",
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            result = response.json()
        except ValueError:
            result = {}
        if response.status_code != 200 or not isinstance(result, dict) or result.get("type") != "success":
            description = result.get("description") if isinstance(result, dict) else None
            return None, None, None, f"API error: {description or 'RMoney login failed'}"

        session = result.get("result") or {}
        auth_token = session.get("token")
        if not auth_token:
            return None, None, None, "RMoney login succeeded but returned no token"
        user_id = session.get("userID")
        logger.info("RMoney auth token received")

        feed_token, feed_user_id, feed_error = get_feed_token()
        if feed_error:
            logger.warning(f"RMoney feed token error: {feed_error}")
            feed_token = None
        elif user_id and feed_user_id and str(user_id).strip().upper() != str(feed_user_id).strip().upper():
            return (
                None,
                None,
                None,
                "The Market Data keys belong to a different RMoney account than the "
                "Interactive keys. Check the keys under Broker Configuration.",
            )

        return auth_token, feed_token, user_id, None

    except Exception as e:
        return None, None, None, f"Error during authentication: {str(e)}"


def get_feed_token():
    try:
        BROKER_API_KEY_MARKET = os.getenv("BROKER_API_KEY_MARKET")
        BROKER_API_SECRET_MARKET = os.getenv("BROKER_API_SECRET_MARKET")

        feed_payload = {
            "secretKey": BROKER_API_SECRET_MARKET,
            "appKey": BROKER_API_KEY_MARKET,
            "source": "WebAPI",
        }

        feed_headers = {"Content-Type": "application/json"}

        feed_url = f"{MARKET_DATA_URL}/auth/login"
        client = get_httpx_client()
        feed_response = client.post(feed_url, json=feed_payload, headers=feed_headers)

        feed_token = None
        user_id = None
        if feed_response.status_code == 200:
            feed_result = feed_response.json()
            if feed_result.get("type") == "success":
                feed_token = feed_result["result"].get("token")
                user_id = feed_result["result"].get("userID")
                logger.info("Feed token received")
            else:
                return None, None, "Feed token request failed. Please check the response."
        else:
            feed_error_detail = feed_response.json()
            feed_error_message = feed_error_detail.get(
                "description", "Feed token request failed. Please try again."
            )
            return None, None, f"API Error (Feed): {feed_error_message}"

        return feed_token, user_id, None
    except Exception as e:
        return None, None, f"An exception occurred: {str(e)}"
