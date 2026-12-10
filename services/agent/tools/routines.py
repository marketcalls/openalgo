"""The bot's routines: tasks it does on a schedule or on an event, each run in a new chat of its own.

A webhook routine is made on the Automations page only: its address is a
credential, and a chat never sees it.

Python the bot writes for a routine is saved only through ``routine_code``,
which waits for the trader's approval with the code shown, and it never places
orders: the trader turns that on, after reading the code, on the Automations
page. A page a check watches must be one the trader typed in the chat
(``routine_pages``).

SECURITY: the trader approves exactly the code that is saved. Its approval
card shows the whole code as the call carries it, never redacted or cut
(:func:`approval_arguments`); a field it cannot show whole keeps Approve
disabled, and a chat app never approves it. New code for a routine is shown
with that routine's stored schedule, task and time limit, which is what it
will run with.

SECURITY: a bot never turns its own trading back on. A routine set to place
orders no one approves (``routines.places_orders_unasked``) is resumed only
through ``routine_resume``, which waits for the trader's approval
(:func:`resume_arguments`).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from database import agent_db
from services.agent import events, routine_code, routine_limits, routines
from services.agent import routine_schedule as schedules
from services.agent.journal import DAY_ZONE as IST
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.tools.websearch import operator_history, operator_message

TOOL = "routine_manage"
CODE_TOOL = "routine_code"
RESUME_TOOL = "routine_resume"
RESUME_ASKS = (
    "Routine #{number} places orders on its own, so the trader approves its resume: "
    "call routine_resume with its number, or they resume it on the Automations page."
)
ONLY_CODE = (
    " Only its code{limit} changed: its name, task and schedule stay as they were; "
    "change those with routine_manage."
)
ACTIONS = ("list", "create", "change", "pause", "resume", "delete")
KIND_WORDS = {"ai": "", "code": ", runs code", "check": ", checks first"}
SHOWN_TEXT_CHARS = routines.TASK_CHARS


class RoutinesToolkit(OpenAlgoToolkit):
    """Make, change, pause and delete the routines of the bot this chat runs as."""

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(
            context,
            name=routines.TOOLKIT,
            tools=[self.routine_manage, self.routine_code, self.routine_resume],
            requires_confirmation_tools=[CODE_TOOL, RESUME_TOOL],
        )

    def _reply(self, text: str, tool: str = TOOL) -> str:
        return wrap_tool_result(tool, text)

    def _line(self, routine: dict[str, Any]) -> str:
        state = "on" if routine["enabled"] else "paused"
        state += KIND_WORDS.get(routine.get("kind") or "ai", "")
        if (routine.get("options") or {}).get("may_trade"):
            state += ", places orders" if routine.get("kind") == "code" else ", trades on its own"
        return f"#{routine['id']} {routine['name']} ({state}): {routines.described(routine)}"

    def _refused(self, tool: str) -> str:
        """Why the call cannot change routines here; empty when it can."""
        if not self.user_id:
            return self._reply("This chat has no trader, so it has no routines.", tool)
        if self.context.turn_origin is not None:
            return self._reply("Routines change only when the trader asks in a chat.", tool)
        return ""

    def _when(self, routine: dict[str, Any]) -> str:
        """A scheduled routine's next times and how often it runs the AI, for the reply."""
        if routine.get("trigger") != "schedule":
            return ""
        now = routines.utcnow()
        upcoming = routines.next_times(routine, now, routines.PREVIEW_TIMES)
        text = (
            f" Next: {', '.join(_ist(moment) for moment in upcoming)}."
            if upcoming
            else " It has no time ahead."
        )
        busiest = schedules.busiest_day(schedules.checked(routine["schedule"]))
        limit = int(routine.get("ai_runs_per_day") or routine_limits.DEFAULT)
        if busiest > limit and routine.get("kind", "ai") == "ai":
            text += (
                f" It comes due up to {busiest} times a day and starts at most {limit} AI runs "
                "a day, so the rest of each day's runs are skipped."
            )
        return text

    def routine_manage(
        self,
        action: str,
        routine: int = 0,
        name: str = "",
        task: str = "",
        when: str = "",
        schedule: dict[str, Any] | None = None,
        event: dict[str, Any] | None = None,
        ai_runs_per_day: int = 0,
        watch_url: str = "",
    ) -> str:
        """Make a routine when the trader asks for a task on a schedule ("every weekday
        at 9:20, check my positions") or each time something happens ("whenever an order
        of mine is rejected, tell me why"). Each run is a new chat of yours that starts
        with the task. Only on the trader's own request in this chat. A routine started
        by a webhook (TradingView, Chartink and the like) is made on the Automations page,
        never here.

        Pick what runs. An AI routine (this tool) is a turn of yours each run: for
        judgement, reading the news, web research. To watch something, a check
        then AI routine is cheaper: give ``watch_url`` and you wake, with what changed
        on the page, only when it changes; a check written as Python goes through
        routine_code. For deterministic work (a fixed calculation, a report from the
        API, an order rule) write a code routine with routine_code instead: it runs
        no model at all.

        Resuming a routine that places orders on its own goes through routine_resume,
        which the trader approves.

        Args:
            action: list, create, change, pause, resume or delete.
            routine: The routine's number, for change, pause, resume and delete.
            name: A short name, for create or change.
            task: What to do each run, in the trader's words, for create or change.
            when: The schedule in words or as a cron line, all in IST, for a
                scheduled routine: "every 15m", "every minute from 9:15 to 15:30
                on trading days", "weekdays at 9:15", "every monday 9am",
                "monday, wednesday at 9am", "in 30m", "tomorrow at 9:15",
                "2026-12-15 09:15", or a cron line "0 8 * * MON-FRI" (minute hour
                day month weekday). End with "on trading days" for only the days
                NSE trades, and with "5 times" to stop after five runs. The
                finest step is one minute.
            schedule: The same as fields, instead of ``when``. ``kind``: once,
                daily, interval or cron. ``at``, IST: YYYY-MM-DD HH:MM for once,
                HH:MM for daily, the first HH:MM for interval. ``days``: weekday
                numbers, 1 Monday to 7 Sunday, such as "12345".
                ``every_minutes`` (1 to 720) and ``until`` (the last HH:MM) for
                interval. ``cron`` for cron. ``trading_days``: true for only the
                days NSE trades. ``repeat``: how many runs before it stops.
            event: For an event routine, instead of a schedule. ``on``:
                order_placed, order_filled, order_rejected, order_cancelled or
                position_closed. ``symbol``: only that symbol, or empty for all.
                The orders you place yourself never start one.
            ai_runs_per_day: The most AI runs the routine may start in a day,
                1 to 1440, only when the trader asks for another limit; 24
                unless set. Runs past it that day are skipped.
            watch_url: For create only: the address of a page to watch, which
                the trader typed in this chat. The routine reads it on its
                schedule and wakes you with the task and what changed only
                when its words change. Needs a schedule.

        Returns:
            What changed with the rule and its next times, or the bot's routines.
        """
        refused = self._refused(TOOL)
        if refused:
            return refused
        action = str(action or "").strip().lower()
        if action not in ACTIONS:
            return self._reply(f"{action!r} is not an action: {', '.join(ACTIONS)}.")
        if action == "list":
            return self._list()
        if when and schedule is not None:
            return self._reply("Give the schedule once: in words as when, or as schedule.")
        asked = _Asked(name, task, when or schedule, event, ai_runs_per_day)
        if action == "create":
            check = {"type": "url", "url": watch_url} if watch_url else None
            return self._create(asked, kind="check" if check else "ai", check=check)
        if watch_url:
            return self._reply("A routine's page is set when it is made: make a new routine.")
        return self._change(action, int(routine or 0), asked)

    def routine_code(
        self,
        code: str,
        routine: int = 0,
        name: str = "",
        task: str = "",
        kind: str = "code",
        when: str = "",
        event: dict[str, Any] | None = None,
        time_limit: int = 0,
    ) -> str:
        """Save Python for a routine: a new code routine or check, or new code for one.
        The trader approves this call with the code shown before anything is saved.

        A code routine runs your Python on its schedule or event, with no model: what
        it prints is sent to the trader as a run's answer (the chat, the inbox, their
        alert channels), and printing nothing sends nothing. Use it for deterministic
        work. A check (kind "check") runs the Python first on each scheduled time, free,
        and wakes you with the task only when it says so: its last printed line
        {"wake": true, "context": "what it found"} wakes you with the context, and
        {"wake": false} wakes nobody. Without such a line, printing nothing wakes nobody
        and printing anything wakes you with it.

        The script reads OpenAlgo through the openalgo_routine module: client =
        openalgo_routine.client() is the openalgo package's api, with a key that works
        only while the run lasts. The run gets no environment variables of OpenAlgo's.
        Its order calls are refused unless the trader turns on Places orders for the
        routine on the Automations page after reading its code; you cannot turn that
        on, and new code turns it off until they confirm again. Even then each order
        call meets your own order limits, exactly as your order tools do, a basket's
        legs count one each toward 10 order calls a run, a run that starts more than 5
        minutes late places none, and only placeorder, basketorder, modifyorder,
        cancelorder, cancelgttorder, cancelallorder and closeposition are allowed.
        A run that started from an event or a webhook finds its details in
        openalgo_routine.call.

        Args:
            code: The whole Python script.
            routine: The routine's number, to replace its code; 0 to make one.
            name: A short name, to make one.
            task: For a check, what to do when it wakes you; for code, what it does in
                a sentence.
            kind: code or check, to make one.
            when: The schedule in words or as a cron line, as routine_manage takes it.
            event: For a code routine started by an event, as routine_manage takes it.
            time_limit: Seconds a run may take, 5 to 900; 60 unless set.

        Returns:
            What was saved, or why not.
        """
        refused = self._refused(CODE_TOOL)
        if refused:
            return refused
        if routine:
            ignored = any((name, task, when, event)) or str(kind or "code") != "code"
            return self._new_code(int(routine), code, time_limit, ignored=ignored)
        asked = _Asked(name, task, when or None, event, 0)
        kind = str(kind or "code").strip().lower()
        extra: dict[str, Any] = {"code": code}
        if time_limit:
            extra["time_limit"] = time_limit
        check = {"type": "code"} if kind == "check" else None
        return self._create(asked, kind=kind, check=check, extra=extra, tool=CODE_TOOL)

    def routine_resume(self, routine: int) -> str:
        """Resume a paused routine that places orders on its own: code whose Places
        orders is on, or an AI routine the trader lets trade on its own. The trader
        approves this call first. Resume any other routine with routine_manage.

        Args:
            routine: The routine's number.

        Returns:
            The routine as it now is, or why it was not resumed.
        """
        refused = self._refused(RESUME_TOOL)
        if refused:
            return refused
        asked = _Asked("", "", None, None, 0)
        return self._change("resume", int(routine or 0), asked, tool=RESUME_TOOL, approved=True)

    def _new_code(self, number: int, code: str, time_limit: int, *, ignored: bool) -> str:
        owned = agent_db.get_routine(number, str(self.user_id)) if number else None
        if owned is None or owned["bot_id"] != self.bot_id:
            return self._reply(f"No routine #{number} of yours. List them first.", CODE_TOOL)
        wanted: dict[str, Any] = {"code": code}
        if time_limit:
            wanted["time_limit"] = time_limit
        try:
            values = routines.checked(wanted, creating=False, stored=owned)
        except routines.RoutineRefusal as refusal:
            return self._reply(f"Not saved. {refusal}", CODE_TOOL)
        changed, error = agent_db.update_routine(number, str(self.user_id), values)
        if changed is None:
            return self._reply(f"Not saved. {error}", CODE_TOOL)
        events.routines_changed()
        text = f"Saved new code for {self._line(changed)}."
        if ignored:
            text += ONLY_CODE.format(limit=" and time limit" if time_limit else "")
        if (owned.get("options") or {}).get("may_trade") and not (changed.get("options") or {}).get(
            "may_trade"
        ):
            text += (
                " It no longer places orders: the trader reads the new code and turns that "
                "back on in the Automations page."
            )
        return self._reply(text, CODE_TOOL)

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
        asked: _Asked,
        *,
        kind: str = "ai",
        check: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
        tool: str = TOOL,
    ) -> str:
        if asked.schedule is not None and asked.event is not None:
            return self._reply("Not made. Give a schedule or an event, not both.", tool)
        wanted: dict[str, Any] = {
            "name": asked.name,
            "task": asked.task,
            "trigger": "event" if asked.event is not None else "schedule",
            "schedule": asked.schedule,
            "event": asked.event,
            "options": {"web_search": self.web_search, "trading_enabled": False},
            "kind": kind,
            "check": check,
            **(extra or {}),
        }
        if asked.ai_runs_per_day:
            wanted["ai_runs_per_day"] = asked.ai_runs_per_day
        typed = "\n".join((operator_message(self.context), operator_history(self.context)))
        try:
            values = routines.checked(wanted, creating=True, typed=typed)
        except routines.RoutineRefusal as refusal:
            return self._reply(f"Not made. {refusal}", tool)
        made, error = agent_db.create_routine(
            str(self.user_id), self.bot_id, self._with_search_words(values)
        )
        if made is None:
            return self._reply(f"Not made. {error}", tool)
        events.routines_changed()
        return self._reply(
            f"Made {self._line(made)}.{self._when(made)} The trader can change it on the Automations page.",
            tool,
        )

    def _change(
        self, action: str, number: int, asked: _Asked, *, tool: str = TOOL, approved: bool = False
    ) -> str:
        owned = agent_db.get_routine(number, str(self.user_id)) if number else None
        if owned is None or owned["bot_id"] != self.bot_id:
            return self._reply(f"No routine #{number} of yours. List them first.", tool)
        if action == "delete":
            agent_db.delete_routine(number, str(self.user_id))
            events.routines_changed()
            return self._reply(f"Deleted routine #{number}.", tool)
        if action == "resume" and not approved and routines.places_orders_unasked(owned):
            return self._reply(RESUME_ASKS.format(number=number), tool)
        wanted = asked.changes()
        if action in ("pause", "resume"):
            wanted["enabled"] = action == "resume"
        if not wanted:
            return self._reply(
                "Nothing to change: give a name, a task, a schedule or an event.", tool
            )
        try:
            values = routines.checked(wanted, creating=False, stored=owned)
        except routines.RoutineRefusal as refusal:
            return self._reply(f"Not changed. {refusal}", tool)
        stopped = bool((owned.get("options") or {}).get("may_trade")) and (
            "task" in values or "schedule" in values
        )
        if stopped:
            values["options"] = routines.trades_alone_switched_off(owned["options"])
        changed, error = agent_db.update_routine(
            number, str(self.user_id), self._with_search_words(values)
        )
        if changed is None:
            return self._reply(f"Not changed. {error}", tool)
        events.routines_changed()
        if stopped:
            return self._reply(
                f"Now {self._line(changed)}.{self._when(changed)} It no longer trades on its "
                "own: the trader turns that back on in the Automations page.",
                tool,
            )
        return self._reply(f"Now {self._line(changed)}.{self._when(changed)}", tool)


