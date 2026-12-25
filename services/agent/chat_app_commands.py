"""The agent's commands and buttons in Slack and Discord, as words to send back.

Both apps take the same commands, typed as a message (``new``, or ``/new``
where the app lets a slash through) or through their own slash commands:
``pair CODE``, ``unpair``, ``new``, ``stop``, ``bots``, ``bot N``, ``usage``
and ``help``. A command answers only the account paired in the chat it is
sent in, as on Telegram, and pairing works only in a direct message with the
bot, so a code is never typed where others read it.

A button carries what Telegram's do: a bot to talk to, or Approve, Always
allow or Deny with the token :mod:`services.agent.channel_approvals` holds the
call under. A press is taken only from the account paired in that chat, and
only once (``channel_approvals.take``); a press from anyone else changes
nothing and is answered to the presser alone.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import channel_approvals, channels, chat_bridge, usage_report
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

BOT_PREFIX = "agent:bot:"
APPROVE_PREFIX = "agent:ok:"
DENY_PREFIX = "agent:no:"
ALWAYS_PREFIX = "agent:always:"
BUILTIN_REF = "builtin"
#: Bots offered as buttons; the rest are picked with ``bot N``.
MAX_BOT_BUTTONS = 20

ALONE = frozenset({"new", "stop", "bots", "usage", "unpair", "help"})

PRIVATE_ONLY = "Pair in a direct message with this bot, not in a channel."
BURNED = (
    "That code was sent where others can read it, so it no longer works. Make a new one "
    "in OpenAlgo and send it in a direct message with this bot."
)
HOW = (
    "Send pair and the code from OpenAlgo (Agent, Settings, Chat apps), "
    "such as pair ABCD-EFGH-JKMN, in a direct message with this bot."
)
PAIRED = (
    "Paired with OpenAlgo as {user}. Messages you send here go to your bots. "
    "Send unpair to end the pairing."
)
UNPAIRED = "Unpaired. This account no longer reaches your bots."
NOT_PAIRED = "This account is not paired in this chat. Send help to see how to pair."
NEW_CHAT = "Your next message starts a new chat with {bot}."
STOPPED = "Stopped."
NOTHING_RUNS = "Nothing is running."
PICK_BOT = "Which bot do you want to talk to? Your next message starts a new chat with it."
MORE_BOTS = "Send bot and a number to pick one not shown as a button, such as bot 2."
SWITCHED = "Now talking to {bot}. Your next message starts a new chat with it."
NO_SUCH_BOT = "There is no bot {number}. Send bots for the list."
GONE_BOT = "That bot is not there any more. Send bots to pick again."
NOT_READ = "OpenAlgo could not read this pairing. Try again in a moment."
NOT_DECIDED = "OpenAlgo could not take that answer. Answer it in the chat in OpenAlgo."
NOT_UNPAIRED = "OpenAlgo could not unpair this account. Try again in a moment."
NOT_YOURS = "Only the trader paired with OpenAlgo here can answer this."
HELP = (
    "Commands: pair CODE pairs this account with OpenAlgo; new starts a new chat; "
    "stop stops the answer running; bots lists your bots and bot N picks one; "
    "usage shows this week's agent usage; unpair ends the pairing. "
    "Anything else you send goes to your bot."
)


def object_at(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """``payload[key]`` when the platform sent a JSON object there, else an empty one."""
    found = payload.get(key)
    return found if isinstance(found, dict) else {}


def list_at(payload: Mapping[str, Any], key: str) -> list[Any]:
    """``payload[key]`` when the platform sent a JSON array there, else an empty one."""
    found = payload.get(key)
    return found if isinstance(found, list) else []


@dataclass(frozen=True)
class Command:
    """A command as typed: its name and the words after it."""

    name: str
    words: tuple[str, ...] = ()


def parse(text: str) -> Command | None:
    """``text`` as one of the agent's commands, or None when it is words for the bot.

    A command stands alone (``stop``, ``/stop``), except ``bot`` with a number and
    ``pair`` with its code, so a sentence that starts with one of the words goes to
    the bot.
    """
    words = text.strip().split()
    if not words:
        return None
    name = words[0].lower().removeprefix("/")
    rest = tuple(words[1:])
    if name in ALONE and not rest:
        return Command(name)
    if name == "bot" and len(rest) == 1 and rest[0].isdigit():
        return Command(name, rest)
    if name == "pair":
        return Command(name, rest)
    return None


@dataclass(frozen=True)
class BotButton:
    """One bot offered by ``bots``: its name and what its button carries."""

    label: str
    data: str


@dataclass(frozen=True)
class Reply:
    """What a command says, and the bots it offers as buttons."""

    text: str
    bots: tuple[BotButton, ...] = ()


def reply(account: ChannelAccount, command: Command, *, private: bool) -> Reply:
    """Answer ``command`` from ``account``, sent in its own direct message when ``private``.

    Never raises: what went wrong is the reply.
    """
    try:
        with session_cleanup():
            return _reply(account, command, private=private)
    except Exception:
        logger.exception("Could not answer an agent command from %s", account.kind)
        return Reply(NOT_READ)


def _reply(account: ChannelAccount, command: Command, *, private: bool) -> Reply:
    if command.name == "help":
        return Reply(HELP)
    if command.name == "pair":
        return Reply(_pair(account, " ".join(command.words), private=private))
    if command.name == "unpair":
        return Reply(_unpair(account))
    link = agent_db.channel_link(account.kind, account.external_id, account.chat_id)
    if link is None:
        return Reply(NOT_PAIRED)
    user_id = str(link["user_id"])
    if command.name == "new":
        return Reply(NEW_CHAT.format(bot=chat_bridge.new_chat(link)))
    if command.name == "stop":
        return Reply(STOPPED if chat_bridge.stop_turn(link) else NOTHING_RUNS)
    if command.name == "usage":
        return Reply(usage_report.report_for(user_id))
    choices = chat_bridge.bot_choices(user_id)
    if command.name == "bots":
        listed = "\n".join(f"{n}. {choice.name}" for n, choice in enumerate(choices, start=1))
        shown = choices[:MAX_BOT_BUTTONS]
        more = f"\n\n{MORE_BOTS}" if len(choices) > len(shown) else ""
        return Reply(
            f"{PICK_BOT}\n\n{listed}{more}",
            tuple(BotButton(choice.name, bot_data(choice.bot_id)) for choice in shown),
        )
    number = int(command.words[0])
    if not 1 <= number <= len(choices):
        return Reply(NO_SUCH_BOT.format(number=number))
    switched = chat_bridge.switch_bot(link, choices[number - 1].bot_id)
    return Reply(GONE_BOT if switched is None else SWITCHED.format(bot=switched))


def _pair(account: ChannelAccount, typed: str, *, private: bool) -> str:
    if not private:
        return BURNED if typed.strip() and channels.burn(typed) else PRIVATE_ONLY
    if not typed.strip():
        return HOW
    result = channels.pair(account, typed)
    if result.user_id is None:
        return result.refusal or channels.WRONG
    return PAIRED.format(user=result.user_id)


def _unpair(account: ChannelAccount) -> str:
    try:
        user_id = channels.unpair_account(account.kind, account.external_id)
    except Exception:
        logger.exception("Could not unpair a %s account", account.kind)
        return NOT_UNPAIRED
    return UNPAIRED if user_id is not None else NOT_PAIRED


def bot_data(bot_id: int | None) -> str:
    """What the button for bot ``bot_id`` carries (None is the built-in bot)."""
    return f"{BOT_PREFIX}{BUILTIN_REF if bot_id is None else bot_id}"


@dataclass(frozen=True)
class Pressed:
    """What a pressed button says, and how.

    Attributes:
        text: The words.
        edit: Shown in place of the pressed message; False shows them to the
            presser alone and leaves the message as it was.
        keep: The pressed message keeps its buttons, after a press that failed
            for a passing reason.
    """

    text: str
    edit: bool = True
    keep: bool = False


def press(presser: ChannelAccount, data: str, messenger: chat_bridge.Messenger) -> Pressed:
    """Answer one press of an agent button by ``presser``, in the chat it names.

    Never raises: what went wrong is what the press says.
    """
    if not data.startswith((BOT_PREFIX, APPROVE_PREFIX, DENY_PREFIX, ALWAYS_PREFIX)):
        return Pressed(NOT_YOURS, edit=False)
    try:
        with session_cleanup():
            link = agent_db.channel_link(presser.kind, presser.external_id, presser.chat_id)
            if link is None:
                return Pressed(NOT_YOURS, edit=False)
            if data.startswith(BOT_PREFIX):
                return Pressed(_switch(link, data.removeprefix(BOT_PREFIX)))
            return _decide(link, data, messenger)
    except Exception:
        logger.exception("Could not take a button press from %s", presser.kind)
        return Pressed(NOT_DECIDED, keep=True)


def _switch(link: dict, ref: str) -> str:
    if ref != BUILTIN_REF and not ref.isdigit():
        return GONE_BOT
    name = chat_bridge.switch_bot(link, None if ref == BUILTIN_REF else int(ref))
    return GONE_BOT if name is None else SWITCHED.format(bot=name)


def _decide(link: dict, data: str, messenger: chat_bridge.Messenger) -> Pressed:
    remember = data.startswith(ALWAYS_PREFIX)
    approve = remember or data.startswith(APPROVE_PREFIX)
    prefix = ALWAYS_PREFIX if remember else APPROVE_PREFIX if approve else DENY_PREFIX
    token = data.removeprefix(prefix)
    said = chat_bridge.decide(link, token, approve, messenger, remember=remember)
    return Pressed(said, keep=channel_approvals.is_held(token))
