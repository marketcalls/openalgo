"""A routine's results, also sent to the channels it chose: its "Also send to".

Each routine picks none, or any of Telegram, WhatsApp, Slack and Discord that
are set up (``options.send_to``). When a run reports something, the report is
sent to each of them on that channel's own worker, with at most
:data:`QUEUE_LIMIT` waiting, so one stalled channel never holds up another; each
send is waited on so the run can say whether it arrived: ``delivered``, or the
reason it did not. A send that fails is the routine's delivery error until a
later send goes through (``agent_db.record_sent``). It is never a run failure
and never counts toward the failure streak: the bot did its job.

A check-back's or a watch's answer goes the same way to the channels it
chose (:func:`deliver_answer`), and the check-back keeps how each took it.

A report that asks the trader something says, in a chat app, that the next
message there answers it (``channel_approvals.hold_question``). A
channel the report did not reach is pinged as "Needs you" instead, as any
channel that did not carry the report is, and so is a chat app whose pairing
is switched off: it gets the report without the question's offer, and nothing
it sends answers the question.

A channel switched off on the Alerts page, or no longer set up, is a delivery
failure saying so, and so is a Telegram or WhatsApp bot the trader stopped:
stopping the bot stops what it sends. Telegram goes to the Telegram account linked to the trader
with alerts on, WhatsApp to the paired number of the trader who paired it.
Slack and Discord go where they reached the trader when chosen
(``options.send_places``): their direct message with the bot, when they had
paired one in Agent settings, Chat apps, which is then a chat app like the
other two; otherwise the saved webhook, which nothing answers. A report for
Slack or Discord is laid out in that app's own formatting, so a table of
figures reads as an aligned table where it fits a phone.

SECURITY: a webhook posts where others may read. A report chosen for the direct
message is refused, never sent to the webhook, when the pairing is gone or
cannot be read, and so is one with no place on record. Its question is not
pinged to that app's webhook either.

SECURITY: every text passes :func:`services.agent.outbound.redacted` whole,
before it is laid out and cut, so a secret split by the cut is still masked.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import channel_approvals, chat_markdown, events, inbox
from services.agent.outbound import redacted
from utils import real_threading
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger
from utils.shared_executors import get_executor

logger = get_logger(__name__)

CHANNELS = ("telegram", "whatsapp", "slack", "discord")
CHAT_APPS = ("telegram", "whatsapp", "slack", "discord")
#: The chat apps that are one only once the trader paired them; a webhook otherwise.
PAIRED_APPS = ("slack", "discord")
DELIVERED = "delivered"
POOL = "agent-report-delivery"
#: Reports one channel may have waiting before a new one is dropped.
QUEUE_LIMIT = 20
TELEGRAM_MAX_CHARS = 4096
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
BOT_STOPPED = "{label} bot is stopped, so nothing was sent. Start it on its page in OpenAlgo."
DISCONNECTED = (
    "{label} is disconnected, so nothing was sent. Connect it again in OpenAlgo: "
    "Agent settings, Chat apps."
)
DIRECT = "direct"
WEBHOOK = "webhook"
CHOOSE_AGAIN = (
    "Pair it again in Agent settings, Chat apps. To use its alert channel instead, turn "
    "{label} off in Also send to, save, then turn it on again."
)
NOT_PAIRED = (
    f"Your direct message with the {{label}} bot is not paired, so nothing was sent. {CHOOSE_AGAIN}"
)
NOT_CHOSEN = (
    "It is not on record whether this goes to your {label} direct message or to its alert "
    "channel, so nothing was sent. Turn {label} off in Also send to, save, then turn it on "
    "again."
)
PAIRING_UNREAD = (
    "OpenAlgo could not read whether your {label} direct message is paired, so nothing was sent."
)
PAIRING_UNREAD_NOW = (
    "OpenAlgo could not read whether your {label} direct message is paired. Try again in a moment."
)
NOT_ACCEPTED = "{label} did not accept the message. Check it on its page in OpenAlgo."
BROKE = "The send broke inside OpenAlgo; its log says why."
QUEUE_FULL = "Too many reports are waiting for {label}, so this one was not sent."
STOPPING = "OpenAlgo was stopping, so this was not sent."
ANSWER_HERE = (
    f"Your next message here in the next {int(channel_approvals.QUESTION_LIFE_SECONDS // 60)} "
    "minutes answers it, in the chat in OpenAlgo this report is in."
)
#: Characters that open an entity in Telegram's legacy Markdown.
_TELEGRAM_MARKS = re.compile(r"([_*`\[])")

_queued_lock = real_threading.Condition()
_queued: dict[str, int] = {}
#: Bumped when the store the queued work was meant for is gone, so that work is dropped.
_generation = [0]
_recording = KeyedLocks(name="agent-report-sent")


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


def ready_for(name: str, user_id: str) -> bool:
    """Whether the trader ``user_id`` may send to a channel: set up, or their
    paired Slack or Discord direct message."""
    if user_id and name in PAIRED_APPS:
        try:
            if agent_db.account_of_trader(user_id, name) is not None:
                return True
        except Exception:
            logger.exception("Could not read whether %s is paired", name)
    return set_up(name)


def direct_places(names: Sequence[str]) -> dict[str, str]:
    """The place of each Slack or Discord in ``names`` when all are the trader's paired apps."""
    return {name: DIRECT for name in names if name in PAIRED_APPS}


