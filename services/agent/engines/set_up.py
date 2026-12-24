"""What one press of Set up on an engine's row does, for every engine that answers chats.

A press takes one step, the one the row showed: install OpenAlgo's own copy where its
pinned release allows it (``Release.set_up_installs``), start the sign-in OpenAlgo may
start (``SignIn.started_by_openalgo``), or ask for the safety Test. The press also asks
for the Test that follows an install, and a sign-in OpenAlgo ran is followed by one
(:mod:`services.agent.engines.retest`); no sign-in ever follows by itself. Everything else
(a vendor's installer, a sign-in in a terminal, another model to test on) is the trader's,
and the row only opens.

The step is read from what discovery found and what is saved, and is kept nowhere, so
after a closed page, a failed step or a restart the same button is at the step still to do.

Security invariant: a step is taken only when a press names it, which its row put into
words first, and only while it is still the next one, so a page left open cannot start a
download, a sign-in or a Test it did not announce. An engine the trader switched off has
no step.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from enum import StrEnum

from database import agent_engines_db
from services.agent.engines import chat as engine_chat
from services.agent.engines import device_login, discovery, retest, standalone
from services.agent.engines.spec import EngineSpec

_presses = threading.Lock()


class Step(StrEnum):
    INSTALL = "install"
    SIGN_IN = "sign_in"
    TEST = "test"


def next_step(spec: EngineSpec) -> Step | None:
    """The step a press of Set up on ``spec`` takes now, or None when it only opens the row.

    Raises:
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    state = discovery.current_state(spec.kind)
    if (
        state is None
        or not state.available
        or spec.kind not in engine_chat.CHAT_ENGINES
        or engine_chat.switched_off(spec)
    ):
        return None
    if state.installed is False:
        return Step.INSTALL if state.cli_path is None and _installs(spec) else None
    if not state.installed or state.outdated or state.sign_in is None:
        return None
    if state.sign_in.signed_in is False:
        waits = spec.sign_in.started_by_openalgo and not signing_in(spec)
        return Step.SIGN_IN if waits else None
    confinement_state = agent_engines_db.engine_switch(spec.kind).confinement
    return Step.TEST if retest.tests_on_set_up(spec, confinement_state) else None


def _installs(spec: EngineSpec) -> bool:
    if spec.release is None or not spec.release.set_up_installs:
        return False
    copy = standalone.state_of(spec)
    return copy is not None and copy["state"] in ("absent", "failed")


def signing_in(spec: EngineSpec) -> bool:
    """Whether a sign-in OpenAlgo started for ``spec`` waits for the trader now."""
    return spec.sign_in.started_by_openalgo and device_login.status(spec.kind).live


def take(spec: EngineSpec, step: Step, cli_paths: Mapping[str, str]) -> bool:
    """Take ``step`` when it is still ``spec``'s next one; otherwise change nothing.

    Two presses at once take it once: the second finds the first one's install, sign-in or
    Test under way.

    Returns:
        Whether the step was still the next one.

    Raises:
        device_login.SignInRefused: The sign-in cannot start now.
        RuntimeError: The press could not be saved.
        SQLAlchemyError: The engine's saved switch could not be read.
    """
    pressed_at = time.time()

    def look_again() -> None:
        discovery.request_refresh(cli_paths)

    with _presses:
        if next_step(spec) is not step:
            return False
        match step:
            case Step.INSTALL:
                retest.ask_for_test(spec, pressed_at)
                standalone.start_install(spec, look_again)
            case Step.SIGN_IN:
                device_login.start(spec.kind, cli_paths=cli_paths)
            case Step.TEST:
                if not retest.ask_for_test(spec, pressed_at):
                    raise RuntimeError(f"Could not save the press on Set up of {spec.kind}")
    return True
