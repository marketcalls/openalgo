# CoinDCX API hosts and request signing.
#
# Every authenticated call is HMAC-SHA256 over the exact JSON body that is
# sent: the signature goes in X-AUTH-SIGNATURE, the key in X-AUTH-APIKEY, and
# the body carries a millisecond `timestamp` (docs: "Authentication").
import hashlib
import hmac
import json
import time

from utils.config import get_broker_api_secret

BASE_URL = "https://api.coindcx.com"
PUBLIC_URL = "https://public.coindcx.com"


class CoinDCXConfigError(Exception):
    """A required CoinDCX setting is missing."""


def get_url(endpoint: str) -> str:
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint
    return BASE_URL + endpoint


def get_public_url(endpoint: str) -> str:
    if not endpoint.startswith("/"):
        endpoint = "/" + endpoint
    return PUBLIC_URL + endpoint


def get_api_secret() -> str:
    """The API secret, or CoinDCXConfigError naming the missing setting."""
    secret = (get_broker_api_secret() or "").strip()
    if not secret:
        raise CoinDCXConfigError("BROKER_API_SECRET is not set")
    return secret


def build_signed_request(body: dict, api_key: str, api_secret: str) -> tuple[str, dict]:
    """Return (json_body, headers) for one authenticated request.

    The body string is signed byte for byte, so the caller must send exactly
    this string (``content=json_body``), never re-serialise the dict.
    """
    payload = dict(body or {})
    payload["timestamp"] = int(round(time.time() * 1000))
    json_body = json.dumps(payload, separators=(",", ":"))
    signature = hmac.new(
        api_secret.encode("utf-8"), json_body.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-AUTH-APIKEY": api_key,
        "X-AUTH-SIGNATURE": signature,
    }
    return json_body, headers
