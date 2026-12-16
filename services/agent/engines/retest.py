"""An engine safety-tested again by itself after its program changed.

Security invariant: a program answers chats only once the program resolved now
has passed the safety Test. Nothing here relaxes that. An update still refuses
every turn until a Test passes; this module only starts that Test without
waiting for the trader, through the Test button's own path
(:func:`services.agent.engines.chat.run_engine_test`), with the same tools,
permissions, time limit and sign-in. A pass saves the fingerprint the Test read
before it ran, and a program that changed while it ran is not saved as passed.

An engine is due when the ``engine_retest`` setting is on; the engine is on for
chats and saved ``confined``; it is not kept off after using its own tools; the
program discovery found for it is installed, current and signed in, and
fingerprints differently from the one that passed; and no Test of that
fingerprint has run in this process. It is tested only while no turn or Test of
that engine runs, and one engine at a time. A Test refused twice in a row for
the same program waits :data:`REFUSED_RETRY_S`.

The Test is an engine turn the server starts on its own, so it runs in one of
the background run queue's engine slots (``run_queue``) and never in one of
the trader's: the agent clock offers it on every tick with the rest of what is
due, and it waits its turn like a routine's run on that engine, keeping its
place in line however long it waits, since the engine answers no chat until
it runs. Each tick also reads what the last discovery refresh found, and starts
discovery's first check when it has none. A chat refused for the change starts
the Test at once when a background engine slot is free, as Run now does, and
is told to wait for it otherwise. Only once the engine is due and free does
discovery look again, without a new search, before the Test runs, so the
fingerprint it saves holds the new version.

How it ends:

- pass: the engine answers again, and the engines page shows one line;
- fail: the Test switched the engine off, as a failed Test does, and one inbox
  line says so;
- inconclusive or stopped at its time limit: the engine is saved ``untested``,
  so chats stay refused and the same program is not tested again after a
  restart, and one inbox line asks for Test. When the program changed again
  after the Test read it, the newer one is due instead and no line is left;
- ended by OpenAlgo stopping: nothing is saved or left, and it is due again
  after the restart.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engines_db
from database.auth_db import get_api_key_for_tradingview
from database.user_db import find_user_by_username
from services.agent import events, inbox, run_queue
from services.agent import settings as agent_settings
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement, discovery
from services.agent.engines import run as engine_run
from services.agent.engines.spec import EngineSpec, UnknownEngine, get_spec
from utils import real_threading
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

#: Where an inbox line about an engine sends the trader.
ENGINES_PAGE = "/agent/config/engines"
#: How long a Test refused twice in a row for the same program waits before it is tried again.
REFUSED_RETRY_S = 3600.0


@dataclass(frozen=True)
class Outcome:
    """How the last automatic Test of an engine ended, for the engines page.

    Attributes:
        result: ``pass``, ``fail`` or ``inconclusive``.
        message: What the trader reads.
        at: When it ended, in Unix seconds.
        fingerprint: The program it tested; the line is shown only while that
            program is still the one installed.
    """

    result: str
    message: str
    at: float
    fingerprint: str

    def to_dict(self) -> dict[str, Any]:
        """The outcome as the engine listing carries it."""
        return {"result": self.result, "message": self.message, "at": int(self.at)}


@dataclass(frozen=True)
class _Due:
    spec: EngineSpec
    fingerprint: str
    owner: str
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class _Refused:
    fingerprint: str
    times: int
    retry_at: float


_lock = real_threading.Lock()
_running: str | None = None
#: The fingerprint each engine's automatic Test was last started on, so one
#: that broke before it could end is not started again for the same program.
_attempted: dict[str, str] = {}
_refused: dict[str, _Refused] = {}
_outcomes: dict[str, Outcome] = {}
#: When each engine's Test first came due for the program it is due for, its place in line.
_due_since: dict[str, tuple[str, datetime]] = {}
_first_check_asked = False


def running(kind: str) -> bool:
    """Whether an automatic Test of ``kind`` runs now."""
    with _lock:
        return _running == kind


def last_outcome(kind: str) -> dict[str, Any] | None:
    """How the last automatic Test of ``kind`` ended, while its program is still installed."""
    with _lock:
        outcome = _outcomes.get(kind)
    if outcome is None or confinement.current_fingerprint(kind) != outcome.fingerprint:
        return None
    return outcome.to_dict()


def forget_outcome(kind: str) -> None:
    """Drop the last automatic Test's line once a Test the trader ran has ended."""
    with _lock:
        _outcomes.pop(kind, None)


