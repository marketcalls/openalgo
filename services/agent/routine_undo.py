"""Undo on the Automations page: a routine put back as it was before the page's last change.

The page's change keeps the fields it replaced on the routine
(``AgRoutine.undo``) with the time it was made, and any other change to the
routine forgets them. Undo writes them back only while the routine is still as
that change left it.

SECURITY: undo can turn ``may_trade`` back on only by restoring the page's own
last change, and a chat that changes the task or schedule clears what undo
holds, so it never restores trading a chat turned off.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from database import agent_db
from services.agent import routines

NOTHING = "Nothing to undo: its last change was not made on this page."
PASSED = "Its earlier time has passed, so it cannot be put back: edit it to pick a new time."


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
        UndoRefusal: No such routine (404), nothing to undo, a one-time time
            that has passed, or a change that landed since (409).
    """
    routine, change = agent_db.routine_undo(routine_id, user_id)
    if routine is None:
        raise UndoRefusal(agent_db.ROUTINE_NOT_FOUND, 404)
    if not change:
        raise UndoRefusal(NOTHING, 409)
    after = {**routine, **change["before"]}
    if after["enabled"] and routines.done(after, now_utc or routines.utcnow()):
        raise UndoRefusal(PASSED, 409)
    restored, message = agent_db.undo_routine_change(routine_id, user_id, change)
    if restored is None:
        reason = message or "Could not undo the change"
        statuses = {agent_db.ROUTINE_NOT_FOUND: 404, agent_db.ROUTINE_CHANGED_SINCE: 409}
        raise UndoRefusal(reason, statuses.get(reason, 500))
    return restored
