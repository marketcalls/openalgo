"""The bot's own memory: written when the trader asks it to remember or forget, and
searched, with its past chats, when the trader refers back to something."""

from __future__ import annotations

from database import agent_db
from services.agent import memory, memory_search
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument
from utils.logging import get_logger

logger = get_logger(__name__)


class MemoryToolkit(OpenAlgoToolkit):
    """Save to, change, forget from and search the memory of the bot this chat runs as."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        super().__init__(context, name="memory", tools=[self.memory_update, self.memory_search])

    def memory_update(
        self, action: str, text: str = "", old_text: str = "", until: str = ""
    ) -> str:
        """Change your memory, the notes under YOUR MEMORY. One fact per call.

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
                memory.TOOL, "This chat has no trader, so there is no memory to change."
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
            return wrap_tool_result(memory.TOOL, f"Not saved. {refusal}")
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
