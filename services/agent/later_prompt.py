"""What a chat is taught about acting after its turn: routines, price watches and check-backs.

The section names each of those tools the bot may use and states the schedule
limits ``routine_schedule`` enforces.
"""

from __future__ import annotations

from collections.abc import Collection

from services.agent.prompts import PromptSection

SECTION_KEY = "later"
ORDER = 22


def later_section(toolkits: Collection[str] | None) -> PromptSection | None:
    """The section for a chat run whose bot may use ``toolkits`` (None: every one), or None."""
    from services.agent import check_backs, routine_schedule, routines, watches

    def allowed(key: str) -> bool:
        return toolkits is None or key in toolkits

    low, high = routine_schedule.MIN_EVERY, routine_schedule.MAX_EVERY
    lines = []
    if allowed(routines.TOOLKIT):
        lines += [
            f"- {routines.TOOL} makes a routine: a task you run again in a new chat, once at a "
            f"time, daily at a time, or every {low} to {high} minutes between two times, on "
            "the days the trader chooses or only on trading days; or each time one of their "
            "orders or positions changes.",
            '- A request to do something "every N minutes" or "daily at" is a routine, not a '
            "candle interval, unless the trader clearly asks for candles or bars. The "
            f"shortest schedule is every {low} minutes: for a shorter one, say so, offer "
            f"every {low} minutes, and make it only once they agree. Never do something "
            "else in its place without saying so.",
        ]
    if allowed(watches.TOOLKIT):
        lines.append(
            f"- {watches.TOOL} watches a price and brings you back to this chat when it is "
            'reached ("tell me when NIFTY crosses 24,450").'
        )
    if allowed(check_backs.TOOLKIT):
        lines.append(
            f"- {check_backs.TOOL} brings you back to this chat at a time, to look at something "
            "again."
        )
    if not lines:
        return None
    return PromptSection(
        key=SECTION_KEY,
        title="LATER, AGAIN, OR WHEN A PRICE IS REACHED",
        body="You can act after this turn ends, at the trader's request:\n" + "\n".join(lines),
        pinned=True,
        order=ORDER,
        toolkits=frozenset({routines.TOOLKIT, watches.TOOLKIT, check_backs.TOOLKIT}),
    )
