"""The Slack and Discord connections the trader saved in Agent settings, Chat apps.

Each app's tokens are sealed in the agent vault (``chat_app:{kind}:{field}``),
like every other agent secret, so a copy of the database and ``.env`` does not
open them, and the log mask hides them once saved. What is not secret (the
bot's id and name, the workspace, a Discord channel the trader picked) is one
agent setting per app.

SECURITY: a token is read here and handed only to the app's own connection and
messenger. Nothing here returns one to a route: :func:`describe` says only
whether each is saved.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from utils.logging import get_logger

logger = get_logger(__name__)

SLACK = "slack"
DISCORD = "discord"
KINDS = (SLACK, DISCORD)
APP_TOKEN = "app_token"
BOT_TOKEN = "bot_token"
#: The tokens each app needs: Slack's app-level token opens Socket Mode and its
#: bot token sends; Discord's bot token does both.
TOKEN_FIELDS = {SLACK: (APP_TOKEN, BOT_TOKEN), DISCORD: (BOT_TOKEN,)}
TOKEN_CHARS = 300

_SHAPES = {
    (SLACK, APP_TOKEN): re.compile(r"xapp-[A-Za-z0-9-]{10,}"),
    (SLACK, BOT_TOKEN): re.compile(r"xoxb-[A-Za-z0-9-]{10,}"),
    (DISCORD, BOT_TOKEN): re.compile(
        r"[A-Za-z0-9_-]{20,40}\.[A-Za-z0-9_-]{4,10}\.[A-Za-z0-9_-]{20,60}"
    ),
}
SHAPE_HINTS = {
    (SLACK, APP_TOKEN): (
        "That is not a Slack app-level token. Make one under Basic Information, "
        "App-Level Tokens, with the connections:write scope; it starts with xapp-."
    ),
    (SLACK, BOT_TOKEN): (
        "That is not a Slack bot token. Copy the Bot User OAuth Token from OAuth and "
        "Permissions after installing the app; it starts with xoxb-."
    ),
    (DISCORD, BOT_TOKEN): (
        "That is not a Discord bot token. Copy it from the Bot page of your application "
        "in the Discord Developer Portal (Reset Token shows it once)."
    ),
}
NOT_SAVED = "OpenAlgo could not save the tokens. Try again in a moment."
#: Events kept across a restart of the server: Slack sends one again for a few minutes.
KEPT_EVENTS = 100
_claiming = threading.Lock()
CHANNEL_ID = re.compile(r"\d{15,22}")


@dataclass(frozen=True)
class Identity:
    """Who the bot is on the platform, as the settings page and the connection read it.

    Attributes:
        bot_user_id: The bot's own user id there, so its own messages are ignored.
        bot_name: The bot's name, to tell the trader whom to message.
        workspace: The Slack workspace's name; empty for Discord.
        application_id: The Discord application's id, which its commands and
            interaction replies are addressed by; empty for Slack.
        channel_id: The Discord channel the trader picked, where only they are
            answered; empty for none.
    """

    bot_user_id: str
    bot_name: str
    workspace: str = ""
    application_id: str = ""
    channel_id: str = ""


def secret_name(kind: str, token_field: str) -> str:
    """The vault name one token is sealed under."""
    return f"chat_app:{kind}:{token_field}"


def setting_key(kind: str) -> str:
    """The agent setting holding what is not secret about ``kind``'s connection."""
    return f"chat_app_{kind}"


def shape_refusal(kind: str, tokens: dict[str, object]) -> str | None:
    """Why ``tokens`` cannot be ``kind``'s, before asking the platform; None when they can.

    Every field is a string of a token's shape, and no other field is sent.
    """
    fields = TOKEN_FIELDS[kind]
    if set(tokens) != set(fields):
        return f"Send {' and '.join(fields)}, each as text."
    for name in fields:
        value = tokens[name]
        if (
            not isinstance(value, str)
            or len(value) > TOKEN_CHARS
            or not _SHAPES[(kind, name)].fullmatch(value)
        ):
            return SHAPE_HINTS[(kind, name)]
    return None