def reset_state() -> None:
    """Forget the running Test, the attempts, the refusals and the outcomes. For tests."""
    global _running, _first_check_asked
    with _lock:
        _running = None
        _first_check_asked = False
        _attempted.clear()
        _refused.clear()
        _outcomes.clear()
        _due_since.clear()


def due_work(now_utc: datetime | None = None) -> list[run_queue.Work]:
    """Each engine's automatic Test that is due, as work for the background run queue.

    The agent clock offers it on every tick with the rest of what is due. An
    engine discovery has not checked yet is skipped, and discovery's first
    check is started for it, once in the life of the process.
    """
    return _works(now_utc or _utcnow(), [])


def check(now_utc: datetime | None = None) -> str | None:
    """Offer the automatic Tests that are due to the background run queue, and nothing else.

    Returns:
        The kind whose Test started, or None.
    """
    now = now_utc or _utcnow()
    started: list[str] = []
    run_queue.offer(lambda: _works(now, started), now, {run_queue.RETEST})
    return started[0] if started else None


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _works(now: datetime, started: list[str]) -> list[run_queue.Work]:
    """The Tests that are due, each adding its engine to ``started`` when it starts."""
    if not agent_settings.retests_engines_after_update():
        return []
    saved = agent_db.engine_settings()
    if not saved:
        return []
    passed = {kind: str(row["confined_fingerprint"]) for kind, row in saved.items() if _passed(row)}
    if any(discovery.current_state(kind) is None for kind in passed):
        _ask_first_check(saved)
    works = []
    for kind, fingerprint in passed.items():
        due = _due(kind, fingerprint)
        if due is not None:
            works.append(_work(due, now, started))
    return works


def _work(due: _Due, now: datetime, started: list[str]) -> run_queue.Work:
    kind = due.spec.kind
    with _lock:
        since = _due_since.get(kind)
        if since is None or since[0] != due.fingerprint:
            since = _due_since[kind] = (due.fingerprint, now)

    def start(slot: run_queue.Slot) -> bool:
        if not _start(due, slot):
            return False
        started.append(kind)
        return True

    return run_queue.Work(
        key=run_queue.key(run_queue.RETEST, kind),
        due=since[1],
        lane=run_queue.Lane.AI,
        owner=run_queue.Owner(due.owner),
        start=start,
        skip=lambda _when, _reason: None,
        engine=kind,
        goes_stale=False,
    )


def _ask_first_check(saved: Mapping[str, Mapping[str, Any]]) -> None:
    global _first_check_asked
    with _lock:
        if _first_check_asked:
            return
        _first_check_asked = True
    discovery.snapshot(discovery.saved_cli_paths(saved))


def after_change(spec: EngineSpec, switch: agent_engines_db.EngineSwitch) -> str | None:
    """What a turn refused for ``spec``'s changed program is told while it waits for the
    automatic Test, or None.

    The Test starts here when it is due and the engine is free. None with the
    setting off or when no Test is due, so the turn is refused as changed, as
    it is without this module.
    """
    if running(spec.kind):
        return confinement.retesting_sentence(spec.title)
    if not _passed_switch(switch) or not agent_settings.retests_engines_after_update():
        return None
    due = _due(spec.kind, str(switch.confined_fingerprint))
    if due is None:
        return None
    if _start_now(due):
        return confinement.retesting_sentence(spec.title)
    return confinement.retest_waits_sentence(spec.title)


