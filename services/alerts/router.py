"""Turning order events and OpenAlgo's own notices into alerts, and alerts into deliveries.

Both steps are run by ``subscribers/alert_subscriber.py`` on the event bus:

1. ``alert_for`` reads an order event, a needs-you ping, a stop that did not
   close its position, a newer OpenAlgo release or a WhatsApp logout and, if it
   raises an alert, returns the ``AlertRaisedEvent`` to publish.
2. ``receivers`` names the channels that group is routed to, switched on, and
   ``recipients`` leaves out those the alert skips, so the alert is published
   only when somebody wants it and handed only to those channels.
"""

from __future__ import annotations

from collections.abc import Iterable

from events.agent_events import NeedsYouEvent
from events.alert_events import AlertRaisedEvent
from events.base import OrderEvent
from events.channel_events import WhatsAppLoggedOutEvent
from events.scalping_events import StopExitEvent
from events.update_events import ReleaseAvailableEvent
from services.alerts.categories import CATEGORY_BY_TOPIC
from services.alerts.channels.base import AlertChannel
from services.alerts.formatting import (
    BOT_REPORT,
    NOTICE_TYPES,
    RELEASE_NOTICE,
    STOP_EXIT_NOTICE,
    WHATSAPP_LOGGED_OUT,
)
from services.alerts.settings import settings_for
from utils.event_bus import Event


def alert_for(event: Event) -> AlertRaisedEvent | None:
    """The alert an order event or one of OpenAlgo's own notices raises, or None for none."""
    category = CATEGORY_BY_TOPIC.get(event.topic)
    if category is None:
        return None
    if isinstance(event, NeedsYouEvent):
        return AlertRaisedEvent(
            api_type=BOT_REPORT,
            request_data={
                "bot": event.bot,
                "kind": event.kind,
                "origin": event.origin,
                "subject": event.subject,
                "text": event.text,
                "skip": list(event.skip),
            },
            category=category,
            source_topic=event.topic,
            username=event.username,
        )
    if isinstance(event, ReleaseAvailableEvent):
        return AlertRaisedEvent(
            api_type=RELEASE_NOTICE,
            request_data={
                "version": event.version,
                "current_version": event.current_version,
                "url": event.url,
                "highlights": list(event.highlights),
                "install": event.install,
                "steps": list(event.steps),
                "guide": event.guide,
            },
            category=category,
            source_topic=event.topic,
            username=event.username,
        )
    if isinstance(event, WhatsAppLoggedOutEvent):
        return AlertRaisedEvent(
            api_type=WHATSAPP_LOGGED_OUT,
            request_data={"link": event.link, "skip": ["whatsapp"]},
            category=category,
            source_topic=event.topic,
            username=event.username,
        )
    if isinstance(event, StopExitEvent):
        return AlertRaisedEvent(
            mode=event.mode,
            api_type=STOP_EXIT_NOTICE,
            request_data={
                "symbol": event.symbol,
                "exchange": event.exchange,
                "product": event.product,
                "mode": event.mode,
                "text": event.text,
                "needs_trader": event.needs_trader,
            },
            category=category,
            source_topic=event.topic,
            username=event.username,
        )
    if not isinstance(event, OrderEvent):
        return None
    return AlertRaisedEvent(
        mode=event.mode,
        api_type=event.api_type,
        request_data=event.request_data,
        response_data=event.response_data,
        api_key=event.api_key,
        category=category,
        source_topic=event.topic,
    )


def receivers(category: str, channels: Iterable[AlertChannel]) -> list[AlertChannel]:
    """The channels that are on and receive ``category``, in registry order.

    A channel may still decline an alert it is given, by its own rules: a
    stopped Telegram bot, an unpaired WhatsApp device.
    """
    return [channel for channel in channels if settings_for(channel).receives(category)]


def recipients(alert: AlertRaisedEvent, channels: Iterable[AlertChannel]) -> list[AlertChannel]:
    """The channels ``alert`` goes to: those that receive its group, but those it skips.

    Only an alert OpenAlgo wrote itself may skip a channel: an order's
    ``request_data`` is what the API caller sent.
    """
    skip = set(alert.request_data.get("skip") or ()) if alert.api_type in NOTICE_TYPES else set()
    return [channel for channel in receivers(alert.category, channels) if channel.name not in skip]


def deliver(channel: AlertChannel, alert: AlertRaisedEvent) -> bool:
    """Hand ``alert`` to ``channel`` if the trader routed its group there.

    Returns:
        Whether the channel was given the alert.
    """
    if not receivers(alert.category, (channel,)):
        return False
    channel.deliver(alert)
    return True