def _ist(moment: datetime) -> str:
    local = moment.replace(tzinfo=UTC).astimezone(IST)
    return f"{local:%H:%M} IST on {local:%a} {local.day} {local:%b}"


@dataclass(frozen=True)
class _Asked:
    """What a call asked to set on a routine."""

    name: str
    task: str
    schedule: str | dict[str, Any] | None
    event: dict[str, Any] | None
    ai_runs_per_day: int

    def changes(self) -> dict[str, Any]:
        """The fields a change sets: the ones given."""
        found: dict[str, Any] = {}
        if self.name:
            found["name"] = self.name
        if self.task:
            found["task"] = self.task
        if self.schedule is not None:
            found["schedule"] = self.schedule
        if self.event is not None:
            found["event"] = self.event
        if self.ai_runs_per_day:
            found["ai_runs_per_day"] = self.ai_runs_per_day
        return found


def _shown_text(value: Any, name: str, missing: list[str]) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        missing.append(name)
        return ""
    if len(value) > SHOWN_TEXT_CHARS:
        missing.append(name)
        return value[:SHOWN_TEXT_CHARS]
    return value


def _shown_number(value: Any, name: str, missing: list[str]) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        missing.append(name)
        return 0
    return value


def _shown_event(value: Any, missing: list[str]) -> str:
    if value is None:
        return ""
    if not isinstance(value, Mapping):
        missing.append("event")
        return ""
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > SHOWN_TEXT_CHARS:
        missing.append("event")
        return text[:SHOWN_TEXT_CHARS]
    return text


