"""Watching a price or an order for the trader, and coming back to this chat when it is met."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agno.exceptions import RetryAgentRun

from database import agent_db
from services import quotes_service
from services.agent import check_backs, events, order_watches, report_delivery, watches
from services.agent.prompts import ASSISTANT_NAME, wrap_tool_result
from services.agent.routines import ORIGIN as ROUTINE_ORIGIN
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit, as_number, call_service
from services.agent.tools.check_back import also_line
from services.agent.tools.market import is_listed, normalise_pair
from utils.logging import get_logger

logger = get_logger(__name__)

NO_CHAT = "This turn has no chat to come back to."
ROUTINE_REFUSAL = "A routine's run sets no watches: the routine runs again on its schedule."
NO_UPDATES = (
    "The broker sends OpenAlgo no order updates, so nothing would bring you back when it "
    "ends. Use check_back to look at it again at a set time."
)


@dataclass(frozen=True, slots=True)
class FoundOrder:
    """An order in today's book, and whether that book was the sandbox's."""

    state: order_watches.OrderState
    paper: bool


class WatchToolkit(OpenAlgoToolkit):
    """Set, or drop, a price or an order to watch in this chat."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(context, name=watches.TOOLKIT, tools=[self.watch_price, self.watch_order])

    def _reply(self, text: str, tool: str = watches.TOOL) -> str:
        return wrap_tool_result(tool, text)

    def watch_price(
        self,
        symbol: str = "",
        exchange: str = "",
        when: str = "",
        note: str = "",
        days: int = 0,
        cancel: int = 0,
        send_to: list[str] | None = None,
        change: int = 0,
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
            send_to: As check_back's.
            change: A watch's number here, price or order, to change only its
                send_to.

        Returns:
            What is watched, or what was dropped or changed.
        """
        if not self.user_id or not isinstance(self.conversation_id, int):
            return self._reply(NO_CHAT)
        if self.context.turn_origin == ROUTINE_ORIGIN:
            return self._reply(ROUTINE_REFUSAL)
        if cancel:
            return self._cancel(int(cancel), self.conversation_id, self.user_id)
        if change:
            return self._change(int(change), send_to, self.conversation_id)
        symbol, exchange, _notices = normalise_pair(symbol, exchange)
        if not is_listed(symbol, exchange):
            return self._reply(f"Not set. {symbol} is not listed on {exchange}.")
        now = check_backs.utcnow()
        try:
            condition, level = watches.condition_of(when)
            text = watches.checked_note(note)
            until = watches.expiry(days, now)
            also, places = self._send_to(send_to, self.conversation_id)
        except (watches.WatchRefusal, report_delivery.SendToRefused) as refusal:
            return self._reply(f"Not set. {refusal}")
        price = self._price(symbol, exchange)
        if price is not None and watches.met(condition, level, price):
            return self._reply(
                f"Not set. {symbol} is at {watches.price_text(price)}, already "
                f"{watches.describe(condition, level)}."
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
                options=self._options(also, places),
            ),
        )
        if stored is None:
            return self._reply(f"Not set. {error}")
        events.watches_changed(self.conversation_id)
        seen = "" if price is None else f" (now {watches.price_text(price)})"
        return self._reply(
            f"Watch #{stored['id']}: {symbol} {watches.describe(condition, level)}{seen}, "
            f"until {check_backs.label(until)}. You come back to this chat when it is met; "
            f"the trader can cancel it.{also_line(also)}"
        )

    def watch_order(
        self,
        order_id: str | int = "",
        note: str = "",
        days: int = 0,
        send_to: list[str] | None = None,
    ) -> str:
        """Watch an order and come back to this chat when it completes, is rejected or is
        cancelled ("when my limit buy fills, place the stop"). The broker's own update
        brings you back as a new turn. Drop one, or change its send_to, with watch_price.

        Args:
            order_id: The broker's order id, exactly as the order's confirmation or the
                order book gave it.
            note: What to do when it ends, in a few words.
            days: How long to watch, 1 to 30 days; 1 when not given.
            send_to: As for watch_price.

        Returns:
            What is watched, or why not.
        """
        if not self.user_id or not isinstance(self.conversation_id, int):
            return self._reply(NO_CHAT, order_watches.TOOL)
        if self.context.turn_origin == ROUTINE_ORIGIN:
            return self._reply(ROUTINE_REFUSAL, order_watches.TOOL)
        orderid = " ".join(str(order_id or "").split())
        if not orderid or " " in orderid or len(orderid) > order_watches.ID_CHARS:
            return self._reply(
                "Not set. Give the order id as the broker gave it.", order_watches.TOOL
            )
        now = check_backs.utcnow()
        try:
            text = watches.checked_note(note)
            until = watches.expiry(days or order_watches.DEFAULT_DAYS, now)
            also, places = self._send_to(send_to, self.conversation_id)
        except (watches.WatchRefusal, report_delivery.SendToRefused) as refusal:
            return self._reply(f"Not set. {refusal}", order_watches.TOOL)
        found, failure = self._order(orderid)
        if found is None:
            return self._reply(f"Not set. {failure}", order_watches.TOOL)
        state = found.state
        named = order_watches.describe(orderid, state)
        if state.ended:
            return self._reply(
                f"Not set. The {named} is already {order_watches.outcome(state)}.",
                order_watches.TOOL,
            )
        stored, error = agent_db.add_watch(
            self.user_id,
            self.bot_id,
            self.conversation_id,
            agent_db.NewWatch(
                symbol=state.symbol,
                exchange=state.exchange,
                condition=agent_db.ORDER_CONDITION,
                level=0.0,
                note=text,
                expires_at=until,
                set_price=None,
                options=self._options(also, places),
                orderid=orderid,
                paper=found.paper,
            ),
        )
        if stored is None:
            return self._reply(f"Not set. {error}", order_watches.TOOL)
        events.watches_changed(self.conversation_id)
        order_watches.after_set(self.user_id, orderid, now)
        return self._reply(
            f"Watch #{stored['id']}: the {named}, {state.status} now, until "
            f"{check_backs.label(until)}. You come back to this chat when it completes, is "
            f"rejected or is cancelled; the trader can cancel the watch.{also_line(also)}",
            order_watches.TOOL,
        )

    def _send_to(self, raw: list[str] | None, chat: int) -> tuple[list[str], dict[str, str]]:
        """Where its answer also goes, and the place of each Slack or Discord: the bot's chat
        apps unless the trader chose.

        Raises:
            report_delivery.SendToRefused: A channel that is unknown or not set up.
        """
        if raw is not None:
            chosen = report_delivery.checked(raw, user_id=self.user_id)
            return chosen, report_delivery.places_for(chosen, self.user_id)
        paired = report_delivery.apps_paired(self.user_id, chat, of_bot=True, bot_id=self.bot_id)
        return paired, report_delivery.direct_places(paired)

    def _options(self, send_to: list[str], places: dict[str, str]) -> dict[str, Any]:
        return {
            "trading_enabled": self.trading_enabled,
            "web_search": self.web_search,
            **agent_db.sending(send_to, places),
        }

    def _change(self, number: int, send_to: list[str] | None, chat: int) -> str:
        if send_to is None:
            return self._reply(
                "Not changed. Give send_to: the channels to also send its answer to, or [] for none."
            )
        stored = agent_db.send_to_stored(agent_db.AgWatch, number, self.user_id)
        try:
            chosen = report_delivery.checked(send_to, stored, self.user_id)
            places = report_delivery.places_for(chosen, self.user_id)
        except report_delivery.SendToRefused as refusal:
            return self._reply(f"Not changed. {refusal}")
        done, error = agent_db.change_send_to(
            agent_db.AgWatch, number, chat, self.user_id, chosen, places
        )
        if not done:
            return self._reply(f"Not changed. {error}")
        events.watches_changed(chat)
        stays = " Its answer stays in this chat."
        return self._reply(f"Watch #{number} is changed.{also_line(chosen) or stays}")

    def _order(self, orderid: str) -> tuple[FoundOrder | None, str]:
        from services.orderstatus_service import get_order_status

        unread = f"Could not read order {orderid} now: try again in a moment."
        try:
            outcome = call_service(
                get_order_status,
                {"orderid": orderid, "strategy": ASSISTANT_NAME},
                api_key=self.api_key,
            )
        except Exception:
            logger.exception("Agent tool watch_order: could not read an order")
            return None, unread
        if not (isinstance(outcome, tuple) and len(outcome) == 3):
            return None, unread
        ok, response, status = outcome
        if not ok and status == 404:
            return None, f"No order {orderid} is in today's order book."
        order = order_watches.order_of(response) if ok else None
        if order is None:
            return None, unread
        found = FoundOrder(
            order_watches.state_of_order(order, response.get("mode")),
            paper=isinstance(response, Mapping) and response.get("mode") == "analyze",
        )
        if found.state.ended or found.paper:
            return found, ""
        try:
            reached = call_service(order_watches.updates_reach, str(self.user_id))
        except Exception:
            logger.exception("Agent tool watch_order: could not read whether updates reach")
            return None, unread
        return (found, "") if reached else (None, NO_UPDATES)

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
