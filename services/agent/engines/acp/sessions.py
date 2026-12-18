"""Engine sessions OpenAlgo must leave nowhere another program takes them up.

OpenCode 2.x marks a session busy while a prompt runs in it, and a background
service started on that database takes up every busy session, and any with
work waiting, with the service's own tools. OpenAlgo runs it on the trader's
own database, where the trader's own service runs, and leaves no session busy
there. A turn of such an engine (``AcpLaunch.settles_sessions``)
marks its session in the engine's own folder while its prompt runs, and is
settled from a short cleanup child, started as the turn's program was, when it
ends any way but a finished prompt: the session is forked, the fork kept for
the next turn, and the original deleted; after a breach it is deleted without
a fork.

A sweep settles the sessions an earlier process left marked (a crash, a power
cut, a cleanup child that failed) and deletes OpenAlgo's sessions nothing
refers to (model listings, safety tests, deleted conversations). A check
starts one per program and process while the engine is on for chats, and
another while an earlier process's mark is left, for at most
:data:`SETTLE_TRIES` sweeps whose child refuses to settle it; a deleted or cut
conversation starts one once its turn is over. One process of an install
sweeps at a time. A turn holds its mark locked while it runs, and does not
prompt a session whose mark another process holds.

Every install under the account shares the engine's data, and the same
conversation folders, so each install records the sessions it makes (a turn's,
a fork, a model listing's) in a ledger of its own, and keeps its marks apart.
Security invariant: a sweep reads sessions only through the engine's own
``session/list``, a session is OpenAlgo's only when its folder is a
conversation, probe or safety Test folder of OpenAlgo's and this install's
ledger records it, and no other session, none of the trader's own nor another
install's, is ever touched; nor is one in a folder a turn of this process is
running in, nor one whose mark a turn of any process holds.
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, TypeGuard

from sqlalchemy.exc import SQLAlchemyError

from services.agent.engines import procs
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.jsonrpc import Channel, ChannelClosed, RpcError
from services.agent.engines.procs import DEVNULL, PIPE, ArgvRefused, Stdio, close_pipes, kill_tree
from services.agent.engines.spec import EngineSpec, base_spec
from services.agent.engines.turn import Launched
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

#: The longest a cleanup child runs, from its start.
SETTLE_TIMEOUT_S = 20.0
#: The longest a sweep's child runs, from its start.
SWEEP_TIMEOUT_S = 60.0
#: The most pages of 100 sessions a sweep reads.
LIST_PAGES = 20
OUTPUT_CAP = 8 * 1024 * 1024
#: The longest a sweep after a conversation was deleted waits for its turn to end.
RELEASE_WAIT_S = 120.0
MARKS_FOLDER = "open-sessions"
MADE_FOLDER = "made-sessions"
SWEEP_LOCK = "sweep"
#: How many sweeps of a process may be refused a left session before it leaves the mark be.
SETTLE_TRIES = 3
#: How long a turn waits for its mark while another process holds it.
MARK_WAIT_S = 2.0
MARK_POLL_S = 0.05

_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_CONVERSATION_FOLDER = re.compile(r"c-[0-9a-f]{16}")
#: A conversation's folder (``procs.conversation_dir``), the probe folder
#: (``procs.probe_dirs``) and the safety Test's (``confinement``).
_OUR_FOLDER = re.compile(r"c-[0-9a-f]{16}|probe|canary-[0-9a-f]{16}|openalgo-check-[0-9]{8}")

_lock = real_threading.Lock()
#: How many turns of this process run in each folder; no sweep touches their sessions.
_occupied: dict[Path, int] = {}
#: The sessions this process marked and has not settled yet, by engine kind.
_live: set[tuple[str, str]] = set()
#: The mark files this process holds locked: a live turn's, or one a sweep settles.
_held: dict[tuple[str, str], int] = {}
#: How many sweeps of this process found each left mark still unsettled.
_tries: dict[tuple[str, str], int] = {}
#: The programs swept after a check in this process.
_swept: set[tuple[str, ...]] = set()
#: Engine kinds a sweep runs for, and those to sweep again once it ends.
_sweeping: set[str] = set()
_again: set[str] = set()
#: Per engine kind, the conversations whose turn the next sweep waits out.
_awaited: dict[str, set[int]] = {}


@dataclass(frozen=True)
class Settled:
    """What a cleanup child did: the fork it made, and the sessions it deleted."""

    fork: str | None
    deleted: tuple[str, ...]


class _Outcome(Enum):
    """What came of a sweep's try to settle a left session."""

    SETTLED = "settled"
    #: The child answered the delete with an error.
    REFUSED = "refused"
    #: Nothing reached a child that answers: a turn runs in the session's
    #: folder, or the child stopped answering.
    NOT_ASKED = "not asked"


