"""An engine's safety Test started by OpenAlgo itself: once after the trader signs
the engine in, and again after its program changed.

Security invariant: a program answers chats only once the program resolved now
has passed the safety Test. Nothing here relaxes that; this module only starts
that Test without waiting for the trader, through the Test button's own path
(:func:`services.agent.engines.chat.run_engine_test`), with the same tools,
permissions, time limit and sign-in. A pass saves the fingerprint the Test read
before it ran, and a program that changed while it ran is not saved as passed.

Both need the ``engine_retest`` setting on, and a program that discovery found
installed, current and signed in. They are tested one engine at a time, and only
while no turn or Test of that engine runs. One refused before it sent anything is
tried again on the next tick. Refused twice in a row for the same program, it is
kept as the last Test with the reason, which the engine's row shows: a first Test
then waits for Set up or Test, and one after an update is tried again after
:data:`REFUSED_RETRY_S`.

**The first Test** spends a request on the trader's own account, so it runs only
for an engine the trader chose in OpenAlgo, on a request kept for it
(``database.agent_engine_tests_db``). These acts make one, for an engine that
answers chats and is saved ``untested``: a sign-in OpenAlgo started that ended
signed in (:func:`_note_sign_ins`), an API key saved for the engine, Check again
on the install or terminal sign-in step of an engine (:func:`ask_for_test`), and Set up
pressed on an engine it installs, or finds signed in and not passed
(:mod:`services.agent.engines.set_up`). An
engine only found signed in waits for one of them. A request is spent in the database before its Test
starts, so none runs twice, a restart included; it lapses after
:data:`REQUEST_LASTS_S` and is dropped by a sign-out, a removed key or a Test of
the trader's own.

**The Test after an update** is due for an engine that is on for chats, saved
``confined`` and not kept off after using its own tools, whose program
fingerprints differently from the one that passed, when no Test of that
fingerprint has run in this process. An engine an upgrade turned on, which its
trader never did, has it only on the trader's first chat (:func:`_on_unasked`).

The Test is an engine turn the server starts on its own, so it runs in one of
the background run queue's engine slots (``run_queue``) and never in one of
the trader's: the agent clock offers it on every tick with the rest of what is
due, and a finished discovery check or sign-in wakes the clock at once. It waits
its turn like a routine's run on that engine, keeping its place in line however
long it waits, since the engine answers no chat until it runs. Each tick also
reads what the last discovery refresh found, and starts discovery's first check
when it has none. A chat refused for an update starts the Test at once when a
background engine slot is free, as Run now does, and is told to wait for it
otherwise. Only once the engine is due and free does discovery look again,
without a new search, before the Test runs, so the fingerprint it saves holds the
new version.

How it ends:

- pass: the engine is on for chats;
- fail: the Test switched the engine off, as a failed Test does, and one inbox
  line says so;
- inconclusive or stopped at its time limit: the engine is saved ``untested``,
  so chats stay refused and the same program is not tested again after a
  restart, and one inbox line asks for Test. When an updated program changed again
  after the Test read it, the newer one is due instead and no line is left;
- ended by OpenAlgo stopping: a Test after an update is due again after the
  restart. A first Test is not, since its request was spent, and the engine's row
  asks for Set up or Test (:func:`last_test`).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engine_tests_db, agent_engines_db
from database.agent_engine_tests_db import AutomaticTest
from database.auth_db import get_api_key_for_tradingview
from database.user_db import find_user_by_username
from services.agent import clock_bell, events, inbox, run_queue
from services.agent import settings as agent_settings
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement, device_login, discovery
from services.agent.engines import run as engine_run
from services.agent.engines.spec import (
    ENGINE_KINDS,
    EngineSpec,
    UnknownEngine,
    get_spec,
    known_engines,
)
from utils import real_threading
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

#: Where an inbox line about an engine sends the trader.
ENGINES_PAGE = "/agent/config/engines"
#: How long a Test after an update waits once it was refused twice in a row for the same program.
REFUSED_RETRY_S = 3600.0
NO_API_KEY = (
    "There is no OpenAlgo API key yet, and the safety test needs one. Generate it on the API "
    "Key page (/apikey), then press Set up or Test."
)
#: How long after the trader's act its first Test may still start by itself.
REQUEST_LASTS_S = 3600.0


@dataclass(frozen=True)
class _Due:
    """A Test to start. ``request`` is what a first Test runs on; None after an update."""

    spec: EngineSpec
    fingerprint: str
    owner: str
    api_key: str = field(repr=False)
    request: AutomaticTest | None = None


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
#: When each engine's Test first came due for the program it is due for, its place in line.
_due_since: dict[str, tuple[str, datetime]] = {}
_first_check_asked = False
#: The sign-in each engine's request was last made for, so one sign-in makes one.
_sign_ins_noted: dict[str, str] = {}


def running(kind: str) -> bool:
    """Whether an automatic Test of ``kind`` runs now."""
    with _lock:
        return _running == kind


def waiting(kind: str) -> bool:
    """Whether a first Test of ``kind`` was asked for and starts by itself once it can."""
    return _first_due(kind) is not None and agent_settings.retests_engines_after_update()


def checking(kind: str) -> bool:
    """Whether an engine that has not passed is in its Test, or about to be."""
    return confinement.testing(kind) or running(kind) or waiting(kind)


def last_test(kind: str) -> dict[str, Any] | None:
    """How the last Test of ``kind`` ended, as the engine listing carries it, or None.

    A first Test whose request was spent and that left no result was cut short
    by OpenAlgo stopping.
    """
    request = agent_engine_tests_db.kept_request(kind)
    if request is not None and request.started and not running(kind):
        return {
            "result": confinement.INCONCLUSIVE,
            "message": confinement.stopped_during_sentence(get_spec(kind).title),
            "at": int(request.at),
            "automatic": True,
            "version": None,
            "refused": False,
        }
    last = agent_engine_tests_db.last_result(kind)
    if last is None:
        return None
    return {
        "result": last.result,
        "message": last.message,
        "at": int(last.at),
        "automatic": last.automatic,
        "version": last.version,
        "refused": last.refused,
    }


def tests_after_sign_in(spec: EngineSpec, confinement_state: str) -> bool:
    """Whether signing ``spec`` in from OpenAlgo now is followed by its first Test. Never
    without an OpenAlgo API key to run it, nor for an engine the trader switched off,
    which only the trader's own Test turns on.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    return (
        spec.kind in engine_chat.CHAT_ENGINES
        and confinement_state == "untested"
        and not engine_run.tripped(spec.kind)
        and agent_settings.retests_engines_after_update()
        and _owner() is not None
        and not engine_chat.switched_off(spec)
    )


