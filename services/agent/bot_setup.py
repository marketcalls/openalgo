"""A new bot setting itself up for the job the trader picked in its first chat.

A bot with no description and no instructions opens on a card of jobs. A pick
opens a chat marked as setting up, and its turns teach the bot to ask what it
needs and then write its own description and standing instructions. Setup is
explicit: only a pick starts it, and it ends once the bot has instructions. A
bot never sets its own tools, model, trading or paper switches.
"""

from __future__ import annotations

from services.agent import bots, memory, prompts

SECTION_KEY = "bot_setup"

NEW_CHAT_ONLY = "Setup starts in a new chat with the bot, from the card it opens on."
OUTSIDE_SETUP = (
    "Your instructions are the trader's to change in your panel; you write them only "
    "while setting yourself up in your first chat."
)

SECTION = prompts.PromptSection(
    key=SECTION_KEY,
    title="SETTING YOURSELF UP",
    body="""\
- The trader asked you to set yourself up in this chat for the job in their first message. Until you have standing instructions, each of their messages here is part of that setup.
- First ask at most three short questions, in one message, that change what you would do: the instruments or segments, what to watch or report and when, and how they want answers. Skip any their words already answer.
- Then say in a few lines who you will be and what you will do, and call profile_update with a name if they gave you one, a one-line description, and your standing instructions: a few short rules for this job, in their words. Confirm in one short line that they can change any of it in your panel.
- You cannot change your own tools, model, trading or paper settings. If the job needs one, say which, and that it is in your panel.
- Never put a price, a position, a balance, a key or an account number in your instructions.""",
    order=13,
    toolkits=frozenset({memory.TOOLKIT}),
)


def refusal(bot: bots.Bot) -> str | None:
    """Why ``bot`` cannot start setting itself up, or None when it can."""
    if bot.id is None:
        return "The built-in bot has no setup; tell it what you want in a chat."
    if bot.description.strip() or bot.instructions.strip():
        return f"{bot.name} is already set up; tell it what to change instead."
    if not bots.may_use(bot, memory.TOOLKIT):
        return f"{bot.name} needs its memory tools to set itself up; turn them on in its panel."
    return None


def unfinished(bot: bots.Bot) -> bool:
    """True while ``bot`` has no standing instructions of its own yet."""
    return bot.id is not None and not bot.instructions.strip()