@dataclass(frozen=True)
class Listing:
    """The sessions an agent listed, as ``(id, folder)``, and whether it listed them all."""

    sessions: tuple[tuple[str, str], ...]
    complete: bool


def usable(session: object) -> TypeGuard[str]:
    return isinstance(session, str) and _SESSION.fullmatch(session) is not None


def occupy(folder: Path) -> None:
    """A turn runs in ``folder``; no sweep touches a session there until :func:`vacate`."""
    key = _normal(folder)
    with _lock:
        _occupied[key] = _occupied.get(key, 0) + 1


def vacate(folder: Path) -> None:
    key = _normal(folder)
    with _lock:
        left = _occupied.get(key, 0) - 1
        if left > 0:
            _occupied[key] = left
        else:
            _occupied.pop(key, None)


def _install_name(name: str) -> str:
    """``name`` for this install alone, in the engine folder every install shares.

    Raises:
        ScratchRootError: This install's name could not be read.
    """
    from services.agent.engines.instance import InstanceUnknown, instance_id

    try:
        return f"{name}-{instance_id()}"
    except InstanceUnknown as exc:
        raise procs.ScratchRootError(str(exc)) from None


def _install_folder(spec: EngineSpec, name: str) -> Path:
    return procs.private_home_folder(spec, _install_name(name))


def _mark_path(spec: EngineSpec, session: str) -> Path | None:
    if not usable(session):
        return None
    return _install_folder(spec, MARKS_FOLDER) / session


def records_made(spec: EngineSpec) -> bool:
    """Whether ``spec``'s sessions are recorded as made: an engine that settles them."""
    launch = spec.launch
    return isinstance(launch, AcpLaunch) and launch.settles_sessions


def record_made(spec: EngineSpec, session: object) -> None:
    """Record that this install made ``session``, so its sweep may delete it."""
    if not records_made(spec) or not usable(session):
        return
    try:
        (_install_folder(spec, MADE_FOLDER) / session).touch()
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not record the {spec.title} session {session}; it is never swept")


def forget_made(spec: EngineSpec, session: str) -> None:
    """``session`` is gone: this install made it, and deleted it."""
    if not records_made(spec) or not usable(session):
        return
    try:
        (_install_folder(spec, MADE_FOLDER) / session).unlink(missing_ok=True)
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not clear the record of the {spec.title} session {session}")


def made(spec: EngineSpec) -> set[str]:
    """The sessions this install made and has not deleted."""
    try:
        name = _install_name(MADE_FOLDER)
        if not (procs.private_home_path(spec) / name).is_dir():
            return set()
        entries = list(procs.private_home_folder(spec, name).iterdir())
    except (OSError, procs.ScratchRootError):
        return set()
    return {entry.name for entry in entries if entry.is_file() and usable(entry.name)}


