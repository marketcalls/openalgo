"""The bot's own memory: written when the trader asks it to remember or forget, and
searched, with its past chats, when the trader refers back to something; its
skills, the trader's rules for how to do one kind of task; and its own name and
description."""

from __future__ import annotations

from database import agent_db
from services.agent import bot_profile, learned_skills, memory, memory_search
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument
from utils.logging import get_logger

logger = get_logger(__name__)


#: SECURITY: a turn the trader did not start (a routine, a watch, a check-back)
#: may have been woken by a page or a feed anyone can write, and a skill is
#: followed exactly by later runs, some of which trade on their own.
ORIGIN_SKILLS = (
    "Not done. Skills change only when the trader asks in a chat, never on a routine, "
    "watch or check-back turn. Tell the trader what you would change, and they can ask "
    "you in the chat."
)


class MemoryToolkit(OpenAlgoToolkit):
    """Save to, change, forget from and search the memory of the bot this chat runs as,
    keep its skills, and change its name and description."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.setting_up = context.bot_setup
        super().__init__(
            context,
            name="memory",
            tools=[
                self.memory_update,
                self.memory_search,
                self.skill_manage,
                self.profile_update,
            ],
        )

    def memory_update(
        self, action: str, text: str = "", old_text: str = "", until: str = ""
    ) -> str:
        """Change your memory, the notes under YOUR MEMORY. One fact per call. A rule
        for how to do a kind of task goes in its skill instead.

        Args:
            action: append, supersede, remove or forget.
            text: For append and supersede, the fact as a plain statement; for
                forget, words that name what to forget.
            old_text: For supersede and remove, a few words of that entry as written.
            until: YYYY-MM-DD, for a fact that ends on a known day.

        Returns:
            What changed.
        """
        if not self.user_id:
            return wrap_tool_result(
                memory.TOOL,
                "This chat has no trader, so there is no memory to change.",
                failed=True,
            )
        action = str(action or "").strip().lower()
        if action not in memory.ACTIONS:
            invalid_argument(
                "action",
                f"{action!r} is not an action.",
                f"Use one of {', '.join(memory.ACTIONS)}.",
            )
        try:
            reply = memory.update(
                memory.Where(
                    user_id=self.user_id,
                    bot_id=self.bot_id,
                    conversation_id=_whole(self.conversation_id),
                    chat=self._chat_title(),
                ),
                memory.Request(action=action, text=text, old_text=old_text, until=until),
            )
        except memory.MemoryRefusal as refusal:
            return wrap_tool_result(memory.TOOL, f"Not saved. {refusal}", failed=True)
        return wrap_tool_result(memory.TOOL, reply)

    def memory_search(self, query: str) -> str:
        """Search your past chats with this trader and your memory archive.

        Args:
            query: A few distinctive words, such as a symbol, a strategy or a name.

        Returns:
            Numbered passages, each with its chat and date.
        """
        if not self.user_id:
            return wrap_tool_result(memory_search.TOOL, "This chat has no trader to recall.")
        try:
            found = memory_search.search(
                memory_search.Asker(
                    user_id=self.user_id,
                    bot_id=self.bot_id,
                    conversation_id=_whole(self.conversation_id),
                ),
                str(query or ""),
            )
        except memory.MemoryRefusal as refusal:
            return wrap_tool_result(memory_search.TOOL, f"Not searched. {refusal}")
        return wrap_tool_result(memory_search.TOOL, found)

    def skill_manage(
        self,
        action: str,
        name: str = "",
        description: str = "",
        body: str = "",
        old_text: str = "",
        new_text: str = "",
    ) -> str:
        """Read, create, patch or delete one of your skills under YOUR SKILLS.

        Args:
            action: read, create, patch or delete.
            name: The skill, lowercase words joined by hyphens, such as option-trade-plan.
            description: For create, one line starting Use when.
            body: For create, the rules as a short checklist in the trader's words.
            old_text: For patch, exact text from the skill, found once.
            new_text: For patch, what replaces old_text.

        Returns:
            The skill, or what changed.
        """
        if not self.user_id:
            return wrap_tool_result(
                learned_skills.TOOL, "This chat has no trader to keep skills for.", failed=True
            )
        action = str(action or "").strip().lower()
        if action not in learned_skills.ACTIONS:
            invalid_argument(
                "action",
                f"{action!r} is not an action.",
                f"Use one of {', '.join(learned_skills.ACTIONS)}.",
            )
        if action not in learned_skills.READ_ACTIONS and self.context.turn_origin is not None:
            return wrap_tool_result(learned_skills.TOOL, ORIGIN_SKILLS, failed=True)
        request = learned_skills.Request(
            action=action,
            name=str(name or ""),
            description=str(description or ""),
            body=str(body or ""),
            old_text=str(old_text or ""),
            new_text=str(new_text or ""),
        )
        where = memory.Where(
            user_id=self.user_id,
            bot_id=self.bot_id,
            conversation_id=_whole(self.conversation_id),
            chat=None,
        )
        try:
            reply = learned_skills.manage(where, request)
        except learned_skills.SkillRefusal as refusal:
            return wrap_tool_result(learned_skills.TOOL, f"Not done. {refusal}", failed=True)
        return wrap_tool_result(learned_skills.TOOL, reply)

    def profile_update(self, name: str = "", description: str = "", instructions: str = "") -> str:
        """Change your own name or description, as the trader asked.

        Args:
            name: Your new name, in the trader's words.
            description: Your new one-line description of what you do.
            instructions: Your standing rules, only during setup.

        Returns:
            What changed.
        """
        if not self.user_id:
            return wrap_tool_result(
                bot_profile.TOOL,
                "This chat has no trader, so there is no profile to change.",
                failed=True,
            )
        try:
            reply = bot_profile.update(
                self.user_id,
                self.bot_id,
                name=str(name or ""),
                description=str(description or ""),
                instructions=str(instructions or ""),
                setup=self.setting_up,
            )
        except bot_profile.ProfileRefusal as refusal:
            return wrap_tool_result(bot_profile.TOOL, f"Not changed. {refusal}", failed=True)
        return wrap_tool_result(bot_profile.TOOL, reply)

    def _chat_title(self) -> str | None:
        conversation_id = _whole(self.conversation_id)
        if conversation_id is None or not self.user_id:
            return None
        try:
            row = agent_db.get_conversation(conversation_id, self.user_id)
        except Exception:
            logger.exception("Could not read the title of agent conversation %s", conversation_id)
            return None
        title = (row.title or "").strip() if row is not None else ""
        return title or None


def _whole(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None
