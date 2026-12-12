"""Login: exchange the ``apisession`` ICICI Direct returns for the stored session token."""

import base64
import binascii
import os
from typing import Any

from broker.icicidirect.api.baseurl import API_V1, unsigned_request
from broker.icicidirect.api.errors import (
    KEYS_MISSING,
    SESSION_NOT_STARTED,
    SESSION_UNREADABLE,
    BreezeError,
)
from utils.logging import get_logger

logger = get_logger(__name__)


def _session_token(reply: dict[str, Any]) -> str | None:
    """Return the session token when it decodes to ``user_id:session_key``.

    The token is what every later request sends as ``X-SessionToken``. A reply
    that does not decode to that pair is refused rather than stored.
    """
    success = reply.get("Success")
    if not isinstance(success, dict):
        return None
    token = success.get("session_token")
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        decoded = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    user_id, separator, session_key = decoded.partition(":")
    if not separator or not user_id or not session_key:
        return None
    return token.strip()


def customer_details(api_session: str, app_key: str) -> dict[str, Any]:
    """Exchange the login ``apisession`` for the session token. Not signed, as the SDK sends it."""
    headers = {"Content-Type": "application/json"}
    body = {"SessionToken": api_session, "AppKey": app_key}
    return unsigned_request("GET", API_V1 + "customerdetails", headers, body=body)


def authenticate_broker(code: str | None) -> tuple[str | None, str | None]:
    """Complete the ICICI Direct login.

    Args:
        code: The ``apisession`` query value ICICI Direct returned to the callback.

    Returns:
        ``(session_token, None)`` on success, or ``(None, sentence)`` with a message
        for the trader. The token is never logged.
    """
    api_session = (code or "").strip()
    if not api_session:
        return None, SESSION_NOT_STARTED
    app_key = (os.getenv("BROKER_API_KEY") or "").strip()
    if not app_key:
        return None, KEYS_MISSING
    try:
        reply = customer_details(api_session, app_key)
    except BreezeError as exc:
        return None, str(exc)
    token = _session_token(reply)
    if token is None:
        logger.error("ICICI Direct login reply did not carry a usable session token")
        return None, SESSION_UNREADABLE
    logger.info("ICICI Direct login completed")
    return token, None