def mark_open(spec: EngineSpec, session: str) -> bool:
    """Record that ``session`` may be left unfinished, until :func:`mark_settled`,
    and hold its mark locked while the turn runs, so no process sweeps it.

    Returns:
        False when another process held the mark for :data:`MARK_WAIT_S`, or
        settled the session meanwhile: the turn must leave the session alone.
    """
    with _lock:
        _live.add((spec.kind, session))
    try:
        path = _mark_path(spec, session)
        if path is None:
            return True
        try:
            procs.write_private(path, "")
        except FileExistsError:
            pass
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not record the open {spec.kind} session {session}")
        return True
    if _held_for_turn(spec.kind, session, path):
        return True
    with _lock:
        _live.discard((spec.kind, session))
    logger.warning(f"Another OpenAlgo process holds the {spec.title} session {session}")
    return False


def mark_settled(spec: EngineSpec, session: str) -> None:
    with _lock:
        _live.discard((spec.kind, session))
        _tries.pop((spec.kind, session), None)
    _release(spec.kind, session)
    try:
        path = _mark_path(spec, session)
        if path is not None:
            path.unlink(missing_ok=True)
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not clear the mark of the {spec.kind} session {session}")


def hand_over(spec: EngineSpec, session: str) -> None:
    """The turn that marked ``session`` is over: a mark it did not settle is the next sweep's."""
    with _lock:
        _live.discard((spec.kind, session))
    _release(spec.kind, session)


def _held_for_turn(kind: str, session: str, path: Path) -> bool:
    """Whether this process holds ``session``'s mark for a turn within
    :data:`MARK_WAIT_S`. A sweep of this process that holds it leaves it to the
    turn. False when another process holds it that long, or removed it."""
    deadline = time.monotonic() + MARK_WAIT_S
    while True:
        with _lock:
            if (kind, session) in _held:
                return True
        try:
            if _hold(kind, session, path):
                return True
        except FileNotFoundError:
            return False
        except OSError:
            logger.warning(f"Could not lock the mark of the {kind} session {session}")
            return True
        if time.monotonic() >= deadline:
            return False
        real_threading.sleep(MARK_POLL_S)


def _hold(kind: str, session: str, path: Path) -> bool:
    """Lock ``session``'s mark for this process; False while another holds it."""
    fd = os.open(path, os.O_RDWR)
    if not _try_lock(fd):
        os.close(fd)
        return False
    with _lock:
        _held[(kind, session)] = fd
    return True


def _release(kind: str, session: str) -> None:
    with _lock:
        fd = _held.pop((kind, session), None)
    if fd is not None:
        _unlock(fd)
        os.close(fd)


def _held_by_sweep(spec: EngineSpec, sessions: Iterable[str]) -> set[str]:
    """The marks of ``sessions`` this sweep could lock: one a turn of any process
    still holds is that turn's."""
    held: set[str] = set()
    for session in sessions:
        try:
            path = _mark_path(spec, session)
            if path is not None and _hold(spec.kind, session, path):
                held.add(session)
        except (OSError, procs.ScratchRootError):
            continue
    return held


def left_open(spec: EngineSpec) -> set[str]:
    """The sessions marked open and not settled yet, by any process of this install."""
    try:
        name = _install_name(MARKS_FOLDER)
        if not (procs.private_home_path(spec) / name).is_dir():
            return set()
        names = [
            entry.name
            for entry in procs.private_home_folder(spec, name).iterdir()
            if entry.is_file()
        ]
    except (OSError, procs.ScratchRootError):
        return set()
    return {name for name in names if usable(name)}


def left_behind(spec: EngineSpec) -> set[str]:
    """The sessions marked open that no turn of this process holds, and that
    fewer than :data:`SETTLE_TRIES` sweeps of this process failed to settle."""
    with _lock:
        live = {session for kind, session in _live if kind == spec.kind}
        tried = {
            session
            for (kind, session), tries in _tries.items()
            if kind == spec.kind and tries >= SETTLE_TRIES
        }
    return left_open(spec) - live - tried


