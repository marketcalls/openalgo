"""A bot's own name and description, changed by the bot when the trader asks it to,
and its standing instructions, written once while it sets itself up."""

from __future__ import annotations

from database import agent_db
from services.agent import bot_history, bot_setup, bots, events

TOOL = "profile_update"


class ProfileRefusal(Exception):
    """A change the model asked for that cannot be made, in words the model can act on."""


def update(
    user_id: str,
    bot_id: int | None,
    *,
    name: str = "",
    description: str = "",
    instructions: str = "",
    setup: bool = False,
) -> str:
    """Change the name, description or instructions of the bot ``bot_id`` of ``user_id``.

    A bot's change is journalled as its own; the built-in bot has a name only.
    Every page is told that the bots changed.

    Args:
        bot_id: The bot's row, None for the built-in bot.
        instructions: Its standing instructions, accepted only with ``setup``.
        setup: The run is the bot setting itself up.

    Returns:
        What changed, for the model.

    Raises:
        ProfileRefusal: Nothing to change, a field too long, a description for
            the built-in bot, instructions outside setup, or the store failed.
    """
    name = name.strip()
    description = description.strip()
    instructions = instructions.strip()
    if instructions and not (setup and bot_id is not None):
        raise ProfileRefusal(bot_setup.OUTSIDE_SETUP)
    if not name and not description and not instructions:
        raise ProfileRefusal("Give a new name, a new description, or both.")
    if bot_id is None:
        if description:
            raise ProfileRefusal("The built-in bot has no description; only its name can change.")
        try:
            renamed = bots.rename_builtin(name)
        except ValueError as exc:
            raise ProfileRefusal(str(exc)) from exc
        events.bots_changed()
        return f"Your name is now {renamed}."
    asked = {"name": name, "description": description, "instructions": instructions}
    try:
        values = bots.checked(
            {field: text for field, text in asked.items() if text}, creating=False
        )
    except ValueError as exc:
        raise ProfileRefusal(str(exc)) from exc
    updated, message = agent_db.update_bot(
        bot_id, user_id, values, journal=bot_history.changes, actor="bot"
    )
    if updated is None:
        raise ProfileRefusal(message or "Could not change your profile.")
    events.bots_changed()
    said = [f"Your name is now {updated['name']}."] if "name" in values else []
    if "description" in values:
        said.append(f"Your description is now: {updated['description']}")
    if "instructions" in values:
        said.append("Your standing instructions are set; they apply from your next turn.")
    return " ".join(said)
