"""An engine safety-tested again by itself after its program changed.

Security invariant: a program answers chats only once the program resolved now
has passed the safety Test. Nothing here relaxes that. An update still refuses
every turn until a Test passes; this module only starts that Test without
waiting for the trader, through the Test button's own path
(:func:`services.agent.engines.chat.run_engine_test`), with the same tools,
permissions, time limit and sign-in. A pass saves the fingerprint the Test read
before it ran, and a program that changed while it ran is not saved as passed.

An engine is due when the ``engine_retest`` setting is on; the engine is on for
chats and saved ``confined``; the program discovery found for it is installed,
current and signed in, and fingerprints differently from the one that passed;
and no Test of that fingerprint has run in this process. It is tested only
while no turn or Test of that engine runs and an engine slot is free, and one
engine at a time.

The agent clock checks on every tick, which also reads what the last discovery
refresh found, and starts discovery's first check when it has none. A chat
refused for the change checks at once and is told to wait for the Test. The
Test asks discovery to look again before it runs, so the fingerprint it saves
holds the new version.

How it ends:

- pass: the engine answers again, and the engines page shows one line;
- fail: the Test switched the engine off, as a failed Test does, and one inbox
  line says so;
- inconclusive or stopped at its time limit: the engine is saved ``untested``,
  so chats stay refused and the same program is not tested again after a
  restart, and one inbox line asks for Test. When the program changed again
  meanwhile, the newer one is due instead and no line is left.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engines_db
from database.auth_db import get_api_key_for_tradingview
from database.user_db import find_user_by_username
from services.agent import events, inbox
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


@dataclass(frozen=True)
class Outcome:
    """How the last automatic Test of an engine ended, for the engines page.

    Attributes:
        result: ``pass``, ``fail`` or ``inconclusive``.
        message: What the trader reads.
        at: When it ended, in Unix seconds.
    """

    result: str
    message: str
    at: float

    def to_dict(self) -> dict[str, Any]:
        """The outcome as the engine listing carries it."""
        return {"result": self.result, "message": self.message, "at": int(self.at)}


@dataclass(frozen=True)
class _Due:
    spec: EngineSpec
    fingerprint: str
    version: str | None
    owner: str
    api_key: str = field(repr=False)


_lock = real_threading.Lock()
_running: str | None = None
#: The fingerprint each engine's automatic Test was last started on, so one
#: that broke before it could end is not started again for the same program.
_attempted: dict[str, str] = {}
_outcomes: dict[str, Outcome] = {}
_first_check_asked = False


def running(kind: str) -> bool:
    """Whether an automatic Test of ``kind`` runs now."""
    with _lock:
        return _running == kind


def last_outcome(kind: str) -> dict[str, Any] | None:
    """How the last automatic Test of ``kind`` in this process ended, or None."""
    with _lock:
        outcome = _outcomes.get(kind)
    return None if outcome is None else outcome.to_dict()


def reset_state() -> None:
    """Forget the running Test, the attempts and the outcomes. For tests."""
    global _running, _first_check_asked
    with _lock:
        _running = None
        _first_check_asked = False
        _attempted.clear()
        _outcomes.clear()


def check() -> str | None:
    """Start the automatic Test of an engine that is due and free.

    The agent clock calls it on every tick. When an engine could be due and
    discovery has not checked yet, it starts discovery's first check instead,
    once in the life of the process.

    Returns:
        The kind whose Test started, or None.
    """
    if not agent_settings.retests_engines_after_update():
        return None
    saved = agent_db.engine_settings()
    if not saved:
        return None
    passed = {kind: str(row["confined_fingerprint"]) for kind, row in saved.items() if _passed(row)}
    if any(discovery.current_state(kind) is None for kind in passed):
        _ask_first_check(saved)
        return None
    for kind, fingerprint in passed.items():
        due = _due(kind, fingerprint)
        if due is not None and _start(due):
            return kind
    return None


def _ask_first_check(saved: Mapping[str, Mapping[str, Any]]) -> None:
    global _first_check_asked
    with _lock:
        if _first_check_asked:
            return
        _first_check_asked = True
    discovery.snapshot(discovery.saved_cli_paths(saved))


def after_change(kind: str, switch: agent_engines_db.EngineSwitch) -> bool:
    """Whether a turn refused for ``kind``'s changed program waits for the automatic Test.

    True while one runs, or when one is due, which starts now if the engine is
    free and on the clock's next tick otherwise. False with the setting off,
    so the turn is refused as changed, as it is without this module.
    """
    if running(kind):
        return True
    if not _passed_switch(switch) or not agent_settings.retests_engines_after_update():
        return False
    due = _due(kind, str(switch.confined_fingerprint))
    if due is None:
        return False
    _start(due)
    return True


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
    if engine_run.unavailable_sentence(spec) is not None:
        return None
    fingerprint = confinement.program_fingerprint(state)
    if fingerprint is None or fingerprint == saved or _tried(kind, fingerprint):
        return None
    owner = _owner()
    if owner is None:
        return None
    return _Due(spec, fingerprint, state.version, owner[0], owner[1])


def _tried(kind: str, fingerprint: str) -> bool:
    """Whether a Test, the trader's or this module's, already ran on ``fingerprint``."""
    if confinement.tested_fingerprint(kind) == fingerprint:
        return True
    with _lock:
        return _attempted.get(kind) == fingerprint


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
    """Whether the Test would compete with nothing: no turn or Test of ``kind`` runs,
    and an engine slot is free."""
    runs = engine_run.running()
    return (
        not confinement.testing(kind)
        and all(run.spec.kind != kind for run in runs)
        and len(runs) < engine_run.MAX_ENGINE_PROCESSES
    )


def _start(due: _Due) -> bool:
    """Claim the one automatic Test for ``due`` and run it on its own thread.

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
    try:
        spawn_background(lambda: _job(due), f"engine-retest-{kind}")
    except BaseException:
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


