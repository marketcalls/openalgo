"""The agent's clock: one loop that starts the turns the server owes, when they come due.

It reads its work from the database on every tick, so nothing it waits on is
lost when OpenAlgo stops; a row it was starting when OpenAlgo stopped is failed
at the next start, never started twice. Each tick checks the price watches
first, so a watch met now starts its turn in the same tick. A webhook call or
an event that records a routine run rings the bell, so that run starts at once
rather than on the next tick. Each tick also starts the safety Test of an engine
whose program changed since it passed (``services.agent.engines.retest``), and
writes the routine reports held for a chat whose turn has ended
(``services.agent.reports``). At start it also listens for order updates and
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
    watches,
)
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
    try:
        watches.check(read_prices, now_utc)
    except Exception:
        logger.exception("The agent clock's watch check failed")
    for work in (routine_calls.start_waiting, check_backs.run_due, routines.run_due):
        try:
            work(start_turn, now_utc)
        except Exception:
            logger.exception("The agent clock's tick failed")
    try:
        engine_retest.check()
    except Exception:
        logger.exception("The agent clock's engine check failed")
    try:
        reports.flush()
    except Exception:
        logger.exception("The agent clock could not write the held reports")


def start(app: Flask, start_turn: TurnStarter) -> bool:
    """Run the clock for the life of the process; False when it already runs."""
    with _start_lock:
        if _started.is_set():
            return False
        _started.set()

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
            clock_bell.wait(TICK_SECONDS)

    spawn_background(run, "AgentClock")
    return True