def follows_sign_in(spec: EngineSpec) -> bool:
    """Whether the trader signing in ``spec`` from OpenAlgo now is followed by a Test: its
    first one, or the one its changed program waits for.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    flow = device_login.status(spec.kind)
    if flow.live:
        with _lock:
            if _sign_ins_noted.get(spec.kind) == flow.flow_id:
                return False
    switch = agent_engines_db.engine_switch(spec.kind)
    return tests_after_sign_in(spec, switch.confinement) or _retest_waits(spec, switch)


def follows_install(spec: EngineSpec) -> bool:
    """Whether Set up installing ``spec`` now is followed by a Test: a first one it asks for,
    or the one its changed program waits for.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    switch = agent_engines_db.engine_switch(spec.kind)
    first = tests_after_sign_in(spec, switch.confinement) and _set_up_asks(spec.kind)
    return first or _retest_waits(spec, switch)


def _set_up_asks(kind: str) -> bool:
    """Whether Set up is what asks for the next Test of ``kind``: it was never sent one, or the
    last did not finish. One that passed was turned off since, as by another program path, and
    one that ended asking for another model waits for the trader's choice."""
    last = last_test(kind)
    if last is not None and last["result"] != confinement.INCONCLUSIVE:
        return False
    return engine_chat.safety_test_note(kind, engine_chat.safety_test_model(kind)) is None


def _retest_waits(spec: EngineSpec, switch: agent_engines_db.EngineSwitch) -> bool:
    """Whether the program of ``spec``, which passed, changed since, and the clock tests it
    once it is signed in."""
    if not _passed_switch(switch) or _on_unasked(spec.kind) or engine_run.tripped(spec.kind):
        return False
    if not confinement.program_changed(spec.kind, switch.confined_fingerprint):
        return False
    fingerprint = confinement.current_fingerprint(spec.kind)
    if fingerprint is not None and _tried(spec.kind, fingerprint):
        return False
    return agent_settings.retests_engines_after_update() and _owner() is not None


def leave_untested(kind: str, flow_id: str | None) -> None:
    """Let no Test follow the sign-in ``flow_id`` of ``kind``, whose start announced none."""
    if flow_id:
        with _lock:
            _sign_ins_noted[kind] = flow_id


def no_api_key() -> str | None:
    """What to do when there is no OpenAlgo API key for a Test to run with, or None."""
    return NO_API_KEY if _owner() is None else None


