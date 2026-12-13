"""Tell the trader that WhatsApp logged OpenAlgo's linked device out.

The /whatsapp page, the send API and Flow say so to whoever looks; an
unattended server has to say it unasked. Once per logout: an item in the agent
Inbox, and an alert on every other channel that is switched on. The open Inbox
item is the record that this logout was told, so a restart that meets the same
logout again tells nobody twice; pairing the device again, or unlinking it,
settles it. An item opened before the logged-out device was paired belongs to
an earlier logout whose settle was lost, so it is settled then and holds
nothing back.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError

from events.channel_events import WhatsAppLoggedOutEvent
from utils.config import build_external_url
from utils.db_sessions import session_cleanup
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)

CHANNEL = "whatsapp"
PAGE = "/whatsapp"
SUBJECT = "WhatsApp logged OpenAlgo out"
TEXT = (
    "WhatsApp logged out the linked device OpenAlgo sends from, so no alert or bot "
    "chat reaches WhatsApp until you pair the device again on the WhatsApp page."
)
PAIRED_AGAIN = "You paired WhatsApp again."
UNLINKED = "You unlinked WhatsApp."


def tell_trader(owner_username: str | None, paired_at: datetime | None) -> bool:
    """Tell the trader about this logout, unless it was told already. Never raises.

    Args:
        owner_username: Who paired the device; the admin is told when None.
        paired_at: When the logged-out device was paired, naive UTC; None when
            not known.

    Returns:
        Whether the alert was published. An Inbox that could not store the
        item does not hold it back: told twice is better than not at all.
    """
    try:
        from services.agent import inbox

        username = owner_username or _admin_username()
        if not username:
            logger.warning(
                "WhatsApp logged OpenAlgo out, and no OpenAlgo account was found to tell"
            )
            return False
        if paired_at is not None:
            _settle(PAIRED_AGAIN, before=paired_at)
        if inbox.channel_stopped(username, CHANNEL, SUBJECT, TEXT, PAGE, since=paired_at) is False:
            return False
        bus.publish(WhatsAppLoggedOutEvent(username=username, link=build_external_url(PAGE)))
        return True
    except Exception:
        logger.exception("Could not tell the trader that WhatsApp logged OpenAlgo out")
        return False


def paired_again() -> None:
    """Settle the logout's Inbox item: the next logout is told again. Never raises."""
    _settle(PAIRED_AGAIN)


def unlinked() -> None:
    """Settle the logout's Inbox item of a device the trader unlinked. Never raises."""
    _settle(UNLINKED)


def _settle(outcome: str, before: datetime | None = None) -> None:
    try:
        from services.agent import inbox

        inbox.channel_back(CHANNEL, outcome, before=before)
    except Exception:
        logger.exception("Could not settle the WhatsApp logout in the Inbox")


def _admin_username() -> str | None:
    from database.user_db import find_user_by_username

    try:
        with session_cleanup():
            user = find_user_by_username()
            return user.username if user is not None else None
    except SQLAlchemyError:
        logger.exception("Could not read the admin account to tell of a WhatsApp logout")
        return None