def _start_now(due: _Due) -> bool:
    """Start the Test in a free background engine slot, ahead of the runs waiting for one."""
    slot = run_queue.claim(run_queue.Lane.AI, run_queue.Owner(due.owner), due.spec.kind)
    if slot is None:
        return False
    try:
        return _start(due, slot)
    finally:
        slot.done_starting()


def _passed(row: Mapping[str, Any]) -> bool:
    return bool(
        row.get("enabled")
        and row.get("confinement") == "confined"
        and row.get("confined_fingerprint")
    )


def _passed_switch(switch: agent_engines_db.EngineSwitch) -> bool:
    return switch.enabled and switch.confinement == "confined" and bool(switch.confined_fingerprint)


def _due(kind: str, saved: str) -> _Due | None:
    """The automatic Test ``kind`` is due for, from what discovery found last, or None."""
    try:
        spec = get_spec(kind)
    except UnknownEngine:
        return None
    state = discovery.current_state(kind)
    if state is None or state.sign_in is None or state.sign_in.signed_in is not True:
        return None
    if engine_run.tripped(kind) or engine_run.unavailable_sentence(spec) is not None:
        return None
    fingerprint = confinement.program_fingerprint(state)
    if fingerprint is None or fingerprint == saved or _tried(kind, fingerprint):
        return None
    owner = _owner()
    if owner is None:
        return None
    return _Due(spec, fingerprint, owner[0], owner[1])


def _tried(kind: str, fingerprint: str) -> bool:
    """Whether a Test already ran on ``fingerprint``, or was refused for it twice lately."""
    if confinement.tested_fingerprint(kind) == fingerprint:
        return True
    with _lock:
        refused = _refused.get(kind)
        return _attempted.get(kind) == fingerprint or (
            refused is not None
            and refused.fingerprint == fingerprint
            and time.monotonic() < refused.retry_at
        )


def _owner() -> tuple[str, str] | None:
    """The trader's username and OpenAlgo API key, which the Test's read tools use."""
    try:
        user = find_user_by_username()
    except SQLAlchemyError:
        logger.exception("Could not read the account an engine's safety test runs for")
        return None
    username = getattr(user, "username", None)
    if not isinstance(username, str) or not username:
        return None
    api_key = get_api_key_for_tradingview(username)
    return (username, api_key) if api_key else None


def _free(kind: str) -> bool:
    """Whether the Test would compete with no turn or Test of ``kind``."""
    return not confinement.testing(kind) and all(
        run.spec.kind != kind for run in engine_run.running()
    )


def _start(due: _Due, slot: run_queue.Slot) -> bool:
    """Claim the one automatic Test for ``due`` and run it on its own thread, holding ``slot``
    until it ends.

    Returns:
        False when the engine is busy or another engine's Test holds the claim.
    """
    global _running
    kind = due.spec.kind
    if not _free(kind):
        return False
    with _lock:
        if _running is not None:
            return False
        _running = kind
    slot.keep()
    try:
        spawn_background(lambda: _job(due.spec, slot), f"engine-retest-{kind}")
    except BaseException:
        slot.release()
        _release(kind, None)
        raise
    events.engines_checked()
    return True


def _release(kind: str, outcome: Outcome | None) -> None:
    global _running
    with _lock:
        if _running == kind:
            _running = None
        if outcome is not None:
            _outcomes[kind] = outcome


def _job(spec: EngineSpec, slot: run_queue.Slot) -> None:
    outcome = None
    try:
        with session_cleanup():
            outcome = _retest(spec)
    except Exception:
        logger.exception(f"The safety test of {spec.title} after its update did not finish")
    finally:
        slot.release()
        _release(spec.kind, outcome)
        events.engines_checked()


def _still_due(spec: EngineSpec) -> _Due | None:
    """The Test ``spec`` is due for now and free to run, from the saved switch, or None."""
    switch = agent_engines_db.engine_switch(spec.kind)
    if not _passed_switch(switch) or not agent_settings.retests_engines_after_update(fresh=True):
        return None
    due = _due(spec.kind, str(switch.confined_fingerprint))
    return due if due is not None and _free(spec.kind) else None


