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

SECURITY: a routine is deleted only through ``routine_delete``, which waits
for the trader's approval of a card showing the routine as stored, whichever
bot it belongs to (:func:`delete_arguments`): a delete drops its run history
and cannot be undone.

SECURITY: a bot never turns its own trading back on. A routine set to place
orders no one approves (``routines.places_orders_unasked``) is resumed only
through ``routine_resume``, which waits for the trader's approval
(:func:`resume_arguments`). Changing its task, schedule or daily limit on AI
runs from a chat turns its trading on its own off.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from database import agent_db
from services.agent import (
    bots,
    events,
    inbox,
    routine_code,
    routine_kinds,
    routine_limits,
    routines,
)
from services.agent import routine_schedule as schedules
from services.agent.journal import DAY_ZONE as IST
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.tools.websearch import operator_history, operator_message

TOOL = "routine_manage"
CODE_TOOL = "routine_code"
RESUME_TOOL = "routine_resume"
DELETE_TOOL = "routine_delete"
DELETE_ASKS = (
    "The trader approves a delete first: call routine_delete with routine #{number}'s number."
)
RESUME_ASKS = (
    "Routine #{number} places orders on its own, so the trader approves its resume: "
    "call routine_resume with its number, or they resume it on the Automations page."
)
ONLY_CODE = (
    " Only its code{limit} changed: its name, task and schedule stay as they were; "
    "change those with routine_manage."
)
ACTIONS = ("list", "create", "change", "pause", "resume")
#: The ones of :data:`ACTIONS` that change nothing.
READ_ACTIONS = frozenset({"list"})
OTHER_BOTS_NOTE = (
    "Another bot's routine can be paused, resumed or deleted from here, never changed."
)
OTHER_BOTS_CHANGE = (
    "Routine #{number} is {bot}'s: from this chat it can only be paused, resumed or "
    "deleted. Change it on the Automations page or in a chat with {bot}."
)
OTHER_BOTS_TRADING = (
    "Routine #{number} is {bot}'s and places orders on its own, so only the trader "
    "resumes it: on the Automations page, or in a chat with {bot}."
)
KIND_WORDS = {"ai": "", "code": ", runs code", "check": ", checks first"}
SHOWN_TEXT_CHARS = routines.TASK_CHARS
CARD_CHANGED = (
    "What {tool} would do changed after the trader saw it, so nothing was changed. Call it "
    "again so the trader sees it as it is now."
)
CARD_UNSEEN = (
    "No card the trader approved came with this {tool} call, so nothing was changed. Call it "
    "again so the trader sees it."
)
NEW_CODE_ORDERS = (
    "It places no orders. Only you can turn that on, on the Automations page, after "
    "reading it; new code turns it off until you confirm again."
)
CHECK_ORDERS = "A check's code places no orders."
ORDERS_KEPT = (
    "This is the code it runs now, so Places orders stays on: it places orders without asking you."
)
ORDERS_OFF = (
    "It places no orders once saved: new code turns Places orders off until you confirm "
    "it again on the Automations page."
)

_APPROVED: ContextVar[list[tuple[str, dict[str, Any]]] | None] = ContextVar(
    "routine_cards_approved", default=None
)


@contextmanager
def approved_cards(cards: Iterable[tuple[str, Mapping[str, Any]]]) -> Iterator[None]:
    """Run ``routine_code`` and ``routine_resume`` calls under the cards the trader
    approved, as ``(tool, card)``, each card once.

    SECURITY: either tool runs only under a card approved for it, on an API turn
    and an engine's alike. It builds its card again from the call and from the
    routine it reads for the write, on that same read, and refuses a card that
    is not one of these, so approving runs exactly what was shown.

    The previous value is set back rather than reset by token, so this may wrap
    a generator another thread ends.
    """
    previous = _APPROVED.get()
    _APPROVED.set([(tool, dict(card)) for tool, card in cards])
    try:
        yield
    finally:
        _APPROVED.set(previous)