def settle(
    spec: EngineSpec, launched: Launched, delete: Iterable[str], *, fork: str | None = None
) -> Settled:
    """From a short child started as ``launched`` was: fork ``fork`` first when
    given, into the same folder, then delete each of ``delete``."""
    forked: str | None = None
    deleted: list[str] = []
    with _Child(spec, launched, SETTLE_TIMEOUT_S) as child:
        if not child.started():
            return Settled(None, ())
        if fork is not None:
            forked = child.fork(fork)
        for session in delete:
            if child.delete(session):
                deleted.append(session)
    return Settled(forked, tuple(deleted))


def sweep(
    spec: EngineSpec,
    launched: Launched,
    *,
    kept: Callable[[], set[str]],
    replaced: Callable[[str, str], None],
) -> int:
    """Settle what an earlier process left of ``spec``'s sessions and delete
    OpenAlgo's sessions nothing refers to. Returns how many sessions went.

    Args:
        kept: The sessions conversations go on with, read again before each delete.
        replaced: Called with each left session a conversation goes on with and
            the fork that takes its place, before the session is deleted; the
            session stays when it raises.
    """
    root = _root()
    if root is None:
        return 0
    gone = 0
    with _sweep_lock(spec) as held:
        if not held:
            return 0
        with _Child(spec, launched, SWEEP_TIMEOUT_S) as child:
            if not child.started() or not child.offers("list"):
                return 0
            listing = child.list_sessions()
            if listing is None:
                return 0
            gone = _sweep_listed(child, spec, listing, root, kept, replaced)
    if gone:
        logger.info(f"Removed {gone} {spec.title} sessions OpenAlgo had left behind")
    return gone


def _sweep_listed(
    child: _Child,
    spec: EngineSpec,
    listing: Listing,
    root: Path,
    kept: Callable[[], set[str]],
    replaced: Callable[[str, str], None],
) -> int:
    """Settle the left marks this sweep can lock, and delete the unused sessions
    of ``listing``. Returns how many sessions went."""
    unsettled = _held_by_sweep(spec, left_behind(spec))
    refused: set[str] = set()
    gone = 0
    try:
        keep = kept()
        ours = made(spec) | unsettled
        for session, folder in listing.sessions:
            if session not in ours:
                continue
            if not _ours(folder, root):
                if session in unsettled:
                    logger.info(
                        f"{spec.title} lists the marked session {session} outside "
                        "OpenAlgo's folders; its mark goes"
                    )
                    mark_settled(spec, session)
                continue
            if session in unsettled:
                outcome = _settle_left(child, spec, session, folder, kept, replaced)
                if outcome is _Outcome.SETTLED:
                    gone += 1
                elif outcome is _Outcome.REFUSED:
                    refused.add(session)
            elif session not in keep and _unused(spec, session, folder, kept):
                gone += child.delete(session)
        if listing.complete:
            listed = {session for session, _ in listing.sessions}
            for session in unsettled - listed:
                mark_settled(spec, session)
    finally:
        _tried(spec, unsettled, refused)
    return gone


def _tried(spec: EngineSpec, sessions: set[str], refused: set[str]) -> None:
    """Count one more try for each of ``refused`` still marked, and let go of the
    marks of ``sessions``, but one a turn of this process marked meanwhile: that
    turn holds it."""
    still = left_open(spec)
    given_up: list[str] = []
    with _lock:
        for session in refused & still:
            tries = _tries.get((spec.kind, session), 0) + 1
            _tries[(spec.kind, session)] = tries
            if tries == SETTLE_TRIES:
                given_up.append(session)
        mine = [(spec.kind, session) for session in sessions]
        freed = [_held.pop(key) for key in mine if key in _held and key not in _live]
    for fd in freed:
        _unlock(fd)
        os.close(fd)
    for session in given_up:
        logger.warning(
            f"OpenAlgo could not settle the {spec.title} session {session} in "
            f"{SETTLE_TRIES} sweeps and leaves it until it restarts"
        )


