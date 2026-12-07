"""Watching a price for the trader, and coming back to this chat when it gets there."""

from __future__ import annotations

from collections.abc import Mapping

from agno.exceptions import RetryAgentRun

from database import agent_db
from services import quotes_service
from services.agent import check_backs, events, watches
from services.agent.prompts import wrap_tool_result
from services.agent.routines import ORIGIN as ROUTINE_ORIGIN
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit, as_number
from services.agent.tools.market import is_listed, normalise_pair


class WatchToolkit(OpenAlgoToolkit):
    """Set, or drop, a price to watch for in this chat."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(context, name=watches.TOOLKIT, tools=[self.watch_price])

    def _reply(self, text: str) -> str:
        return wrap_tool_result(watches.TOOL, text)

    def watch_price(
        self,
        symbol: str = "",
        exchange: str = "",
        when: str = "",
        note: str = "",
        days: int = 0,
        cancel: int = 0,
    ) -> str:
        """Watch a price for the trader ("tell me when NIFTY crosses 24,450"). Plain
        code checks it every 15 seconds with no model running; when it is met you
        come back to this chat as a new turn. It never places an order.

        Args:
            symbol: OpenAlgo symbol, as for get_quote.
            exchange: Its exchange code; an index such as NIFTY is on NSE_INDEX.
            when: "above <price>" or "below <price>": met at or past that price.
            note: What to do when it gets there, in a few words.
            days: How long to watch, 1 to 30 days; 7 when not given.
            cancel: The number of a watch you set here, to drop it.

        Returns:
            What is watched, or what was dropped.
        """
        if not self.user_id or not isinstance(self.conversation_id, int):
            return self._reply("This turn has no chat to come back to.")
        if self.context.turn_origin == ROUTINE_ORIGIN:
            return self._reply(
                "A routine's run sets no watches: the routine runs again on its schedule."
            )
        if cancel:
            return self._cancel(int(cancel), self.conversation_id, self.user_id)
        symbol, exchange, _notices = normalise_pair(symbol, exchange)
        if not is_listed(symbol, exchange):
            return self._reply(f"Not set. {symbol} is not listed on {exchange}.")
        now = check_backs.utcnow()
        try:
            condition, level = watches.condition_of(when)
            text = watches.checked_note(note)
            until = watches.expiry(days, now)
        except watches.WatchRefusal as refusal:
            return self._reply(f"Not set. {refusal}")
        price = self._price(symbol, exchange)
        if price is not None and watches.met(condition, level, price):
            return self._reply(
                f"Not set. {symbol} is at {check_backs.price_text(price)}, already "
                f"{check_backs.describe(condition, level)}."
            )
        stored, error = agent_db.add_watch(
            self.user_id,
            self.bot_id,
            self.conversation_id,
            agent_db.NewWatch(
                symbol=symbol,
                exchange=exchange,
                condition=condition,
                level=level,
                note=text,
                expires_at=until,
                set_price=price,
                options={"trading_enabled": self.trading_enabled, "web_search": self.web_search},
            ),
        )
        if stored is None:
            return self._reply(f"Not set. {error}")
        events.watches_changed(self.conversation_id)
        seen = "" if price is None else f" (now {check_backs.price_text(price)})"
        return self._reply(
            f"Watch #{stored['id']}: {symbol} {check_backs.describe(condition, level)}{seen}, "
            f"until {check_backs.label(until)}. You come back to this chat when it is met; "
            "the trader can cancel it."
        )

    def _cancel(self, number: int, conversation_id: int, user_id: str) -> str:
        _done, error = agent_db.cancel_watch(number, conversation_id, user_id)
        if error:
            return self._reply(error)
        events.watches_changed(conversation_id)
        return self._reply(f"Watch #{number} is dropped.")

    def _price(self, symbol: str, exchange: str) -> float | None:
        try:
            response = self.service_call(
                quotes_service.get_quotes, symbol=symbol, exchange=exchange
            )
        except RetryAgentRun:
            return None
        data = response.get("data") if isinstance(response, Mapping) else None
        price = as_number(data.get("ltp")) if isinstance(data, Mapping) else None
        return price if price is not None and price > 0 else None
