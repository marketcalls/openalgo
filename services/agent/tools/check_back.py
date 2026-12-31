"""Coming back to this chat at a time the bot sets, to check on something then."""

from __future__ import annotations

from typing import Any

from database import agent_db
from services.agent import check_backs, events, report_delivery
from services.agent.prompts import wrap_tool_result
from services.agent.routines import ORIGIN as ROUTINE_ORIGIN
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit


class CheckBackToolkit(OpenAlgoToolkit):
    """Set, or drop, a time to come back to this chat."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(context, name=check_backs.TOOLKIT, tools=[self.check_back])

    def _reply(self, text: str) -> str:
        return wrap_tool_result(check_backs.TOOL, text)

    def check_back(
        self,
        note: str = "",
        at: str = "",
        in_minutes: int = 0,
        cancel: int = 0,
        send_to: list[str] | None = None,
        change: int = 0,
    ) -> str:
        """Come back to this chat later as a new turn, to look again at what the
        trader wants checked then, such as a level or an order. The trader sees it
        in the chat and can cancel it.

        Args:
            note: What to check then, in a few words.
            at: An IST time: HH:MM for the next one, or YYYY-MM-DD HH:MM.
            in_minutes: Minutes from now, instead of at.
            cancel: The number of a check-back you set here, to drop it.
            send_to: Only if asked: channels for its answer too (telegram,
                whatsapp, slack, discord; [] none).
            change: A check-back's number here, to change only its send_to.

        Returns:
            When you come back, or what was dropped or changed.
        """
        if not self.user_id or not isinstance(self.conversation_id, int):
            return self._reply("This turn has no chat to come back to.")
        if self.context.turn_origin == ROUTINE_ORIGIN:
            return self._reply(
                "A routine's run sets no check-backs: the routine runs again on its schedule."
            )
        if cancel:
            _done, error = agent_db.cancel_check_back(
                int(cancel), self.conversation_id, self.user_id
            )
            if error:
                return self._reply(error)
            events.check_backs_changed(self.conversation_id)
            return self._reply(f"Check-back #{int(cancel)} is cancelled.")
        if change:
            return self._change(int(change), send_to)
        now = check_backs.utcnow()
        try:
            due = check_backs.due_time(at, in_minutes, now)
            text = check_backs.checked_note(note)
            if send_to is None:
                also = report_delivery.apps_paired(self.user_id, self.conversation_id)
                places = report_delivery.direct_places(also)
            else:
                also = report_delivery.checked(send_to, user_id=self.user_id)
                places = report_delivery.places_for(also, self.user_id)
        except (check_backs.CheckBackRefusal, report_delivery.SendToRefused) as refusal:
            return self._reply(f"Not set. {refusal}")
        stored, error = agent_db.add_check_back(
            self.user_id,
            self.bot_id,
            self.conversation_id,
            text,
            due,
            {
                "trading_enabled": self.trading_enabled,
                "web_search": self.web_search,
                **agent_db.sending(also, places),
            },
        )
        if stored is None:
            return self._reply(f"Not set. {error}")
        events.check_backs_changed(self.conversation_id)
        return self._reply(
            f"Check-back #{stored['id']} is set for {check_backs.label(due)}. You come back "
            f"to this chat then; the trader can cancel it.{also_line(also)}"
        )

    def _change(self, number: int, send_to: Any) -> str:
        if send_to is None:
            return self._reply(
                "Not changed. Give send_to: the channels to also send its answer to, or [] for none."
            )
        stored = agent_db.send_to_stored(agent_db.AgCheckBack, number, self.user_id)
        try:
            chosen = report_delivery.checked(send_to, stored, self.user_id)
            places = report_delivery.places_for(chosen, self.user_id)
        except report_delivery.SendToRefused as refusal:
            return self._reply(f"Not changed. {refusal}")
        done, error = agent_db.change_send_to(
            agent_db.AgCheckBack, number, self.conversation_id, self.user_id, chosen, places
        )
        if not done:
            return self._reply(f"Not changed. {error}")
        events.check_backs_changed(self.conversation_id)
        stays = " Its answer stays in this chat."
        return self._reply(f"Check-back #{number} is changed.{also_line(chosen) or stays}")


def also_line(send_to: list[str]) -> str:
    """The sentence a reply ends with when an answer also goes to other channels."""
    if not send_to:
        return ""
    return f" Its answer is also sent to {report_delivery.labels(send_to)}."