class RoutinesToolkit(OpenAlgoToolkit):
    """Make, change, pause and delete the routines of the bot this chat runs as.

    SECURITY: another bot's routines are listed, paused, resumed and deleted
    from here, never made, changed or given code, and one that places orders
    on its own is never resumed from here, so a bot never widens what another
    bot may do. Every delete waits for the trader's approval.
    """

    def __init__(self, context: ToolContext) -> None:
        self.bot_id = context.bot_id
        self.web_search = bool(context.web_search_enabled)
        super().__init__(
            context,
            name=routines.TOOLKIT,
            tools=[
                self.routine_manage,
                self.routine_code,
                self.routine_resume,
                self.routine_delete,
            ],
            requires_confirmation_tools=[CODE_TOOL, RESUME_TOOL, DELETE_TOOL],
        )

    def _reply(self, text: str, tool: str = TOOL) -> str:
        return wrap_tool_result(tool, text)

    def _refusal(self, text: str, tool: str = TOOL) -> str:
        """``text`` as the result of a call that changed nothing it was asked to."""
        return wrap_tool_result(tool, text, failed=True)

    def _line(self, routine: dict[str, Any]) -> str:
        state = "on" if routine["enabled"] else "paused"
        state += KIND_WORDS.get(routine.get("kind") or "ai", "")
        if (routine.get("options") or {}).get("may_trade"):
            state += ", places orders" if routine.get("kind") == "code" else ", trades on its own"
        return f"#{routine['id']} {routine['name']} ({state}): {routines.described(routine)}"

    def _refused(self, tool: str) -> str:
        """Why the call cannot change routines here; empty when it can."""
        if not self.user_id:
            return self._refusal("This chat has no trader, so it has no routines.", tool)
        if self.context.turn_origin is not None:
            return self._refusal("Routines change only when the trader asks in a chat.", tool)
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
        event: dict[str, str] | None = None,
        ai_runs_per_day: int = 0,
        watch_url: str = "",
    ) -> str:
        """Make a routine when the trader asks for a task on a schedule ("every weekday
        at 9:20, check my positions") or each time something happens ("whenever an order
        of mine is rejected, tell me why"). Each run is a new chat of yours that starts
        with the task. Only on the trader's own request in this chat. A routine started
        by a webhook (TradingView, Chartink and the like) is made on the Automations page,
        never here. list shows every bot's routines; another bot's can be paused
        or resumed, never changed. Delete with routine_delete.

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
            action: list, create, change, pause or resume.
            routine: The routine's number, for change, pause and resume.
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
            event: For an event routine, instead of a schedule. ``on``:
                order_placed, order_filled, order_rejected, order_cancelled or
                position_closed. ``symbol``: only that symbol, or empty for all.
                The orders you place yourself never start one.
            ai_runs_per_day: The most AI runs the routine may start in a day,
                1 to 1440, only when the trader asks for another limit; 24
                unless set. Runs past it that day are skipped. Changing it turns
                off trading on its own, as a new task or schedule does.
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
        if action == "delete":
            return self._reply(DELETE_ASKS.format(number=int(routine or 0)))
        if action not in ACTIONS:
            return self._refusal(f"{action!r} is not an action: {', '.join(ACTIONS)}.")
        if action == "list":
            return self._list()
        asked = _Asked(name, task, when or None, event, ai_runs_per_day)
        if action == "create":
            check = {"type": "url", "url": watch_url} if watch_url else None
            return self._create(asked, kind="check" if check else "ai", check=check)
        if watch_url:
            return self._refusal("A routine's page is set when it is made: make a new routine.")
        return self._change(action, int(routine or 0), asked)

    def routine_code(
        self,
        code: str,
        routine: int = 0,
        name: str = "",
        task: str = "",
        kind: str = "code",
        when: str = "",
        event: dict[str, str] | None = None,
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

        The script reads OpenAlgo through openalgo_routine.client(), the openalgo
        package's api, and a run an event or webhook started finds its details in
        openalgo_routine.call; read_sdk_guide has the rest. Its order calls are
        refused until the trader turns on Places orders on the Automations page after
        reading the code, and new code turns that off.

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
        called = {
            "code": code,
            "routine": routine,
            "name": name,
            "task": task,
            "kind": kind,
            "when": when,
            "event": event,
            "time_limit": time_limit,
        }
        if routine:
            ignored = any((name, task, when, event)) or str(kind or "code") != "code"
            return self._new_code(int(routine), called, ignored=ignored)
        _check_approved(CODE_TOOL, *_code_card(*_code_fields(called), None))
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

    def routine_delete(self, routine: int) -> str:
        """Delete a routine of the trader's, whichever bot's it is, when they ask in
        this chat. The trader approves this call first, on a card showing the routine.

        Args:
            routine: The routine's number.

        Returns:
            What was deleted, or why not.
        """
        refused = self._refused(DELETE_TOOL)
        if refused:
            return refused
        number = int(routine or 0)
        stored = agent_db.get_routine(number, str(self.user_id)) if number > 0 else None
        if stored is None:
            return self._refusal(f"No routine #{number} of yours. List them first.", DELETE_TOOL)
        card, unshown = _delete_card(number, stored, str(self.user_id))
        _check_approved(DELETE_TOOL, card, unshown)
        deleted, error = agent_db.delete_routine(
            number,
            str(self.user_id),
            unchanged=lambda now: _delete_card(number, now, str(self.user_id))[0] == card,
        )
        if not deleted:
            return self._refusal(f"Not deleted. {error}.", DELETE_TOOL)
        inbox.routine_removed(number)
        events.routines_changed()
        return self._reply(f"Deleted routine #{number}.", DELETE_TOOL)

    def _new_code(self, number: int, called: Mapping[str, Any], *, ignored: bool) -> str:
        owned = agent_db.get_routine(number, str(self.user_id)) if number else None
        if owned is None or owned["bot_id"] != self.bot_id:
            return self._refusal(f"No routine #{number} of yours. List them first.", CODE_TOOL)
        card = _code_card(*_code_fields(called), owned)
        _check_approved(CODE_TOOL, *card)
        code, time_limit = called["code"], called["time_limit"]
        wanted: dict[str, Any] = {"code": code}
        if time_limit:
            wanted["time_limit"] = time_limit
        try:
            values = routines.checked(
                wanted, creating=False, stored=owned, user_id=str(self.user_id)
            )
        except routines.RoutineRefusal as refusal:
            return self._refusal(f"Not saved. {refusal}", CODE_TOOL)
        changed, error = agent_db.update_routine(
            number,
            str(self.user_id),
            values,
            unchanged=lambda now: _code_card(*_code_fields(called), now) == card,
        )
        if changed is None:
            return self._refusal(f"Not saved. {error}", CODE_TOOL)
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
        found = agent_db.list_user_routines(str(self.user_id))
        if found is None:
            return self._reply("Could not read the routines.")
        if not found:
            return self._reply("You have no routines.")
        names = self._bot_names()
        lines: list[str] = []
        for bot_id, listed in _by_bot(found, self.bot_id):
            name = names.get(bot_id, "A removed bot")
            lines.append(f"{name} (this chat's bot):" if bot_id == self.bot_id else f"{name}'s:")
            lines.extend(self._line(routine) for routine in listed)
        if any(routine["bot_id"] != self.bot_id for routine in found):
            lines.append(OTHER_BOTS_NOTE)
        return self._reply("\n".join(lines))

    def _bot_names(self) -> dict[int | None, str]:
        names: dict[int | None, str] = {None: bots.builtin_name()}
        names.update({bot["id"]: bot["name"] for bot in agent_db.list_bots(str(self.user_id))})
        return names

    def _other_bots_refusal(
        self, action: str, number: int, stored: Mapping[str, Any], asked: _Asked, tool: str
    ) -> str:
        """Why a call may not touch another bot's routine; empty when it may."""
        bot = self._bot_names().get(stored["bot_id"], "another bot")
        if action == "resume" and routines.places_orders_unasked(stored):
            return self._refusal(OTHER_BOTS_TRADING.format(number=number, bot=bot), tool)
        if tool != TOOL or action not in ("pause", "resume") or asked.changes():
            return self._refusal(OTHER_BOTS_CHANGE.format(number=number, bot=bot), tool)
        return ""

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
            return self._refusal("Not made. Give a schedule or an event, not both.", tool)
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
            values = routines.checked(wanted, creating=True, typed=typed, user_id=str(self.user_id))
        except routines.RoutineRefusal as refusal:
            return self._refusal(f"Not made. {refusal}", tool)
        made, error = agent_db.create_routine(
            str(self.user_id), self.bot_id, self._with_search_words(values)
        )
        if made is None:
            return self._refusal(f"Not made. {error}", tool)
        events.routines_changed()
        return self._reply(
            f"Made {self._line(made)}.{self._when(made)} The trader can change it on the Automations page.",
            tool,
        )

    def _change(
        self, action: str, number: int, asked: _Asked, *, tool: str = TOOL, approved: bool = False
    ) -> str:
        owned = agent_db.get_routine(number, str(self.user_id)) if number else None
        if owned is None:
            return self._refusal(f"No routine #{number} of yours. List them first.", tool)
        if owned["bot_id"] != self.bot_id:
            refused = self._other_bots_refusal(action, number, owned, asked, tool)
            if refused:
                return refused
        card = _resume_card(number, owned)
        if tool == RESUME_TOOL:
            _check_approved(RESUME_TOOL, *card)
        if action == "resume" and not approved and routines.places_orders_unasked(owned):
            return self._reply(RESUME_ASKS.format(number=number), tool)
        wanted = asked.changes()
        if action in ("pause", "resume"):
            wanted["enabled"] = action == "resume"
        if not wanted:
            return self._refusal(
                "Nothing to change: give a name, a task, a schedule or an event.", tool
            )
        try:
            values = routines.checked(
                wanted, creating=False, stored=owned, user_id=str(self.user_id)
            )
        except routines.RoutineRefusal as refusal:
            return self._refusal(f"Not changed. {refusal}", tool)
        stopped = bool((owned.get("options") or {}).get("may_trade")) and any(
            field in values for field in ("task", "schedule", "ai_runs_per_day")
        )
        if stopped:
            values["options"] = routines.trades_alone_switched_off(owned["options"])
        changed, error = agent_db.update_routine(
            number,
            str(self.user_id),
            self._with_search_words(values),
            unchanged=(lambda now: _resume_card(number, now) == card) if approved else None,
        )
        if changed is None:
            return self._refusal(f"Not changed. {error}", tool)
        events.routines_changed()
        if stopped:
            return self._reply(
                f"Now {self._line(changed)}.{self._when(changed)} It no longer trades on its "
                "own: the trader turns that back on in the Automations page.",
                tool,
            )
        return self._reply(f"Now {self._line(changed)}.{self._when(changed)}", tool)