def places_for(names: Sequence[str], user_id: str) -> dict[str, str]:
    """Where each Slack or Discord in ``names`` reaches the trader now: their paired direct
    message, else the webhook.

    Raises:
        SendToRefused: Whether one is paired could not be read.
    """
    places: dict[str, str] = {}
    for name in names:
        if name not in PAIRED_APPS:
            continue
        try:
            paired = bool(user_id) and agent_db.account_of_trader(user_id, name) is not None
        except Exception:
            logger.exception("Could not read whether %s is paired", name)
            raise SendToRefused(PAIRING_UNREAD_NOW.format(label=_label(name))) from None
        places[name] = DIRECT if paired else WEBHOOK
    return places


def channels_set_up(user_id: str = "") -> list[str]:
    """The channels a routine of ``user_id`` may send to now, in the Alerts page's order."""
    return [name for name in CHANNELS if ready_for(name, user_id)]


def checked(raw: Any, stored: Sequence[str] = (), user_id: str = "") -> list[str]:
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
    missing = [name for name in chosen if name not in stored and not ready_for(name, user_id)]
    if missing:
        labels = ", ".join(_label(name) for name in missing)
        raise SendToRefused(f"{labels} is not set up. Set it up first, then choose it here.")
    return chosen


def _label(name: str) -> str:
    channel = _channel(name)
    return channel.label if channel is not None else name


#: How a report is laid out in each channel; plain text where none is named.
MARKUP = {"slack": chat_markdown.SLACK, "discord": chat_markdown.DISCORD}


def message(
    heading: str, text: str, limit: int, markup: chat_markdown.Markup = chat_markdown.PLAIN
) -> str:
    """A report as one message for a phone: its heading, then the text, cut between lines."""
    room = limit - len(heading) - 2
    whole = chat_markdown.messages(text, room, markup) or [""]
    if len(whole) == 1:
        return f"{heading}\n\n{whole[0]}".strip()
    (first, *_rest) = chat_markdown.messages(text, room - len(REST_IN_OPENALGO) - 2, markup)
    return f"{heading}\n\n{first}\n\n{REST_IN_OPENALGO}"


def send_one(name: str, user_id: str, text: str, place: str | None = DIRECT) -> str:
    """Send ``text`` to one channel now and wait: :data:`DELIVERED` or why it was not.

    ``place`` is where Slack or Discord was chosen to reach the trader; None is
    not on record, and nothing is sent there.
    """
    channel = _channel(name)
    if channel is None:
        return f"Unknown channel {name}."
    label = channel.label
    try:
        from services.alerts.settings import settings_for

        if name in PAIRED_APPS and place is None:
            logger.warning("A report was not sent to %s: where it goes is not on record", label)
            return NOT_CHOSEN.format(label=label)
        if name in PAIRED_APPS and place != WEBHOOK:
            return _direct(name, user_id, text, label)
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

    if not telegram_alert_service.is_bot_active():
        return BOT_STOPPED.format(label=label)
    linked = get_telegram_user_by_username(user_id)
    if not linked or not linked.get("notifications_enabled"):
        return NO_TELEGRAM_ACCOUNT
    if telegram_alert_service.send_alert_sync(linked["telegram_id"], text):
        return DELIVERED
    return NOT_ACCEPTED.format(label=label)


