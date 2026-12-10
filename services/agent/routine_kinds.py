"""What a routine's run does: a turn of its bot, its own code, or a check that wakes the bot.

- ``ai``: a turn of the bot with the task (``routines``).
- ``code``: the routine's Python runs in a process of its own
  (``routine_code``). What it prints is the result, delivered as a turn's
  answer is: a chat of the run's own, the inbox, the bot's alert channels. A
  run that prints nothing, and makes no order call, says nothing. It is not a
  turn, so the daily limit on AI runs never counts it.
- ``check``: on each scheduled time a check runs first, free, and the bot
  wakes with the task and what the check found only when the check says so.
  Only woken runs count against the daily limit. The check is the routine's
  Python, or a page it watches (``routine_pages``).

A check's Python speaks through its last printed line that is not blank: a
JSON object with ``wake`` decides, ``{"wake": true, "context": "..."}`` waking
the bot with ``context`` (or, without one, with what it printed before that
line) and ``{"wake": false}`` waking nobody. Without such a line, printing
nothing wakes nobody and printing anything wakes the bot with what it printed.

The kind and the trigger are set when a routine is made, and a check runs on a
schedule only.

SECURITY: a code routine's run places orders only when :func:`order_refusal`
is empty: the trader turned on Places orders on the Automations page after
reading its code, the code is still the code they confirmed, its schedule
started the run no more than ``routine_trading.ON_TIME`` late, and its bot
may place orders and does not trade on paper. It is read again for every
order call (:func:`fresh_refusal`), so turning any of it off stops the next
call. A check's Python never places orders, and the turn a check wakes never
trades on its own. The refusal is the run key's (``routine_keys``), so the
script's order calls are refused at the API whatever the script does; the
calls it lets through still meet the agent's order guard (``routine_orders``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from database import agent_db
from services.agent import bots, routine_code, routine_pages, routine_trading

KINDS = agent_db.ROUTINE_KINDS
CHECK_TYPES = ("code", "url")

CHECKS_READ = "A check reads; it does not place orders."
NOT_ALLOWED = (
    "This routine may not place orders: turn on Places orders for it on the Automations page."
)
NOT_CONFIRMED = (
    "Its code changed since the trader confirmed it, so it places no orders until they "
    "confirm the new code on the Automations page."
)
ONLY_SCHEDULED = "Only its scheduled runs place orders; this run ran without them."
BOT_MAY_NOT = "Its bot may not place orders: turn on May place orders in the bot's details first."
PAPER_BOT = "Its bot trades on paper, and a routine's code cannot send orders to the sandbox."
BOT_UNREAD = "Its bot could not be read, so its orders are refused."
ROUTINE_UNREAD = "The routine could not be read, so its orders are refused."
PAGE_HAS_NO_CODE = (
    "This routine watches a page, so it has no code to change: make a new routine for code."
)
CONFIRM = "Read its code and confirm it before it places orders."


class KindRefusal(ValueError):
    """A routine's kind or its parts as asked cannot be stored; the message says why."""


def kind_of(values: Mapping[str, Any], stored: Mapping[str, Any] | None) -> str:
    """The kind ``values`` asks for, or the stored one; it is set when the routine is made.

    Raises:
        KindRefusal: It is not a kind, or differs from the stored one.
    """
    kept = None if stored is None else str(stored.get("kind") or "ai")
    asked = str(values.get("kind") or kept or "ai").strip().lower()
    if kept is not None and asked != kept:
        raise KindRefusal("A routine's kind is set when it is made: make a new routine.")
    if asked not in KINDS:
        raise KindRefusal("kind is ai, code or check.")
    return asked


def options_asked(kind: str, raw: Any) -> Any:
    """The options as ``routines`` reads them: a code routine's one switch, Places orders."""
    if kind != "code":
        return raw
    places = isinstance(raw, Mapping) and raw.get("may_trade") is True
    return {"web_search": False, "trading_enabled": places, "may_trade": places}


def checked(
    values: Mapping[str, Any],
    *,
    creating: bool,
    stored: Mapping[str, Any] | None,
    trigger: str,
    typed: str | None = None,
) -> dict[str, Any]:
    """The kind fields of ``values`` a routine stores: kind, code, check and time limit.

    Args:
        values: The fields asked for.
        creating: Whether the routine is being made.
        stored: The routine as stored, when changing one.
        trigger: Its trigger.
        typed: What the trader typed, which a watched page's address must be
            in; None when the trader typed the address itself, as on the page.

    Raises:
        KindRefusal: A field is missing, does not fit the kind, or the code
            does not compile.
    """
    kind = kind_of(values, None if creating else stored)
    found: dict[str, Any] = {"kind": kind} if creating else {}
    if kind == "ai":
        for name in ("code", "check", "time_limit"):
            if values.get(name) is not None:
                raise KindRefusal(f"Only a code routine or a check has {name.replace('_', ' ')}.")
        return found
    if kind == "check" and trigger != "schedule":
        raise KindRefusal("A check runs on a schedule: give it one.")
    if kind == "code" and values.get("check") is not None:
        raise KindRefusal("Only a check routine has a check.")
    if kind == "check" and (creating or "check" in values):
        found["check_spec"] = _check_spec(values.get("check"), typed)
    spec = found.get("check_spec") or (stored or {}).get("check") or {}
    if spec.get("type") == "url" and values.get("code") is not None:
        raise KindRefusal(PAGE_HAS_NO_CODE)
    with_code = kind == "code" or spec.get("type") == "code"
    try:
        if with_code and (creating or "code" in values or "check_spec" in found):
            found["code"] = routine_code.checked_code(
                values["code"] if "code" in values else (stored or {}).get("code")
            )
        elif not with_code and (creating or "check_spec" in found):
            found["code"] = None
        if "time_limit" in values:
            found["time_limit"] = routine_code.checked_time_limit(values["time_limit"])
    except routine_code.CodeRefusal as refusal:
        raise KindRefusal(str(refusal)) from None
    return found