def _by_bot(
    found: Sequence[dict[str, Any]], first: int | None
) -> list[tuple[int | None, list[dict[str, Any]]]]:
    """``found`` grouped by bot, the bot ``first`` leading and the rest as they come."""
    groups: dict[int | None, list[dict[str, Any]]] = {}
    for routine in found:
        groups.setdefault(routine["bot_id"], []).append(routine)
    return sorted(groups.items(), key=lambda group: group[0] != first)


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
    named in the second value. ``orders`` says what saving does to Places
    orders, worked out as the save works it out.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for; its trader and bot own the
            routines it may show.

    Returns:
        ``({"code", "routine", "name", "task", "kind", "when", "event", "time_limit",
        "orders"}, the fields that cannot be shown whole)``.
    """
    shown, missing = _code_fields(tool_args)
    return _code_card(shown, missing, _chat_routine(shown["routine"], chat))


def _code_fields(tool_args: Any) -> tuple[dict[str, Any], list[str]]:
    """A ``routine_code`` call's own fields as its card shows them."""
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
        "kind": _shown_text(raw.get("kind"), "kind", missing).strip().lower() or "code",
        "when": _shown_text(raw.get("when"), "when", missing),
        "event": _shown_event(raw.get("event"), missing),
        "time_limit": _shown_number(raw.get("time_limit"), "time_limit", missing),
    }
    return shown, missing


