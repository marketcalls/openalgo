"""The agent's clock: one loop that starts the turns the server owes, when they come due.

It reads its work from the database on every tick, so nothing it waits on is
lost when OpenAlgo stops; a row it was starting when OpenAlgo stopped is failed
at the next start, never started twice. Each tick checks the price watches
first, so a watch met now starts its turn in the same tick, then offers all
that is due to the background run queue (``run_queue``) in one pass, earliest
first; what finds no free slot stays due for a later tick. A webhook call or an
event that records a routine run rings the bell, so that run starts at once
rather than on the next tick, and so does a background run that ends while
others wait. The clock also wakes when the spacing between starts lets the next
one go. What it offers includes the safety Test of an engine the trader
just signed in, or whose program changed since it passed (``services.agent.engines.retest``). Each tick also
writes the routine reports held for a chat whose turn has ended
(``services.agent.reports``), and asks whether an engine's own model catalog
is due to be read again (``services.agent.engines.catalogs``). At start it also listens for order updates and
the events routines wait on, and settles the watches on orders that ended while
OpenAlgo was not running.

Before the first tick, every approval still open in the Inbox is ended: its
call ended with the process that was waiting on it.
"""

from __future__ import annotations

import threading
from datetime import datetime

from flask import Flask

from database import agent_db
from services.agent import (
    check_backs,
    clock_bell,
    inbox,
    order_watches,
    reports,
    routine_calls,
    routines,
    run_queue,
    watches,
)
from services.agent.engines import catalogs as engine_catalogs
from services.agent.engines import retest as engine_retest
from services.agent.unattended import TurnStarter
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

TICK_SECONDS = 15

_started = threading.Event()
_start_lock = threading.Lock()


def tick(
    start_turn: TurnStarter,
    now_utc: datetime | None = None,
    read_prices: watches.PriceReader = watches.read_prices,
) -> None:
    """Start what has come due. Never raises: a bad tick must not stop the clock."""
    now = now_utc or routines.utcnow()
    try:
        watches.check(read_prices, now)
    except Exception:
        logger.exception("The agent clock's watch check failed")
    try:
        run_queue.offer(lambda: _due(start_turn, now), now)
    except Exception:
        logger.exception("The agent clock could not start the runs that came due")
    try:
        reports.flush()
    except Exception:
        logger.exception("The agent clock could not write the held reports")
    try:
        engine_catalogs.check()
    except Exception:
        logger.exception("The agent clock could not check the engines' model catalogs")


def _due(start_turn: TurnStarter, now: datetime) -> list[run_queue.Work]:
    due: list[run_queue.Work] = []
    for source in (routine_calls.due_work, check_backs.due_work, routines.due_work):
        try:
            due.extend(source(start_turn, now))
        except Exception:
            logger.exception("The agent clock's tick failed")
    try:
        due.extend(engine_retest.due_work(now))
    except Exception:
        logger.exception("The agent clock's engine check failed")
    return due


def start(app: Flask, start_turn: TurnStarter, engine_of: run_queue.EngineOf | None = None) -> bool:
    """Run the clock for the life of the process; False when it already runs.

    ``engine_of`` tells the run queue which engine a background turn runs on.
    """
    with _start_lock:
        if _started.is_set():
            return False
        _started.set()
    if engine_of is not None:
        run_queue.resolve_engines_with(engine_of)

    with app.app_context(), session_cleanup():
        ended = inbox.end_at_restart()
        if ended:
            logger.info("Ended %s approvals left open when OpenAlgo stopped", ended)

    def run() -> None:
        with app.app_context(), session_cleanup():
            failed = agent_db.fail_interrupted_check_backs(check_backs.INTERRUPTED)
            failed += agent_db.fail_interrupted_routine_runs(routines.INTERRUPTED)
            if failed:
                logger.info("Failed %s check-backs and runs a stop caught while starting", failed)
            order_watches.subscribe()
            routine_calls.subscribe()
            try:
                order_watches.reconcile(order_watches.read_state)
            except Exception:
                logger.exception("Could not settle the watched orders at start")
        while True:
            with app.app_context(), session_cleanup():
                tick(start_turn)
            clock_bell.wait(run_queue.wait_seconds(routines.utcnow(), TICK_SECONDS))

    spawn_background(run, "AgentClock")
    return True
