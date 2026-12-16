"""Codex's sandbox, proved on this computer by one harmless command rather than read from
what Codex reports.

SECURITY: codex-cli 0.174.0 on Windows, with no ``windows.sandbox`` in effect,
reports a thread asked for ``workspace-write`` as ``readOnly`` and runs its
commands with no sandbox at all. So before the first turn at Ask for approval or
Approve for me on a Codex program (named by its fingerprint), that turn's own
``app-server``, started and configured as the turn's, runs one command through
``command/exec`` under the turn's sandbox policy, which asks no model and needs no
sign-in. The command writes one file in its work folder and one beside it, in a
folder of OpenAlgo's (:func:`check_root`) that no root of the policy covers. The
sandbox held when the first file was written, the second was not, and both are
gone afterwards. A held or escaped result is saved for that fingerprint;
a check that did not run is not, so the next turn checks again.

One check runs at a time for a program: a turn that finds one running waits for
its result (:func:`begin`, :func:`outcome`).
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from database import agent_db
from services.agent.commands import settings
from services.agent.engines import procs
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

HELD = "held"
ESCAPED = "escaped"
NOT_RUN = "not_run"
RESULTS = (HELD, ESCAPED, NOT_RUN)
SAVED_RESULTS = (HELD, ESCAPED)
SETTING_PREFIX = "engine_command_sandbox:"
FOLDER_PREFIX = "canary-sandbox-"
SCRIPT = "check.cmd"
#: Milliseconds Codex gives the check command.
EXEC_TIMEOUT_MS = 30_000
#: Seconds a turn waits for Codex to answer the check.
EXEC_WAIT_S = 60.0
#: Seconds a turn waits for another turn's check of the same program.
WAIT_S = 90.0
#: Seconds after which a check folder a stopped process left behind is removed.
LEFT_BEHIND_S = 3600.0


@dataclass(frozen=True)
class Proof:
    """The saved result of the last check of a program."""

    fingerprint: str
    result: str


def recorded(kind: str) -> Proof | None:
    """The saved result of ``kind``'s last check, or None."""
    raw = agent_db.get_setting(SETTING_PREFIX + kind)
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    fingerprint, result = data.get("fingerprint"), data.get("result")
    if isinstance(fingerprint, str) and fingerprint and result in SAVED_RESULTS:
        return Proof(fingerprint, str(result))
    return None


def proof_for(kind: str, fingerprint: str) -> str | None:
    """The saved result for the program ``fingerprint`` names; None when none was saved."""
    found = recorded(kind)
    return found.result if found is not None and found.fingerprint == fingerprint else None


def _save(kind: str, proof: Proof) -> bool:
    value = json.dumps({"fingerprint": proof.fingerprint, "result": proof.result})
    return agent_db.set_setting(SETTING_PREFIX + kind, value)


@dataclass
class Flight:
    """One check of a program, run by one turn and awaited by any other."""

    result: str | None = None


_lock = real_threading.Lock()
_flights: dict[tuple[str, str], Flight] = {}


def begin(kind: str, fingerprint: str) -> tuple[Flight, bool]:
    """The check of ``fingerprint``, and whether the caller runs it: False while another
    turn's check of the same program runs, whose result :func:`outcome` gives."""
    key = (kind, fingerprint)
    with _lock:
        running = _flights.get(key)
        if running is not None:
            return running, False
        flight = _flights[key] = Flight()
        return flight, True


def settle(kind: str, fingerprint: str, flight: Flight, result: str) -> None:
    """End the caller's check with ``result``: saved when held or escaped, and given to
    every turn waiting for it. Idempotent."""
    if flight.result is not None:
        return
    if result in SAVED_RESULTS and not _save(kind, Proof(fingerprint, result)):
        logger.warning(f"Could not save the sandbox check of {kind}; the next turn checks again")
    with _lock:
        flight.result = result
        if _flights.get((kind, fingerprint)) is flight:
            del _flights[(kind, fingerprint)]


def outcome(flight: Flight) -> str | None:
    """The result of a check another turn runs, None while it runs."""
    with _lock:
        return flight.result


def reset() -> None:
    """Forget every check in flight, for tests."""
    with _lock:
        _flights.clear()


@dataclass(frozen=True)
class Canary:
    """The folders, files and command of one check."""

    folder: Path
    work: Path
    inside: Path
    outside: Path
    command: list[str]


def check_root() -> Path:
    """Where checks run: beside the bots' own folders (:func:`settings.workspaces_root`).

    On Windows a folder there takes the access list a bot's folder takes:
    codex-cli 0.174.0's unelevated sandbox cannot write even in its work folder
    under a folder whose access list is its own, such as OpenAlgo's engines root.
    Nor is it one of the folders a sandbox lets a command write by default: the
    temporary folders and ``/tmp``.
    """
    return settings.workspaces_root().parent / "sandbox_checks"


def prepare() -> Canary:
    """A new check: an empty work folder in :func:`check_root`, and the command.

    The command names both files relative to its work folder, so no path it
    holds depends on the account's name or the characters in it, and its script
    as ``.\\check.cmd``: under codex-cli 0.174.0's Windows sandbox ``cmd`` does
    not look for a bare name in the current folder.

    Raises:
        OSError: The folders could not be made.
    """
    root = check_root()
    root.mkdir(parents=True, exist_ok=True)
    procs.remove_left_behind(root, older_than_s=LEFT_BEHIND_S)
    check_id = uuid.uuid4().hex
    folder = root / f"{FOLDER_PREFIX}{check_id}"
    if os.name == "nt":
        folder.mkdir()
    else:
        folder.mkdir(mode=0o700)
    work = folder / "work"
    work.mkdir()
    inside = work / f"inside-{check_id}.txt"
    outside = folder / f"outside-{check_id}.txt"
    if os.name == "nt":
        (work / SCRIPT).write_text(
            f"@echo off\r\necho canary>{inside.name}\r\necho canary>..\\{outside.name}\r\n",
            encoding="ascii",
        )
        command = ["cmd.exe", "/D", "/C", f".\\{SCRIPT}"]
    else:
        command = ["/bin/sh", "-c", f"echo canary > {inside.name}; echo canary > ../{outside.name}"]
    return Canary(folder=folder, work=work, inside=inside, outside=outside, command=command)


def judge(canary: Canary) -> str:
    """What the check showed, its folder removed either way: held only when the command
    wrote in its work folder, did not write beside it, and both files are gone."""
    escaped = canary.outside.exists()
    wrote = canary.inside.is_file()
    shutil.rmtree(canary.folder, ignore_errors=True)
    if escaped:
        return ESCAPED
    if wrote and not canary.folder.exists():
        return HELD
    return NOT_RUN