def _code_card(
    shown: dict[str, Any], missing: list[str], stored: Mapping[str, Any] | None
) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``routine_code`` call whose own fields are ``shown``, for the
    routine it names as ``stored``."""
    if not shown["routine"]:
        return {
            **shown,
            "time_limit": shown["time_limit"] or routine_code.TIME_LIMIT,
            "orders": CHECK_ORDERS if shown["kind"] == "check" else NEW_CODE_ORDERS,
        }, missing
    when = _described(stored)
    if stored is None or when is None:
        return {**shown, "orders": ""}, [*missing, "routine"]
    return {
        **shown,
        "name": stored["name"],
        "task": stored["task"],
        "kind": stored["kind"],
        "when": when,
        "event": "",
        "time_limit": shown["time_limit"] or stored["time_limit"] or routine_code.TIME_LIMIT,
        "orders": _orders_after(stored, shown["code"]),
    }, missing


def _orders_after(stored: Mapping[str, Any], code: str) -> str:
    """What saving ``code`` as ``stored``'s code leaves Places orders at, in words;
    empty for a routine that takes no code."""
    if stored["kind"] != "code":
        return CHECK_ORDERS if stored["kind"] == "check" else ""
    after = routine_kinds.approval({"code": code}, {"code": code}, stored)
    if (after.get("options", stored.get("options")) or {}).get("may_trade"):
        return ORDERS_KEPT
    return ORDERS_OFF if routines.places_orders_unasked(stored) else NEW_CODE_ORDERS


def _chat_routine(number: int, chat: object) -> dict[str, Any] | None:
    """A routine of the chat's trader and bot; None when it is not theirs or cannot be read."""
    if number <= 0:
        return None
    return agent_db.shown_routine(number, *agent_db.chat_owner(chat))


def _described(stored: Mapping[str, Any] | None) -> str | None:
    """A routine's trigger in words; None when there is no routine or it cannot be described."""
    if stored is None:
        return None
    try:
        return routines.described(stored)
    except ValueError:
        return None


