"""Events the agent raises for the trader's alert channels."""

from dataclasses import dataclass, field

from utils.event_bus import Event

#: The topic a needs-you ping is published on.
NEEDS_YOU_TOPIC = "agent.needs_you"


@dataclass
class NeedsYouEvent(Event):
    """Something waits on the trader: the item the Inbox opened, as a phone ping.

    Published once when an item opens, for the alert channels the trader ticked
    "Needs you" for. A routine's results are not pinged: they go to the
    channels the routine chose ("Also send to").

    Attributes:
        username: The trader the item is for.
        bot: The bot's name, or what raised the item when no bot did.
        kind: ``approval``, ``question``, ``sign_in``, ``failed`` or ``engine``.
        origin: ``check_back``, ``routine``, ``watch``, ``engine``, or empty for
            a chat the trader asked in.
        subject: What it is about, on one line.
        text: What it asks or says, already redacted for leaving OpenAlgo.
        skip: Channels that already carry it in a routine's report.
    """

    topic: str = NEEDS_YOU_TOPIC
    username: str = ""
    bot: str = ""
    kind: str = ""
    origin: str = ""
    subject: str = ""
    text: str = ""
    skip: tuple[str, ...] = field(default=())