def _whatsapp(user_id: str, text: str, label: str) -> str:
    from database.whatsapp_db import get_bot_config
    from services.whatsapp_alert_service import whatsapp_alert_service
    from services.whatsapp_bot_service import whatsapp_bot_service

    if not whatsapp_bot_service.is_running:
        return BOT_STOPPED.format(label=label)
    if (get_bot_config() or {}).get("owner_username") != user_id:
        return NOT_YOUR_WHATSAPP
    if whatsapp_alert_service.send_alert_sync("", text):
        return DELIVERED
    return NOT_ACCEPTED.format(label=label)


def _direct(name: str, user_id: str, text: str, label: str) -> str:
    """Send to the trader's direct message with the Slack or Discord bot, or nowhere: the
    account paired now, checked again before each try, so a report waiting out a rate limit
    is not sent once it is unpaired."""
    from services.agent import channels, chat_app_service
    from services.agent.discord_chat import DiscordMessenger
    from services.agent.slack_chat import SlackMessenger

    try:
        account = agent_db.account_of_trader(user_id, name)
    except Exception:
        logger.exception("Could not read whether %s is paired", name)
        return PAIRING_UNREAD.format(label=label)
    if account is None:
        return NOT_PAIRED.format(label=label)
    if not chat_app_service.active(name):
        return DISCONNECTED.format(label=label)
    messenger = (
        SlackMessenger(account.chat_id, account=account)
        if name == "slack"
        else DiscordMessenger(account.chat_id, account=account)
    )
    if messenger.post(text):
        return DELIVERED
    if not chat_app_service.active(name):
        return DISCONNECTED.format(label=label)
    if not channels.still_paired(account):
        return NOT_PAIRED.format(label=label)
    return NOT_ACCEPTED.format(label=label)


def laid_out(name: str, heading: str, text: str, *, asks: bool = False) -> str:
    """A report as channel ``name`` gets it: redacted whole first, then laid out and cut.

    A report that ``asks`` ends, in a chat app, with how to answer it there,
    never cut. Telegram reads Markdown, so its copy has the characters that
    would start an entity escaped, and is cut shorter when the escapes would
    make it too long.
    """
    heading, text = redacted(heading), redacted(text)
    ending = f"\n\n{ANSWER_HERE}" if asks and name in CHAT_APPS else ""
    limit = LIMITS.get(name, 1800) - len(ending)
    said = message(heading, text, limit, MARKUP.get(name, chat_markdown.PLAIN)) + ending
    if name != "telegram":
        return said
    for _attempt in range(3):
        escaped = _TELEGRAM_MARKS.sub(r"\\\1", said)
        if len(escaped) <= TELEGRAM_MAX_CHARS:
            break
        limit -= len(escaped) - TELEGRAM_MAX_CHARS
        said = message(heading, text, limit) + ending
    return escaped


def _record(run_id: int, routine_id: int, sent: Mapping[str, str]) -> None:
    with _recording.hold(("run", run_id)):
        agent_db.record_sent(run_id, routine_id, sent, order=CHANNELS)
    events.routines_changed()


