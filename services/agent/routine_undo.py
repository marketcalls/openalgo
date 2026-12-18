"""Undo on the Automations page: a routine put back as it was before the page's last change.

The page's change keeps the fields it replaced that a person edits
(``AgRoutine.undo``) with the time it was made, and any other change to the
routine forgets them. Undo writes them back only while the routine is still as
that change left it, and never brings back what the clock used since: a
routine the clock finished after the change is refused, and the runs a repeat
has left are never more than it has now nor more than it had before the change.
An undo that turns the routine on or puts back a schedule runs no time already
passed, as any such change (``AgRoutine.due_from``).

SECURITY: undo can turn ``may_trade`` back on only by restoring the page's own
last change, and a chat that changes the task or schedule clears what undo
holds, so it never restores trading a chat turned off.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from database import agent_db
from services.agent import routines

NOTHING = "Nothing to undo: its last change was not made on this page."
PASSED = "Its earlier time has passed, so it cannot be put back: edit it to pick a new time."
FINISHED = (
    "It used its last run after that change, so the change cannot be undone: edit it instead."
)
UNREAD = "Could not undo the change"


class UndoRefusal(ValueError):
    """An undo that cannot be done; the message says why and ``status`` is the HTTP answer."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def undo(routine_id: int, user_id: str, now_utc: datetime | None = None) -> dict[str, Any]:
    """Put back the fields the page's last change to the routine replaced.

    Returns:
        The routine as it is now.

    Raises:
        UndoRefusal: No such routine (404), nothing to undo, a routine the
            clock finished since, a one-time time that has passed, or a
            change that landed since (409).
    """
    now = now_utc or routines.utcnow()
    routine, change = agent_db.routine_undo(routine_id, user_id)
    if routine is None:
        raise UndoRefusal(agent_db.ROUTINE_NOT_FOUND, 404)
    if not change:
        raise UndoRefusal(NOTHING, 409)
    if _finished_since(routine, change):
        raise UndoRefusal(FINISHED, 409)
    before = agent_db.undoable_before(change)
    after = {**routine, **before}
    left = _runs_left(after, routine["runs_left"], change.get("left"))
    if after["enabled"] and left == 0:
        raise UndoRefusal(FINISHED, 409)
    if after["enabled"] and routines.time_passed(after, now):
        raise UndoRefusal(PASSED, 409)
    restored, message = agent_db.undo_routine_change(
        routine_id,
        user_id,
        change,
        {**before, "runs_left": left, "due_from": now},
        enabled=routine["enabled"],
        runs_left=routine["runs_left"],
    )
    if restored is None:
        reason = message or UNREAD
        statuses = {agent_db.ROUTINE_NOT_FOUND: 404, agent_db.ROUTINE_CHANGED_SINCE: 409}
        raise UndoRefusal(reason, statuses.get(reason, 500))
    return restored


def _finished_since(routine: Mapping[str, Any], change: Mapping[str, Any]) -> bool:
    """Whether the clock turned the routine off, or took its one time, after the change."""
    if change.get("on") and not routine["enabled"]:
        return True
    if (routine.get("schedule") or {}).get("kind") != "once":
        return False
    taken = agent_db.scheduled_runs_since(routine["id"], datetime.fromisoformat(change["at"]))
    if taken is None:
        raise UndoRefusal(UNREAD, 500)
    return taken > 0


def _runs_left(after: Mapping[str, Any], now: int | None, before: int | None) -> int | None:
    """The runs left once undone: never more than now, nor than before the change."""
    repeat = (after.get("schedule") or {}).get("repeat") or 0
    if after.get("trigger") != "schedule" or not repeat:
        return None
    known = [left for left in (now, before) if left is not None]
    return min(known) if known else repeat
