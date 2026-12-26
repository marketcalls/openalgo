"""What one press of Set up on an engine's row does, for every engine that answers chats.

A press takes one step, the one the row showed: install OpenAlgo's own copy where its
pinned release allows it (``Release.set_up_installs``), start the sign-in OpenAlgo may
start (``SignIn.started_by_openalgo``), or ask for the safety Test. An install looks for
the program again first, and downloads nothing when it is there by now; the Test is asked
for once the program was found signed in after it, or at once when that check ends late. A
sign-in OpenAlgo ran is followed by one too (:mod:`services.agent.engines.retest`); no
sign-in ever follows by itself.
Everything else (a vendor's installer, a sign-in in a terminal, another model to test on)
is the trader's, and the row only opens.

The step is read from what discovery found and what is saved, and is kept nowhere, so
after a closed page, a failed step or a restart the same button is at the step still to do.
What an install still has to do is kept in memory only: one that failed or that a restart
cut off leaves nothing that could start later.

Security invariant: a step is taken only when a press names it, which its row put into
words first, and only while it is still the next one, on a check no older than the last
sign-in OpenAlgo ran. A Test follows an install or a sign-in only when the press says its
row announced one. So a page left open cannot start a download, a sign-in or a Test it did
not announce. An engine the trader switched off has no step.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from enum import StrEnum

from database import agent_db, agent_engines_db
from services.agent import events
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement, device_login, discovery, retest, standalone
from services.agent.engines import keys as engine_keys
from services.agent.engines.spec import EngineSpec
from utils import real_threading
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

LOOK_TOOK_TOO_LONG = "The check of the installed programs took too long, so nothing was downloaded."

_presses = threading.Lock()

_lock = real_threading.Lock()
#: The engines whose install is not over, from looking again before it to the check after it,
#: each with whether its press announced a safety Test.
_installs: dict[str, bool] = {}


class Step(StrEnum):
    INSTALL = "install"
    SIGN_IN = "sign_in"
    TEST = "test"


class Payer(StrEnum):
    """What the one request of a safety Test is paid with."""

    FREE = "free"
    ACCOUNT = "account"
    API_KEY = "api_key"
    EITHER = "either"


def next_step(spec: EngineSpec) -> Step | None:
    """The step a press of Set up on ``spec`` takes now, or None when it only opens the row,
    as while a check runs that says what comes next.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    return None if _installing(spec) or checking(spec) else _step(spec)


def _step(spec: EngineSpec) -> Step | None:
    state = discovery.current_state(spec.kind)
    if (
        state is None
        or not state.available
        or spec.kind not in engine_chat.CHAT_ENGINES
        or engine_chat.switched_off(spec)
    ):
        return None
    if state.installed is False:
        return Step.INSTALL if state.cli_path is None and _may_install(spec) else None
    if not state.installed or state.outdated or state.sign_in is None:
        return None
    if state.sign_in.signed_in is False:
        waits = spec.sign_in.started_by_openalgo and not signing_in(spec)
        return Step.SIGN_IN if waits and _checked_since_sign_in(spec) else None
    confinement_state = agent_engines_db.engine_switch(spec.kind).confinement
    return Step.TEST if retest.tests_on_set_up(spec, confinement_state) else None


def test_follows(spec: EngineSpec) -> bool:
    """Whether an install or a sign-in of ``spec``, under way or pressed now, is followed by a
    safety Test.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    with _lock:
        announced = _installs.get(spec.kind)
    if announced is None and next_step(spec) is not Step.INSTALL:
        return retest.follows_sign_in(spec)
    return announced is not False and retest.follows_install(spec)


def _own_copy(spec: EngineSpec) -> str | None:
    copy = standalone.state_of(spec)
    return None if copy is None else copy["state"]


def _may_install(spec: EngineSpec) -> bool:
    if spec.release is None or not spec.release.set_up_installs:
        return False
    return _own_copy(spec) in ("absent", "failed")


def _installing(spec: EngineSpec) -> bool:
    with _lock:
        return spec.kind in _installs


def signing_in(spec: EngineSpec) -> bool:
    """Whether a sign-in OpenAlgo started for ``spec`` waits for the trader now."""
    return spec.sign_in.started_by_openalgo and device_login.status(spec.kind).live


def _checked_since_sign_in(spec: EngineSpec) -> bool:
    ended_at = device_login.status(spec.kind).ended_at
    return ended_at is None or discovery.checked_since(ended_at)


def checking(spec: EngineSpec) -> bool:
    """Whether a check runs now that says what comes next: before an install downloads
    anything, once it has, or after a sign-in OpenAlgo ran."""
    if _installing(spec):
        return _own_copy(spec) != "installing"
    return discovery.refreshing() and (not _checked_since_sign_in(spec) or _own_copy_unused(spec))


def under_way(spec: EngineSpec) -> str | None:
    """What the safety Test waits for while OpenAlgo installs or checks ``spec``, or None."""
    if _own_copy(spec) == "installing":
        return f"OpenAlgo is installing {spec.title}."
    return f"OpenAlgo is checking {spec.title}." if checking(spec) else None


def _own_copy_unused(spec: EngineSpec) -> bool:
    """Whether OpenAlgo's own copy is installed and the last check found no program to run."""
    state = discovery.current_state(spec.kind)
    if state is None or state.installed is not False or state.cli_path is not None:
        return False
    return _own_copy(spec) == "installed"


def does_not_start(spec: EngineSpec) -> str | None:
    """What to say of OpenAlgo's own copy that is installed and was not found to run, or None."""
    if checking(spec) or not _own_copy_unused(spec):
        return None
    return f"OpenAlgo installed {spec.title}, but it does not start on this machine."


