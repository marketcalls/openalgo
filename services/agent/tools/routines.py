"""The bot's routines: tasks it does on a schedule or on an event, each run in a new chat of its own.

A webhook routine is made on the Routines page only: its address is a
credential, and a chat never sees it.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from database import agent_db
from services.agent import events, routines
from services.agent import routine_schedule as schedules
from services.agent import routine_triggers as triggers
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.tools.websearch import operator_history, operator_message

TOOL = routines.TOOL
ACTIONS = ("list", "create", "change", "pause", "resume", "delete")

#: Set whole: agno 3.0.5 derives ``dict[str, Any]`` as an object whose every
#: value must be an empty object, which would tell a model a schedule cannot
#: hold a time.
SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "routine": {
            "type": "integer",
            "description": "The routine's number, for change, pause, resume and delete.",
        },
        "name": {"type": "string", "description": "A short name, for create or change."},
        "task": {
            "type": "string",
            "description": "What to do each run, in the trader's words, for create or change.",
        },
        "schedule": {
            "type": "object",
            "description": "For a scheduled routine. Times are IST.",
            "properties": {
                "kind": {"type": "string", "enum": list(schedules.KINDS)},
                "at": {
                    "type": "string",
                    "description": (
                        "YYYY-MM-DD HH:MM for once, HH:MM for daily, the first HH:MM for interval."
                    ),
                },
                "every_minutes": {
                    "type": "integer",
                    "minimum": schedules.MIN_EVERY,
                    "maximum": schedules.MAX_EVERY,
                    "description": "For interval.",
                },
                "until": {"type": "string", "description": "The last HH:MM, for interval."},
                "days": {
                    "type": "string",
                    "description": 'Weekday numbers, 1 Monday to 7 Sunday, such as "12345".',
                },
                "trading_days": {
                    "type": "boolean",
                    "description": "Only the days NSE trades.",
                },
            },
            "required": ["kind", "at"],
        },
        "event": {
            "type": "object",
            "description": (
                "For an event routine, instead of a schedule. The orders you place "
                "yourself never start one."
            ),
            "properties": {
                "on": {"type": "string", "enum": [event.on for event in triggers.EVENTS]},
                "symbol": {
                    "type": "string",
                    "description": "Only that symbol, or empty for all.",
                },
            },
            "required": ["on"],
        },
    },
    "required": ["action"],
}


class RoutinesToolkit(OpenAlgoToolkit):
    """Make, change, pause and delete the routines of the bot this chat runs as."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(context, name=routines.TOOLKIT, tools=[self.routine_manage])
        self.functions[TOOL].parameters = copy.deepcopy(dict(SCHEMA))

    def _reply(self, text: str) -> str:
        return wrap_tool_result(TOOL, text)

    def _line(self, routine: dict[str, Any]) -> str:
        state = "on" if routine["enabled"] else "paused"
        if (routine.get("options") or {}).get("may_trade"):
            state += ", trades on its own"
        return f"#{routine['id']} {routine['name']} ({state}): {routines.described(routine)}"

    def routine_manage(
        self,
        action: str,
        routine: int = 0,
        name: str = "",
        task: str = "",
        schedule: dict[str, Any] | None = None,
        event: dict[str, Any] | None = None,
    ) -> str:
        """Make a routine: a task run in a new chat of yours on a schedule ("every
        weekday at 9:20, check my positions") or each time something happens
        ("whenever an order of mine is rejected, tell me why"). Only at the trader's
        own request in this chat; a webhook routine is made on the Routines page.

        Args:
            action: One of :data:`ACTIONS`.
            routine: The routine's number, for change, pause, resume and delete.
            name: A short name, for create or change.
            task: What to do each run, in the trader's words, for create or change.
            schedule: For a scheduled routine, as :data:`SCHEMA` describes it.
            event: For an event routine, instead of a schedule, as
                :data:`SCHEMA` describes it.

        Returns:
            What changed, or the bot's routines.
        """
        if not self.user_id:
            return self._reply("This chat has no trader, so it has no routines.")
        if self.context.turn_origin is not None:
            return self._reply("Routines change only when the trader asks in a chat.")
        action = str(action or "").strip().lower()
        if action not in ACTIONS:
            return self._reply(f"{action!r} is not an action: {', '.join(ACTIONS)}.")
        if action == "list":
            return self._list()
        if action == "create":
            return self._create(name, task, schedule, event)
        return self._change(action, int(routine or 0), name, task, schedule, event)

    def _list(self) -> str:
        found = agent_db.list_routines(str(self.user_id), self.bot_id)
        if found is None:
            return self._reply("Could not read the routines.")
        if not found:
            return self._reply("You have no routines.")
        return self._reply("\n".join(self._line(routine) for routine in found))

    def _with_search_words(self, values: dict[str, Any]) -> dict[str, Any]:
        return routines.with_search_words(
            values, operator_message(self.context), operator_history(self.context)
        )

    def _create(
        self,
        name: str,
        task: str,
        schedule: dict[str, Any] | None,
        event: dict[str, Any] | None,
    ) -> str:
        if schedule is not None and event is not None:
            return self._reply("Not made. Give a schedule or an event, not both.")
        try:
            values = routines.checked(
                {
                    "name": name,
                    "task": task,
                    "trigger": "event" if event is not None else "schedule",
                    "schedule": schedule,
                    "event": event,
                    "options": {"web_search": self.web_search, "trading_enabled": False},
                },
                creating=True,
            )
        except routines.RoutineRefusal as refusal:
            return self._reply(f"Not made. {refusal}")
        made, error = agent_db.create_routine(
            str(self.user_id), self.bot_id, self._with_search_words(values)
        )
        if made is None:
            return self._reply(f"Not made. {error}")
        events.routines_changed()
        return self._reply(f"Made {self._line(made)}. The trader can change it in your panel.")

    def _change(
        self,
        action: str,
        number: int,
        name: str,
        task: str,
        schedule: dict[str, Any] | None,
        event: dict[str, Any] | None,
    ) -> str:
        owned = agent_db.get_routine(number, str(self.user_id)) if number else None
        if owned is None or owned["bot_id"] != self.bot_id:
            return self._reply(f"No routine #{number} of yours. List them first.")
        if action == "delete":
            agent_db.delete_routine(number, str(self.user_id))
            events.routines_changed()
            return self._reply(f"Deleted routine #{number}.")
        asked: dict[str, Any] = {}
        if action in ("pause", "resume"):
            asked["enabled"] = action == "resume"
        if name:
            asked["name"] = name
        if task:
            asked["task"] = task
        if schedule is not None:
            asked["schedule"] = schedule
        if event is not None:
            asked["event"] = event
        if not asked:
            return self._reply("Nothing to change: give a name, a task, a schedule or an event.")
        try:
            values = routines.checked(asked, creating=False, trigger=owned["trigger"])
        except routines.RoutineRefusal as refusal:
            return self._reply(f"Not changed. {refusal}")
        stopped = bool((owned.get("options") or {}).get("may_trade")) and (
            "task" in values or "schedule" in values
        )
        if stopped:
            values["options"] = routines.trades_alone_switched_off(owned["options"])
        changed, error = agent_db.update_routine(
            number, str(self.user_id), self._with_search_words(values)
        )
        if changed is None:
            return self._reply(f"Not changed. {error}")
        events.routines_changed()
        if stopped:
            return self._reply(
                f"Now {self._line(changed)}. It no longer trades on its own: the trader "
                "turns that back on in the Routines page."
            )
        return self._reply(f"Now {self._line(changed)}.")
