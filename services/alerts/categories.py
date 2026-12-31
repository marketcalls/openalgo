"""The groups of events a trader can route to each alert channel.

The /alerts page shows one row per group and one column per channel. A group
is the smallest thing a trader decides about: "tell me on Slack when a GTT
fires" is a sensible choice, "tell me about gtt.modified but not gtt.placed"
is not one anybody makes.

Two groups are not about an order. Needs you is something that waits on the
trader, such as a bot's order waiting for approval, a question it asked, a
routine that failed, or an engine a safety test switched off. OpenAlgo updates
is a newer OpenAlgo release, once per version. A routine's results are not a
group: each routine picks the channels they also go to.

Two alerts are not groups at all. WhatsApp logging OpenAlgo's linked device out
(``ALERTS_STOPPED``) goes to every channel that is switched on, whatever groups
it has, as nobody would choose not to hear that their alerts stopped. A stop of
the scalping terminal that fired and did not close its position (``STOP_EXIT``)
goes to every channel that receives any group about orders or Needs you.

Only events that report something that happened are here. Failures and
validation errors (``order.failed``, ``analyzer.error`` and the like) have
never been sent to Telegram or WhatsApp, because a script retrying a bad order
turns every chat into a stream of rejections. They stay off every channel.
"""

from __future__ import annotations

from dataclasses import dataclass

from events.agent_events import NEEDS_YOU_TOPIC
from events.channel_events import WHATSAPP_LOGGED_OUT_TOPIC
from events.scalping_events import STOP_EXIT_TOPIC
from events.update_events import RELEASE_TOPIC

NEEDS_YOU = "needs_you"
OPENALGO_UPDATES = "openalgo_updates"
ALERTS_STOPPED = "alerts_stopped"
STOP_EXIT = "stop_exit"
#: The group before Needs you, which also carried every result; a stored one reads as Needs you.
LEGACY_BOT_REPORTS = "bot_reports"


@dataclass(frozen=True)
class AlertCategory:
    """One group of events, as the /alerts page shows it.

    Attributes:
        id: Stable identifier stored with each channel's settings.
        label: What the trader reads.
        description: One sentence on what the group covers.
        topics: The event-bus topics that belong to the group.
    """

    id: str
    label: str
    description: str
    topics: tuple[str, ...]


CATEGORIES: tuple[AlertCategory, ...] = (
    AlertCategory(
        id="orders_placed",
        label="Orders placed",
        description="New orders, and smart orders that found nothing to change.",
        topics=("order.placed", "order.no_action"),
    ),
    AlertCategory(
        id="orders_modified",
        label="Orders modified",
        description="A change to the price or quantity of an open order.",
        topics=("order.modified",),
    ),
    AlertCategory(
        id="orders_cancelled",
        label="Orders cancelled",
        description="One order cancelled, or every open order cancelled at once.",
        topics=("order.cancelled", "orders.all_cancelled"),
    ),
    AlertCategory(
        id="positions_closed",
        label="Positions closed",
        description="One position or every open position squared off.",
        topics=("position.closed",),
    ),
    AlertCategory(
        id="batch_orders",
        label="Basket, split and options orders",
        description="Orders sent together, with how many went through.",
        topics=(
            "basket.completed",
            "split.completed",
            "options.completed",
            "multiorder.completed",
        ),
    ),
    AlertCategory(
        id="gtt_orders",
        label="GTT orders",
        description="GTT orders placed, modified, cancelled, triggered or expired.",
        topics=("gtt.placed", "gtt.modified", "gtt.cancelled", "gtt.triggered", "gtt.expired"),
    ),
    AlertCategory(
        id=NEEDS_YOU,
        label="Needs you",
        description="A bot's order or change waiting on your approval, a question it asked, "
        "a routine that could not run, and an engine switched off.",
        topics=(NEEDS_YOU_TOPIC,),
    ),
    AlertCategory(
        id=OPENALGO_UPDATES,
        label="OpenAlgo updates",
        description="A newer OpenAlgo release, once per version, with how to update this install.",
        topics=(RELEASE_TOPIC,),
    ),
)

#: Every group id, in the order the page shows them.
CATEGORY_IDS: tuple[str, ...] = tuple(category.id for category in CATEGORIES)

#: Alerts every channel that is on receives, whatever its groups: not on the /alerts page.
ALWAYS_SENT: frozenset[str] = frozenset({ALERTS_STOPPED})

#: Alerts a channel receives with any one of these groups: not on the /alerts page either.
SENT_WITH: dict[str, frozenset[str]] = {
    STOP_EXIT: frozenset(CATEGORY_IDS) - {OPENALGO_UPDATES},
}

#: Which group a topic belongs to, ALERTS_STOPPED or STOP_EXIT. A topic missing
#: here raises no alert.
CATEGORY_BY_TOPIC: dict[str, str] = {
    **{topic: category.id for category in CATEGORIES for topic in category.topics},
    WHATSAPP_LOGGED_OUT_TOPIC: ALERTS_STOPPED,
    STOP_EXIT_TOPIC: STOP_EXIT,
}

#: The topics that raise an alert, for the subscriber to register.
ALERT_TOPICS: tuple[str, ...] = tuple(CATEGORY_BY_TOPIC)
