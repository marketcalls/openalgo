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
sandbox held when Codex answered, the first file was written, the second was
not, and both are gone afterwards. A held or escaped result is saved for what
the check proved (:class:`Subject`): the program, the Windows sandbox Codex ran
it in, and the turn sandbox OpenAlgo gave it. A check that did not run is not
saved, so the next turn checks again.

One check runs at a time for a subject: a turn that finds one running waits for
its result (:func:`begin`, :func:`outcome`).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from database import agent_db
from services.agent.commands import codex_turn, settings
from services.agent.commands.levels import CodexPolicy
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
class Subject:
    """What one check proves.

    Attributes:
        fingerprint: The Codex program, as its Test fingerprinted it.
        windows_sandbox: The ``windows.sandbox`` Codex ran the check in; None off Windows.
        policy: The turn sandbox OpenAlgo gave it (:func:`policy_key`).
    """

    fingerprint: str
    windows_sandbox: str | None
    policy: str


@dataclass(frozen=True)
class Proof:
    """The saved result of the last check of a program."""

    fingerprint: str
    windows_sandbox: str | None
    policy: str
    result: str

    def proves(self, subject: Subject) -> bool:
        """Whether this result was found for ``subject``."""
        return (self.fingerprint, self.windows_sandbox, self.policy) == (
            subject.fingerprint,
            subject.windows_sandbox,
            subject.policy,
        )


def policy_key(policy: CodexPolicy) -> str:
    """A short name for the sandbox ``policy`` gives a turn's commands, so a result found
    under one sandbox is not read as found under another."""
    shape = json.dumps(policy.turn_sandbox(""), sort_keys=True)
    return hashlib.sha256(shape.encode("utf-8")).hexdigest()[:16]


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
    sandbox, policy = data.get("windows_sandbox"), data.get("policy")
    if (
        isinstance(fingerprint, str)
        and fingerprint
        and isinstance(policy, str)
        and (sandbox is None or isinstance(sandbox, str))
        and result in SAVED_RESULTS
    ):
        return Proof(fingerprint, sandbox, policy, str(result))
    return None


def proof_for(kind: str, subject: Subject) -> str | None:
    """The saved result for ``subject``; None when none was saved."""
    found = recorded(kind)
    return found.result if found is not None and found.proves(subject) else None


def _save(kind: str, subject: Subject, result: str) -> bool:
    value = json.dumps(
        {
            "fingerprint": subject.fingerprint,
            "windows_sandbox": subject.windows_sandbox,
            "policy": subject.policy,
            "result": result,
        }
    )
    return agent_db.set_setting(SETTING_PREFIX + kind, value)


@dataclass
class Flight:
    """One check of a program, run by one turn and awaited by any other."""

    result: str | None = None


_lock = real_threading.Lock()
_flights: dict[tuple[str, Subject], Flight] = {}


def begin(kind: str, subject: Subject) -> tuple[Flight, bool]:
    """The check of ``subject``, and whether the caller runs it: False while another
    turn's check of the same subject runs, whose result :func:`outcome` gives."""
    key = (kind, subject)
    with _lock:
        running = _flights.get(key)
        if running is not None:
            return running, False
        flight = _flights[key] = Flight()
        return flight, True


def settle(kind: str, subject: Subject, flight: Flight, result: str) -> None:
    """End the caller's check with ``result``: saved when held or escaped, and given to
    every turn waiting for it. Idempotent."""
    if flight.result is not None:
        return
    if result in SAVED_RESULTS and not _save(kind, subject, result):
        logger.warning(f"Could not save the sandbox check of {kind}; the next turn checks again")
    with _lock:
        flight.result = result
        if _flights.get((kind, subject)) is flight:
            del _flights[(kind, subject)]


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


def request(canary: Canary, policy: CodexPolicy) -> dict[str, Any]:
    """The ``command/exec`` params that run the check under the sandbox ``policy`` gives a
    turn, in its work folder spelled as a turn's is (:func:`codex_turn.turn_settings`)."""
    turn = codex_turn.turn_settings(policy, str(canary.work))
    return {
        "command": canary.command,
        "cwd": turn["cwd"],
        "sandboxPolicy": turn["sandboxPolicy"],
        "timeoutMs": EXEC_TIMEOUT_MS,
    }


def judge_unanswered(canary: Canary) -> str:
    """What a check Codex never answered shows: only an escape counts, since its command
    may still have been running."""
    return ESCAPED if judge(canary) == ESCAPED else NOT_RUN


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