def _look_again() -> None:
    """Have discovery check the programs again, after any check already running and
    without rebuilding its search path, and wait for it."""
    saved = agent_db.engine_settings()
    discovery.request_refresh(discovery.saved_cli_paths(saved or {}), rescan=False)
    if not discovery.wait_for_refresh(confinement.REFRESH_WAIT_S):
        logger.warning("The engine check was still running when an updated engine was tested")


def _retest(spec: EngineSpec) -> Outcome | None:
    """Run the Test if it is still due and free once discovery looked again.

    Returns:
        How it ended, or None when it did not run, was ended by OpenAlgo
        stopping, or the program changed again after the Test read it.
    """
    if _still_due(spec) is None:
        return None
    _look_again()
    due = _still_due(spec)
    if due is None:
        return None
    with _lock:
        _attempted[spec.kind] = due.fingerprint
    try:
        result = engine_chat.run_engine_test(
            spec.kind,
            api_key=due.api_key,
            sign_in_command=_sign_in_command(spec),
            after_update=True,
        )
    except engine_chat.EngineRefusal as exc:
        logger.info(f"The safety test of {spec.title} after its update was refused: {exc.sentence}")
        _note_refused(spec.kind, due.fingerprint)
        return None
    return _settle(due, result)


def _note_refused(kind: str, fingerprint: str) -> None:
    """Let a refused Test be tried again on the next tick, and after a second refusal of
    the same program, only after :data:`REFUSED_RETRY_S`."""
    with _lock:
        _attempted.pop(kind, None)
        before = _refused.get(kind)
        times = before.times + 1 if before is not None and before.fingerprint == fingerprint else 1
        wait = REFUSED_RETRY_S if times > 1 else 0.0
        _refused[kind] = _Refused(fingerprint, times, time.monotonic() + wait)


def _sign_in_command(spec: EngineSpec) -> str | None:
    state = discovery.current_state(spec.kind)
    return discovery.sign_in_command(
        spec,
        state.path if state is not None else None,
        discovery.command_context(remote_client=True),
        spoken=True,
    )


def _settle(due: _Due, result: confinement.SafetyTestResult) -> Outcome | None:
    """Tell the trader how the Test ended, and keep an unfinished one from running again."""
    spec = due.spec
    tested = result.fingerprint or due.fingerprint
    with _lock:
        _refused.pop(spec.kind, None)
        if result.interrupted and result.result == confinement.INCONCLUSIVE:
            _attempted.pop(spec.kind, None)
            return None
        _attempted[spec.kind] = tested
    named = f"{spec.title} {result.version}" if result.version else spec.title
    if result.result == confinement.PASS:
        inbox.engine_passed(spec.kind)
        return Outcome(result.result, passed_sentence(named), time.time(), tested)
    if result.result == confinement.FAIL:
        text = failed_sentence(named, result.reason or result.message)
        inbox.engine_notice(
            due.owner, spec.kind, f"{named} is switched off for chats", text, ENGINES_PAGE
        )
        return Outcome(result.result, text, time.time(), tested)
    if confinement.current_fingerprint(spec.kind) != tested:
        return None
    if agent_engines_db.mark_untested(spec.kind):
        engine_chat.record_engine_rows(spec)
    text = unfinished_sentence(spec.title, result.message)
    inbox.engine_notice(due.owner, spec.kind, f"{named} needs its safety test", text, ENGINES_PAGE)
    return Outcome(result.result, text, time.time(), tested)


def passed_sentence(named: str) -> str:
    return f"{named} passed the safety test OpenAlgo ran by itself after the update."


def failed_sentence(named: str, reason: str) -> str:
    return (
        f"OpenAlgo ran the safety test again by itself after the update, and {named} did not "
        f"pass: {reason} It stays switched off for chats. Run Test in Agent settings, Engines, "
        "once a newer version is installed."
    )


def unfinished_sentence(title: str, message: str) -> str:
    return (
        f"OpenAlgo ran the safety test again by itself after the update. {message} Chats on "
        f"{title} wait until it passes: press Test in Agent settings, Engines."
    )
