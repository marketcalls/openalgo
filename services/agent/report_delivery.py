"""A routine's results, also sent to the channels it chose: its "Also send to".

Each routine picks none, or any of Telegram, WhatsApp, Slack and Discord that
are set up (``options.send_to``). When a run reports something, the report is
sent to each of them on a worker of its own, and each send is waited on so the
run can say whether it arrived: ``delivered``, or the reason it did not. A send
that fails is the routine's delivery error until a later send goes through
(``agent_db.record_sent``). It is never a run failure and never counts toward
the failure streak: the bot did its job.

A channel switched off on the Alerts page, or no longer set up, is a delivery
failure saying so. Telegram goes to the Telegram account linked to the trader
with alerts on, WhatsApp to the paired number of the trader who paired it,
Slack and Discord to their saved webhook.

SECURITY: every text passes :func:`services.agent.outbound.redacted` first.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from database import agent_db
from services.agent import chat_markdown, events
from services.agent.outbound import redacted
from utils.logging import get_logger
from utils.shared_executors import get_executor

logger = get_logger(__name__)

CHANNELS = ("telegram", "whatsapp", "slack", "discord")
DELIVERED = "delivered"
POOL = "agent-report-delivery"
WORKERS = 2
#: Each app's longest message, under its own limit, so the closing line fits.
LIMITS = {"telegram": 3800, "whatsapp": 3400, "slack": 3800, "discord": 1800}
REST_IN_OPENALGO = "The rest is in the chat in OpenAlgo."
NOT_SET_UP = (
    "{label} is not set up. Set it up on its page in OpenAlgo, or remove it from this routine."
)
SWITCHED_OFF = "{label} alerts are turned off on the Alerts page."
NO_TELEGRAM_ACCOUNT = (
    "No Telegram account with alerts on is linked to you. Send /link to the bot from Telegram."
)
NOT_YOUR_WHATSAPP = "The WhatsApp device was paired by someone else, so nothing was sent."
NOT_ACCEPTED = "{label} did not accept the message. Check it on its page in OpenAlgo."
BROKE = "The send broke inside OpenAlgo; its log says why."


class SendToRefused(ValueError):
    """A ``send_to`` that names an unknown channel, or one that is not set up. For the trader."""


def _channel(name: str) -> Any:
    from services.alerts.registry import get_channel

    return get_channel(name)


def set_up(name: str) -> bool:
    """Whether a channel is set up enough to send at all."""
    channel = _channel(name)
    if channel is None:
        return False
    try:
        return bool(channel.status().configured)
    except Exception:
        logger.exception("Could not read whether %s is set up", name)
        return False


def channels_set_up() -> list[str]:
    """The channels a routine may send to now, in the Alerts page's order."""
    return [name for name in CHANNELS if set_up(name)]


def checked(raw: Any, stored: Sequence[str] = ()) -> list[str]:
    """``raw`` as a routine's ``send_to``: known channels, each once, in a fixed order.

    A channel the routine already sends to may stay when it stops being set up,
    so editing another field of the routine is not refused; its sends then fail
    with the reason.

    Raises:
        SendToRefused: Not a list of channel names, or a new one that is not set up.
    """
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(name, str) for name in raw):
        raise SendToRefused("send_to must be a list of channel names.")
    unknown = sorted({name for name in raw if name not in CHANNELS})
    if unknown:
        raise SendToRefused(
            f"Unknown channel: {', '.join(unknown)}. Choose from {', '.join(CHANNELS)}."
        )
    chosen = [name for name in CHANNELS if name in raw]
    missing = [name for name in chosen if name not in stored and not set_up(name)]
    if missing:
        labels = ", ".join(_label(name) for name in missing)
        raise SendToRefused(f"{labels} is not set up. Set it up first, then choose it here.")
    return chosen


def _label(name: str) -> str:
    channel = _channel(name)
    return channel.label if channel is not None else name


def message(heading: str, text: str, limit: int) -> str:
    """A report as one message for a phone: its heading, then the text, cut between lines."""
    room = limit - len(heading) - 2
    whole = chat_markdown.messages(text, room, chat_markdown.PLAIN) or [""]
    if len(whole) == 1:
        return f"{heading}\n\n{whole[0]}".strip()
    (first, *_rest) = chat_markdown.messages(
        text, room - len(REST_IN_OPENALGO) - 2, chat_markdown.PLAIN
    )
    return f"{heading}\n\n{first}\n\n{REST_IN_OPENALGO}"


def send_one(name: str, user_id: str, text: str) -> str:
    """Send ``text`` to one channel now and wait: :data:`DELIVERED` or why it was not."""
    channel = _channel(name)
    if channel is None:
        return f"Unknown channel {name}."
    label = channel.label
    try:
        from services.alerts.settings import settings_for

        if not channel.status().configured:
            return NOT_SET_UP.format(label=label)
        if not settings_for(channel).enabled:
            return SWITCHED_OFF.format(label=label)
        if name == "telegram":
            return _telegram(user_id, text, label)
        if name == "whatsapp":
            return _whatsapp(user_id, text, label)
        result = channel.send_text(text, wait=True)
        return DELIVERED if result.delivered else result.message
    except Exception:
        logger.exception("Could not send a routine's report to %s", label)
        return BROKE


def _telegram(user_id: str, text: str, label: str) -> str:
    from database.telegram_db import get_telegram_user_by_username
    from services.telegram_alert_service import telegram_alert_service

    linked = get_telegram_user_by_username(user_id)
    if not linked or not linked.get("notifications_enabled"):
        return NO_TELEGRAM_ACCOUNT
    if telegram_alert_service.send_alert_sync(linked["telegram_id"], text):
        return DELIVERED
    return NOT_ACCEPTED.format(label=label)


def _whatsapp(user_id: str, text: str, label: str) -> str:
    from database.whatsapp_db import get_bot_config
    from services.whatsapp_alert_service import whatsapp_alert_service

    if (get_bot_config() or {}).get("owner_username") != user_id:
        return NOT_YOUR_WHATSAPP
    if whatsapp_alert_service.send_alert_sync("", text):
        return DELIVERED
    return NOT_ACCEPTED.format(label=label)


def send_all(
    run_id: int, routine_id: int, user_id: str, channels: Iterable[str], heading: str, text: str
) -> dict[str, str]:
    """Send a report to each channel, keep how each went, and tell the page; the outcomes."""
    outcomes = {
        name: send_one(name, user_id, redacted(message(heading, text, LIMITS.get(name, 1800))))
        for name in channels
    }
    if outcomes:
        agent_db.record_sent(run_id, routine_id, outcomes)
        events.routines_changed()
    return outcomes


def deliver(run_id: int, routine: Mapping[str, Any], user_id: str, heading: str, text: str) -> bool:
    """Send a run's report to its routine's channels on a worker; False when it sends to none."""
    channels = [name for name in (routine.get("options") or {}).get("send_to") or () if name]
    if not channels:
        return False

    def work() -> None:
        from utils.db_sessions import session_cleanup

        with session_cleanup():
            send_all(run_id, int(routine["id"]), user_id, channels, heading, text)

    try:
        get_executor(POOL, WORKERS).submit(work)
    except RuntimeError:
        logger.warning("OpenAlgo is stopping, so run %s's report was not sent", run_id)
        agent_db.record_sent(
            run_id, int(routine["id"]), dict.fromkeys(channels, "OpenAlgo was stopping.")
        )
        return False
    return True