def _unused(spec: EngineSpec, session: str, folder: str, kept: Callable[[], set[str]]) -> bool:
    """Read again just before a delete: a turn may run in ``folder`` now, a turn of
    any process may hold ``session`` marked, or one that ended since the listing
    may have saved ``session`` for its conversation."""
    return not _in_occupied(folder) and not _marked(spec, session) and session not in kept()


def _marked(spec: EngineSpec, session: str) -> bool:
    """Whether ``session`` is marked open; True when the mark cannot be read."""
    try:
        path = _mark_path(spec, session)
        return path is not None and path.exists()
    except (OSError, procs.ScratchRootError):
        return True


@contextmanager
def _sweep_lock(spec: EngineSpec) -> Iterator[bool]:
    """Whether this process holds the install's sweep lock for ``spec``, until the block ends.

    Raises:
        OSError: The lock file could not be opened.
    """
    try:
        lock = procs.private_home_folder(spec) / f"{_install_name(SWEEP_LOCK)}.lock"
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not open {spec.title}'s sweep lock")
        yield False
        return
    with open(lock, "a+b") as handle:
        held = _try_lock(handle.fileno())
        try:
            yield held
        finally:
            if held:
                _unlock(handle.fileno())


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def _settle_left(
    child: _Child,
    spec: EngineSpec,
    session: str,
    folder: str,
    kept: Callable[[], set[str]],
    replaced: Callable[[str, str], None],
) -> _Outcome:
    """Delete a session left marked; when a conversation still goes on with it,
    first fork it into its folder and have the conversation go on with the fork.
    Whether a turn of this process runs in its folder or holds the session is
    read again right before the fork and right before the delete, and so is,
    once it is forked, whether anything refers to it again."""
    goes_on = session in kept() and _CONVERSATION_FOLDER.fullmatch(Path(folder).name)
    if _taken(spec, session, folder):
        return _Outcome.NOT_ASKED
    fork = child.fork(session, cwd=folder) if goes_on else None
    if _taken(spec, session, folder):
        return _Outcome.NOT_ASKED
    if fork is not None:
        replaced(session, fork)
    if _taken(spec, session, folder) or (fork is not None and session in kept()):
        return _Outcome.NOT_ASKED
    if not child.delete(session):
        return _Outcome.REFUSED if child.answering() else _Outcome.NOT_ASKED
    mark_settled(spec, session)
    return _Outcome.SETTLED


def after_check(states: Iterable[Any]) -> None:
    """Consider a sweep of each checked program of an engine that settles its
    sessions (:func:`_due`), off the checking thread, which holds no database
    session."""
    for state in states:
        spec = base_spec(state.kind).at_version(state.version)
        if _cleanup_program(spec, state) is not None:
            sweep_soon(spec, state)


def _due(spec: EngineSpec, state: Any) -> bool:
    """Whether a check's sweep runs: once per program and process while the
    engine is on for chats, and again while an earlier process's mark is left."""
    program = _cleanup_program(spec, state)
    if program is None:
        return False
    with _lock:
        first = program not in _swept
    if not left_behind(spec) and not (first and _switched_on(spec.kind)):
        return False
    with _lock:
        _swept.add(program)
    return True


def _switched_on(kind: str) -> bool:
    from database import agent_engines_db

    try:
        return bool(agent_engines_db.engine_switch(kind).enabled)
    except SQLAlchemyError:
        logger.warning(f"Could not read whether {kind} is on for chats")
        return False


def tidy(kind: str | None, conversation_id: int) -> bool:
    """Sweep ``kind``'s sessions once ``conversation_id``'s turn is over: the
    conversation was deleted, or lost its session to an edit."""
    if kind is None:
        return False
    from services.agent.engines import discovery

    state = discovery.current_state(kind)
    if state is None:
        return False
    spec = base_spec(kind).at_version(state.version)
    if _cleanup_program(spec, state) is None:
        return False
    with _lock:
        _awaited.setdefault(kind, set()).add(conversation_id)
    return sweep_soon(spec, state)


