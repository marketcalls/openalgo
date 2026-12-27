"""The agent's usage report: a week's tokens and spend, by source and by bot.

Read-only, so every bot and the trading panel are offered it, and a routine's
bot can send the report to the trader's channels as its answer.
"""

from __future__ import annotations

from services.agent import usage_report
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit

TOOLKIT = "usage"
TOOL = "usage_report"


class UsageToolkit(OpenAlgoToolkit):
    """Read the agent's usage report."""

    def __init__(self, context: ToolContext) -> None:
        self._user_id = str(context.user_id or "")
        super().__init__(context, name=TOOLKIT, tools=[self.usage_report])

    def usage_report(self, weeks_ago: int = 0) -> str:
        """The agent's usage in one IST week (Monday to Sunday) as text to show or send on:
        tokens, API spend, and plan or engine tokens, by who started the work (you,
        routines, chat apps, bots) and by bot, with this month's spend. Plan and engine
        tokens have no per-token cost; never call them free.

        Args:
            weeks_ago: 0 for this week, 1 for last week, up to 52.

        Returns:
            The report, word for word.
        """
        weeks = usage_report.weeks_ago_of(weeks_ago)
        if weeks is None:
            return wrap_tool_result(TOOL, usage_report.WEEKS_REFUSED, failed=True)
        text = usage_report.report_for(self._user_id, weeks)
        return wrap_tool_result(TOOL, text, failed=text == usage_report.UNREADABLE)