def _job(due: _Due) -> None:
    outcome = None
    try:
        with session_cleanup():
            outcome = _retest(due.spec)
    except Exception:
        logger.exception(f"The safety test of {due.spec.title} after its update did not finish")
    finally:
        _release(due.spec.kind, outcome)
        events.engines_checked()


def _retest(spec: EngineSpec) -> Outcome | None:
    """Have discovery look again, then run the Test if it is still due and free.

    Returns:
        How it ended, or None when it did not run or the program changed again.
    """
    saved = agent_db.engine_settings()
    if saved is None:
        return None
    discovery.request_refresh(discovery.saved_cli_paths(saved))
    if not discovery.wait_for_refresh(confinement.REFRESH_WAIT_S):
        logger.warning(f"The engine check was still running when {spec.title} was tested again")
    switch = agent_engines_db.engine_switch(spec.kind)
    if not _passed_switch(switch) or not agent_settings.retests_engines_after_update(fresh=True):
        return None
    due = _due(spec.kind, str(switch.confined_fingerprint))
    if due is None or not _free(spec.kind):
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
        if exc.status < 500:
            with _lock:
                _attempted.pop(spec.kind, None)
            return None
        result = confinement.SafetyTestResult(confinement.INCONCLUSIVE, exc.sentence)
    return _settle(due, result)


def _sign_in_command(spec: EngineSpec) -> str | None:
    state = discovery.current_state(spec.kind)
    return discovery.sign_in_command(
        spec,
        state.path if state is not None else None,
        discovery.command_context(remote_client=True),
    )


def _settle(due: _Due, result: confinement.SafetyTestResult) -> Outcome | None:
    """Tell the trader how the Test ended, and keep an unfinished one from running again."""
    spec = due.spec
    named = f"{spec.title} {due.version}" if due.version else spec.title
    if result.result == confinement.PASS:
        return Outcome(result.result, passed_sentence(named), time.time())
    if result.result == confinement.FAIL:
        text = failed_sentence(named, result.reason or result.message)
        inbox.engine_notice(due.owner, f"{named} is switched off for chats", text, ENGINES_PAGE)
        return Outcome(result.result, text, time.time())
    if confinement.current_fingerprint(spec.kind) != due.fingerprint:
        return None
    if agent_engines_db.mark_untested(spec.kind):
        engine_chat.record_engine_rows(spec)
    text = unfinished_sentence(spec.title, result.message)
    inbox.engine_notice(due.owner, f"{named} needs its safety test", text, ENGINES_PAGE)
    return Outcome(result.result, text, time.time())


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
