"""The one Inbox item an upgraded install gets when skills go per bot.

Before skills went per bot, the skills that ship with OpenAlgo were on for every
bot. Now every skill starts off, on an upgrade as on a new install, and an
install that was in use is asked once, in the Inbox, whether to turn them on
for a bot. A new install is asked nothing.

The first of the upgrade script and the app's start to run decides, once: it
claims :data:`agent_db.SETTING_SKILLS_OFFER` by inserting its row, which only
one writer can do, and only that writer opens the item. So the item is made at
most once, and answering it, either way, never brings it back.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError

from database import agent_db
from services.agent import bots
from services.agent.skills import catalog, registry
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = "offer"
OFFERED = "offered"
FRESH = "fresh"
SUBJECT = "Skills are now turned on per bot"
NOT_NOW = "Not now. Turn a skill on in any bot's Skills settings."


def _offered() -> list[registry.SkillSpec]:
    return [spec for spec in registry.SKILLS if spec.name in registry.ON_FOR_EVERY_BOT_BEFORE]


def titles() -> str:
    """The skills the item offers back, by title, as it names them: ``OpenScript and Flow``."""
    names = [spec.title or spec.name for spec in _offered()]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _claim(value: str) -> bool:
    """Write the marker once: True only for the writer that wrote it."""
    session = agent_db.db_session
    try:
        session.add(agent_db.AgSetting(key=agent_db.SETTING_SKILLS_OFFER, value=value))
        session.commit()
    except IntegrityError:
        session.rollback()
        return False
    agent_db._settings_cache.invalidate(agent_db.SETTING_SKILLS_OFFER)
    return True


def _user_in_use() -> str | None:
    """The trader of an install that used the agent before: its newest chat's or bot's owner."""
    session = agent_db.db_session
    for model in (agent_db.AgConversation, agent_db.AgBot):
        row = session.query(model.user_id).order_by(model.id.desc()).first()
        if row is not None and row[0]:
            return str(row[0])
    return None


def settle_install() -> int | None:
    """Decide, once per install, whether to ask about skills; the item's id when one is made.

    An install with no chat and no bot yet is new: it is marked and asked
    nothing. Never raises: the agent starts either way.
    """
    try:
        if agent_db.get_setting(agent_db.SETTING_SKILLS_OFFER) is not None:
            return None
        user_id = _user_in_use()
        if not _claim(OFFERED if user_id else FRESH) or user_id is None:
            return None
        return agent_db.open_inbox_item(
            user_id,
            None,
            None,
            agent_db.NewInboxItem(
                kind=KIND,
                origin="setup",
                subject=SUBJECT,
                text=f"{SUBJECT}. Turn on {titles()} for a bot?",
                link="/agent?settings=skills",
                card={
                    "offer": "skills",
                    "skills": [
                        {"name": spec.name, "title": spec.title or spec.name} for spec in _offered()
                    ],
                },
            ),
        )
    except Exception:
        agent_db.db_session.rollback()
        logger.exception("Could not decide whether to ask about skills on this install")
        return None


@dataclass(frozen=True)
class Answer:
    """What answering the item does: the bot and skills to turn on (none for Not now)."""

    outcome: str
    bot_id: int | None = None
    skills: tuple[str, ...] = ()


def planned(user_id: str, item: Mapping[str, Any], turn_on: bool, bot_id: Any) -> Answer:
    """What answering the item with ``turn_on`` for bot ``bot_id`` would do.

    Raises:
        ValueError: ``bot_id`` names no bot of the trader's.
    """
    if not turn_on:
        return Answer(NOT_NOW)
    if bot_id is not None and (isinstance(bot_id, bool) or not isinstance(bot_id, int)):
        raise ValueError("bot_id must be a bot's id, or null for the built-in bot")
    bot = bots.by_id(bot_id, user_id)
    if bot is None:
        raise ValueError(agent_db.BOT_NOT_FOUND)
    card = item.get("card") or {}
    offered = {str(entry.get("name")) for entry in card.get("skills") or () if entry}
    wanted = (offered & registry.ON_FOR_EVERY_BOT_BEFORE) | (bot.skills & catalog.known_names())
    return Answer(f"Turned on {titles()} for {bot.name}.", bot.id, tuple(sorted(wanted)))


def carry_out(user_id: str, answer: Answer) -> None:
    """Turn on what :func:`planned` found; nothing for Not now.

    Raises:
        ValueError: The switches could not be stored.
    """
    if answer.skills:
        bots.set_skills(answer.bot_id, user_id, list(answer.skills))