def labels(names: Sequence[str]) -> str:
    """Channels named for the trader: ``Telegram``, ``Telegram and Slack``, ``A, B and C``."""
    shown = [_label(name) for name in names]
    return " and ".join(shown) if len(shown) < 3 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def apps_paired(
    user_id: str, conversation_id: int, *, of_bot: bool = False, bot_id: int | None = None
) -> list[str]:
    """The chat apps whose messages go to ``conversation_id``, and with ``of_bot`` every
    chat app talking to ``bot_id`` (None is the built-in bot)."""
    try:
        links = agent_db.channels_of(user_id) or []
    except Exception:
        logger.exception("Could not read the chat apps of %s", user_id)
        return []
    kinds = {
        str(link["kind"])
        for link in links
        if link.get("conversation_id") == conversation_id
        or (of_bot and link.get("bot_id") == bot_id)
    }
    return [name for name in CHAT_APPS if name in kinds]


@dataclass(frozen=True)
class Outgoing:
    """A report on its way to the channels: a routine run's, or a check-back's answer.

    ``question`` is what a run's report asks, if anything; ``send_to`` every
    channel the report goes to, and ``places`` where Slack and Discord were
    chosen to reach the trader.
    """

    run_id: int | None
    routine_id: int | None
    user_id: str
    heading: str
    text: str
    question: str = ""
    bot_id: int | None = None
    check_back_id: int | None = None
    send_to: tuple[str, ...] = ()
    places: Mapping[str, str] = field(default_factory=dict)

    def to_webhook(self, name: str) -> bool:
        """Whether ``name`` is a webhook for this report, not a chat app."""
        return name in PAIRED_APPS and self.places.get(name) == WEBHOOK


@dataclass(frozen=True)
class AskedHere:
    """A chat app that may answer a report's question, and the account that is asked there:
    None for a Telegram or WhatsApp account not paired yet."""

    account: ChannelAccount | None


def _asks_here(name: str, report: Outgoing) -> AskedHere | None:
    """Who may answer the report's question in chat app ``name``; None when nobody may: the
    trader's pairing there is switched off, or could not be read."""
    if not report.question or name not in CHAT_APPS or report.to_webhook(name):
        return None
    try:
        account = agent_db.account_of_trader(report.user_id, name)
    except Exception:
        logger.exception("Could not read whether %s is paired", name)
        return None
    if account is None and name in PAIRED_APPS:
        return None
    links = agent_db.channels_of(report.user_id)
    if links is None:
        return None
    pairings = [link for link in links if link.get("kind") == name]
    if not all(channel_approvals.answers(link) for link in pairings):
        return None
    return AskedHere(account)


def _send(name: str, report: Outgoing, asked: AskedHere | None) -> str:
    text = laid_out(name, report.heading, report.text, asks=asked is not None)
    return send_one(name, report.user_id, text, report.places.get(name))


def _after(name: str, outcome: str, report: Outgoing, asked: AskedHere | None = None) -> None:
    """Let a chat app that carried the question answer it, or ping the trader when one missed it.

    The ping goes to every "Needs you" channel but the report's other ones, which
    carry the question themselves, so a stopped Telegram bot still reaches the
    trader through WhatsApp, Slack or Discord. A chat app switched off carries
    the report but not the question, so it is pinged for. A question meant for
    the Slack or Discord direct message is not pinged to that app, whose ping
    would go to its webhook.
    """
    if not report.question:
        return
    if outcome == DELIVERED and asked is not None:
        request_id = f"{inbox.REPORT_REQUEST}{report.run_id}"
        account = None if asked.account is None else channel_approvals.account_key(asked.account)
        channel_approvals.hold_question(name, report.user_id, request_id, asked=account)
        return
    webhook = report.to_webhook(name)
    if outcome == DELIVERED and (webhook or name not in CHAT_APPS):
        return
    private = name in PAIRED_APPS and not webhook
    carrying = tuple(channel for channel in report.send_to if channel != name)
    if private:
        carrying = (*carrying, name)
    inbox.ping_question(report.user_id, report.bot_id, report.heading, report.question, carrying)


def deliver(
    run_id: int,
    routine: Mapping[str, Any],
    user_id: str,
    heading: str,
    text: str,
    *,
    question: str = "",
) -> bool:
    """Send a run's report to each of its routine's channels; False when it sends to none."""
    channels = [name for name in (routine.get("options") or {}).get("send_to") or () if name]
    bot_id = routine.get("bot_id")
    report = Outgoing(
        run_id,
        int(routine["id"]),
        user_id,
        heading,
        text,
        question,
        None if bot_id is None else int(bot_id),
        send_to=tuple(channels),
        places=agent_db.send_places_of(routine.get("options")),
    )
    for name in channels:
        _queue(name, report)
    return bool(channels)