def _check_spec(raw: Any, typed: str | None) -> dict[str, str]:
    if not isinstance(raw, Mapping) or raw.get("type") not in CHECK_TYPES:
        raise KindRefusal('A check is {"type": "code"} or {"type": "url", "url": "..."}.')
    if raw["type"] == "code":
        return {"type": "code"}
    url = str(raw.get("url") or "")
    try:
        address = routine_pages.checked_url(url, url if typed is None else typed)
    except routine_pages.PageRefusal as refusal:
        raise KindRefusal(str(refusal)) from None
    return {"type": "url", "url": address}


def approval(
    values: Mapping[str, Any],
    found: Mapping[str, Any],
    stored: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The approval fields a code routine's change stores.

    A routine lets its code place orders only with the trader's confirmation of
    the code as it is: ``confirm_code`` in ``values`` must be that code. A change
    to the code without it turns Places orders off; asking to turn it on without
    it is refused.

    Args:
        values: The fields asked for, ``confirm_code`` among them.
        found: The checked fields, ``kind``, ``code`` and ``options`` among them.
        stored: The routine as stored, when changing one.

    Raises:
        KindRefusal: Places orders asked for without confirming the code.
    """
    stored = stored or {}
    if found.get("kind", stored.get("kind")) != "code":
        return {}
    code = found["code"] if "code" in found else stored.get("code")
    changed = "code" in found and found["code"] != stored.get("code")
    options = found.get("options")
    wants = bool((options if options is not None else stored.get("options") or {}).get("may_trade"))
    if not wants:
        return {"approved_code": None} if stored.get("code_approved") or not stored else {}
    if stored.get("code_approved") and not changed:
        return {}
    if values.get("confirm_code") == code:
        return {"approved_code": agent_db.code_digest(code)}
    if (
        options is not None
        and options.get("may_trade")
        and "may_trade" in (values.get("options") or {})
    ):
        raise KindRefusal(CONFIRM)
    return {"approved_code": None, "options": _without_orders(stored.get("options") or {})}


def _without_orders(options: Mapping[str, Any]) -> dict[str, Any]:
    return {**options, "trading_enabled": False, "may_trade": False}


def late_refusal(late: timedelta) -> str:
    """Why the order calls of a run that started ``late`` are refused."""
    return (
        f"This run started {routine_trading.minutes_late(late)} minutes after its time, and a "
        f"run more than {routine_trading.ON_TIME_MINUTES} minutes late "
        "places no orders."
    )


def order_refusal(
    work: agent_db.RoutineWork, source: str, late: timedelta = routine_trading.NOT_LATE
) -> str:
    """Why a run's order calls are refused; empty when it may place orders.

    Args:
        work: The routine as it is now.
        source: What started the run.
        late: How long after its time the run started.
    """
    if work.kind != "code":
        return CHECKS_READ
    if not work.options.get("may_trade"):
        return NOT_ALLOWED
    if not work.code_approved:
        return NOT_CONFIRMED
    if source != "schedule":
        return ONLY_SCHEDULED
    if late > routine_trading.ON_TIME:
        return late_refusal(late)
    try:
        bot = bots.by_id(work.bot_id, work.user_id)
    except bots.BotUnreadable:
        return BOT_UNREAD
    if bot is None or not bot.may_trade:
        return BOT_MAY_NOT
    return PAPER_BOT if bot.paper else ""


def fresh_refusal(routine_id: int, source: str, late: timedelta) -> str:
    """:func:`order_refusal` with the routine and its bot read again now; refused when unread."""
    work = agent_db.routine_work(routine_id)
    if work is None:
        return ROUTINE_UNREAD
    return order_refusal(work, source, late)


@dataclass(frozen=True)
class Verdict:
    """What a check's Python said: whether to wake the bot, and with what."""

    wakes: bool
    context: str


def verdict(output: str) -> Verdict:
    """A check's printed output read by the contract in the module's docstring."""
    lines = output.rstrip().splitlines()
    last = next((at for at in range(len(lines) - 1, -1, -1) if lines[at].strip()), None)
    if last is None:
        return Verdict(False, "")
    try:
        said = json.loads(lines[last])
    except ValueError:
        said = None
    if not isinstance(said, dict) or "wake" not in said:
        return Verdict(True, output.strip())
    context = said.get("context")
    if not isinstance(context, str) or not context.strip():
        context = "\n".join(lines[:last]).strip()
    return Verdict(said["wake"] is True, context)