def _cleanup_program(spec: EngineSpec, state: Any) -> tuple[str, ...] | None:
    """The argv of ``spec``'s ACP server as the check found it, for an engine
    that settles its sessions and a usable program; else None."""
    launch = spec.launch
    if not isinstance(launch, AcpLaunch) or not launch.settles_sessions:
        return None
    if state.installed is not True or not state.argv or state.outdated:
        return None
    return (*state.argv, *launch.args)


def cleanup_launch(spec: EngineSpec, state: Any) -> Launched | None:
    """How a cleanup child of ``spec`` starts outside a turn: as a turn's
    program would, in the probe folder. None for an engine without shared
    sessions, a program the check did not find usable, or one a turn would
    not start for now (``StatusCheck.refuse``). Real threads only: the first
    environment builds the search path."""
    program = _cleanup_program(spec, state)
    if program is None:
        return None
    refuse = spec.status.refuse if spec.status is not None else None
    refused = refuse() if refuse is not None else None
    if refused is not None:
        logger.warning(f"{spec.title}'s sessions are not cleaned up now: {refused}")
        return None
    from services.agent.engines import discovery

    try:
        cwd, tmp = procs.probe_dirs()
        env = discovery.env_for(spec, "turn", tmp_dir=tmp)
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not prepare a {spec.title} cleanup")
        return None
    return Launched(program, env, cwd)


def sweep_soon(spec: EngineSpec, state: Any) -> bool:
    """Start :func:`sweep` in a real thread, or once more after the one running."""
    with _lock:
        if spec.kind in _sweeping:
            _again.add(spec.kind)
            return False
        _sweeping.add(spec.kind)
    thread = real_threading.Thread(
        target=_sweep_until_done,
        args=(spec, state),
        name=f"engine-{spec.kind}-sweep",
        daemon=True,
    )
    thread.start()
    return True


def _sweep_until_done(spec: EngineSpec, state: Any) -> None:
    while True:
        with _lock:
            awaited = _awaited.pop(spec.kind, set())
        try:
            _wait_released(awaited)
            launched = cleanup_launch(spec, state) if awaited or _due(spec, state) else None
            if launched is not None:
                sweep(spec, launched, kept=_kept, replaced=_replaced)
        except Exception:
            logger.exception(f"Could not remove the {spec.title} sessions OpenAlgo left behind")
        with _lock:
            if spec.kind not in _again:
                _sweeping.discard(spec.kind)
                break
            _again.discard(spec.kind)
    _release_database()


def _release_database() -> None:
    from database import agent_db

    agent_db.db_session.remove()


def _wait_released(conversations: Iterable[int]) -> None:
    from services.agent.engines import run

    deadline = time.monotonic() + RELEASE_WAIT_S
    for conversation_id in conversations:
        run.wait_released(conversation_id, max(0.0, deadline - time.monotonic()))


def _kept() -> set[str]:
    from database import agent_engines_db
    from services.agent import compaction
    from services.agent.engines import chat

    return (
        agent_engines_db.session_ids()
        | chat.unsaved_sessions()
        | compaction.undoable_engine_sessions()
    )


def _replaced(original: str, fork: str) -> None:
    from database import agent_engines_db
    from services.agent import compaction
    from services.agent.engines import chat

    agent_engines_db.replace_session_id(original, fork)
    chat.replace_unsaved_session(original, fork)
    compaction.replace_undoable_engine_session(original, fork)


def _in_occupied(folder: str) -> bool:
    key = _normal(Path(folder))
    with _lock:
        return key in _occupied


def _taken(spec: EngineSpec, session: str, folder: str) -> bool:
    """Whether a turn of this process runs in ``folder``, or holds ``session``."""
    key = _normal(Path(folder))
    with _lock:
        return key in _occupied or (spec.kind, session) in _live


def _root() -> Path | None:
    try:
        return _normal(procs.scratch_root_path())
    except (OSError, ValueError):
        return None


def _normal(path: Path) -> Path:
    """``path`` with links resolved, as macOS's /tmp is /private/tmp, on both sides of a match."""
    return Path(os.path.normcase(os.path.realpath(path)))