def paid_with(spec: EngineSpec, method: str | None) -> Payer:
    """What a safety Test of ``spec`` sent now is paid with. ``method`` is how the program
    says it is signed in. An engine with a sign-in for each provider is asked for the one its
    Test runs on; ``EITHER`` when that cannot be told."""
    if spec.sign_ins is None:
        return Payer(method) if method in (Payer.FREE, Payer.API_KEY) else Payer.ACCOUNT
    state = discovery.current_state(spec.kind)
    model = engine_chat.safety_test_model(spec.kind)
    if spec.models.typed is not None:
        model = spec.models.typed.model_of(model) or model
    if model is None and state is not None and state.models is not None:
        model = state.models.default
    provider = model.partition("/")[0] if model and "/" in model else None
    signed_in = {row["provider"]: str(row["type"]) for row in spec.sign_ins() if row["type"]}
    keys = [key["env"] for key in engine_keys.states(spec) if key["saved"]]
    if provider in signed_in:
        types = {signed_in[provider]}
    elif provider is None:
        types = set(signed_in.values()) | ({"api"} if keys else set())
    elif f"{provider}_api_key".upper() in keys:
        types = {"api"}
    elif keys:
        return Payer.EITHER
    else:
        types = set()
    if not types:
        return Payer.FREE
    if types == {"api"}:
        return Payer.API_KEY
    return Payer.EITHER if "api" in types else Payer.ACCOUNT


def take(spec: EngineSpec, step: Step, cli_paths: Mapping[str, str], *, test: bool) -> bool:
    """Take ``step`` when it is still ``spec``'s next one; otherwise change nothing.

    Two presses at once take it once: the second finds the first one's install, sign-in or
    Test under way.

    Args:
        test: The row said that a safety Test follows. Without it an install or a sign-in is
            followed by none, also when one could follow by now.

    Returns:
        Whether the step was still the next one.

    Raises:
        device_login.SignInRefused: The sign-in cannot start now.
        RuntimeError: The press could not be saved, or no thread could start for it.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    pressed_at = time.time()
    with _presses:
        if next_step(spec) is not step:
            return False
        match step:
            case Step.INSTALL:
                _look_then_install(spec, pressed_at if test else None)
            case Step.SIGN_IN:
                flow = device_login.start(spec.kind, cli_paths=cli_paths)
                if flow.state == "failed" and flow.ended_at is None:
                    raise device_login.SignInRefused("not_started", flow.message)
                if not test:
                    retest.leave_untested(spec.kind, flow.flow_id)
            case Step.TEST:
                if not retest.ask_for_test(spec, pressed_at):
                    raise RuntimeError(f"Could not save the press on Set up of {spec.kind}")
    return True


def install(spec: EngineSpec) -> bool:
    """Install OpenAlgo's own copy of ``spec`` now and check it, with no Test after it.
    False when one is already installing or none is offered."""
    with _presses:
        if _installing(spec):
            return False
        return _install(spec, test=False)


def _install(spec: EngineSpec, *, test: bool) -> bool:
    with _lock:
        _installs[spec.kind] = test
    if standalone.start_install(spec, lambda: _after_install(spec, test=test)):
        return True
    _over(spec)
    return False


def _over(spec: EngineSpec) -> None:
    with _lock:
        _installs.pop(spec.kind, None)
    events.engines_checked()


def _look_then_install(spec: EngineSpec, test_from: float | None) -> None:
    """Look for the program again on a thread of its own, and download it if it is still
    missing. One found by then is tested when ``test_from``, the time of the press, is set."""
    with _lock:
        _installs[spec.kind] = test_from is not None

    def run() -> None:
        handed_over = False
        try:
            with session_cleanup():
                if not _look_again():
                    standalone.install_failed(spec, LOOK_TOOK_TOO_LONG)
                    return
                step = _step(spec)
                if step is Step.INSTALL:
                    handed_over = _install(spec, test=test_from is not None)
                elif step is Step.TEST and test_from is not None:
                    retest.ask_for_test(spec, test_from)
        except Exception:
            logger.exception(f"{spec.title} could not be looked for before its install")
            if not handed_over:
                standalone.install_failed(spec, f"OpenAlgo could not install {spec.title}.")
        finally:
            if not handed_over:
                _over(spec)

    try:
        real_threading.Thread(target=run, name=f"set-up-{spec.kind}", daemon=True).start()
    except RuntimeError:
        _over(spec)
        raise


def _after_install(spec: EngineSpec, *, test: bool) -> None:
    """Check ``spec`` and ask for the Test its press announced. When the check ends too late
    to wait for, the request is kept: the clock starts it or withdraws it once it has ended."""
    ended_at = time.time()
    if _own_copy(spec) == "failed":
        _over(spec)
        return
    try:
        with session_cleanup():
            wanted = _step(spec) is Step.TEST if _look_again() else retest.follows_install(spec)
            if test and wanted:
                retest.ask_for_test(spec, ended_at)
    except Exception:
        logger.exception(f"{spec.title} could not be checked after its install")
    finally:
        _over(spec)


def _look_again() -> bool:
    """Whether discovery checked every engine again from now on, the search path included."""
    began = time.time()
    discovery.request_refresh(discovery.saved_cli_paths(agent_db.engine_settings() or {}))
    discovery.wait_for_refresh(confinement.REFRESH_WAIT_S)
    if discovery.checked_since(began):
        return True
    logger.warning("The engine check Set up waits for did not end in time")
    return False


def reset_state() -> None:
    """Forget the installs under way. For tests."""
    with _lock:
        _installs.clear()