def ask_for_test(spec: EngineSpec, at: float | None = None) -> bool:
    """Keep the trader's act on ``spec``, now or ``at``, as a request for its first Test,
    which starts once discovery finds the engine signed in.

    Returns:
        False when no Test would follow, or the request could not be saved.
    """
    switch = agent_engines_db.engine_switch(spec.kind)
    if not tests_after_sign_in(spec, switch.confinement):
        return False
    if not agent_engine_tests_db.request_test(spec.kind, at):
        return False
    with _lock:
        _refused.pop(spec.kind, None)
    clock_bell.ring_from_any_thread()
    return True


def tests_on_set_up(spec: EngineSpec, confinement_state: str) -> bool:
    """Whether the trader pressing Set up on ``spec``, installed and signed in, starts its
    Test: found able to run one, with none running or asked for, and the next one is Set up's
    to ask for."""
    return (
        tests_after_sign_in(spec, confinement_state)
        and _testable(spec) is not None
        and not confinement.testing(spec.kind)
        and not running(spec.kind)
        and _open_request(spec.kind) is None
        and _set_up_asks(spec.kind)
    )


def reset_state() -> None:
    """Forget the running Test, the attempts, the refusals and the sign-ins. For tests."""
    global _running, _first_check_asked
    with _lock:
        _running = None
        _first_check_asked = False
        _attempted.clear()
        _refused.clear()
        _sign_ins_noted.clear()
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
    wanted = agent_settings.retests_engines_after_update()
    _note_sign_ins(ask=wanted)
    _drop_unmet()
    if not wanted:
        return []
    settings = agent_db.engine_settings()
    if settings is None:
        return []
    saved = known_engines(settings)
    passed = {
        kind: str(row["confined_fingerprint"])
        for kind, row in saved.items()
        if _passed(row) and not _on_unasked(kind)
    }
    asked = [kind for kind in ENGINE_KINDS if _open_request(kind) is not None]
    if any(discovery.current_state(kind) is None for kind in (*passed, *asked)):
        _ask_first_check(saved)
    found = [_due(kind, fingerprint) for kind, fingerprint in passed.items()]
    found += [_first_due(kind) for kind in asked]
    return [_work(due, now, started) for due in found if due is not None]


def _note_sign_ins(*, ask: bool) -> None:
    """Make a request for each sign-in OpenAlgo started that ended signed in, once each.

    Read from the flow's own status, so every way an engine signs in from
    OpenAlgo counts. With ``ask`` false the sign-in is only noted, so turning the
    setting on later tests nothing for it.
    """
    for kind in ENGINE_KINDS:
        flow = device_login.status(kind)
        if flow.state != "signed_in" or not flow.flow_id:
            continue
        with _lock:
            if _sign_ins_noted.get(kind) == flow.flow_id:
                continue
            _sign_ins_noted[kind] = flow.flow_id
        if ask:
            ask_for_test(get_spec(kind), flow.ended_at)


def _drop_unmet() -> None:
    """Withdraw each request whose engine the check that followed it did not find ready for a
    Test: missing, outdated, or not known to be signed in. So nothing the trader does later
    starts a Test no press asked for."""
    for kind in ENGINE_KINDS:
        request = _open_request(kind)
        if request is None or not discovery.checked_since(request.at):
            continue
        state = discovery.current_state(kind)
        if state is None or device_login.status(kind).live:
            continue
        signed_in = state.sign_in is not None and state.sign_in.signed_in is True
        if not state.installed or state.outdated or not signed_in:
            agent_engine_tests_db.withdraw_request(kind, request)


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
    return None if _on_unasked(spec.kind) else confinement.retest_waits_sentence(spec.title)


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


def _on_unasked(kind: str) -> bool:
    """Whether an upgrade turned ``kind`` on and nothing has run on it since. A chat on it
    starts the Test its changed program needs; the clock, which no act of the trader
    precedes, does not."""
    return (
        kind in agent_engines_db.turned_on_by_upgrade()
        and agent_engine_tests_db.last_result(kind) is None
        and not agent_engines_db.has_run_chats(kind)
    )


def _passed_switch(switch: agent_engines_db.EngineSwitch) -> bool:
    return switch.enabled and switch.confinement == "confined" and bool(switch.confined_fingerprint)


def _due(kind: str, saved: str) -> _Due | None:
    """The Test ``kind`` is due for after an update, from what discovery found last, or None."""
    try:
        spec = get_spec(kind)
    except UnknownEngine:
        return None
    fingerprint = _testable(spec)
    if fingerprint is None or fingerprint == saved or _tried(kind, fingerprint):
        return None
    owner = _owner()
    if owner is None:
        return None
    return _Due(spec, fingerprint, owner[0], owner[1])


