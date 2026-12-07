"""Telegram as a chat app the trader talks to their bots from.

The OpenAlgo Telegram bot hands each command here from its own thread. Each
function answers with the words to send back, and never raises.
"""

from __future__ import annotations

from database.agent_db import ChannelAccount
from services.agent import channels
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = "telegram"

PRIVATE_ONLY = "Pair in a private chat with this bot, not in a group."
HOW = (
    "Send /pair and the code from OpenAlgo (Agent, Settings, Chat apps), "
    "such as /pair ABCD-EFGH-JKMN."
)
PAIRED = (
    "Paired with OpenAlgo as {user}. Messages you send here go to your bots. "
    "/unpair ends the pairing."
)
UNPAIRED = "Unpaired. This account no longer reaches your bots."
NOT_PAIRED = "This account is not paired."
NOT_UNPAIRED = "OpenAlgo could not unpair this account. Try again in a moment."


def label_of(username: str | None, full_name: str | None, user_id: int) -> str:
    """How the settings page names a Telegram account."""
    if username:
        return f"@{username}"
    return full_name or str(user_id)


def pair_reply(external_id: str, chat_id: str, chat_type: str, label: str, typed: str) -> str:
    """Pair the account that sent ``/pair <code>``, from a private chat only."""
    if chat_type != "private":
        return PRIVATE_ONLY
    if not typed.strip():
        return HOW
    try:
        with session_cleanup():
            result = channels.pair(ChannelAccount(KIND, external_id, chat_id, label), typed)
    except Exception:
        logger.exception("Could not pair a Telegram account")
        return channels.NOT_STORED
    if result.user_id is None:
        return result.refusal or channels.WRONG
    return PAIRED.format(user=result.user_id)


def unpair_reply(external_id: str) -> str:
    """Unpair the account that sent ``/unpair``."""
    try:
        with session_cleanup():
            user_id = channels.unpair_account(KIND, external_id)
    except Exception:
        logger.exception("Could not unpair a Telegram account")
        return NOT_UNPAIRED
    return UNPAIRED if user_id is not None else NOT_PAIRED