def identity(kind: str) -> Identity | None:
    """The saved connection's bot, or None when ``kind`` is not connected or unreadable."""
    raw = agent_db.get_setting(setting_key(kind))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return Identity(**{key: str(data.get(key) or "") for key in Identity.__annotations__})
    except (ValueError, TypeError, AttributeError):
        logger.warning("The saved %s connection could not be read", kind)
        return None


def tokens(kind: str) -> dict[str, str] | None:
    """Every token ``kind`` needs, or None when one is missing or does not open here."""
    found: dict[str, str] = {}
    for name in TOKEN_FIELDS[kind]:
        value = agent_db.get_secret(secret_name(kind, name))
        if not value:
            return None
        found[name] = value
    return found


def token(kind: str, token_field: str) -> str | None:
    """One saved token, or None."""
    return agent_db.get_secret(secret_name(kind, token_field))


def token_state(kind: str) -> str:
    """``set`` when every token is saved and opens, ``unreadable`` when one does not open,
    ``partial`` when only some of the connection is saved, else ``missing``."""
    states = [agent_db.secret_state(secret_name(kind, name)) for name in TOKEN_FIELDS[kind]]
    if "unreadable" in states:
        return "unreadable"
    if all(state == "set" for state in states):
        return "set"
    if "set" in states or agent_db.get_setting(setting_key(kind)):
        return "partial"
    return "missing"


def save(kind: str, given: dict[str, str], who: Identity) -> str | None:
    """Seal ``given`` and keep ``who``: None when saved, else why not, for the trader."""
    for name in TOKEN_FIELDS[kind]:
        ok, error = agent_db.set_secret(secret_name(kind, name), given[name])
        if not ok:
            return error or NOT_SAVED
    if not agent_db.set_setting(setting_key(kind), json.dumps(asdict(who), sort_keys=True)):
        return NOT_SAVED
    return None


def set_channel(kind: str, channel_id: str) -> Identity | None:
    """Keep ``channel_id`` as the channel the bot answers the trader in; empty for none.

    Returns:
        The connection as saved now, or None when it is not connected or was not saved.
    """
    current = identity(kind)
    if current is None:
        return None
    changed = Identity(**{**asdict(current), "channel_id": channel_id})
    if not agent_db.set_setting(setting_key(kind), json.dumps(asdict(changed), sort_keys=True)):
        return None
    return changed


def forget(kind: str) -> bool:
    """Remove ``kind``'s tokens and settings: whether the database confirms all of it is gone."""
    names = [secret_name(kind, name) for name in TOKEN_FIELDS[kind]]
    keys = [setting_key(kind), _events_key(kind)]
    for name in names:
        agent_db.delete_secret(name)
    for key in keys:
        agent_db.delete_setting(key)
    session = agent_db.db_session
    try:
        left = [
            session.query(agent_db.AgSecret.id).filter(agent_db.AgSecret.name.in_(names)).first(),
            session.query(agent_db.AgSetting.key).filter(agent_db.AgSetting.key.in_(keys)).first(),
        ]
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not check that %s is gone: %s", kind, type(exc).__name__)
        return False
    return left == [None, None]


def _events_key(kind: str) -> str:
    return f"chat_app_{kind}_seen"


def claim_event(kind: str, event_id: str) -> bool | None:
    """Whether ``event_id`` is this caller's to act on: False when it was acted on before,
    even before a restart, and None when that could not be recorded."""
    if not event_id:
        return True
    with _claiming:
        try:
            kept = json.loads(agent_db.get_setting(_events_key(kind)) or "[]")
        except ValueError:
            kept = []
        ids = [str(item) for item in kept] if isinstance(kept, list) else []
        if event_id in ids:
            return False
        saved = json.dumps([*ids, event_id][-KEPT_EVENTS:])
        return True if agent_db.set_setting(_events_key(kind), saved) else None


def describe(kind: str) -> dict[str, object]:
    """What the settings page shows about ``kind``'s connection; never a token."""
    who = identity(kind)
    return {
        "tokens": token_state(kind),
        "bot_name": who.bot_name if who else None,
        "workspace": (who.workspace or None) if who else None,
        "channel_id": (who.channel_id or None) if who else None,
    }