def _open_request(kind: str) -> AutomaticTest | None:
    """The request ``kind`` may still be tested on: not spent, not lapsed, and with no Test
    begun since the trader's act, whether or not the clock had seen that act by then."""
    request = agent_engine_tests_db.kept_request(kind)
    if request is None or request.started:
        return None
    last = agent_engine_tests_db.last_result(kind)
    if last is not None and last.began >= request.at:
        return None
    return request if 0 <= time.time() - request.at <= REQUEST_LASTS_S else None


def _first_due(kind: str) -> _Due | None:
    """The first Test ``kind`` is due for on its request, or None.

    Never while a sign-in of it still runs: the sign-in it replaces would be tested.
    """
    request = _open_request(kind)
    if request is None or device_login.status(kind).live:
        return None
    if agent_engines_db.engine_switch(kind).confinement != "untested":
        return None
    spec = get_spec(kind)
    if engine_chat.switched_off(spec):
        return None
    fingerprint = _testable(spec)
    if fingerprint is None:
        return None
    owner = _owner()
    return None if owner is None else _Due(spec, fingerprint, owner[0], owner[1], request)


def _testable(spec: EngineSpec) -> str | None:
    """The fingerprint of ``spec``'s program when discovery found it able to run a Test."""
    state = discovery.current_state(spec.kind)
    if state is None or state.sign_in is None or state.sign_in.signed_in is not True:
        return None
    if engine_run.tripped(spec.kind) or engine_run.unavailable_sentence(spec) is not None:
        return None
    return confinement.program_fingerprint(state)


def _tried(kind: str, fingerprint: str) -> bool:
    """Whether a Test already ran on ``fingerprint``, or was refused for it twice lately."""
    if confinement.tested_fingerprint(kind) == fingerprint:
        return True
    with _lock:
        attempted = _attempted.get(kind) == fingerprint
    return attempted or _refused_lately(kind, fingerprint)


