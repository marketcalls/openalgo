"""Refusals and failures of the ICICI Direct plugin, with the sentences a trader reads.

Every message names the cause and the next step. None carries a status code,
an endpoint, a header name or a key.
"""

import re

from utils.logging import get_logger

logger = get_logger(__name__)

SESSION_ENDED = (
    "Your ICICI Direct session has ended. Log in to ICICI Direct again from Select Broker."
)
SESSION_NOT_STARTED = (
    "ICICI Direct did not return a login session. Start the login again from Select Broker."
)
SESSION_UNREADABLE = (
    "ICICI Direct returned a session this server could not use. Log in to ICICI Direct again."
)
KEYS_MISSING = (
    "ICICI Direct keys are not saved. Add the AppKey and secret key in Broker Configuration."
)
KEYS_REJECTED = (
    "ICICI Direct did not accept these API keys. "
    "Check the AppKey and secret key in Broker Configuration."
)
STATIC_IP_REFUSED = (
    "ICICI Direct accepts orders only from the static IP registered with it. "
    "Register this server's IP in your ICICI Direct account, or wait for the weekly "
    "change window, then try again."
)
CLOCK_SKEW = (
    "This server's clock is more than a minute away from the internet time. "
    "Sync the clock, then try again."
)
RATE_LIMITED = "ICICI Direct limits API calls per minute. Try again shortly."
DAILY_LIMIT = (
    "ICICI Direct's daily API call limit for this app is used up. Requests resume tomorrow."
)
NO_DEPTH = (
    "ICICI Direct's Breeze API gives only the best bid and offer, not a market depth "
    "ladder. Use Quotes for the best bid and offer."
)
UNREACHABLE = "Could not reach ICICI Direct. Check this server's internet connection and try again."
BAD_REPLY = "ICICI Direct sent a reply this server could not read. Try again shortly."
NOT_COMPLETED = "ICICI Direct did not complete this request. Try again shortly."
ORDER_NUMBER_MISSING = (
    "ICICI Direct accepted the request but did not return an order number. "
    "Check the order book in ICICI Direct before you try again."
)
ORDER_NOT_TODAY = (
    "This order is not in today's ICICI Direct order book, so it cannot be cancelled here. "
    "Check the order in ICICI Direct."
)

_IP_WORD = re.compile(r"\bip\b", re.IGNORECASE)


class BreezeError(Exception):
    """A refusal or failure. ``str(exc)`` is the sentence shown to the trader."""


def message_for_broker_error(error: str | None) -> str:
    """Turn ICICI Direct's error text into the trader sentence for it.

    The three texts the SDK maps (invalid session, unknown AppKey, expired
    session) get fixed sentences. Other texts are the broker's own plain
    English and are shown after a short lead-in, so the trader sees the reason.
    """
    text = (error or "").strip()
    lowered = text.lower()
    if text in ("Invalid session.", "Resource not available."):
        return SESSION_ENDED
    if text == "Public Key does not exist.":
        return KEYS_REJECTED
    if "static ip" in lowered or "not registered" in lowered or _IP_WORD.search(text):
        return STATIC_IP_REFUSED
    if "timestamp" in lowered or "time stamp" in lowered:
        return CLOCK_SKEW
    if "too many" in lowered or "rate limit" in lowered:
        return RATE_LIMITED
    if text:
        return f"ICICI Direct did not complete this request: {text}"
    return NOT_COMPLETED
