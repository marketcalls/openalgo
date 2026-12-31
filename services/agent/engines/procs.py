# Partly ported from OpenMausBot (server/procs.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Every child process OpenAlgo starts for engines, and the folders they run in.

Public surface, used by discovery, the status probes, the device login and
(later) the engine runners:

- :func:`child_env` builds the environment of **every** child from one
  allowlist. Nothing is copied by stripping: OpenAlgo loads ``.env`` into
  ``os.environ`` with ``override=True``, so a default ``Popen`` would hand broker
  keys, ``APP_KEY`` and ``API_KEY_PEPPER`` to a vendor CLI or a shell rc file.
- :func:`scratch_root`, :func:`probe_dirs`, :func:`login_dirs`,
  :func:`conversation_dir`, :func:`run_dir`: private 0700 folders under an
  explicitly chosen root, never ``tempfile.gettempdir()``.
- :func:`spawn` (argv list, never a shell, own process group), :func:`run_probe`
  (bounded wait and output), :func:`kill_tree`, :func:`kill_leftover_group`,
  :func:`wait_exit`,
  :func:`close_pipes` and the reap list (:func:`defer_reap`).
- :class:`PipeReader` (a child's pipe read without blocking) and
  :class:`BoundedBuffer`, the in-memory buffer a login keeps its output in.
  Never logged, never written to a file.
- :data:`probe_worker`, the module-level ``engine-probe`` real thread.

Everything that waits here (:func:`run_probe`, :func:`wait_exit`) blocks its
OS thread, so it runs only on a real thread from ``utils.real_threading``,
never on the eventlet hub.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import stat
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psutil

from services.agent.engines import win_access
from services.agent.engines.spec import PURPOSES
from utils import real_threading, runtime
from utils.logging import get_logger

if TYPE_CHECKING:
    from services.agent.engines.spec import EngineSpec

logger = get_logger(__name__)

_subprocess = runtime.original("subprocess")
_os = runtime.original("os")

PIPE = _subprocess.PIPE
DEVNULL = _subprocess.DEVNULL
STDOUT = _subprocess.STDOUT
TimeoutExpired = _subprocess.TimeoutExpired

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")

#: Longest argv OpenAlgo starts, counted in characters (Windows caps a command
#: line at 32,767).
ARGV_MAX_CHARS = 30_000
#: Bytes kept from a version or status command, per stream.
PROBE_OUTPUT_CAP = 64 * 1024
#: Bytes kept from the login-shell PATH probe.
PATH_PROBE_OUTPUT_CAP = 1024 * 1024
#: Bytes a device login or sign-out keeps in memory.
LOGIN_OUTPUT_CAP = 64 * 1024
REAP_POLL_S = 0.05
REAP_GRACE_S = 5.0
#: How often a probe looks at its pipes while they are quiet.
PROBE_POLL_S = 0.02
#: How long a probe keeps reading after its child has exited, for a pipe a
#: grandchild still holds open.
EXIT_DRAIN_S = 1.0
READ_CHUNK = 4096

#: Variables a child may inherit, by exact name. Proxy variables and ``LC_*``
#: are added below. ``PATH`` and the temporary-folder variables are never
#: copied: :func:`child_env` sets them.
BASE_ENV_NAMES: tuple[str, ...] = (
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "SYSTEMDRIVE",
    "LANG",
    "TERM",
    "USER",
    "LOGNAME",
    "USERNAME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
)
PROXY_ENV_NAMES: tuple[str, ...] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "all_proxy",
)
#: Known open risk: a CLI whose sign-in lives in the desktop keyring cannot
#: reach it without these. They join the allowlist per OS only once a
#: keyring-backed sign-in has been checked on Linux and macOS.
PENDING_KEYRING_ENV_NAMES: tuple[str, ...] = (
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "NODE_EXTRA_CA_CERTS",
)
TMP_ENV_NAMES: tuple[str, ...] = ("TMPDIR", "TEMP", "TMP")

#: Child purposes beyond the spec's own: stopping a tree on Windows.
_PURPOSES = (*PURPOSES, "kill")

#: Folders under the scratch root. Tests point SCRATCH_BASE at a folder of
#: their own; production leaves it None.
SCRATCH_BASE: Path | None = None
SCRATCH_REFUSED = "OpenAlgo cannot prepare a private folder for engines."
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_OWNED_NAME = re.compile(r"(c-[0-9a-f]{16}|login-[a-z][a-z0-9_]{1,31}-[0-9a-f]{12})")


class ScratchRootError(Exception):
    """The scratch root or one of its folders is not safe to use.

    ``sentence`` is what a trader reads. The exception text adds the path for
    the log.
    """

    def __init__(self, detail: str, *, sentence: str = SCRATCH_REFUSED) -> None:
        super().__init__(detail)
        self.sentence = sentence


class ArgvRefused(ValueError):
    """An argv that is empty, not all strings, holds a NUL or is too long."""


class MemoryUnreadable(Exception):
    """A process of a tree that still runs would not say how much memory it holds."""