def _ours(folder: str, root: Path) -> bool:
    """True for a session whose folder is a conversation, probe or safety Test
    folder directly in the scratch root."""
    if not folder:
        return False
    found = _normal(Path(folder))
    return found.parent == root and _OUR_FOLDER.fullmatch(found.name) is not None


class _Child:
    """A short ACP child started as a turn's program was, killed on leaving."""

    def __init__(self, spec: EngineSpec, launched: Launched, limit_s: float) -> None:
        self._spec = spec
        self._title = spec.title
        self._launched = launched
        self._deadline = time.monotonic() + limit_s
        self._proc: Any = None
        self._channel: Channel | None = None
        self._capabilities: Mapping[str, Any] = {}
        self._lost = False

    def __enter__(self) -> _Child:
        try:
            self._proc = procs.spawn(
                self._launched.argv,
                env=self._launched.env,
                cwd=self._launched.cwd,
                purpose="turn",
                stdio=Stdio(stdin=PIPE, stdout=PIPE, stderr=DEVNULL),
            )
        except (ArgvRefused, OSError):
            logger.exception(f"Could not start {self._title} to settle its sessions")
            return self
        self._channel = Channel(self._proc, output_cap=OUTPUT_CAP)
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._proc is not None:
            kill_tree(self._proc)
            close_pipes(self._proc)

    def started(self) -> bool:
        started = self._ask(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "openalgo", "title": "OpenAlgo", "version": "1"},
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
            },
        )
        if not isinstance(started, dict):
            return False
        agent = started.get("agentCapabilities")
        sessions = agent.get("sessionCapabilities") if isinstance(agent, dict) else None
        self._capabilities = sessions if isinstance(sessions, dict) else {}
        return self.offers("delete")

    def offers(self, capability: str) -> bool:
        return isinstance(self._capabilities.get(capability), dict)

    def fork(self, session: str, *, cwd: str | None = None) -> str | None:
        if not self.offers("fork"):
            return None
        params = {"sessionId": session, "cwd": cwd or str(self._launched.cwd), "mcpServers": []}
        forked = self._ask("session/fork", params)
        fork = forked.get("sessionId") if isinstance(forked, dict) else None
        if not usable(fork):
            return None
        record_made(self._spec, fork)
        return fork

    def delete(self, session: str) -> bool:
        if self._ask("session/delete", {"sessionId": session}) is None:
            return False
        forget_made(self._spec, session)
        return True

    def answering(self) -> bool:
        """Whether the child started and answered every request so far, if only
        with an error."""
        return self._channel is not None and not self._lost

    def list_sessions(self) -> Listing | None:
        """The sessions the agent lists in at most :data:`LIST_PAGES` pages; None
        when it did not answer."""
        found: list[tuple[str, str]] = []
        cursor: str | None = None
        for _ in range(LIST_PAGES):
            params = {"cursor": cursor} if cursor else {}
            page = self._ask("session/list", params)
            if not isinstance(page, dict):
                return None
            for entry in page.get("sessions") or ():
                if not isinstance(entry, dict):
                    continue
                session, folder = entry.get("sessionId"), entry.get("cwd")
                if usable(session) and isinstance(folder, str):
                    found.append((session, folder))
            cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
            if cursor is None:
                return Listing(tuple(found), complete=True)
        return Listing(tuple(found), complete=False)

    def _ask(self, method: str, params: Mapping[str, Any]) -> object | None:
        channel = self._channel
        if channel is None:
            return None
        try:
            answer = channel.request(method, dict(params), deadline=self._deadline)
        except RpcError as exc:
            logger.warning(f"{self._title} refused {method} while settling: {exc}")
            return None
        except (TimeoutError, ChannelClosed) as exc:
            self._lost = True
            logger.warning(f"{self._title} did not answer {method} while settling: {exc}")
            return None
        return answer if answer is not None else {}
