"""Events the agent raises for the trader's alert channels."""

from dataclasses import dataclass

from utils.event_bus import Event

#: The topic a bot report is published on.
BOT_REPORT_TOPIC = "agent.report"


@dataclass
class BotReportEvent(Event):
    """What a bot did with nobody watching: the news its inbox line carries.

    Published once for each line the inbox keeps, so the alert channels the
    trader routed "Bot reports" to carry the same news as the inbox.

    Attributes:
        username: The trader the report is for.
        bot: The bot's name.
        kind: ``result``, ``approval`` (waits on the trader) or ``failed``
            (could not start).
        origin: ``check_back``, ``routine``, ``watch``, or ``engine`` for an
            engine's safety Test after an update.
        subject: What the turn was asked, without its marker.
        text: What the bot found, as plain text laid out for a phone (a table
            as lines, not pipes, and cut between rows), or why the turn could
            not start.
    """

    topic: str = BOT_REPORT_TOPIC
    username: str = ""
    bot: str = ""
    kind: str = ""
    origin: str = ""
    subject: str = ""
    text: str = ""
