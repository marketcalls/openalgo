"""Switches that hold a bot's work without deleting it.

Each bot's "Automations on" and Pause all hold its routine runs, its
check-backs and its price watches; each routine, bot and the built-in bot keeps
its own switch. An order watch still notes its order's end while held, and the
check-back that brings the bot back waits for the switch. A price watch or
check-back is also paused on its own.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from services.agent import bot_history, events, order_watches
from utils.logging import get_logger

logger = get_logger(__name__)

COULD_NOT_SWITCH = "Could not change the automations. Try again."
COULD_NOT_PAUSE_ALL = "Could not change Pause all. Try again."


def set_bot(user_id: str, bot_id: int | None, on: bool) -> str | None:
    """Turn a bot's automations on or off, the built-in bot's for None: why not, or None."""
    if bot_id is None:
        if not agent_db.set_builtin_automations(user_id, on):
            return COULD_NOT_SWITCH
    else:
        updated, message = agent_db.update_bot(
            bot_id, user_id, {"automations_on": on}, journal=bot_history.changes
        )
        if updated is None:
            return message or COULD_NOT_SWITCH
        events.bots_changed()
    events.routines_changed()
    return None


def set_paused_all(paused: bool) -> str | None:
    """Turn Pause all on or off: why not, or None."""
    if not agent_db.set_automations_paused(paused):
        return COULD_NOT_PAUSE_ALL
    events.routines_changed()
    return None


def switches(user_id: str, bot_id: int | None, *, every_bot: bool = False) -> dict[str, Any] | None:
    """Pause all, and "Automations on" by bot ref (``builtin`` or the id as text) for one bot,
    or for every bot of the trader; None when a bot's switch could not be read."""
    on: dict[str, bool] = {}
    if every_bot or bot_id is None:
        on["builtin"] = agent_db.builtin_automations_on()
    if every_bot:
        on.update(
            {str(row["id"]): bool(row["automations_on"]) for row in agent_db.list_bots(user_id)}
        )
    elif bot_id is not None:
        try:
            row = agent_db.get_bot(bot_id, user_id)
        except SQLAlchemyError:
            logger.exception("Could not read the automations switch of bot %s", bot_id)
            return None
        on[str(bot_id)] = row is not None and bool(row.automations_on)
    return {"paused_all": agent_db.automations_paused(), "on": on}


def set_watch_paused(watch_id: int, user_id: str, paused: bool) -> tuple[dict | None, str | None]:
    """Pause a watch or resume it: the watch, or why not."""
    row, refusal = agent_db.set_watch_paused(watch_id, user_id, paused)
    if row is None:
        return None, refusal
    if not paused and row.get("orderid") and _settled_on_resume(user_id, str(row["orderid"])):
        row = agent_db.watch_of(watch_id, user_id) or row
    events.watches_changed(int(row["conversation_id"]))
    return row, None


def _settled_on_resume(user_id: str, orderid: str) -> bool:
    """Whether the order a resumed watch waits on ended while it was paused, which fires it."""
    if order_watches.after_set(user_id, orderid):
        return True
    return order_watches.reconcile(order_watches.read_state, one=(user_id, orderid)) > 0


def set_check_back_paused(
    check_back_id: int, user_id: str, paused: bool
) -> tuple[dict | None, str | None]:
    """Pause a check-back or resume it: the check-back, or why not."""
    row, refusal = agent_db.set_check_back_paused(check_back_id, user_id, paused)
    if row is None:
        return None, refusal
    events.check_backs_changed(int(row["conversation_id"]))
    return row, None
