"""The bot's own memory, written when the trader asks it to remember or forget."""

from __future__ import annotations

from database import agent_db
from services.agent import memory
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument
from utils.logging import get_logger

logger = get_logger(__name__)


class MemoryToolkit(OpenAlgoToolkit):
    """Save to, change and forget from the memory of the bot this chat runs as."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        super().__init__(context, name="memory", tools=[self.memory_update])

    def memory_update(
        self, action: str, text: str = "", old_text: str = "", until: str = ""
    ) -> str:
        """Change your memory, the notes shown under YOUR MEMORY in every chat with this trader.

        Use it when the trader asks you to remember or forget something, or a
        fact in your memory has changed. One fact per call.

        Args:
            action: ``append`` saves ``text`` as a new entry. ``supersede``
                replaces the entry containing ``old_text`` with ``text``.
                ``remove`` deletes the entry containing ``old_text``.
                ``forget`` removes every entry naming the words in ``text``.
            text: The fact, as a plain statement about the trader; for
                ``forget``, a few words that name what to forget.
            old_text: A few words of the entry to supersede or remove, exactly
                as written in YOUR MEMORY.
            until: For a fact that stops holding on a known day, that day as
                YYYY-MM-DD.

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
