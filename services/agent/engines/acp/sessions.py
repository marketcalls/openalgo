"""Engine sessions OpenAlgo must leave nowhere another program takes them up.

OpenCode 2.x keeps its sessions in the trader's own database. The trader's
background service, when it starts, takes up every session a process claimed
and never released, and any with work waiting, with the trader's own tools.
A turn of such an engine (``AcpLaunch.shared_sessions``) records its session
here while its prompt runs, and is settled from a short cleanup child, started
as the turn's program was, when it ends any way but a finished prompt: the
session is forked, the fork kept for the next turn, and the original deleted;
after a breach it is deleted without a fork.

A check that finds such an engine starts one sweep per program and process,
and a deleted or cut conversation one more once its turn is over. A sweep
settles the sessions left marked (a crash, a power cut, a cleanup child that
failed) and deletes OpenAlgo's sessions nothing refers to (model listings,
safety tests, deleted conversations). Security invariant: a session is
OpenAlgo's only when its folder is one of OpenAlgo's own working folders, and
no other session is ever touched; nor is one in a folder a turn is running in.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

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

_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_KIND = re.compile(r"[a-z][a-z0-9_]{1,31}")
_CONVERSATION_FOLDER = re.compile(r"c-[0-9a-f]{16}")

_lock = real_threading.Lock()
#: How many turns of this process run in each folder; no sweep touches their sessions.
_occupied: dict[Path, int] = {}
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


def _marks_dir() -> Path:
    return procs.open_sessions_dir()


def _mark_path(kind: str, session: str) -> Path | None:
    if not _KIND.fullmatch(kind) or not usable(session):
        return None
    return _marks_dir() / f"{kind}-{session}"


def mark_open(kind: str, session: str) -> None:
    """Record that ``session`` may be left unfinished, until :func:`mark_settled`."""
    try:
        path = _mark_path(kind, session)
        if path is not None:
            procs.write_private(path, "")
    except FileExistsError:
        pass
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not record the open {kind} session {session}")


def mark_settled(kind: str, session: str) -> None:
    try:
        path = _mark_path(kind, session)
        if path is not None:
            path.unlink(missing_ok=True)
    except (OSError, procs.ScratchRootError):
        logger.warning(f"Could not clear the mark of the {kind} session {session}")


def left_open(kind: str) -> set[str]:
    """The sessions marked open and not settled yet."""
    prefix = f"{kind}-"
    try:
        names = [entry.name for entry in _marks_dir().iterdir() if entry.is_file()]
    except (OSError, procs.ScratchRootError):
        return set()
    found = {name[len(prefix) :] for name in names if name.startswith(prefix)}
    return {session for session in found if usable(session)}


def settle(
    title: str, launched: Launched, delete: Iterable[str], *, fork: str | None = None
) -> Settled:
    """From a short child started as ``launched`` was: fork ``fork`` first when
    given, into the same folder, then delete each of ``delete``."""
    made: str | None = None
    deleted: list[str] = []
    with _Child(title, launched, SETTLE_TIMEOUT_S) as child:
        if not child.started():
            return Settled(None, ())
        if fork is not None:
            made = child.fork(fork)
        for session in delete:
            if child.delete(session):
                deleted.append(session)
    return Settled(made, tuple(deleted))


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
        kept: The sessions conversations go on with.
        replaced: Called with each settled session and the fork that takes its place.
    """
    root = _root()
    if root is None:
        return 0
    gone = 0
    with _Child(spec.title, launched, SWEEP_TIMEOUT_S) as child:
        if not child.started() or not child.offers("list"):
            return 0
        listed = child.list_sessions()
        if listed is None:
            return 0
        unsettled = left_open(spec.kind)
        keep = kept()
        for session, folder in listed:
            if not _ours(folder, root) or _in_occupied(folder):
                continue
            if session in unsettled:
                gone += _settle_left(child, spec.kind, session, folder, keep, replaced)
            elif session not in keep and child.delete(session):
                gone += 1
        listed_ids = {session for session, _ in listed}
        for session in unsettled - listed_ids:
            mark_settled(spec.kind, session)
    if gone:
        logger.info(f"Removed {gone} {spec.title} sessions OpenAlgo had left behind")
    return gone


def _settle_left(
    child: _Child,
    kind: str,
    session: str,
    folder: str,
    keep: set[str],
    replaced: Callable[[str, str], None],
) -> int:
    """Delete a session left marked, first forking it into its folder when a
    conversation still goes on with it."""
    made = None
    if session in keep and _CONVERSATION_FOLDER.fullmatch(Path(folder).name):
        made = child.fork(session, cwd=folder)
    if not child.delete(session):
        return 0
    mark_settled(kind, session)
    if made is not None:
        replaced(session, made)
    return 1


def after_check(states: Iterable[Any]) -> None:
    """Sweep each checked program of an engine with shared sessions: once per
    program in this process, and again while a session is left marked."""
    for state in states:
        spec = base_spec(state.kind).at_version(state.version)
        program = _cleanup_program(spec, state)
        if program is None:
            continue
        with _lock:
            swept = program in _swept
            _swept.add(program)
        if not swept or left_open(spec.kind):
            sweep_soon(spec, state)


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
    with shared sessions and a usable program; else None."""
    launch = spec.launch
    if not isinstance(launch, AcpLaunch) or not launch.shared_sessions:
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
            launched = cleanup_launch(spec, state)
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

    agent_engines_db.replace_session_id(original, fork)


def _in_occupied(folder: str) -> bool:
    key = _normal(Path(folder))
    with _lock:
        return key in _occupied


def _root() -> Path | None:
    try:
        return _normal(procs.scratch_root_path())
    except (OSError, ValueError):
        return None


def _normal(path: Path) -> Path:
    return Path(os.path.normcase(os.path.abspath(path)))


def _ours(folder: str, root: Path) -> bool:
    """True for a session whose folder is one of OpenAlgo's own working folders."""
    if not folder:
        return False
    return _normal(Path(folder)).parent == root


class _Child:
    """A short ACP child started as a turn's program was, killed on leaving."""

    def __init__(self, title: str, launched: Launched, limit_s: float) -> None:
        self._title = title
        self._launched = launched
        self._deadline = time.monotonic() + limit_s
        self._proc: Any = None
        self._channel: Channel | None = None
        self._capabilities: Mapping[str, Any] = {}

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
        made = forked.get("sessionId") if isinstance(forked, dict) else None
        return made if usable(made) else None

    def delete(self, session: str) -> bool:
        return self._ask("session/delete", {"sessionId": session}) is not None

    def list_sessions(self) -> list[tuple[str, str]] | None:
        """Every session the agent lists, as ``(id, folder)``; None when it did not answer."""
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
                return found
        return found

    def _ask(self, method: str, params: Mapping[str, Any]) -> object | None:
        channel = self._channel
        if channel is None:
            return None
        try:
            answer = channel.request(method, dict(params), deadline=self._deadline)
        except (TimeoutError, ChannelClosed, RpcError) as exc:
            logger.warning(f"{self._title} did not answer {method} while settling: {exc}")
            return None
        return answer if answer is not None else {}