def child_env(
    spec: EngineSpec | None,
    purpose: str,
    *,
    search_path: str,
    tmp_dir: Path | None,
    source: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The environment for one child, built from the allowlist.

    Args:
        spec: The engine the child belongs to, or None for the login-shell
            PATH probe and a tree kill.
        purpose: One of :data:`services.agent.engines.spec.PURPOSES`, or
            ``"kill"``.
        search_path: The ``PATH`` the child gets (discovery's search path).
        tmp_dir: The child's own temporary folder, set as ``TMPDIR``, ``TEMP``
            and ``TMP``; None leaves all three unset.
        source: Where allowed values are read from; ``os.environ`` by default.

    Returns:
        A new dict. It holds no name from ``.env`` and none of the spec's
        ``keep_out_env``. A ``private_home`` spec's homes are OpenAlgo's own.

    Raises:
        ScratchRootError: A ``private_home`` spec's folders could not be made.
    """
    if purpose not in _PURPOSES:
        raise ValueError(f"unknown child purpose {purpose!r}")
    if spec is None and purpose not in ("path_probe", "kill"):
        raise ValueError(f"a {purpose} child needs an engine spec")
    source = os.environ if source is None else source
    names = list(BASE_ENV_NAMES) + list(PROXY_ENV_NAMES)
    if spec is not None and spec.home_env:
        names.append(spec.home_env)

    if IS_WINDOWS:
        by_upper = {key.upper(): (key, value) for key, value in source.items()}
        picked = {}
        for name in names:
            hit = by_upper.get(name.upper())
            if hit is not None:
                picked[name.upper()] = hit[1]
        locale = {key: value for key, value in source.items() if key.upper().startswith("LC_")}
    else:
        picked = {name: source[name] for name in names if name in source}
        locale = {key: value for key, value in source.items() if key.startswith("LC_")}

    env = {**locale, **picked}
    env["PATH"] = search_path
    if tmp_dir is not None:
        for name in TMP_ENV_NAMES:
            env[name] = str(tmp_dir)
    if spec is not None and purpose != "kill":
        for name in spec.keep_out_env:
            env.pop(name, None)
        if spec.private_home:
            _make_private_home(spec, source)
        if purpose == "version":
            for name in spec.version_keeps_out:
                env.pop(name, None)
        env.update(set_for_child(spec, purpose, source))
    return {key: str(value) for key, value in env.items() if value is not None}


def set_for_child(
    spec: EngineSpec, purpose: str, source: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Every variable :func:`child_env` sets for a child of ``spec`` and ``purpose``,
    over what the child inherits: the spec's switches, and a ``private_home``
    spec's homes. A command the trader runs as such a child sets exactly these.
    Makes no folder.

    Raises:
        ScratchRootError: A ``private_home`` spec's folder could not be named.
    """
    source = os.environ if source is None else source
    values = {
        name: value
        for name, value in spec.env_switches_for(purpose).items()
        if name not in spec.keep_out_env
    }
    if spec.private_home:
        values.update(_private_home_values(spec, private_home_path(spec, source), source))
    if purpose == "version":
        for name in spec.version_keeps_out:
            values.pop(name, None)
    return values


def _instance(spec: EngineSpec) -> str:
    from services.agent.engines.instance import InstanceUnknown, instance_id

    try:
        return instance_id()
    except InstanceUnknown as exc:
        raise ScratchRootError(
            str(exc),
            sentence=(
                f"OpenAlgo could not read its own settings to find {spec.title}'s folder. "
                "Choose Check again in Agent settings."
            ),
        ) from None


def private_home_path(spec: EngineSpec, source: Mapping[str, str] | None = None) -> Path:
    """The engine's own folder, ``home-<kind>`` (``home-<kind>-<install>`` for
    ``EngineSpec.private_home_per_instance``), without creating or checking it:
    under the scratch root, or on POSIX for ``EngineSpec.private_home_kept`` under
    ``<HOME>/.local/state/openalgo/engines``.

    Raises:
        ScratchRootError: This install's name could not be read.
    """
    source = os.environ if source is None else source
    name = f"home-{spec.kind}"
    if spec.private_home_per_instance:
        name = f"{name}-{_instance(spec)}"
    if spec.private_home_kept and not IS_WINDOWS:
        kept = user_home(source) / ".local" / "state" / "openalgo" / "engines"
        return kept / name
    return _default_scratch_root(source) / name


def _engine_folder(spec: EngineSpec, path: Path, *, parents: bool = False) -> Path:
    """``path``, one of ``spec``'s own folders, made or accepted as private, or a
    refusal whose sentence names it and how to fix it."""
    try:
        return _ensure_private_dir(path, parents=parents)
    except ScratchRootError as exc:
        fix = (
            "Remove it" if IS_WINDOWS else "Make it this account's own with mode 700, or remove it"
        )
        raise ScratchRootError(
            str(exc),
            sentence=(
                f"OpenAlgo keeps {spec.title}'s own files in {path}, which must be a folder "
                f"only this account can open. {fix}, then choose Check again in Agent settings."
            ),
        ) from None


def _ensure_private_home(spec: EngineSpec, source: Mapping[str, str]) -> Path:
    own = private_home_path(spec, source)
    if own.parent == _default_scratch_root(source):
        scratch_root(check_markers=False, source=source)
    else:
        _engine_folder(spec, own.parent, parents=True)
    return _engine_folder(spec, own)


def private_home_folder(spec: EngineSpec, name: str | None = None) -> Path:
    """The engine's own folder (:func:`private_home_path`), or the folder ``name``
    in it, created or accepted as private.

    Raises:
        ScratchRootError: with a ``sentence`` for the trader.
    """
    own = _ensure_private_home(spec, os.environ)
    return own if name is None else _engine_folder(spec, own / name)


def _make_private_home(spec: EngineSpec, source: Mapping[str, str]) -> None:
    """Make ``EngineSpec.private_home``'s folders private: ``home-<kind>``
    (:func:`private_home_path`), its ``home`` and ``config``, and the folders
    each of the spec's ``private_paths`` sits in."""
    own = _ensure_private_home(spec, source)
    _engine_folder(spec, own / "home")
    _engine_folder(spec, own / "config")
    for path in spec.private_paths.values():
        folder = own
        for part in Path(path).parts[:-1]:
            folder = _engine_folder(spec, folder / part)


def _private_home_values(spec: EngineSpec, own: Path, source: Mapping[str, str]) -> dict[str, str]:
    """``EngineSpec.private_home``'s variables: ``home`` and ``config`` in ``own``,
    the operator's own XDG data folder, and the spec's ``private_paths``."""
    home = str(own / "home")
    data = source.get("XDG_DATA_HOME") or str(user_home(source) / ".local" / "share")
    return {
        "HOME": home,
        "USERPROFILE": home,
        "XDG_CONFIG_HOME": str(own / "config"),
        "XDG_DATA_HOME": data,
        **{name: str(own / path) for name, path in spec.private_paths.items()},
    }


def _default_scratch_root(source: Mapping[str, str]) -> Path:
    if IS_WINDOWS:
        base = SCRATCH_BASE
        if base is None:
            local = source.get("LOCALAPPDATA")
            if not local:
                profile = source.get("USERPROFILE") or str(Path.home())
                local = str(Path(profile) / "AppData" / "Local")
            base = Path(local) / "OpenAlgo"
        return Path(base) / "engines"
    base = SCRATCH_BASE if SCRATCH_BASE is not None else Path("/tmp")
    return Path(base) / f"openalgo-engines-{_posix_uid()}"


def _posix_uid() -> int:
    """This process's user id, for the POSIX scratch root."""
    if sys.platform == "win32":
        raise ScratchRootError("a POSIX user id was asked for on Windows")
    return os.getuid()


def scratch_root_path(source: Mapping[str, str] | None = None) -> Path:
    """Where the scratch root is, without creating or checking it."""
    return _default_scratch_root(os.environ if source is None else source)


def own_folder(path: Path, *, parents: bool = False) -> Path:
    """``path`` made, or accepted, as a folder only this account can open.

    Raises:
        ScratchRootError: It is a link, another user's, or cannot be made.
    """
    return _ensure_private_dir(path, parents=parents)


def _ensure_private_dir(path: Path, *, parents: bool = False) -> Path:
    """Create ``path`` 0700, or accept it only if it is ours and private."""
    if IS_WINDOWS:
        try:
            path.mkdir(parents=parents, exist_ok=True)
        except OSError as exc:
            raise ScratchRootError(f"cannot create {path}: {exc.strerror}") from None
        if path.is_symlink() or path.is_junction() or not path.is_dir():
            raise ScratchRootError(f"{path} is a link or not a folder")
        return path

    if parents:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ScratchRootError(f"cannot create {path.parent}: {exc.strerror}") from None
    try:
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise ScratchRootError(f"cannot create {path}: {exc.strerror}") from None
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise ScratchRootError(f"cannot inspect {path}: {exc.strerror}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ScratchRootError(f"{path} is a link or not a folder")
    if info.st_uid != _posix_uid():
        raise ScratchRootError(f"{path} belongs to another user")
    if stat.S_IMODE(info.st_mode) != 0o700:
        raise ScratchRootError(f"{path} is open to other users")
    return path


def _ancestor_dirs(folder: Path) -> Iterator[Path]:
    """``folder`` and every folder above it, up to the filesystem root."""
    yield folder
    yield from folder.parents


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def marker_above(root: Path, specs: Iterable[EngineSpec], *, home: Path) -> Path | None:
    """The first project marker in ``root`` or a folder above it, or None.

    A CLI walks upward from its working folder for instruction and project
    files, so a ``CLAUDE.md`` or ``.mcp.json`` above the scratch root would
    reach every turn. The CLIs' own config homes under ``home`` (``~/.claude``,
    ``~/.codex``) are the user's configuration, loaded wherever a CLI runs, so
    they are exempt and are never looked at.
    """
    specs = tuple(specs)
    markers = sorted({name for spec in specs for name in spec.project_markers})
    exempt = {_norm(home / name) for spec in specs for name in spec.user_config_dirs}
    for folder in _ancestor_dirs(root):
        for name in markers:
            candidate = folder / name
            if _norm(candidate) in exempt:
                continue
            if os.path.lexists(candidate):
                return candidate
    return None


_root_lock = real_threading.Lock()
_warned_shared: set[Path] = set()


def _this_accounts_alone(root: Path) -> bool:
    """Windows: give ``root`` an access list of its own that lets in only the account
    this process runs as and SYSTEM, passed down to everything in it, unless it
    already has one. Returns whether it has one; when it cannot get one, the root
    is used as it is and the log says so once."""
    with _root_lock:
        try:
            user = win_access.this_account()
            alone = win_access.is_this_accounts_alone(win_access.read(root), user)
            if not alone:
                win_access.protect(root)
                alone = win_access.is_this_accounts_alone(win_access.read(root), user)
            problem = "it still lets other accounts in"
        except OSError as exc:
            alone, problem = False, str(exc)
        if alone:
            _warned_shared.discard(root)
        elif root not in _warned_shared:
            _warned_shared.add(root)
            logger.warning(
                f"The engines' folder {root} could not be made this account's alone: {problem}"
            )
        return alone


def protect_existing_root(source: Mapping[str, str] | None = None) -> None:
    """At app start on Windows: make the scratch root, if there is one, this account's
    alone, as :func:`scratch_root` does at every use. Nothing is created, and a root
    that cannot be made so is used as it is."""
    if not IS_WINDOWS:
        return
    root = _default_scratch_root(os.environ if source is None else source)
    if root.is_dir() and not root.is_symlink() and not root.is_junction():
        _this_accounts_alone(root)


_protecting = real_threading.Event()


def protect_existing_root_in_background(source: Mapping[str, str] | None = None) -> None:
    """At app start on Windows: :func:`protect_existing_root` on a thread of its own,
    since Windows passes the new list down to every file the root holds. Until it
    ends, :func:`root_being_protected` names the root, and :func:`scratch_root` uses
    the root as it is rather than wait for it."""
    if not IS_WINDOWS:
        return
    _protecting.set()
    real_threading.Thread(
        target=_protect_then_end, args=(source,), name="engines-root-access", daemon=True
    ).start()


def _protect_then_end(source: Mapping[str, str] | None) -> None:
    try:
        protect_existing_root(source)
    except Exception:
        logger.exception("Could not make the engines' folder this account's alone")
    finally:
        _protecting.clear()


def root_being_protected(source: Mapping[str, str] | None = None) -> Path | None:
    """The scratch root while app start's :func:`protect_existing_root_in_background`
    still runs, else None."""
    if not _protecting.is_set():
        return None
    return _default_scratch_root(os.environ if source is None else source)


def root_left_shared(source: Mapping[str, str] | None = None) -> Path | None:
    """For an engine whose sign-in lives under the scratch root: on Windows, make the
    root, created when missing, this account's alone as at every use, and return it
    when other accounts can still open it, or while app start is still making it so
    (:func:`root_being_protected`). None when it is this account's alone and on
    POSIX, where :func:`scratch_root` refuses a root that is not.

    Raises:
        ScratchRootError: The root could not be created.
    """
    if not IS_WINDOWS:
        return None
    root = _default_scratch_root(os.environ if source is None else source)
    _ensure_private_dir(root, parents=True)
    if _protecting.is_set():
        return root
    return None if _this_accounts_alone(root) else root


def scratch_root(
    *,
    check_markers: bool = True,
    specs: Iterable[EngineSpec] | None = None,
    home: Path | None = None,
    source: Mapping[str, str] | None = None,
) -> Path:
    """Create or check the scratch root and return it.

    POSIX: ``/tmp/openalgo-engines-<uid>``, 0700, a real folder owned by this
    uid. Windows: ``%LOCALAPPDATA%\\OpenAlgo\\engines`` with an access list of its
    own that lets in only the account this process runs as and SYSTEM and is
    passed down to every file and folder in it (:mod:`win_access`): the
    profile's list, which it would otherwise take, can let other accounts of
    the machine in. A root that cannot be given one is used as it is
    (:func:`root_left_shared`), as is one app start is still giving one
    (:func:`protect_existing_root_in_background`).

    With ``check_markers`` (every working folder), no folder from the root up
    may hold a spec's project marker; probes and logins, which do not run in
    a working folder, skip that check.

    Raises:
        ScratchRootError: with a ``sentence`` for the trader.
    """
    source = os.environ if source is None else source
    root = _default_scratch_root(source)
    _ensure_private_dir(root, parents=True)
    if IS_WINDOWS and not _protecting.is_set():
        _this_accounts_alone(root)
    if check_markers:
        from services.agent.engines.spec import all_specs

        found = marker_above(
            root,
            all_specs() if specs is None else specs,
            home=home if home is not None else user_home(source),
        )
        if found is not None:
            raise ScratchRootError(
                f"project marker {found} above {root}",
                sentence=(
                    f"OpenAlgo cannot run engines in {root}, because {found} sits in a "
                    "folder above it and the engine would read it. Move that file or "
                    "folder, then check again."
                ),
            )
    return root


def user_home(source: Mapping[str, str] | None = None) -> Path:
    """The home a child gets: ``USERPROFILE`` on Windows, ``HOME`` elsewhere."""
    source = os.environ if source is None else source
    if IS_WINDOWS:
        value = source.get("USERPROFILE") or source.get("HOME")
    else:
        value = source.get("HOME") or source.get("USERPROFILE")
    return Path(value) if value else Path.home()


def _private_child(name: str, *, check_markers: bool) -> Path:
    root = scratch_root(check_markers=check_markers)
    return _ensure_private_dir(root / name)


def probe_dirs() -> tuple[Path, Path]:
    """``(cwd, tmp)`` for version, status and PATH probes."""
    cwd = _private_child("probe", check_markers=False)
    return cwd, _ensure_private_dir(cwd / "tmp")


def login_dirs(kind: str) -> tuple[Path, Path]:
    """``(cwd, tmp)`` for one engine's device login or sign-out."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,31}", kind):
        raise ValueError(f"bad engine kind {kind!r}")
    cwd = _private_child(f"login-{kind}", check_markers=False)
    return cwd, _ensure_private_dir(cwd / "tmp")


def conversation_dir(conversation_id: object) -> Path:
    """A conversation's working folder, ``<root>/c-<sha256(id)[:16]>``."""
    digest = hashlib.sha256(str(conversation_id).encode("utf-8")).hexdigest()[:16]
    return _private_child(f"c-{digest}", check_markers=True)


def engine_conversation_dir(spec: EngineSpec, conversation_id: object) -> Path:
    """``spec``'s working folder for a conversation: for
    ``EngineSpec.private_home_per_instance`` one of this install's own, since
    two installs under one account count their conversations alike, noted in
    this install's ledger (:func:`owned_folders`).

    Raises:
        ScratchRootError: This install's name could not be read.
    """
    if not spec.private_home_per_instance:
        return conversation_dir(conversation_id)
    folder = conversation_dir(f"{_instance(spec)}-{conversation_id}")
    _note_owned(spec, folder.name)
    return folder


def engine_login_dirs(spec: EngineSpec) -> tuple[Path, Path]:
    """``(cwd, tmp)`` for ``spec``'s sign-in: for
    ``EngineSpec.private_home_per_instance`` a folder of this install's own,
    noted in its ledger.

    Raises:
        ScratchRootError: The folder or this install's name could not be made or read.
    """
    if not spec.private_home_per_instance:
        return login_dirs(spec.kind)
    cwd = _private_child(f"login-{spec.kind}-{_instance(spec)}", check_markers=False)
    _note_owned(spec, cwd.name)
    return cwd, _ensure_private_dir(cwd / "tmp")


def _ledger_name(spec: EngineSpec, instance: str) -> str:
    return f"i-{instance}-{spec.kind}"


def _note_owned(spec: EngineSpec, name: str) -> None:
    ledger = _private_child(_ledger_name(spec, _instance(spec)), check_markers=False)
    try:
        (ledger / name).touch(exist_ok=True)
    except OSError as exc:
        raise ScratchRootError(
            str(exc),
            sentence=f"OpenAlgo could not note {spec.title}'s folder for this install.",
        ) from exc


def owned_folders(spec: EngineSpec) -> list[Path]:
    """The folders this install made for ``spec`` (chats and sign-in), which
    only it may delete; their homes sit beside them as ``h-<name>``.

    Raises:
        ScratchRootError: This install's name could not be read.
    """
    root = scratch_root_path()
    try:
        names = [entry.name for entry in (root / _ledger_name(spec, _instance(spec))).iterdir()]
    except FileNotFoundError:
        return []
    return [root / name for name in sorted(names) if _OWNED_NAME.fullmatch(name)]


def forget_owned(spec: EngineSpec, folder: Path) -> None:
    """Take ``folder`` out of this install's ledger for ``spec``."""
    try:
        (scratch_root_path() / _ledger_name(spec, _instance(spec)) / folder.name).unlink(
            missing_ok=True
        )
    except OSError:
        return


def others_own(spec: EngineSpec) -> bool:
    """Whether another install under this account has folders of ``spec``
    noted, or a ledger that cannot be read, which counts as having some."""
    root = scratch_root_path()
    mine = _ledger_name(spec, _instance(spec))
    try:
        ledgers = [path for path in root.glob(f"i-*-{spec.kind}") if path.name != mine]
    except OSError:
        return True
    for ledger in ledgers:
        try:
            if any(ledger.iterdir()):
                return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


def run_dir(run_id: str) -> Path:
    """One run's folder, ``<root>/r-<run_id>``, for its launch files and ``tmp/``."""
    if not _RUN_ID.fullmatch(run_id or ""):
        raise ValueError("bad run id")
    return _private_child(f"r-{run_id}", check_markers=True)


_LEFT_BEHIND = re.compile(r"(?:r|canary)-[A-Za-z0-9_-]{1,64}|openalgo-check-[0-9]{8}")


def remove_left_behind(root: Path, *, older_than_s: float, now: float | None = None) -> None:
    """Remove the run and canary folders in ``root`` that a stopped process never cleaned up,
    the safety Test's plainly named ones (``openalgo-check-<8 digits>``) included.

    A process stopped by a signal, a crash or a power cut cannot remove its
    run folder, and the folder still holds that turn's launch files. Only a
    folder older than ``older_than_s`` goes, which is longer than any turn or
    safety test lasts, so a folder in use by another OpenAlgo on this machine
    is never touched. A conversation's working folder is never removed.
    """
    horizon = (time.time() if now is None else now) - older_than_s
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for entry in entries:
        if not _LEFT_BEHIND.fullmatch(entry.name):
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            if entry.stat(follow_symlinks=False).st_mtime > horizon:
                continue
            shutil.rmtree(entry.path)
        except OSError:
            logger.warning(f"Could not remove the left-behind folder {entry.path}")


def private_dir(name: str) -> Path:
    """A private folder ``<root>/<name>`` for something other than a turn, such as a canary."""
    if not _RUN_ID.fullmatch(name or ""):
        raise ValueError("bad folder name")
    return _private_child(name, check_markers=False)


def write_private(path: Path, text: str) -> None:
    """Create ``path`` 0600 with ``text``; an existing file or link is refused."""
    flags = (
        _os.O_WRONLY
        | _os.O_CREAT
        | _os.O_EXCL
        | getattr(_os, "O_NOFOLLOW", 0)
        | getattr(_os, "O_BINARY", 0)
    )
    fd = _os.open(path, flags, 0o600)
    with open(fd, "wb") as handle:
        handle.write(text.encode("utf-8"))


def check_argv(argv: Iterable[object]) -> list[str]:
    """The argv as a list of strings, or :class:`ArgvRefused`."""
    items = list(argv)
    words = [item for item in items if isinstance(item, str)]
    if not items or len(words) != len(items):
        raise ArgvRefused("argv must be a non-empty list of strings")
    if any("\0" in word for word in words):
        raise ArgvRefused("argv holds a NUL")
    if sum(len(word) + 1 for word in words) > ARGV_MAX_CHARS:
        raise ArgvRefused(f"argv is longer than {ARGV_MAX_CHARS} characters")
    return words


@dataclass(frozen=True)
class Stdio:
    """Where a child's standard streams go: :data:`PIPE` or :data:`DEVNULL`, and
    :data:`STDOUT` for ``stderr`` to merge it into stdout."""

    stdin: int = DEVNULL
    stdout: int = PIPE
    stderr: int = PIPE


_OUTPUT_PIPED = Stdio()


def spawn(
    argv: Iterable[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    purpose: str,
    stdio: Stdio = _OUTPUT_PIPED,
) -> Any:
    """Start a child in its own process group, from a real thread.

    The unpatched ``subprocess``: a green pipe read from a real thread is
    eventlet's cross-thread failure. POSIX children get a new session;
    Windows children a new process group and no console window. argv is
    logged and holds no secret by construction.
    """
    args = check_argv(argv)
    options: dict[str, Any] = {
        "env": dict(env),
        "cwd": str(cwd),
        "stdin": stdio.stdin,
        "stdout": stdio.stdout,
        "stderr": stdio.stderr,
        "close_fds": True,
    }
    if IS_WINDOWS:
        options["creationflags"] = (
            _subprocess.CREATE_NEW_PROCESS_GROUP | _subprocess.CREATE_NO_WINDOW
        )
    else:
        options["start_new_session"] = True
    logger.debug(f"Starting engine {purpose} child: {args}")
    return _subprocess.Popen(args, **options)


@dataclass(frozen=True)
class ProbeOutput:
    """What one bounded probe saw. ``error`` is ``not_found``, ``permission``,
    ``failed`` or ``argv`` when the child never started. The text is never
    logged: a status answer can carry a masked key or an email."""

    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    error: str | None = None
    truncated: bool = False

    @property
    def text(self) -> str:
        return f"{self.stdout}\n{self.stderr}"

    def __repr__(self) -> str:
        return (
            f"ProbeOutput(returncode={self.returncode}, timed_out={self.timed_out}, "
            f"error={self.error}, stdout={len(self.stdout)} chars, "
            f"stderr={len(self.stderr)} chars)"
        )


class PipeReader:
    """One of a child's output pipes, read without blocking.

    Windows pipes take ``os.set_blocking`` from Python 3.12, which this
    project requires. The unpatched ``os`` is used: eventlet's ``os.read``
    would wait on the hub from a real thread.
    """

    def __init__(self, stream: Any) -> None:
        self._fd = stream.fileno()
        _os.set_blocking(self._fd, False)
        self.eof = False

    def read(self, limit: int = READ_CHUNK) -> bytes:
        if self.eof or limit <= 0:
            return b""
        try:
            data = _os.read(self._fd, limit)
        except BlockingIOError:
            return b""
        except OSError:
            self.eof = True
            return b""
        if not data:
            self.eof = True
        return data


class _CappedPipe:
    """A probe's pipe and the bytes kept from it, never more than ``cap``."""

    def __init__(self, stream: Any, cap: int) -> None:
        self.reader = PipeReader(stream)
        self.cap = cap
        self.kept = bytearray()
        self.overflowed = False

    @property
    def done(self) -> bool:
        return self.reader.eof or self.overflowed

    def pull(self) -> bool:
        """Read what is waiting; True when anything arrived."""
        if self.done:
            return False
        data = self.reader.read(min(READ_CHUNK, self.cap + 1 - len(self.kept)))
        if not data:
            return False
        self.kept += data
        if len(self.kept) > self.cap:
            del self.kept[self.cap :]
            self.overflowed = True
        return True

    def text(self) -> str:
        return bytes(self.kept).decode("utf-8", errors="replace")


def _collect(proc: Any, pipes: list[_CappedPipe], deadline: float) -> str:
    """Read the probe's pipes until it has exited and they are drained.

    Returns ``exited``, ``deadline`` or ``overflow`` (a pipe passed its cap).
    Memory stays within the caps however much the child writes.
    """
    exited_at: float | None = None
    while True:
        arrived = False
        for pipe in pipes:
            arrived = pipe.pull() or arrived
            if pipe.overflowed:
                return "overflow"
        now = time.monotonic()
        if proc.poll() is not None:
            if all(pipe.done for pipe in pipes):
                return "exited"
            exited_at = now if exited_at is None else exited_at
            if now - exited_at >= EXIT_DRAIN_S:
                return "exited"
        if now >= deadline:
            return "deadline"
        if not arrived:
            real_threading.sleep(PROBE_POLL_S)


@dataclass(frozen=True)
class ProbeCapture:
    """What a probe keeps: at most ``cap`` bytes per pipe, and stderr only
    when ``stderr`` is True (otherwise it goes to :data:`DEVNULL`)."""

    cap: int = PROBE_OUTPUT_CAP
    stderr: bool = True


_BOTH_STREAMS_CAPPED = ProbeCapture()


def run_probe(
    argv: Iterable[str],
    *,
    env: Mapping[str, str],
    cwd: Path,
    timeout: float,
    purpose: str,
    capture: ProbeCapture = _BOTH_STREAMS_CAPPED,
) -> ProbeOutput:
    """Run a short command to completion, bounded in time and in memory.

    Each pipe keeps at most ``capture.cap`` bytes; a child that writes more
    has its tree killed at once and comes back ``truncated``. A command still
    running at ``timeout`` has its tree killed and comes back with
    ``timed_out``: unknown, never "not installed". Call from a real thread.
    """
    try:
        proc = spawn(
            argv,
            env=env,
            cwd=cwd,
            purpose=purpose,
            stdio=Stdio(stderr=PIPE if capture.stderr else DEVNULL),
        )
    except ArgvRefused:
        logger.exception(f"Refused an engine {purpose} command line")
        return ProbeOutput(None, "", "", error="argv")
    except FileNotFoundError:
        return ProbeOutput(None, "", "", error="not_found")
    except PermissionError:
        return ProbeOutput(None, "", "", error="permission")
    except OSError:
        logger.exception(f"Could not start an engine {purpose} command")
        return ProbeOutput(None, "", "", error="failed")

    outcome = "failed"
    out: _CappedPipe | None = None
    err: _CappedPipe | None = None
    try:
        out = _CappedPipe(proc.stdout, capture.cap)
        err = _CappedPipe(proc.stderr, capture.cap) if capture.stderr else None
        outcome = _collect(proc, [pipe for pipe in (out, err) if pipe], time.monotonic() + timeout)
        if outcome != "exited":
            kill_tree(proc)
    finally:
        close_pipes(proc)
        if proc.poll() is None:
            kill_tree(proc)
    return ProbeOutput(
        returncode=proc.returncode,
        stdout=out.text() if out else "",
        stderr=err.text() if err else "",
        timed_out=outcome == "deadline",
        truncated=bool((out and out.overflowed) or (err and err.overflowed)),
    )


def close_pipes(proc: Any) -> None:
    """Close whichever of the child's pipes are open."""
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def wait_exit(proc: Any, timeout: float) -> bool:
    """Poll every 50 ms until the child has exited or ``timeout`` passes."""
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            return False
        real_threading.sleep(REAP_POLL_S)
    return True


def _signal_group(pid: int, *, force: bool) -> None:
    """``SIGTERM``, or ``SIGKILL`` with ``force``, to the child's process group."""
    if sys.platform == "win32":
        raise OSError("process groups are signalled on POSIX only")
    try:
        os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_tree_posix(proc: Any, grace: float) -> bool:
    # Signalled only while this child is unreaped: until then its pid, and so
    # its group id, cannot belong to another process. Linux keeps a group id
    # out of reuse while any member lives, which covers the SIGKILL that
    # follows the reap.
    if proc.returncode is not None:
        return True
    _signal_group(proc.pid, force=False)
    if not wait_exit(proc, grace):
        _signal_group(proc.pid, force=True)
        if not wait_exit(proc, grace):
            defer_reap(proc)
            return False
    _signal_group(proc.pid, force=True)
    return True


def _taskkill_path() -> str:
    root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    return str(Path(root) / "System32" / "taskkill.exe")


def _kill_tree_windows(proc: Any, grace: float) -> bool:
    if proc.poll() is not None:
        return True
    taskkill = _taskkill_path()
    try:
        killer = spawn(
            [taskkill, "/PID", str(proc.pid), "/T", "/F"],
            env=child_env(None, "kill", search_path=str(Path(taskkill).parent), tmp_dir=None),
            cwd=Path(taskkill).parent,
            purpose="kill",
            stdio=Stdio(stdout=DEVNULL, stderr=DEVNULL),
        )
    except OSError:
        logger.exception("Could not start taskkill to stop an engine process tree")
        killer = None
    if killer is not None:
        if not wait_exit(killer, grace):
            killer.kill()
            wait_exit(killer, REAP_GRACE_S)
    if wait_exit(proc, grace):
        return True
    try:
        proc.kill()
    except OSError:
        pass
    if wait_exit(proc, grace):
        return True
    defer_reap(proc)
    return False


def tree_memory_bytes(pid: int) -> int | None:
    """The memory ``pid`` and every process below it hold, or None once ``pid`` has exited.

    Committed (private) memory on Windows, where a runaway exhausts the page
    file before the working set shows it; resident memory elsewhere. A
    process below ``pid`` that exits while it is read holds nothing.

    Raises:
        MemoryUnreadable: A process of the tree that still runs could not be read.
    """
    try:
        top = psutil.Process(pid)
        members = [top, *top.children(recursive=True)]
    except psutil.NoSuchProcess:
        return None
    except psutil.Error as exc:
        raise MemoryUnreadable(f"process {pid}: {type(exc).__name__}") from None
    total = 0
    for member in members:
        try:
            info = member.memory_info()
        except psutil.NoSuchProcess:
            continue
        except psutil.Error as exc:
            raise MemoryUnreadable(f"a process below {pid}: {type(exc).__name__}") from None
        total += int(getattr(info, "private", 0) or info.rss)
    return total


def kill_tree(proc: Any, *, grace: float = REAP_GRACE_S) -> bool:
    """Stop a child and everything it started; True once it is reaped.

    POSIX: ``SIGTERM`` to the process group, a bounded poll, then ``SIGKILL``.
    Windows: ``taskkill /PID <pid> /T /F``, polled rather than waited on, since
    taskkill returns before the tree is gone. A child still running after
    both polls goes on the reap list. Call from a real thread.
    """
    if IS_WINDOWS:
        return _kill_tree_windows(proc, grace)
    return _kill_tree_posix(proc, grace)


def kill_leftover_group(proc: Any) -> None:
    """``SIGKILL`` whatever is left in the process group of a child that has exited.

    Call at once after the reap. A descendant that outlived the child keeps the
    group id out of reuse while it lives, so the signal reaches that group
    only; an empty group answers nothing. Windows has no group to signal once
    the child is gone, so this does nothing there.
    """
    if IS_WINDOWS or proc.returncode is None:
        return
    _signal_group(proc.pid, force=True)


_reap_lock = real_threading.Lock()
_reap_list: list[Any] = []


def defer_reap(proc: Any) -> None:
    """Hand a child that would not exit to the ``engine-probe`` thread."""
    with _reap_lock:
        _reap_list.append(proc)
    probe_worker.wake()


def reap_pending() -> int:
    """Poll every deferred child once; return how many are still running."""
    with _reap_lock:
        pending = list(_reap_list)
    exited = [proc for proc in pending if proc.poll() is not None]
    with _reap_lock:
        for proc in exited:
            if proc in _reap_list:
                _reap_list.remove(proc)
        return len(_reap_list)


def _reap_waiting() -> bool:
    with _reap_lock:
        return bool(_reap_list)


class BoundedBuffer:
    """Bytes from a child's output, kept in memory and bounded.

    The first half of ``cap`` and the most recent half are kept; anything in
    between is counted in ``dropped``. A sign-in link and code arrive early and
    the outcome late, so both ends matter. ``repr`` never shows content.
    """

    def __init__(self, cap: int = LOGIN_OUTPUT_CAP) -> None:
        self._lock = real_threading.Lock()
        self._half = max(1, cap // 2)
        self._head = bytearray()
        self._tail = bytearray()
        self.dropped = 0

    def append(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            room = self._half - len(self._head)
            if room > 0:
                self._head += data[:room]
                data = data[room:]
            if data:
                self._tail += data
                excess = len(self._tail) - self._half
                if excess > 0:
                    del self._tail[:excess]
                    self.dropped += excess

    def text(self) -> str:
        with self._lock:
            joined = bytes(self._head) + (b"\n" if self.dropped else b"") + bytes(self._tail)
        return joined.decode("utf-8", errors="replace")

    def __len__(self) -> int:
        with self._lock:
            return len(self._head) + len(self._tail)

    def __repr__(self) -> str:
        return f"<BoundedBuffer {len(self)} bytes, {self.dropped} dropped>"


class ProbeWorker:
    """The ``engine-probe`` thread: discovery refreshes, status probes and the reap list.

    One real thread for the life of the process, started on first use. Jobs
    run in order; ``urgent`` jobs (a path check a route is waiting on) run
    before queued ones, and a long job calls :meth:`run_urgent` between its
    steps so they never wait behind a whole refresh.
    """

    NAME = "engine-probe"

    def __init__(self) -> None:
        self._cond = real_threading.Condition(real_threading.Lock())
        self._jobs: deque[Callable[[], None]] = deque()
        self._urgent: deque[Callable[[], None]] = deque()
        self._thread: Any = None
        self._ident: int | None = None
        self._stopping = False

    def _ensure_started_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping = False
        thread = real_threading.Thread(target=self._loop, name=self.NAME, daemon=True)
        self._thread = thread
        thread.start()

    def submit(self, job: Callable[[], None], *, urgent: bool = False) -> None:
        """Queue ``job``. Returns at once; safe from a greenlet."""
        with self._cond:
            (self._urgent if urgent else self._jobs).append(job)
            self._ensure_started_locked()
            self._cond.notify()

    def wake(self) -> None:
        with self._cond:
            self._ensure_started_locked()
            self._cond.notify()

    def on_worker_thread(self) -> bool:
        return self._ident is not None and real_threading.get_ident() == self._ident

    def call(self, fn: Callable[[], Any], *, timeout: float) -> Any:
        """Run ``fn`` on this thread ahead of queued work and return its result.

        The caller waits with ``real_threading.wait_for``, which yields under
        eventlet. Raises TimeoutError when ``fn`` did not finish in time.
        """
        if self.on_worker_thread():
            return fn()
        done = real_threading.Event()
        box: dict[str, Any] = {}

        def job() -> None:
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 (handed to the calling thread, which re-raises it)
                box["error"] = exc
            finally:
                done.set()

        self.submit(job, urgent=True)
        if not real_threading.wait_for(done, timeout):
            raise TimeoutError(f"the engine check did not finish within {timeout}s")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def run_urgent(self) -> None:
        """Run any urgent jobs now, when called from a job on this thread."""
        if not self.on_worker_thread():
            return
        while True:
            with self._cond:
                if not self._urgent:
                    return
                job = self._urgent.popleft()
            self._run(job)

    def wait_serving_urgent(self, seconds: float) -> None:
        """Wait ``seconds``; on this thread, run urgent jobs as they arrive meanwhile."""
        until = time.monotonic() + seconds
        if not self.on_worker_thread():
            while (left := until - time.monotonic()) > 0:
                real_threading.wait_for(real_threading.Event(), left)
            return
        while True:
            self.run_urgent()
            left = until - time.monotonic()
            if left <= 0:
                return
            with self._cond:
                if not self._urgent:
                    self._cond.wait(left)

    def _run(self, job: Callable[[], None]) -> None:
        try:
            job()
        except Exception:
            logger.exception("An engine check failed on the engine-probe thread")

    def _loop(self) -> None:
        self._ident = real_threading.get_ident()
        while True:
            with self._cond:
                while not self._urgent and not self._jobs and not self._stopping:
                    if _reap_waiting():
                        self._cond.wait(REAP_POLL_S)
                        break
                    self._cond.wait()
                if self._stopping:
                    return
                if self._urgent:
                    job = self._urgent.popleft()
                elif self._jobs:
                    job = self._jobs.popleft()
                else:
                    job = None
            reap_pending()
            if job is not None:
                self._run(job)

    def stop(self, timeout: float = REAP_GRACE_S) -> None:
        """Stop after the current job and kill anything left on the reap list."""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
            thread = self._thread
        with _reap_lock:
            leftover = list(_reap_list)
        for proc in leftover:
            try:
                proc.kill()
            except OSError:
                pass
        if thread is not None:
            real_threading.join(thread, timeout)


probe_worker = ProbeWorker()


def _register_shutdown() -> None:
    from utils.shutdown import register_shutdown_hook

    register_shutdown_hook(probe_worker.stop, name=ProbeWorker.NAME, budget_s=REAP_GRACE_S + 1)


_register_shutdown()