def resume_arguments(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """What the approval card shows for one ``routine_resume`` call, and what it could not show.

    Everything but the routine's number is read from the routine as stored,
    written by the server, never by the model.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for, as :func:`approval_arguments` takes it.

    Returns:
        ``({"routine", "name", "kind", "when", "task", "orders", "ai_runs_per_day"},
        ["routine"] when it is not the chat's or cannot be read)``. ``task`` is what an
        AI run is told, empty for code; ``ai_runs_per_day`` is 0 for code, which starts
        no AI run.
    """
    raw = tool_args if isinstance(tool_args, Mapping) else {}
    missing: list[str] = []
    number = _shown_number(raw.get("routine"), "routine", missing)
    shown, unshown = _resume_card(number, _chat_routine(number, chat))
    return shown, list(dict.fromkeys([*missing, *unshown]))


def _resume_card(number: int, stored: Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``routine_resume`` call for routine ``number``, stored as ``stored``."""
    when = _described(stored)
    if stored is None or when is None:
        return {
            "routine": number,
            "name": "",
            "kind": "",
            "when": "",
            "task": "",
            "orders": "",
            "ai_runs_per_day": 0,
        }, ["routine"]
    if not routines.places_orders_unasked(stored):
        orders = "It asks you before each order."
    elif stored["kind"] == "code":
        orders = "Its code places orders without asking you: Places orders is on."
    else:
        orders = "It trades on its own: its orders go out without asking you."
    return {
        "routine": number,
        "name": stored["name"],
        "kind": stored["kind"],
        "when": when,
        "task": "" if stored["kind"] == "code" else stored["task"],
        "orders": orders,
        "ai_runs_per_day": 0 if stored["kind"] == "code" else int(stored["ai_runs_per_day"]),
    }, []


def _check_approved(tool: str, shown: Mapping[str, Any], unshown: Sequence[str]) -> None:
    """Use up the approved card (:func:`approved_cards`) that ``shown`` is; refuse the
    call when it is none of them."""
    from agno.exceptions import RetryAgentRun

    approved = _APPROVED.get() or []
    card = (tool, dict(shown))
    if not unshown and card in approved:
        approved.remove(card)
        return
    seen = any(name == tool for name, _card in approved)
    raise RetryAgentRun((CARD_CHANGED if seen else CARD_UNSEEN).format(tool=tool))


def delete_arguments(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """What the approval card shows for one ``routine_delete`` call, and what it could not show.

    Everything but the routine's number is read from the routine as stored,
    any bot's of the chat's trader, never written by the model.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for; its trader owns the routines it may show.

    Returns:
        ``({"routine", "name", "bot", "kind", "when", "task"}, ["routine"] when it is
        not the trader's or cannot be read)``.
    """
    raw = tool_args if isinstance(tool_args, Mapping) else {}
    missing: list[str] = []
    number = _shown_number(raw.get("routine"), "routine", missing)
    user_id, _bot_id = agent_db.chat_owner(chat)
    stored = agent_db.get_routine(number, user_id) if user_id and number > 0 else None
    shown, unshown = _delete_card(number, stored, user_id or "")
    return shown, list(dict.fromkeys([*missing, *unshown]))


def _delete_card(
    number: int, stored: Mapping[str, Any] | None, user_id: str
) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``routine_delete`` call for routine ``number``, stored as ``stored``."""
    when = _described(stored)
    if stored is None or when is None:
        empty = {"routine": number, "name": "", "bot": "", "kind": "", "when": "", "task": ""}
        return empty, ["routine"]
    return {
        "routine": number,
        "name": stored["name"],
        "bot": _bot_name(stored["bot_id"], user_id),
        "kind": stored["kind"],
        "when": when,
        "task": "" if stored["kind"] == "code" else stored["task"],
    }, []


def _bot_name(bot_id: int | None, user_id: str) -> str:
    """The name of the trader's bot ``bot_id``; empty when it is gone or cannot be read."""
    try:
        bot = bots.by_id(bot_id, user_id)
    except bots.BotUnreadable:
        return ""
    return bot.name if bot is not None else ""


#: What the approval card of each tool here that waits for the trader shows, on
#: an API turn's confirm card and an engine's request card alike. Each tool runs
#: only under a card the trader approved (:func:`approved_cards`), checked on the
#: read it writes from.
APPROVAL_VIEWS: Mapping[str, Callable[[Any, object], tuple[dict[str, Any], list[str]]]] = {
    CODE_TOOL: approval_arguments,
    RESUME_TOOL: resume_arguments,
    DELETE_TOOL: delete_arguments,
}
