"""Routines for the Agent suites: made over the routes, run by the clock the way the server runs them.

A scheduled routine is made due by moving its ``created_at`` back, so the clock
finds this minute's time owed and starts it; nothing waits for a real clock.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from evals.common.agent_world import USER, AgentWorld

IST = ZoneInfo("Asia/Kolkata")
EVERY_DAY = "1234567"


@dataclass(frozen=True)
class Routine:
    """A routine as the trader fills in its form; a scheduled one runs daily a minute before now, IST."""

    name: str
    task: str
    trigger: str = "schedule"
    options: Mapping[str, Any] = field(default_factory=dict)
    event: Mapping[str, Any] | None = None
    bot: str = "builtin"


def create(world: AgentWorld, routine: Routine) -> tuple[int, dict[str, Any]]:
    """Make ``routine`` over the routes; the status and the answer's data."""
    body: dict[str, Any] = {
        "name": routine.name,
        "task": routine.task,
        "trigger": routine.trigger,
        "options": dict(routine.options),
    }
    if routine.trigger == "schedule":
        at = (datetime.now(IST) - timedelta(minutes=1)).strftime("%H:%M")
        body["schedule"] = {"kind": "daily", "at": at, "days": EVERY_DAY}
    if routine.event is not None:
        body["event"] = dict(routine.event)
    status, answer = world.call("POST", f"/bots/{routine.bot}/routines", body)
    return status, dict(answer.get("data") or answer)


def token_of(address: str) -> str:
    """The token at the end of a webhook routine's address."""
    return urlsplit(address).path.rstrip("/").rsplit("/", 1)[-1]


def make_due(routine_id: int) -> None:
    """Move the routine's making two days back, so this minute's time is owed to it."""
    from database import agent_db

    moved = (
        agent_db.db_session.query(agent_db.AgRoutine)
        .filter(agent_db.AgRoutine.id == routine_id)
        .update(
            {
                agent_db.AgRoutine.created_at: datetime.now(UTC).replace(tzinfo=None)
                - timedelta(days=2)
            }
        )
    )
    agent_db.db_session.commit()
    if not moved:
        raise LookupError(f"no routine {routine_id}")


def run_due(world: AgentWorld, now_utc: datetime | None = None) -> int:
    """The clock's routine step: start every due scheduled routine; how many started."""
    import blueprints.agent as agent_routes
    from services.agent import routines

    original = routines.trading_day
    routines.trading_day = lambda _day: True  # type: ignore[assignment]
    try:
        with world.app.app_context():
            return routines.run_due(agent_routes.start_unattended_turn, now_utc)
    finally:
        routines.trading_day = original


def start_waiting(world: AgentWorld) -> int:
    """The clock's step for webhook calls and events: start every run waiting; how many started."""
    import blueprints.agent as agent_routes
    from services.agent import routine_calls

    with world.app.app_context():
        return routine_calls.start_waiting(agent_routes.start_unattended_turn)


def tick(world: AgentWorld, read_prices: Any = None, now_utc: datetime | None = None) -> None:
    """One whole clock tick: watches, waiting runs, check-backs and due routines."""
    import blueprints.agent as agent_routes
    from services.agent import clock, watches

    with world.app.app_context():
        clock.tick(agent_routes.start_unattended_turn, now_utc, read_prices or watches.read_prices)


def run_now(world: AgentWorld, routine_id: int) -> tuple[int, dict[str, Any]]:
    """The routine's Run now button."""
    return world.call("POST", f"/routines/{routine_id}/run")


def call_webhook(
    world: AgentWorld, token: str, body: bytes | str, headers: Mapping[str, str] | None = None
) -> tuple[int, dict[str, Any]]:
    """Call a webhook routine's public address, signed out, as an outside service would."""
    raw = body.encode() if isinstance(body, str) else body
    sent = {"Content-Type": "application/json", **dict(headers or {})}
    response = world.app.test_client().post(f"/agent/webhook/{token}", data=raw, headers=sent)
    return response.status_code, response.get_json(silent=True) or {}


def runs(routine_id: int) -> list[dict[str, Any]]:
    """The routine's runs, newest first."""
    from database import agent_db

    return [dict(run) for run in agent_db.routine_runs(routine_id, USER) or []]