def _queue(name: str, report: Outgoing) -> None:
    """Send on ``name``'s own worker, so a stalled channel holds up no other one.

    A channel with :data:`QUEUE_LIMIT` reports waiting drops this one and the
    run records why.
    """
    with _queued_lock:
        waiting = _queued.get(name, 0)
        if waiting < QUEUE_LIMIT:
            _queued[name] = waiting + 1
    if waiting >= QUEUE_LIMIT:
        _ended(name, QUEUE_FULL.format(label=_label(name)), report)
        return

    generation = _generation[0]

    def work() -> None:
        from utils.db_sessions import session_cleanup

        try:
            if generation != _generation[0]:
                return
            with session_cleanup():
                asked = _asks_here(name, report)
                _ended(name, _send(name, report, asked), report, asked)
        finally:
            _done(name)

    try:
        get_executor(f"{POOL}-{name}", 1).submit(work)
    except RuntimeError:
        _done(name)
        logger.warning("OpenAlgo is stopping, so run %s's report was not sent", report.run_id)
        _ended(name, STOPPING, report)


def _ended(name: str, outcome: str, report: Outgoing, asked: AskedHere | None = None) -> None:
    if report.run_id is not None and report.routine_id is not None:
        _record(report.run_id, report.routine_id, {name: outcome})
        _after(name, outcome, report, asked)
    elif report.check_back_id is not None:
        with _recording.hold(("check_back", report.check_back_id)):
            agent_db.record_check_back_sent(report.check_back_id, {name: outcome})


#: The turn option naming the check-back a turn was started for.
CHECK_BACK_OPTION = "check_back"


@dataclass(frozen=True)
class AlsoSend:
    """A check-back's turn, whose answer also goes to ``send_to``, at ``places``."""

    check_back_id: int
    send_to: tuple[str, ...]
    places: Mapping[str, str] = field(default_factory=dict)


#: A server-started turn's option, set when its answer or report also goes out
#: as text: a connector's view is not shown in it, since the text cannot carry it,
#: and the model is told which figures it must write out.
SENT_AS_TEXT = "sent_as_text"


def also_send_of(options: Mapping[str, Any]) -> AlsoSend | None:
    """Where a server-started turn's answer also goes, from the options it was started with."""
    check_back_id = options.get(CHECK_BACK_OPTION)
    send_to = tuple(agent_db.send_to_of(options))
    if type(check_back_id) is not int or not send_to:
        return None
    return AlsoSend(check_back_id, send_to, agent_db.send_places_of(options))


def deliver_answer(
    check_back_id: int,
    user_id: str,
    send_to: Sequence[str],
    heading: str,
    text: str,
    *,
    places: Mapping[str, str],
) -> bool:
    """Send a check-back's or a watch's answer to the channels it chose; False for none."""
    channels = [name for name in send_to if name in CHANNELS]
    report = Outgoing(
        None, None, user_id, heading, text, check_back_id=check_back_id, places=places
    )
    for name in channels:
        _queue(name, report)
    return bool(channels)


def _done(name: str) -> None:
    with _queued_lock:
        _queued[name] = max(_queued.get(name, 1) - 1, 0)
        _queued_lock.notify_all()


def drain(timeout: float = 10.0) -> bool:
    """Wait until no channel has a report waiting or sending; False if one still does."""
    with _queued_lock:
        return _queued_lock.wait_for(lambda: not any(_queued.values()), timeout)


def forget_waiting(timeout: float = 10.0) -> None:
    """Let the work queued so far finish, then drop whatever is left before it starts.

    For a store that is about to go away: a report queued for it is never sent,
    and nothing it queued touches the next one.
    """
    if not drain(timeout):
        logger.warning("Reports were still being sent after %s s; the rest are dropped", timeout)
    with _queued_lock:
        _generation[0] += 1