def approval_arguments(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """What the approval card shows for one ``routine_code`` call, and what it could not show.

    SECURITY: the code is shown exactly as it would be saved, never redacted.
    Code past ``routine_code.CODE_CHARS``, a text past
    :data:`SHOWN_TEXT_CHARS`, or a field of the wrong type is named in the
    second value, which keeps Approve disabled; the tool refuses such a call
    after any approval too.

    New code for a routine (``routine`` set) keeps that routine's name, task,
    kind and trigger, whatever else the call carries, so those are shown as
    stored, with the time limit the call sets or else the stored one; a
    routine that is not the chat's trader's and bot's, or cannot be read, is
    named in the second value.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for; its trader and bot own the
            routines it may show.

    Returns:
        ``({"code", "routine", "name", "task", "kind", "when", "event", "time_limit"},
        the fields that cannot be shown whole)``.
    """
    raw = tool_args if isinstance(tool_args, Mapping) else {}
    missing: list[str] = []
    code = raw.get("code")
    if not isinstance(code, str) or not code.strip():
        missing.append("code")
        code = code if isinstance(code, str) else ""
    elif len(code) > routine_code.CODE_CHARS:
        missing.append("code")
        code = code[: routine_code.CODE_CHARS]
    shown = {
        "code": code,
        "routine": _shown_number(raw.get("routine"), "routine", missing),
        "name": _shown_text(raw.get("name"), "name", missing),
        "task": _shown_text(raw.get("task"), "task", missing),
        "kind": _shown_text(raw.get("kind"), "kind", missing) or "code",
        "when": _shown_text(raw.get("when"), "when", missing),
        "event": _shown_event(raw.get("event"), missing),
        "time_limit": _shown_number(raw.get("time_limit"), "time_limit", missing),
    }
    if shown["routine"]:
        return _as_stored(shown, missing, chat)
    shown["time_limit"] = shown["time_limit"] or routine_code.TIME_LIMIT
    return shown, missing


def _stored(number: int, chat: object) -> tuple[dict[str, Any] | None, str]:
    """A routine of the chat's trader and bot as a card names it, and its trigger in words.

    None when it is not theirs or cannot be read.
    """
    if number <= 0:
        return None, ""
    stored = agent_db.shown_routine(number, *agent_db.chat_owner(chat))
    if stored is None:
        return None, ""
    try:
        return stored, routines.described(stored)
    except ValueError:
        return None, ""


def _as_stored(
    shown: dict[str, Any], missing: list[str], chat: object
) -> tuple[dict[str, Any], list[str]]:
    stored, when = _stored(shown["routine"], chat)
    if stored is None:
        return shown, [*missing, "routine"]
    return {
        **shown,
        "name": stored["name"],
        "task": stored["task"],
        "kind": stored["kind"],
        "when": when,
        "event": "",
        "time_limit": shown["time_limit"] or stored["time_limit"] or routine_code.TIME_LIMIT,
    }, missing


def resume_arguments(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """What the approval card shows for one ``routine_resume`` call, and what it could not show.

    Everything but the routine's number is read from the routine as stored,
    written by the server, never by the model.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for, as :func:`approval_arguments` takes it.

    Returns:
        ``({"routine", "name", "kind", "when", "orders"}, ["routine"] when it is not
        the chat's or cannot be read)``.
    """
    raw = tool_args if isinstance(tool_args, Mapping) else {}
    missing: list[str] = []
    number = _shown_number(raw.get("routine"), "routine", missing)
    stored, when = _stored(number, chat)
    if stored is None:
        return {"routine": number, "name": "", "kind": "", "when": "", "orders": ""}, ["routine"]
    if not routines.places_orders_unasked(stored):
        orders = "It asks you before each order."
    elif stored["kind"] == "code":
        orders = "Its code places orders without asking you: Places orders is on."
    else:
        orders = "It trades on its own: its orders go out without asking you."
    shown = {
        "routine": number,
        "name": stored["name"],
        "kind": stored["kind"],
        "when": when,
        "orders": orders,
    }
    return shown, missing


#: What the approval card of each tool here that waits for the trader shows, on
#: an API turn's confirm card and an engine's request card alike.
APPROVAL_VIEWS: Mapping[str, Callable[[Any, object], tuple[dict[str, Any], list[str]]]] = {
    CODE_TOOL: approval_arguments,
    RESUME_TOOL: resume_arguments,
}