def _refused_lately(kind: str, fingerprint: str) -> bool:
    with _lock:
        refused = _refused.get(kind)
    return (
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
        spawn_background(lambda: _job(due, slot), f"engine-retest-{kind}")
    except BaseException:
        slot.release()
        _release(kind)
        raise
    events.engines_checked()
    return True


def _release(kind: str) -> None:
    global _running
    with _lock:
        if _running == kind:
            _running = None


def _job(due: _Due, slot: run_queue.Slot) -> None:
    try:
        with session_cleanup():
            _test(due)
    except Exception:
        logger.exception(f"The safety test OpenAlgo started for {due.spec.title} did not finish")
    finally:
        slot.release()
        _release(due.spec.kind)
        events.engines_checked()


def _still_due(due: _Due) -> _Due | None:
    """The same Test as due now and free to run, from the saved switch, or None."""
    spec = due.spec
    if not agent_settings.retests_engines_after_update(fresh=True) or not _free(spec.kind):
        return None
    if due.request is not None:
        return _first_due(spec.kind)
    switch = agent_engines_db.engine_switch(spec.kind)
    if not _passed_switch(switch):
        return None
    return _due(spec.kind, str(switch.confined_fingerprint))


def _look_again() -> None:
    """Have discovery check the programs again, after any check already running and
    without rebuilding its search path, and wait for it."""
    saved = agent_db.engine_settings()
    discovery.request_refresh(discovery.saved_cli_paths(saved or {}), rescan=False)
    if not discovery.wait_for_refresh(confinement.REFRESH_WAIT_S):
        logger.warning("The engine check was still running when an updated engine was tested")


def _test(wanted: _Due) -> None:
    """Run the Test if it is still due and free once discovery looked again."""
    if _still_due(wanted) is None:
        return
    _look_again()
    due = _still_due(wanted)
    if due is None:
        return
    if due.request is not None:
        _first_test(due, due.request)
        return
    kind = due.spec.kind
    with _lock:
        _attempted[kind] = due.fingerprint
    result = _run(due, confinement.StartedBy.UPDATE)
    if result is None:
        with _lock:
            _attempted.pop(kind, None)
        return
    _settle_update(due, result)


def _first_test(due: _Due, request: AutomaticTest) -> None:
    kind = due.spec.kind
    started = agent_engine_tests_db.start_request(kind, request)
    if started is None:
        return
    result = _run(due, confinement.StartedBy.SIGN_IN)
    if result is None:
        agent_engine_tests_db.hand_back(kind, started, request)
        return
    if result.interrupted and result.result == confinement.INCONCLUSIVE:
        return
    _tell(due, result, first_unfinished_sentence(due.spec.title, result.message))


def _run(due: _Due, started_by: confinement.StartedBy) -> confinement.SafetyTestResult | None:
    """Run the Test, or None when it was refused before it sent anything."""
    spec = due.spec
    try:
        result = engine_chat.run_engine_test(
            spec.kind,
            api_key=due.api_key,
            sign_in_command=_sign_in_command(spec),
            started_by=started_by,
        )
    except engine_chat.EngineRefusal as exc:
        logger.info(
            f"The safety test OpenAlgo started for {spec.title} was refused: {exc.sentence}"
        )
        if _refused_again(spec.kind, due.fingerprint):
            _keep_refusal(due, exc.sentence)
        return None
    with _lock:
        _refused.pop(spec.kind, None)
    return result


def _refused_again(kind: str, fingerprint: str) -> bool:
    """Count a refused Test, and whether the same program's last one was refused too, which
    holds a Test after an update back for :data:`REFUSED_RETRY_S`."""
    with _lock:
        before = _refused.get(kind)
        times = before.times + 1 if before is not None and before.fingerprint == fingerprint else 1
        wait = REFUSED_RETRY_S if times > 1 else 0.0
        _refused[kind] = _Refused(fingerprint, times, time.monotonic() + wait)
    return times > 1


def _keep_refusal(due: _Due, reason: str) -> None:
    """Keep ``reason`` as how the Test ended, which also ends a first Test's request."""
    state = discovery.current_state(due.spec.kind)
    now = time.time()
    agent_engine_tests_db.record_last(
        due.spec.kind,
        agent_engine_tests_db.LastTest(
            result=confinement.INCONCLUSIVE,
            message=reason,
            at=now,
            automatic=True,
            began=now,
            version=state.version if state is not None else None,
            fingerprint=due.fingerprint,
            refused=True,
        ),
    )


def _sign_in_command(spec: EngineSpec) -> str | None:
    state = discovery.current_state(spec.kind)
    return discovery.sign_in_command(
        spec,
        state.path if state is not None else None,
        discovery.command_context(remote_client=True),
        spoken=True,
    )


def _settle_update(due: _Due, result: confinement.SafetyTestResult) -> None:
    """Tell the trader how the Test ended, and keep an unfinished one from running again."""
    kind = due.spec.kind
    tested = result.fingerprint or due.fingerprint
    interrupted = result.interrupted and result.result == confinement.INCONCLUSIVE
    with _lock:
        if interrupted:
            _attempted.pop(kind, None)
        else:
            _attempted[kind] = tested
    if interrupted:
        return
    if result.result == confinement.INCONCLUSIVE:
        if confinement.current_fingerprint(kind) != tested:
            return
        if agent_engines_db.mark_untested(kind):
            engine_chat.record_engine_rows(due.spec)
    _tell(due, result, unfinished_sentence(due.spec.title, result.message))


def _tell(due: _Due, result: confinement.SafetyTestResult, unfinished: str) -> None:
    """Settle the engine's inbox line on a pass; open one otherwise, with ``unfinished``
    for a Test that showed nothing."""
    spec = due.spec
    named = f"{spec.title} {result.version}" if result.version else spec.title
    if result.result == confinement.PASS:
        inbox.engine_passed(spec.kind)
        return
    if result.result == confinement.FAIL:
        subject = f"{named} did not pass its safety test"
        text = failed_sentence(
            named, result.reason or result.message, first=due.request is not None
        )
    else:
        subject, text = f"{named} needs its safety test", unfinished
    inbox.engine_notice(due.owner, spec.kind, subject, text, ENGINES_PAGE)


def failed_sentence(named: str, reason: str, *, first: bool = False) -> str:
    ran = (
        "OpenAlgo ran the safety test after you connected the engine"
        if first
        else "OpenAlgo ran the safety test again by itself after the update"
    )
    return (
        f"{ran}, and {named} did not pass: {reason} It answers no chat until it does. Run Test "
        "in Agent settings, Engines, once a newer version is installed."
    )


def unfinished_sentence(title: str, message: str) -> str:
    return (
        f"OpenAlgo ran the safety test again by itself after the update. {message} Chats on "
        f"{title} wait until it passes: press Test in Agent settings, Engines."
    )


def first_unfinished_sentence(title: str, message: str) -> str:
    return (
        f"OpenAlgo ran the safety test after you connected the engine. {message} Chats on "
        f"{title} wait until it passes: press Test in Agent settings, Engines."
    )
