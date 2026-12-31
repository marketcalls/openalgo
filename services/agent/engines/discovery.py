# Partly ported from OpenMausBot (server/env-path.ts, server/drivers/acp/version-probe.ts, server/procs.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Finding each engine's CLI, asking its version and sign-in, and caching the answer.

The search path, in order: ``PATH``; the login shell's ``PATH`` (POSIX); then
the known install folders that exist. Each spec's ``cli_names`` are looked up
across it, every copy is kept, and on Windows an npm ``.cmd`` shim is resolved
to what it wraps rather than run through ``cmd.exe``. The engine is the first
copy whose ``--version`` matches the spec's pattern and meets its floor; when
every copy that answers is older, it is the first of those, marked outdated. A
program that answers as something else is refused. Its sign-in is asked of the
CLI, and so are its models where the CLI can list them (``models.py``).

Everything here that starts a process runs on the ``engine-probe`` thread
(``procs.probe_worker``). Request code only reads the cached snapshot.

**For the routes.** ``GET /engines`` calls :func:`engine_rows`, which never
waits on a probe and returns::

    {
      "refreshing": bool,         # a refresh is running; poll again in 2 s
      "checked_at": str | None,   # ISO 8601 UTC of the snapshot shown
      "engines": [                # every spec, in engines.md order
        {
          "kind": "claude_code" | "codex" | "grok" | "opencode" | "antigravity",
          "title": "Claude Code",
          "installed": bool | None,       # None: could not tell (timeout, permission, ...)
          "path": str | None,             # the copy in use, absolute
          "candidates": [str, ...],       # every copy found on the search path
          "cli_path": str | None,         # the saved override, echoed back
          "version": str | None,
          "outdated": bool,               # older than the spec's floor
          "signed_in": bool | None,       # None: unknown or not reported
          "sign_in_reported": bool,
          "account": {"email"?, "organization"?, "method"?} | None,
          "confinement": "untested",      # the routes replace it from ag_engine
          "reason": str | None,           # a sentence for the trader, when one applies
          "install_command": str | None,  # copyable; server form when needed
          "install_note": str | None,     # e.g. "OpenAlgo does not support Grok Build on Windows yet. ..."
          "update_command": str | None,   # set when outdated
          "sandbox_blocked": bool,        # the CLI's own sandbox refused to start (Linux)
          "sign_in_kind": "terminal" | "device" | "pasted_code",
          "sign_in_command": str | None,  # absolute path, server prefix when needed;
                                          # None while the spec's refuse holds
          "sign_out_command": str | None,
          "command_prompt_forms": {str: str},  # Windows: a command above -> its Command Prompt form
          "docs_url": str,
          "models": {                     # None until the program is found and asked
            "source": "cli" | "openalgo" | None,   # None: no list, see "note"
            "default": str | None,        # the model the program uses when none is chosen
            "options": [{"id": str, "label": str}, ...],
            "note": str | None,           # why there is no list
          } | None,
          "checked_at": str | None,
        },
      ],
    }

``POST /engines/refresh`` calls :func:`request_refresh`, which also asks each
CLI for its models afresh; a refresh started because the snapshot is stale uses
the list kept from the last time. ``PUT /engines/<kind>``
calls :func:`validate_cli_path` before saving a path, then
:func:`request_refresh` with the saved paths.

**For a device login or sign-out.** :func:`current_state` gives the copy in
use (``argv`` is the resolved command; refuse when ``installed`` is not True),
and :func:`env_for` with purpose ``"login"`` or ``"logout"`` its environment.
Run it in ``procs.login_dirs(kind)`` with ``procs.spawn``, keep its output in a
``procs.BoundedBuffer``, and call :func:`request_refresh` when it ends.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from subprocess import list2cmdline
from typing import Any

from services.agent import clock_bell, events
from services.agent.engines import keys as engine_keys
from services.agent.engines import procs, standalone
from services.agent.engines.acp import sessions as engine_sessions
from services.agent.engines.models import EngineModels, engine_models, outdated_models
from services.agent.engines.models import forget as forget_models
from services.agent.engines.procs import (
    PATH_PROBE_OUTPUT_CAP,
    ProbeCapture,
    ScratchRootError,
    child_env,
    probe_dirs,
    probe_worker,
    run_probe,
    user_home,
)
from services.agent.engines.spec import (
    EngineModel,
    EngineSpec,
    InstallStep,
    all_specs,
    at_least,
    current_platform,
    follow_versions,
    get_spec,
    known_engines,
)
from services.agent.engines.status import SignInStatus, check_sign_in
from utils import real_threading
from utils.install_kind import in_docker
from utils.logging import get_logger

logger = get_logger(__name__)

VERSION_TIMEOUT_S = 8.0
LOGIN_SHELL_TIMEOUT_S = 5.0
SNAPSHOT_TTL_S = 60.0
#: How long a status answer that let a turn start lets later turns of the same
#: program start without asking again, for a spec whose status gates its
#: turns. Asking costs opencode 1.19.0 about a second and 600 MB.
TURN_STATUS_FRESH_S = 30.0
#: How long a route waits for a path check on the engine-probe thread.
VALIDATE_TIMEOUT_S = 30.0
MAX_CLI_PATH_CHARS = 4096

#: Install folders shared by every npm-installed or brewed CLI (engines.md,
#: "Finding the binary"). Per-engine folders live on each spec.
COMMON_FOLDERS: Mapping[str, tuple[str, ...]] = {
    "posix": (
        "~/.npm-global/bin",
        "~/.volta/bin",
        "~/.bun/bin",
        "~/.asdf/shims",
        "~/.local/share/mise/shims",
    ),
    "win32": (),
}
#: Absolute system folders, searched after the per-user ones. Tests set this
#: to () so a CLI installed on the test machine is never found.
SYSTEM_FOLDERS: tuple[str, ...] = ("/opt/homebrew/bin", "/usr/local/bin")

_PATH_MARKER = re.compile(r"__OA_PATH__([^\n]*?)__OA_END__")
_LOGIN_SHELL_SCRIPT = 'printf "__OA_PATH__%s__OA_END__" "$PATH"'
_DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"
_POWERSHELL_NAMES = ("powershell.exe", "pwsh.exe")
_POWERSHELL_COMMAND_SWITCHES = {"c", "command", "e", "ec", "enc", "encodedcommand"}


class CommandRefused(Exception):
    """A copy of a CLI that OpenAlgo will not start. ``sentence`` is for the trader."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def _env_get(source: Mapping[str, str], name: str) -> str | None:
    if procs.IS_WINDOWS and not isinstance(source, type(os.environ)):
        upper = name.upper()
        for key, value in source.items():
            if key.upper() == upper:
                return value
        return None
    return source.get(name)


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _win_path(text: str) -> Path:
    """A Windows path from a shim, usable on this OS (tests parse shims anywhere)."""
    return Path(text.replace("\\", "/")) if os.sep == "/" else Path(text)


def _platform_keys(platform: str) -> tuple[str, ...]:
    return (platform,) if platform == "win32" else (platform, "posix")


def expand_folder(template: str, *, home: Path, source: Mapping[str, str]) -> Path | None:
    """Expand a folder template: ``~``, ``%APPDATA%``, ``%LOCALAPPDATA%`` or an absolute path."""
    head, _, rest = template.partition("/")
    parts = [part for part in rest.split("/") if part]
    if head == "~":
        base = home
    elif head == "%APPDATA%":
        base = Path(_env_get(source, "APPDATA") or home / "AppData" / "Roaming")
    elif head == "%LOCALAPPDATA%":
        base = Path(_env_get(source, "LOCALAPPDATA") or home / "AppData" / "Local")
    elif template.startswith("/"):
        return Path(template)
    else:
        return None
    return base.joinpath(*parts)


def _nvm_bin_dirs(home: Path) -> list[Path]:
    base = home / ".nvm" / "versions" / "node"
    try:
        names = [entry.name for entry in base.iterdir() if entry.name.startswith("v")]
    except OSError:
        return []

    def version_key(name: str) -> tuple[int, ...]:
        return tuple(int(part) if part.isdigit() else -1 for part in name[1:].split("."))

    return [base / name / "bin" for name in sorted(names, key=version_key, reverse=True)]


def known_folders(
    specs: Iterable[EngineSpec] | None = None,
    *,
    source: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> list[Path]:
    """Every known install folder for this platform, existing or not, in search order."""
    source = os.environ if source is None else source
    platform = platform or current_platform()
    home = user_home(source)
    templates: list[str] = []
    for spec in all_specs() if specs is None else specs:
        templates.extend(spec.folders_for(platform))
    for key in _platform_keys(platform):
        templates.extend(COMMON_FOLDERS.get(key, ()))
    folders = [expand_folder(template, home=home, source=source) for template in templates]
    out = [folder for folder in folders if folder is not None]
    if platform != "win32":
        out.extend(_nvm_bin_dirs(home))
        out.extend(Path(folder) for folder in SYSTEM_FOLDERS)
    return out


def _split_path(value: str | None) -> list[str]:
    out = []
    for raw in (value or "").split(os.pathsep):
        entry = raw.strip().strip('"')
        if entry and os.path.isabs(entry):
            out.append(entry)
    return out


def login_shell_path(source: Mapping[str, str] | None = None) -> list[str]:
    """The ``PATH`` an interactive login shell builds, or [] when skipped or failed.

    POSIX only. Skipped when ``SHELL`` is unset, not absolute, or ``nologin``
    or ``false``, as for a systemd web user. The shell starts in a new session:
    an interactive shell otherwise takes the terminal's foreground, and a
    server started from that terminal then stops on SIGTTOU.
    """
    if procs.IS_WINDOWS:
        return []
    source = os.environ if source is None else source
    shell = source.get("SHELL") or ""
    if not os.path.isabs(shell) or Path(shell).name in ("nologin", "false"):
        return []
    try:
        cwd, tmp = probe_dirs()
    except ScratchRootError:
        logger.exception("Could not prepare the engines folder for the login-shell PATH probe")
        return []
    env = child_env(
        None, "path_probe", search_path=source.get("PATH", ""), tmp_dir=tmp, source=source
    )
    out = run_probe(
        [shell, "-l", "-i", "-c", _LOGIN_SHELL_SCRIPT],
        env=env,
        cwd=cwd,
        timeout=LOGIN_SHELL_TIMEOUT_S,
        purpose="path_probe",
        capture=ProbeCapture(cap=PATH_PROBE_OUTPUT_CAP, stderr=False),
    )
    if out.returncode != 0:
        return []
    match = _PATH_MARKER.search(out.stdout)
    if not match:
        return []
    return [entry for entry in match.group(1).split(":") if os.path.isabs(entry)]


def build_search_path(
    source: Mapping[str, str] | None = None, *, login_shell: bool = True
) -> tuple[str, ...]:
    """``PATH``, then the login shell's ``PATH``, then known folders that exist,
    then the folder of each engine program OpenAlgo installed for itself whose
    program still matches its pin (:mod:`services.agent.engines.standalone`).

    Blocks for up to :data:`LOGIN_SHELL_TIMEOUT_S`; call from a real thread.
    """
    source = os.environ if source is None else source
    entries = _split_path(_env_get(source, "PATH"))
    if login_shell:
        entries.extend(login_shell_path(source))
    entries.extend(str(folder) for folder in known_folders(source=source) if folder.is_dir())
    entries.extend(str(folder) for folder in standalone.verified_folders(source=source))
    seen: set[str] = set()
    out: list[str] = []
    for entry in entries:
        key = _norm(entry)
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return tuple(out)


_path_lock = real_threading.Lock()
_path_cache: tuple[str, ...] | None = None


def search_path(*, rebuild: bool = False) -> tuple[str, ...]:
    """The cached search path; built on first use and on a rescan. Real threads only."""
    global _path_cache
    with _path_lock:
        cached = _path_cache
    if cached is not None and not rebuild:
        return cached
    built = build_search_path()
    with _path_lock:
        _path_cache = built
    return built


def _lookup(name: str, folder: str, *, platform: str, source: Mapping[str, str]) -> Path | None:
    base = Path(folder) / name
    if platform == "win32":
        pathext = _env_get(source, "PATHEXT") or _DEFAULT_PATHEXT
        exts = [ext.lower() for ext in pathext.split(";") if ext]
        for candidate in [Path(f"{base}{ext}") for ext in exts] + [base]:
            if candidate.is_file():
                return candidate
        return None
    if base.is_file() and os.access(base, os.X_OK):
        return base
    return None


def find_candidates(
    spec: EngineSpec,
    dirs: Iterable[str],
    *,
    platform: str | None = None,
    source: Mapping[str, str] | None = None,
) -> list[Path]:
    """Every copy of the spec's CLI on ``dirs``, in lookup order, one per real file."""
    platform = platform or current_platform()
    source = os.environ if source is None else source
    dirs = list(dirs)
    seen: set[str] = set()
    out: list[Path] = []
    for name in spec.cli_names:
        for folder in dirs:
            hit = _lookup(name, folder, platform=platform, source=source)
            if hit is None:
                continue
            key = _norm(os.path.realpath(hit))
            if key not in seen:
                seen.add(key)
                out.append(hit)
    return out


def split_cli_string(line: str) -> list[str]:
    """Split a command line on whitespace, with quotes grouping. Never a shell."""
    out: list[str] = []
    current = ""
    quote: str | None = None
    for char in line.strip():
        if quote:
            if char == quote:
                quote = None
            else:
                current += char
        elif char in "\"'":
            quote = char
        elif char.isspace():
            if current:
                out.append(current)
            current = ""
        else:
            current += char
    if current:
        out.append(current)
    return out


def _node_exe(near: Path, dirs: Iterable[str]) -> str | None:
    local = near / "node.exe"
    if local.is_file():
        return str(local)
    for folder in dirs:
        candidate = Path(folder) / "node.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _node_missing(name: str) -> CommandRefused:
    return CommandRefused(
        f"OpenAlgo found `{name}` but not the Node.js that runs it. Install Node.js on the "
        "machine running OpenAlgo, then check again."
    )


def parse_node_shebang(file: Path, *, dirs: Iterable[str]) -> list[str] | None:
    """``[node, file]`` for a script whose first line is a ``#!...node`` shebang."""
    try:
        with open(file, "rb") as handle:
            head = handle.read(128)
    except OSError:
        return None
    first = head.decode("utf-8", errors="replace").split("\n", 1)[0]
    if not re.match(r"^#!.*\bnode(\.exe)?\b", first):
        return None
    node = _node_exe(file.parent, dirs)
    if node is None:
        raise _node_missing(file.stem)
    return [node, str(file)]


def _shim_target(folder: Path, relative: str) -> Path | None:
    parts = [part for part in re.split(r"[\\/]+", relative) if part]
    if not parts:
        return None
    return Path(os.path.normpath(folder.joinpath(*parts)))


def _expand_windows_root(token: str, source: Mapping[str, str]) -> str:
    root = _env_get(source, "SYSTEMROOT") or _env_get(source, "WINDIR") or ""
    token = re.sub(r"%SystemRoot%", lambda _: root, token, flags=re.I)
    return re.sub(r"%WINDIR%", lambda _: root, token, flags=re.I)


def _powershell_exe(token: str, dirs: Iterable[str], source: Mapping[str, str]) -> str | None:
    expanded = _expand_windows_root(token, source)
    name = re.split(r"[\\/]", expanded)[-1].lower()
    if name not in _POWERSHELL_NAMES:
        return None
    if re.search(r"[\\/]", expanded) or re.match(r"^[A-Za-z]:", expanded):
        path = _win_path(expanded)
        return str(path) if path.suffix.lower() == ".exe" and path.is_file() else None
    for folder in dirs:
        candidate = Path(folder) / name
        if candidate.is_file():
            return str(candidate)
    return None


def _is_powershell_command_switch(token: str) -> bool:
    name = token[1:] if token[:1] in "-/" else token
    name = name.split(":", 1)[0]
    return name.lower() in _POWERSHELL_COMMAND_SWITCHES


def _sibling_ps1(operand: str, shim_dir: Path) -> Path | None:
    prefix = re.match(r"^(?:%SCRIPT_DIR%|%~dp0)\\?", operand, re.I)
    if not prefix and re.search(r"%[^%]+%", operand):
        return None
    rest = operand[prefix.end() :] if prefix else operand
    if re.search(r"%[^%]+%", rest):
        return None
    absolute = bool(re.match(r"^[A-Za-z]:[\\/]", rest)) or rest.startswith("\\\\")
    if not prefix and not absolute:
        return None
    script = _shim_target(shim_dir, rest) if prefix else _win_path(rest)
    if script is None or script.suffix.lower() != ".ps1" or not script.is_file():
        return None
    if _norm(script.parent) != _norm(shim_dir):
        return None
    return script


def parse_powershell_file_shim(
    shim: Path, text: str, *, dirs: Iterable[str], source: Mapping[str, str]
) -> list[str] | None:
    """A ``powershell.exe ... -File <sibling .ps1>`` launcher line, as argv.

    ``-Command`` and its aliases run before ``-File``, so a line carrying one
    is not a script launch.
    """
    dirs = list(dirs)
    for line in text.splitlines():
        tokens = split_cli_string(line)
        if len(tokens) < 3:
            continue
        command = _powershell_exe(tokens[0], dirs, source)
        if command is None:
            continue
        rest = tokens[1:]
        if any(_is_powershell_command_switch(token) for token in rest):
            continue
        file_at = next((i for i, token in enumerate(rest) if token.lower() == "-file"), -1)
        if file_at < 0 or file_at + 1 >= len(rest):
            continue
        script = _sibling_ps1(rest[file_at + 1], shim.parent)
        if script is None:
            continue
        args = [
            str(script) if index == file_at + 1 else token
            for index, token in enumerate(rest)
            if token and token != "%*"
        ]
        return [command, *args]
    return None


def parse_cmd_shim(
    shim: Path, *, dirs: Iterable[str], source: Mapping[str, str] | None = None
) -> list[str] | None:
    """What an npm or pnpm ``.cmd`` shim runs, as argv, or None when unrecognised.

    npm spells its target ``"%dp0%\\..."`` (or ``"%~dp0\\..."``): a ``.js``
    script runs under ``node.exe``, an ``.exe`` runs as itself, and a target
    with a node shebang runs under node. A PowerShell ``-File`` launcher is
    followed only to a ``.ps1`` beside the shim.
    """
    source = os.environ if source is None else source
    dirs = list(dirs)
    try:
        with open(shim, encoding="utf-8", errors="replace") as handle:
            text = handle.read(64 * 1024)
    except OSError:
        return None
    folder = shim.parent
    raw: list[str] = []
    npm_entry = re.search(r'^SET "NP[MX]_CLI_JS=%~dp0\\([^"]+)"', text, re.I | re.M)
    if npm_entry:
        raw.append(npm_entry.group(1))
    raw.extend(re.findall(r'"%~?dp0%?\\?([^"]+)"', text))
    targets = []
    for relative in raw:
        target = _shim_target(folder, relative)
        if target is not None and target.is_file() and target.name.lower() != "node.exe":
            targets.append(target)
    script = next((t for t in targets if re.search(r"\.[cm]?js$", t.name, re.I)), None)
    if script is not None:
        node = _node_exe(folder, dirs)
        if node is None:
            raise _node_missing(shim.stem)
        return [node, str(script)]
    exe = next((t for t in targets if t.suffix.lower() == ".exe"), None)
    if exe is not None:
        return [str(exe)]
    for target in targets:
        via_node = parse_node_shebang(target, dirs=dirs)
        if via_node is not None:
            return via_node
    return parse_powershell_file_shim(shim, text, dirs=dirs, source=source)


def resolve_command(
    candidate: Path,
    *,
    dirs: Iterable[str],
    source: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> list[str]:
    """The argv that starts ``candidate`` directly.

    POSIX runs the file itself. On Windows an ``.exe`` runs as itself, a
    ``.cmd`` or ``.bat`` is resolved to what it wraps (CreateProcess would run
    it through ``cmd.exe``, which re-parses every argument), and a script runs
    under node. Anything else is refused.
    """
    platform = platform or current_platform()
    if platform != "win32":
        return [str(candidate)]
    suffix = candidate.suffix.lower()
    if suffix in (".exe", ".com"):
        return [str(candidate)]
    name = candidate.stem if suffix else candidate.name
    if suffix in (".cmd", ".bat"):
        resolved = parse_cmd_shim(candidate, dirs=dirs, source=source)
    else:
        resolved = parse_node_shebang(candidate, dirs=dirs)
    if not resolved:
        raise CommandRefused(
            f"OpenAlgo cannot start this copy of `{name}` safely; point it at the program itself."
        )
    return resolved


#: The ``VersionCheck`` outcomes that say nothing of which program is there.
_VERSION_UNANSWERED = frozenset({"timeout", "failed"})


@dataclass(frozen=True)
class VersionCheck:
    """``outcome`` is ``ok``, ``not_found``, ``permission``, ``timeout``,
    ``wrong_program`` or ``failed``."""

    outcome: str
    version: str | None = None
    reason: str | None = None


def probe_version(
    spec: EngineSpec, argv: list[str], *, env: Mapping[str, str], cwd: Path, path: str
) -> VersionCheck:
    """Run ``<cli> --version`` and read it against the spec's pattern.

    stderr stands in when stdout is empty, since some CLIs print their banner
    there. A timeout is unknown, never "not installed".
    """
    out = run_probe(
        [*argv, "--version"], env=env, cwd=cwd, timeout=VERSION_TIMEOUT_S, purpose="version"
    )
    if out.error == "not_found":
        return VersionCheck("not_found", reason=f"{spec.title} was not found at {path}.")
    if out.error == "permission":
        return VersionCheck(
            "permission",
            reason=(
                f"OpenAlgo found {spec.title} at {path} but is not allowed to run it. "
                "Check that file's permissions, then check again."
            ),
        )
    if out.error is not None:
        return VersionCheck(
            "failed",
            reason=(
                f"OpenAlgo could not start {spec.title} at {path}. Check that it starts in a "
                "terminal, then check again."
            ),
        )
    if out.timed_out:
        return VersionCheck(
            "timeout",
            reason=(
                f"{spec.title} took longer than {int(VERSION_TIMEOUT_S)} seconds to report its "
                "version. The machine may be busy; check again."
            ),
        )
    text = out.stdout.strip()
    if not text:
        text = (out.stderr.strip().splitlines() or [""])[0].strip()
    version = spec.version_from(text) if out.returncode == 0 and not out.truncated else None
    if version is not None:
        return VersionCheck("ok", version=version)
    if out.returncode == 0 and text:
        return VersionCheck(
            "wrong_program",
            reason=f"{path} is not {spec.title}: it answered --version as another program.",
        )
    return VersionCheck(
        "failed",
        reason=(
            f"{spec.title} at {path} could not report its version. Check that it starts in a "
            "terminal, then check again."
        ),
    )


@dataclass(frozen=True)
class EngineState:
    """One engine as the last refresh found it. ``argv`` is the resolved command
    for the copy in use, empty when none can be started. ``update_in_place`` is
    False when the account OpenAlgo runs as cannot write where that copy is
    installed, so the CLI's own update would fail there."""

    kind: str
    installed: bool | None
    path: str | None = None
    argv: tuple[str, ...] = ()
    candidates: tuple[str, ...] = ()
    version: str | None = None
    outdated: bool = False
    sign_in: SignInStatus | None = None
    reason: str | None = None
    cli_path: str | None = None
    available: bool = True
    update_in_place: bool = True
    sandbox_blocked: bool = False
    models: EngineModels | None = None
    checked_at: float = field(default_factory=time.time)


def can_update_in_place(program: Path) -> bool:
    """Whether this account can write the folder holding ``program`` and the
    folder of the file it links to, as an update of that copy must.

    A global npm install owned by root (``/usr/bin/claude`` linking into
    ``/usr/lib/node_modules``) is the case this catches for a service user.
    """
    if procs.IS_WINDOWS:
        # os.access on Windows reads only the read-only attribute, never the
        # folder's permissions, so it cannot answer this.
        return True
    real = Path(os.path.realpath(program))
    return all(os.access(folder, os.W_OK) for folder in (program.parent, real.parent))


def own_sandbox_blocked(
    spec: EngineSpec,
    argv: Sequence[str],
    *,
    version: str | None,
    env: Mapping[str, str],
    cwd: Path,
) -> bool:
    """Whether the program's own sandbox refused to start on this Linux server.

    False when it starts, when the engine has no such check, off Linux, below
    the version the check needs, and when the check could not run or timed
    out: only a refusal says so.
    """
    if not procs.IS_LINUX or not spec.linux_sandbox_probe:
        return False
    if at_least(version, spec.linux_sandbox_probe_since) is not True:
        return False
    out = run_probe(
        [*argv, *spec.linux_sandbox_probe],
        env=env,
        cwd=cwd,
        timeout=VERSION_TIMEOUT_S,
        purpose="sandbox",
    )
    return out.error is None and not out.timed_out and out.returncode != 0


@dataclass(frozen=True)
class _Answered:
    """A copy that answered ``--version`` as the engine."""

    path: Path
    argv: list[str]
    version: str | None
    outdated: bool


def _choose_copy(
    spec: EngineSpec,
    to_try: list[Path],
    *,
    dirs: list[str],
    source: Mapping[str, str],
    env: Mapping[str, str],
    cwd: Path,
) -> _Answered | EngineState:
    """The first copy at or above the floor of its own version's spec, else the
    first older copy that answered, else the first failure.

    A copy that times out ends the search: the next one is not asked.
    """
    older: _Answered | None = None
    failure: EngineState | None = None
    for candidate in to_try:
        try:
            argv = resolve_command(candidate, dirs=dirs, source=source)
        except CommandRefused as exc:
            failure = failure or EngineState(
                spec.kind, installed=None, path=str(candidate), reason=exc.sentence
            )
            continue
        check = probe_version(spec, argv, env=env, cwd=cwd, path=str(candidate))
        if check.outcome == "ok":
            floor = spec.at_version(check.version).min_version
            outdated = at_least(check.version, floor) is False
            answered = _Answered(candidate, argv, check.version, outdated)
            if not outdated:
                return answered
            older = older or answered
            continue
        installed = False if check.outcome in ("not_found", "wrong_program") else None
        failure = failure or EngineState(
            spec.kind, installed=installed, path=str(candidate), reason=check.reason
        )
        if check.outcome == "timeout":
            break
    if older is not None:
        return older
    assert failure is not None
    return failure


def _outdated_reason(spec: EngineSpec, answered: _Answered, *, in_place: bool, saved: bool) -> str:
    needs = (
        f"{spec.title} {answered.version} is older than {spec.min_version}, the version "
        "OpenAlgo needs."
    )
    if in_place:
        return f"{needs} Update {spec.title} on the machine running OpenAlgo."
    install = f"install {spec.title} for that account"
    if saved:
        install += " and clear the path saved for it"
    return (
        f"{needs} The account OpenAlgo runs as cannot update the copy at {answered.path}: "
        f"{install}, or ask whoever installed that copy to update it."
    )


def _paths_to_try(
    spec: EngineSpec, found: tuple[str, ...], cli_path: str | None, source: Mapping[str, str]
) -> list[Path] | EngineState:
    """The saved path alone when one is set, else every copy found; or why not."""
    if not cli_path:
        return [Path(path) for path in found]
    refusal = program_path_refusal(spec, cli_path, source=source)
    if refusal is not None:
        return EngineState(
            spec.kind, installed=False, candidates=found, cli_path=cli_path, reason=refusal
        )
    if not Path(cli_path).is_file():
        return EngineState(
            spec.kind,
            installed=False,
            candidates=found,
            cli_path=cli_path,
            reason=(
                f"The path saved for {spec.title} no longer points at a program: {cli_path}. "
                "Clear it or choose another."
            ),
        )
    return [Path(cli_path)]


def probe_engine(
    spec: EngineSpec,
    *,
    dirs: Iterable[str],
    cli_path: str | None = None,
    source: Mapping[str, str] | None = None,
    fresh_models: bool = False,
    refetch_models: bool = False,
) -> EngineState:
    """Find, resolve, version and status one engine, and list its models. Real
    threads only; never raises for a CLI's own failure. ``fresh_models`` asks
    the CLI for its models even when a list is kept; ``refetch_models`` has it
    read its own model catalog again first (``ModelList.refresh``)."""
    source = os.environ if source is None else source
    own = spec.hooks.get("probe")
    if own is not None:
        return own(spec, source=source)
    dirs = list(dirs)
    found = tuple(str(path) for path in find_candidates(spec, dirs, source=source))
    to_try = _paths_to_try(spec, found, cli_path, source)
    if isinstance(to_try, EngineState):
        return to_try
    if not to_try:
        return EngineState(spec.kind, installed=False, candidates=found)

    search = os.pathsep.join(dirs)
    try:
        cwd, tmp = probe_dirs()
        version_env = child_env(spec, "version", search_path=search, tmp_dir=tmp, source=source)
    except ScratchRootError as exc:
        logger.exception(f"Could not prepare the engines folder to check {spec.title}")
        return EngineState(
            spec.kind, installed=None, candidates=found, cli_path=cli_path, reason=exc.sentence
        )
    chosen = _choose_copy(spec, to_try, dirs=dirs, source=source, env=version_env, cwd=cwd)
    if isinstance(chosen, EngineState):
        return replace(chosen, candidates=found, cli_path=cli_path)
    spec = spec.at_version(chosen.version)
    status_env = engine_env(spec, "status", search_path=search, tmp_dir=tmp, source=source)

    in_place = can_update_in_place(chosen.path)
    reason = None
    if chosen.outdated:
        reason = _outdated_reason(spec, chosen, in_place=in_place, saved=bool(cli_path))
    sign_in = check_sign_in(spec, chosen.argv, env=status_env, cwd=cwd)
    sandbox_blocked = own_sandbox_blocked(
        spec, chosen.argv, version=chosen.version, env=version_env, cwd=cwd
    )
    if chosen.outdated:
        models = outdated_models(spec)
    else:
        models = engine_models(
            spec,
            chosen.argv,
            signed_in=sign_in.signed_in,
            env=engine_env(spec, "models", search_path=search, tmp_dir=tmp, source=source),
            cwd=cwd,
            fresh=fresh_models,
            version=chosen.version,
            refetch=refetch_models,
        )
        if spec.models.signs_in and sign_in.signed_in is True:
            sign_in = signed_in_by_models(spec, sign_in, models)
    return EngineState(
        spec.kind,
        installed=True,
        path=str(chosen.path),
        argv=tuple(chosen.argv),
        candidates=found,
        version=chosen.version,
        outdated=chosen.outdated,
        sign_in=sign_in,
        reason=reason,
        cli_path=cli_path,
        update_in_place=in_place,
        sandbox_blocked=sandbox_blocked,
        models=models,
    )


def signed_in_by_models(
    spec: EngineSpec, status: SignInStatus, models: EngineModels
) -> SignInStatus:
    """``status`` as a ``ModelList.signs_in`` spec's model listing settles it:
    signed in when the program offered a model, not when it answered with
    none, unknown when it did not answer."""
    if not models.answered:
        detail = models.note or f"OpenAlgo could not ask {spec.title} for its models."
        return replace(status, signed_in=None, detail=detail)
    if not models.options:
        return replace(status, signed_in=False)
    return status


#: The container ``docker-compose.yaml`` and ``install-docker.sh`` run OpenAlgo
#: in, and the volume every Docker starter keeps its home on: an engine
#: installed there, and the trader's sign-in to it, outlive an image update.
#: A starter that names the container otherwise says so in ``CONTAINER_ENV``.
DOCKER_CONTAINER = "openalgo-web"
DOCKER_HOME_VOLUME = "openalgo_home"
CONTAINER_ENV = "OPENALGO_CONTAINER"


@dataclass(frozen=True)
class Snapshot:
    states: tuple[EngineState, ...]
    refreshing: bool
    checked_at: float | None


@dataclass(frozen=True)
class _Generation:
    states: tuple[EngineState, ...]
    cli_paths: tuple[tuple[str, str], ...]
    checked_at: float
    checked_mono: float
    #: When its first program was asked: what changed after this may not show in it.
    began_at: float


_state_lock = real_threading.Lock()
_generation: _Generation | None = None
_in_flight = False
#: Set while no refresh runs; cleared and set with ``_in_flight``, under ``_state_lock``.
_idle = real_threading.Event()
_idle.set()
_follow_up: tuple[tuple[tuple[str, str], ...], bool] | None = None
_invalidated = False
#: The kinds whose next check refetches their model catalog.
_refetch_due: set[str] = set()
#: ``(kind, *argv)``: when a status answer last let a turn start.
_turn_passed: dict[tuple[str, ...], float] = {}


def _paths_key(cli_paths: Mapping[str, str] | None) -> tuple[tuple[str, str], ...]:
    return tuple(sorted((kind, path) for kind, path in (cli_paths or {}).items() if path))


def saved_cli_paths(settings: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """``{kind: path}`` for the engines whose ``agent_db.engine_settings`` row saves a path."""
    return {
        kind: saved["cli_path"]
        for kind, saved in known_engines(settings).items()
        if saved.get("cli_path")
    }


def unavailable_reason(spec: EngineSpec, platform: str | None = None) -> str | None:
    """Why ``spec`` cannot run on this platform at all (no vendor installer), or None."""
    here = current_platform()
    platform = platform or here
    step = spec.install.step_for(platform)
    if step is not None and platform == here and spec.install.refused_here is not None:
        refused = spec.install.refused_here()
        if refused is not None:
            return refused
    if step is not None and not (
        step.method == "pip" and platform == here and standalone.offered(spec) is None
    ):
        return None
    return _not_offered(spec, platform, f"{spec.title} is not available on this system.")


def _not_offered(spec: EngineSpec, platform: str, fallback: str) -> str:
    """``spec``'s sentence for a system it has no installer for, naming the engines that do."""
    sentence = spec.install.unavailable or fallback
    offered = [other.title for other in all_specs() if other.install.step_for(platform)]
    if not offered:
        return sentence
    names = offered[0] if len(offered) == 1 else f"{', '.join(offered[:-1])} and {offered[-1]}"
    return f"{sentence} On this system OpenAlgo offers {names}."


def never_runs_here(spec: EngineSpec, platform: str | None = None) -> str | None:
    """Why ``spec`` cannot run on this server whatever is installed, or None.

    Known without a probe: on a platform with no vendor installer.
    """
    return unavailable_reason(spec, platform)


def _probe_all(cli_paths: Mapping[str, str], rescan: bool, forced: bool) -> tuple[EngineState, ...]:
    specs = all_specs()
    try:
        dirs = search_path(rebuild=rescan)
    except Exception:
        logger.exception("Building the engine search path failed")
        dirs = tuple(_split_path(os.environ.get("PATH", "")))
    with _state_lock:
        refetch = frozenset(_refetch_due)
        _refetch_due.clear()
    states = []
    for spec in specs:
        probe_worker.run_urgent()
        unavailable = unavailable_reason(spec)
        if unavailable is not None:
            states.append(
                EngineState(spec.kind, installed=None, available=False, reason=unavailable)
            )
            continue
        try:
            states.append(
                probe_engine(
                    spec,
                    dirs=dirs,
                    cli_path=cli_paths.get(spec.kind),
                    fresh_models=forced,
                    refetch_models=spec.kind in refetch,
                )
            )
        except Exception:
            logger.exception(f"Checking {spec.title} failed")
            states.append(
                EngineState(
                    spec.kind,
                    installed=None,
                    cli_path=cli_paths.get(spec.kind),
                    reason=f"OpenAlgo could not check {spec.title}. Check again.",
                )
            )
    _learn_windows_names(states)
    return tuple(states)


def _refresh(key: tuple[tuple[str, str], ...], rescan: bool, forced: bool) -> None:
    global _generation, _in_flight, _follow_up
    began_at = time.time()
    try:
        states = _probe_all(dict(key), rescan, forced)
        generation = _Generation(states, key, time.time(), time.monotonic(), began_at)
        with _state_lock:
            _generation = generation
            follow_versions({state.kind: state.version for state in states})
        engine_sessions.after_check(states)
    except Exception:
        logger.exception("The engine check did not finish")
    finally:
        with _state_lock:
            follow = _follow_up
            _follow_up = None
            if follow is None:
                _in_flight = False
                _idle.set()
        if follow is not None:
            probe_worker.submit(lambda: _refresh(*follow, True))
        else:
            events.engines_checked()
            clock_bell.ring_from_any_thread()


def snapshot(cli_paths: Mapping[str, str] | None = None) -> Snapshot:
    """The cached snapshot, starting one single-flight refresh when it is stale.

    Never waits on a probe. Stale means older than :data:`SNAPSHOT_TTL_S`,
    invalidated, or taken with other saved paths than ``cli_paths``.
    """
    global _in_flight, _invalidated
    key = _paths_key(cli_paths)
    with _state_lock:
        generation = _generation
        stale = (
            generation is None
            or _invalidated
            or generation.cli_paths != key
            or time.monotonic() - generation.checked_mono > SNAPSHOT_TTL_S
        )
        start = stale and not _in_flight
        if start:
            _in_flight = True
            _idle.clear()
            _invalidated = False
        refreshing = _in_flight
    if start:
        probe_worker.submit(lambda: _refresh(key, False, False))
    return Snapshot(
        states=generation.states if generation else (),
        refreshing=refreshing,
        checked_at=generation.checked_at if generation else None,
    )


def request_refresh(
    cli_paths: Mapping[str, str] | None = None,
    *,
    rescan: bool = True,
    refetch: Collection[str] = (),
    forced: bool = True,
) -> bool:
    """Force a refresh ("Check again", a sign-in, a sign-out, a saved path).

    Returns True when a refresh started now. While one is running, exactly one
    more is queued to start after it, however many callers ask. ``rescan``
    rebuilds the search path, the login-shell probe included. With ``forced``
    every CLI that lists its models is asked for them again; the kinds in
    ``refetch`` are, and read their own model catalog again first.
    """
    global _in_flight, _follow_up, _invalidated
    key = _paths_key(cli_paths)
    with _state_lock:
        _refetch_due.update(refetch)
        if _in_flight:
            _follow_up = (key, rescan or bool(_follow_up and _follow_up[1]))
            return False
        _in_flight = True
        _idle.clear()
        _invalidated = False
    probe_worker.submit(lambda: _refresh(key, rescan, forced))
    return True


def wait_for_refresh(timeout: float) -> bool:
    """Wait for a refresh already running, and any queued after it, to publish; start none.

    Waits through ``real_threading.wait_for``, so a greenlet may wait.

    Returns:
        True once no refresh runs, False when ``timeout`` passed first.
    """
    return bool(real_threading.wait_for(_idle, timeout))


def refreshing() -> bool:
    """Whether a refresh runs now or is queued behind one."""
    with _state_lock:
        return _in_flight


def checked_since(at: float) -> bool:
    """Whether the last refresh that ended had begun at ``at`` (``time.time()``) or later,
    so what it found holds what the trader did before then."""
    with _state_lock:
        return _generation is not None and _generation.began_at >= at


def invalidate() -> None:
    """Make the next :func:`snapshot` start a refresh."""
    global _invalidated
    with _state_lock:
        _invalidated = True


def reset_state() -> None:
    """Forget the search path, the snapshot and the kept model lists. For tests
    and rescans."""
    global _path_cache, _generation, _in_flight, _follow_up, _invalidated
    forget_models()
    _forget_windows_names()
    with _path_lock:
        _path_cache = None
    with _state_lock:
        _generation = None
        follow_versions({})
        _in_flight = False
        _idle.set()
        _follow_up = None
        _invalidated = False
        _refetch_due.clear()
        _turn_passed.clear()


def engine_env(
    spec: EngineSpec,
    purpose: str,
    *,
    search_path: str,
    tmp_dir: Path | None,
    source: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """``procs.child_env`` and the keys the trader saved for ``spec``
    (:mod:`services.agent.engines.keys`), for every purpose but a version probe."""
    env = child_env(spec, purpose, search_path=search_path, tmp_dir=tmp_dir, source=source)
    env.update(engine_keys.for_child(spec, purpose))
    return env


def env_for(spec: EngineSpec, purpose: str, *, tmp_dir: Path | None) -> dict[str, str]:
    """:func:`engine_env` with the cached search path as ``PATH``.

    The first call builds the search path, which can take seconds: real
    threads only.
    """
    return engine_env(spec, purpose, search_path=os.pathsep.join(search_path()), tmp_dir=tmp_dir)


def turn_refusal(spec: EngineSpec, argv: Sequence[str], *, tmp_dir: Path) -> str | None:
    """Why a turn of ``spec`` must not start now, or None. Real threads only.

    The spec's own ``turn_refusal`` hook, given ``argv``, and
    ``StatusCheck.refuse`` are asked every time. For a spec whose
    ``StatusCheck.gates_turns``, the CLI at ``argv`` is asked again unless a
    known answer let a turn start less than :data:`TURN_STATUS_FRESH_S`
    before, and an unknown answer refuses the turn with its sentence. A
    ``background_only`` check is never run here: the last engine check's
    answer for the same program decides.

    Raises:
        ScratchRootError: The probe folder could not be made.
    """
    unopened = engine_keys.refusal(spec)
    if unopened is not None:
        return unopened
    own = spec.hooks.get("turn_refusal")
    if own is not None:
        refused = own(tuple(argv))
        if refused is not None:
            return refused
    check = spec.status
    if check is None:
        return None
    refused = check.refuse() if check.refuse is not None else None
    if refused is not None or not check.gates_turns:
        return refused
    if check.background_only:
        return _checked_refusal(spec, argv, tmp_dir=tmp_dir)
    key = (spec.kind, *argv)
    with _state_lock:
        passed = _turn_passed.get(key)
    if passed is not None and time.monotonic() - passed < TURN_STATUS_FRESH_S:
        return None
    cwd, _ = probe_dirs()
    answer = check_sign_in(spec, list(argv), env=env_for(spec, "status", tmp_dir=tmp_dir), cwd=cwd)
    if answer.signed_in is None:
        return answer.detail or f"OpenAlgo could not ask {spec.title} about its sign-in."
    with _state_lock:
        _turn_passed[key] = time.monotonic()
    return None


def _checked_refusal(spec: EngineSpec, argv: Sequence[str], *, tmp_dir: Path) -> str | None:
    """Why the last engine check's answer does not let a turn of ``spec`` start, or None.

    An answer older than :data:`TURN_STATUS_FRESH_S` holds only while the
    program still reports the version the check found; a program changed in
    place, gone or replaced refuses the turn and starts a check. A program that
    does not answer twice does too, as one OpenAlgo could not ask, never as
    one that changed."""
    state = current_state(spec.kind)
    if state is None or state.argv != tuple(argv) or state.sign_in is None:
        return (
            f"OpenAlgo has not checked this copy of {spec.title} yet. Choose Check again "
            "in Agent settings, then try again."
        )
    if state.sign_in.signed_in is None:
        return state.sign_in.detail or f"OpenAlgo could not ask {spec.title} about its sign-in."
    key = (spec.kind, *argv)
    with _state_lock:
        passed = _turn_passed.get(key)
    if time.time() - state.checked_at < TURN_STATUS_FRESH_S or (
        passed is not None and time.monotonic() - passed < TURN_STATUS_FRESH_S
    ):
        return None
    cwd, _ = probe_dirs()
    env = env_for(spec, "version", tmp_dir=tmp_dir)
    path = state.path or argv[0]
    found = probe_version(spec, list(argv), env=env, cwd=cwd, path=path)
    if found.outcome in _VERSION_UNANSWERED:
        found = probe_version(spec, list(argv), env=env, cwd=cwd, path=path)
    if found.outcome in _VERSION_UNANSWERED:
        request_refresh()
        return (
            f"OpenAlgo could not ask {spec.title} its version just now. OpenAlgo is checking "
            "it again; try again in a moment."
        )
    if found.outcome != "ok" or found.version != state.version:
        request_refresh()
        return (
            f"{spec.title} changed since OpenAlgo last checked it. OpenAlgo is checking it "
            "again; try again in a moment."
        )
    with _state_lock:
        _turn_passed[key] = time.monotonic()
    return None


def current_state(kind: str) -> EngineState | None:
    """The last refresh's state for ``kind``, without starting a probe."""
    with _state_lock:
        generation = _generation
    if generation is None:
        return None
    return next((state for state in generation.states if state.kind == kind), None)


@dataclass(frozen=True)
class CommandContext:
    """Who will run a shown command. ``home`` is the ``HOME`` OpenAlgo runs
    with, on POSIX. ``run_as`` is set when the process user is not the person
    at the keyboard, and every command then starts
    ``sudo -u <run_as> env HOME=<home>``. ``container`` is set inside OpenAlgo's
    Docker image: the person types the command on the machine that runs Docker,
    and it starts ``docker exec -it <container>``."""

    platform: str
    run_as: str | None = None
    home: str | None = None
    container: str | None = None
    path_env: str | None = None
    pathext: str | None = None

    @property
    def shell(self) -> str:
        """The shell the commands are written for: ``powershell`` on Windows, ``sh`` elsewhere."""
        return "powershell" if self.platform == "win32" else "sh"


def command_context(
    *, remote_client: bool, source: Mapping[str, str] | None = None
) -> CommandContext:
    """The server prefix applies on POSIX when the browser is on another machine,
    when OpenAlgo runs as a systemd service, or when its ``HOME`` is not its
    account's own (``install.sh`` sets ``HOME=$OPENALGO_PATH/tmp``)."""
    source = os.environ if source is None else source
    if in_docker():
        home = source.get("HOME") or str(Path.home())
        container = source.get(CONTAINER_ENV, "").strip() or DOCKER_CONTAINER
        return CommandContext("linux", home=home, container=container)
    platform = current_platform()
    if platform == "win32":
        return CommandContext(
            platform, path_env=source.get("PATH") or "", pathext=source.get("PATHEXT")
        )
    home = source.get("HOME") or str(Path.home())
    user = source.get("USER") or source.get("LOGNAME") or ""
    account_home: str | None = None
    account = _process_account()
    if account is not None:
        user, account_home = account
    # systemd sets INVOCATION_ID in every unit it starts (systemd 232 and later).
    service = bool(source.get("INVOCATION_ID"))
    other_home = account_home is not None and _norm(account_home) != _norm(home)
    if user and (remote_client or service or other_home):
        return CommandContext(platform, run_as=user, home=home)
    return CommandContext(platform, home=home)


def _process_account() -> tuple[str, str] | None:
    """This process's account name and home from the password database, or None."""
    if sys.platform == "win32":
        return None
    import pwd

    try:
        entry = pwd.getpwuid(os.getuid())
    except KeyError:
        return None
    return entry.pw_name, entry.pw_dir


def _join(words: list[str], platform: str) -> str:
    if platform == "win32":
        return list2cmdline(words)
    return shlex.join(words)


def _prefix(ctx: CommandContext) -> list[str]:
    if ctx.container is not None:
        return ["docker", "exec", "-it", ctx.container]
    if ctx.run_as is None:
        return []
    return ["sudo", "-u", ctx.run_as, "env", f"HOME={ctx.home}"]


_POWERSHELL_BARE_WORD = re.compile(r"[A-Za-z0-9._/:=-]+")
# PowerShell reads the typographic single quotes as quote marks too, so each is
# doubled inside a quoted word like the ASCII one.
_POWERSHELL_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def _powershell_word(word: str, *, quote: bool = False) -> str:
    if not quote and _POWERSHELL_BARE_WORD.fullmatch(word):
        return word
    for mark in _POWERSHELL_QUOTES:
        word = word.replace(mark, mark * 2)
    return f"'{word}'"


_PLAIN_WORD = re.compile(r"[A-Za-z0-9._/:-]+")
_WINDOWS_PATHEXT = ".COM;.EXE;.BAT;.CMD"
# Command Prompt expands %name% inside double quotes too, and !name! where
# delayed expansion is on; a double quote cannot be quoted at all.
_COMMAND_PROMPT_UNQUOTABLE = re.compile(r'["%!\x00-\x1f]')


_names_lock = real_threading.Lock()
#: ``(PATH, PATHEXT, program)`` to the bare name both Windows shells run the
#: program by, or None: each resolved once per check (:func:`_windows_name`).
_windows_names: dict[tuple[str, str, str], str | None] = {}
_DRIVE_REMOTE = 4


def _remote_folder(folder: str) -> bool:
    """Whether ``folder`` is on a network share, where a look can hang for as long
    as the share takes to time out."""
    if folder.startswith(("\\\\", "//")):
        return True
    drive = os.path.splitdrive(folder)[0]
    if sys.platform != "win32" or len(drive) != 2:
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\") == _DRIVE_REMOTE


def _name_key(ctx: CommandContext, path: str) -> tuple[str, str, str]:
    return (ctx.path_env or "", ctx.pathext or "", _norm(path))


def _learn_windows_names(states: Iterable[EngineState]) -> None:
    """Resolve each found program's bare name for the next check's commands, in
    one swap, so a command shown while a check runs looks at no folder."""
    if current_platform() != "win32":
        return
    ctx = command_context(remote_client=False)
    learned = {
        _name_key(ctx, state.path): _resolve_windows_name(ctx, state.path)
        for state in states
        if state.path
    }
    with _names_lock:
        _windows_names.clear()
        _windows_names.update(learned)


def _windows_name(ctx: CommandContext, path: str) -> str | None:
    """:func:`_resolve_windows_name`, kept for each program and search path until
    the next check."""
    key = _name_key(ctx, path)
    with _names_lock:
        if key in _windows_names:
            return _windows_names[key]
    name = _resolve_windows_name(ctx, path)
    with _names_lock:
        _windows_names[key] = name
    return name


def _forget_windows_names() -> None:
    with _names_lock:
        _windows_names.clear()


def _resolve_windows_name(ctx: CommandContext, path: str) -> str | None:
    """The bare name both Windows shells run ``path`` by from the search path, or None.

    Command Prompt takes the first folder on ``PATH`` holding the name with an
    extension from ``PATHEXT``, in that order. PowerShell looks in the same
    folders but runs ``<name>.ps1`` first, such as the one npm writes next to
    its ``.cmd``, and Windows' default script policy refuses to run it. A
    network folder before the program's own is never looked in, so the
    program is not shown by name: what that folder holds is unknown.
    """
    folder, _, file_name = path.replace("\\", "/").rpartition("/")
    name, dot, suffix = file_name.rpartition(".")
    extensions = [ext.lower() for ext in (ctx.pathext or _WINDOWS_PATHEXT).split(";") if ext]
    if not folder or not dot or f".{suffix.lower()}" not in extensions:
        return None
    if not _PLAIN_WORD.fullmatch(name):
        return None
    for entry in (ctx.path_env or "").split(";"):
        entry = entry.strip().strip('"')
        if not entry:
            continue
        if _remote_folder(entry):
            return None
        found = next(
            (
                candidate
                for candidate in (os.path.join(entry, name + ext) for ext in extensions)
                if os.path.isfile(candidate)
            ),
            None,
        )
        script = os.path.isfile(os.path.join(entry, f"{name}.ps1"))
        if found is None and not script:
            continue
        return name if not script and found and _norm(found) == _norm(path) else None
    return None


def _command_prompt_word(word: str, *, quote: bool = False) -> str | None:
    if not quote and _PLAIN_WORD.fullmatch(word):
        return word
    if _COMMAND_PROMPT_UNQUOTABLE.search(word):
        return None
    return f'"{word}"'


def _program_command(ctx: CommandContext, path: str, args: Iterable[str]) -> str:
    """``path`` and ``args`` as the person types them on that machine.

    On Windows a program both shells run by its bare name from ``PATH``
    (:func:`_windows_name`) is written by that name. Any other gets
    PowerShell's call operator: PowerShell, the default shell of Windows
    Terminal, reads a quoted path at the start of a line as a string, not as
    a command, and refuses the words after it; :func:`_command_prompt_command`
    is its Command Prompt form.
    """
    args = list(args)
    if ctx.platform == "win32":
        name = _windows_name(ctx, path)
        if name is not None and all(_PLAIN_WORD.fullmatch(arg) for arg in args):
            return " ".join([name, *args])
        words = [_powershell_word(path, quote=True), *(_powershell_word(arg) for arg in args)]
        return " ".join(["&", *words])
    return shlex.join([*_prefix(ctx), path, *args])


def _command_prompt_command(ctx: CommandContext, path: str, args: Iterable[str]) -> str | None:
    """Command Prompt's form of a Windows command written for PowerShell, or None
    when :func:`_program_command` wrote one both shells run, or when a word
    cannot be quoted for Command Prompt."""
    args = list(args)
    if ctx.platform != "win32" or not _program_command(ctx, path, args).startswith("& "):
        return None
    words = [_command_prompt_word(path, quote=True), *(_command_prompt_word(arg) for arg in args)]
    return None if None in words else " ".join(word for word in words if word is not None)


def shells_named(
    ctx: CommandContext, path: str | None, args: Iterable[str], *, own_home: bool = False
) -> str:
    """The shells a shown command runs in, as a sentence names them: PowerShell
    alone for a Windows command written only for it, as one run in the
    engine's own home (``sign_in.terminal_in_own_home``) is."""
    if ctx.shell != "powershell":
        return "a terminal"
    if own_home:
        return "PowerShell"
    args = list(args)
    if path and _program_command(ctx, path, args).startswith("& "):
        if _command_prompt_command(ctx, path, args) is None:
            return "PowerShell"
    return "PowerShell or Command Prompt"


def _spoken(ctx: CommandContext, path: str, args: Iterable[str]) -> str:
    """A command for a sentence: both Windows forms, each named, when there are two."""
    args = list(args)
    command = _program_command(ctx, path, args)
    prompt = _command_prompt_command(ctx, path, args)
    return command if prompt is None else f"{command} (PowerShell) or {prompt} (Command Prompt)"


def _install_step(spec: EngineSpec, ctx: CommandContext) -> InstallStep | None:
    """The step that installs ``spec`` where ``ctx`` runs it: in a container
    with no Node.js, a script step or the vendor's ``native`` one."""
    step = spec.install.step_for(ctx.platform)
    if ctx.container is None or (step is not None and step.method in ("script", "pip")):
        return step
    return spec.install.native


def install_command(spec: EngineSpec, ctx: CommandContext) -> tuple[str | None, str | None]:
    """``(command, note)``: the vendor's install command, per user on a server
    and inside the container in Docker, or None with a note where the vendor
    has none for this system."""
    step = _install_step(spec, ctx)
    if step is None:
        if ctx.container is not None and spec.install.step_for(ctx.platform) is not None:
            return None, (
                f"{spec.title} installs with Node.js, which OpenAlgo's Docker image does not have."
            )
        return None, _not_offered(
            spec, ctx.platform, f"{spec.title} has no installer for this system."
        )
    if step.method == "npm":
        return _npm_install(step.package or "", ctx), None
    if step.method == "pip":
        return None, f"OpenAlgo installs {spec.title} for its own use: choose Install."
    if ctx.container is not None:
        return _join([*_prefix(ctx), step.shell, "-c", step.text], ctx.platform), None
    if ctx.run_as is None:
        return step.text, None
    pipe_to = _join([*_prefix(ctx), step.shell], ctx.platform)
    return f"curl -fsSL {shlex.quote(step.script_url or '')} | {pipe_to}", None


def _npm_install(package: str, ctx: CommandContext, *, per_user: bool = False) -> str:
    """``npm install -g``, into ``<home>/.local`` on a server or when ``per_user``
    asks for it: a global prefix owned by another account refuses the install."""
    if ctx.run_as is None and not (per_user and ctx.home):
        return _join(["npm", "install", "-g", package], ctx.platform)
    words = [*_prefix(ctx), "npm", "install", "-g", "--prefix", f"{ctx.home}/.local", package]
    return _join(words, ctx.platform)


def update_command(
    spec: EngineSpec, path: str | None, ctx: CommandContext, *, in_place: bool = True
) -> str | None:
    """The CLI's own update command, or its install step at the latest release.

    With ``in_place`` False (:func:`can_update_in_place`) the CLI's own update
    could not write that copy, so it is the per-user install at the latest
    release instead. Discovery finds that copy in ``<home>/.local/bin`` and
    prefers it to the older one, since it meets the floor.
    """
    if in_place and spec.install.update_args and path:
        return _program_command(ctx, path, spec.install.update_args)
    step = _install_step(spec, ctx)
    if step is None:
        return None
    if step.method == "npm":
        return _npm_install(f"{step.package}@latest", ctx, per_user=not in_place)
    return install_command(spec, ctx)[0]


def sign_in_command(
    spec: EngineSpec, path: str | None, ctx: CommandContext, *, spoken: bool = False
) -> str | None:
    """The terminal sign-in, with the absolute path: a per-user install's folder
    (``~/.local/bin``) is not on sudo's ``secure_path``. With
    ``sign_in.terminal_in_own_home`` it runs in the engine's own home, where its
    turns look for the sign-in, with every variable a sign-in child is set.
    ``spoken`` is for a sentence: on Windows it names both shells' forms when
    there are two."""
    if not path or spec.sign_in.kind == "browser":
        return None
    if spec.sign_in.terminal_in_own_home:
        return _own_home_command(spec, "login", ctx, path, spec.sign_in.terminal_args)
    if spoken:
        return _spoken(ctx, path, spec.sign_in.terminal_args)
    return _program_command(ctx, path, spec.sign_in.terminal_args)


def _own_home_command(
    spec: EngineSpec, purpose: str, ctx: CommandContext, path: str, args: Iterable[str]
) -> str | None:
    """``path`` and ``args`` run with every variable a child of ``purpose`` is set
    (:func:`procs.set_for_child`), for that command alone; None when the
    engine's folder cannot be named.

    PowerShell has no per-command environment, so each variable is set inside
    a script block and put back in ``finally``, which also runs on Ctrl+C.
    """
    try:
        names = sorted(procs.set_for_child(spec, purpose).items())
    except procs.ScratchRootError:
        return None
    if ctx.platform == "win32":
        program = _program_command(ctx, path, args)
        kept = "; ".join(f"$before{i} = $env:{name}" for i, (name, _) in enumerate(names))
        given = "; ".join(
            f"$env:{name} = {_powershell_word(value, quote=True)}" for name, value in names
        )
        back = "; ".join(f"$env:{name} = $before{i}" for i, (name, _) in enumerate(names))
        return f"& {{ {kept}; try {{ {given}; {program} }} finally {{ {back} }} }}"
    if ctx.container is not None:
        prefix = ["docker", "exec", "-it", ctx.container]
    elif ctx.run_as is not None:
        prefix = ["sudo", "-u", ctx.run_as]
    else:
        prefix = []
    variables = [f"{name}={value}" for name, value in names]
    return shlex.join([*prefix, "env", *variables, path, *args])


def own_sign_in(spec: EngineSpec, *, out: bool = False) -> str:
    """``spec``'s terminal sign-in, or its sign-out, as the trader reads it in a
    sentence on the machine that runs OpenAlgo: the program last found, else its
    name, with the server or ``docker exec`` prefix, in the engine's own home
    where its sign-in is (:func:`sign_in_command`)."""
    state = current_state(spec.kind)
    path = state.path if state is not None and state.path else spec.cli_names[0]
    build = sign_out_command if out else sign_in_command
    command = build(spec, path, command_context(remote_client=True), spoken=True)
    if command is not None:
        return command
    return f"the sign-{'out' if out else 'in'} command Agent settings shows for {spec.title}"


def installed_sign_in(spec: EngineSpec, ctx: CommandContext, *, dirs: Iterable[str]) -> str | None:
    """The terminal sign-in Agent settings shows in ``ctx`` for ``spec``'s program
    found in ``dirs``, for the release it reports (:meth:`EngineSpec.at_version`),
    or None when none is found or answers. Runs only ``--version``, so no sign-in
    or server of the program's own starts. Real threads only."""
    dirs = list(dirs)
    found = find_candidates(spec, dirs, source=os.environ)
    if not found:
        return None
    try:
        cwd, tmp = probe_dirs()
        env = child_env(spec, "version", search_path=os.pathsep.join(dirs), tmp_dir=tmp)
    except ScratchRootError:
        return None
    chosen = _choose_copy(spec, found, dirs=dirs, source=os.environ, env=env, cwd=cwd)
    if isinstance(chosen, EngineState):
        return None
    return sign_in_command(spec.at_version(chosen.version), str(chosen.path), ctx)


def sign_out_command(
    spec: EngineSpec, path: str | None, ctx: CommandContext, *, spoken: bool = False
) -> str | None:
    """The terminal sign-out, in the engine's own home where its sign-in is, with the
    switches OpenAlgo's own sign-out sets."""
    if not path or not spec.sign_in.logout_args:
        return None
    if spec.sign_in.terminal_in_own_home:
        return _own_home_command(spec, "logout", ctx, path, spec.sign_in.logout_args)
    if spoken:
        return _spoken(ctx, path, spec.sign_in.logout_args)
    return _program_command(ctx, path, spec.sign_in.logout_args)


def command_prompt_forms(
    spec: EngineSpec, state: EngineState, ctx: CommandContext
) -> dict[str, str]:
    """Each command the row shows for ``state``'s program, as PowerShell's form,
    mapped to its Command Prompt form, where the two differ. A sign-in in the
    engine's own home has none: it sets its home for that command alone, which
    only the PowerShell form does."""
    if ctx.platform != "win32" or state.installed is not True or not state.path:
        return {}
    own_home = spec.sign_in.terminal_in_own_home
    shown = [] if own_home else [spec.sign_in.terminal_args, spec.sign_in.logout_args]
    if state.update_in_place:
        shown.append(spec.install.update_args)
    forms = {}
    for args in shown:
        if not args:
            continue
        prompt = _command_prompt_command(ctx, state.path, args)
        if prompt is not None:
            forms[_program_command(ctx, state.path, args)] = prompt
    return forms


def _iso(stamp: float | None) -> str | None:
    if stamp is None:
        return None
    return datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _model_option(model: EngineModel) -> dict[str, Any]:
    option: dict[str, Any] = {"id": model.id, "label": model.label}
    if model.group:
        option["group"] = model.group
    if model.levels:
        option["levels"] = list(model.levels)
    return option


def _models_row(models: EngineModels | None) -> dict[str, Any] | None:
    if models is None:
        return None
    return {
        "source": models.source,
        "default": models.default,
        "options": [_model_option(model) for model in models.options],
        "note": models.note,
    }


def _row(spec: EngineSpec, state: EngineState | None, ctx: CommandContext) -> dict[str, Any]:
    install, note = install_command(spec, ctx)
    row: dict[str, Any] = {
        "kind": spec.kind,
        "title": spec.title,
        "installed": None,
        "path": None,
        "candidates": [],
        "cli_path": None,
        "version": None,
        "outdated": False,
        "signed_in": None,
        "sign_in_reported": spec.status is not None,
        "account": None,
        "confinement": "untested",
        "reason": None,
        "install_command": install,
        "install_note": note,
        "update_command": None,
        "sandbox_blocked": False,
        "sign_in_kind": spec.sign_in.kind,
        "sign_in_command": None,
        "sign_out_command": None,
        "command_prompt_forms": {},
        "docs_url": spec.install.docs_url,
        "models": None,
        "checked_at": None,
    }
    if state is None:
        return row
    sign_in = state.sign_in
    row.update(
        installed=state.installed,
        path=state.path,
        candidates=list(state.candidates),
        cli_path=state.cli_path,
        version=state.version,
        outdated=state.outdated,
        signed_in=sign_in.signed_in if sign_in else None,
        sign_in_reported=sign_in.reported if sign_in else spec.status is not None,
        account=dict(sign_in.account) if sign_in and sign_in.account else None,
        reason=state.reason or (sign_in.detail if sign_in else None),
        update_command=(
            update_command(spec, state.path, ctx, in_place=state.update_in_place)
            if state.outdated
            else None
        ),
        sandbox_blocked=state.sandbox_blocked,
        sign_in_command=(
            sign_in_command(spec, state.path, ctx)
            if state.installed and not (sign_in and sign_in.refused)
            else None
        ),
        sign_out_command=sign_out_command(spec, state.path, ctx) if state.installed else None,
        command_prompt_forms=command_prompt_forms(spec, state, ctx),
        models=_models_row(state.models),
        checked_at=_iso(state.checked_at),
    )
    if not state.available:
        row.update(install_command=None, install_note=None)
    return row


def engine_rows(
    cli_paths: Mapping[str, str] | None = None, *, remote_client: bool = False
) -> dict[str, Any]:
    """The engine listing Agent settings reads; never waits on a probe. Shape in the module docstring.

    Args:
        cli_paths: ``{kind: path}`` saved in ``ag_engine.cli_path``.
        remote_client: True when the browser is not on the server itself, so
            every command shown carries the server-user prefix.
    """
    snap = snapshot(cli_paths)
    ctx = command_context(remote_client=remote_client)
    by_kind = {state.kind: state for state in snap.states}
    rows = [_row(spec, by_kind.get(spec.kind), ctx) for spec in all_specs()]
    return {
        "refreshing": snap.refreshing,
        "checked_at": _iso(snap.checked_at),
        "engines": rows,
    }


@dataclass(frozen=True)
class CliPathCheck:
    """The answer to a saved-path check. ``message`` is the trader's sentence."""

    ok: bool
    message: str
    path: str | None = None
    version: str | None = None


#: What a saved program path may end in on Windows: what discovery can start.
WINDOWS_PROGRAM_SUFFIXES = frozenset({"", ".exe", ".com", ".cmd", ".bat", ".js", ".cjs", ".mjs"})
#: Names a program never has and a secrets file often does.
_SECRET_FILE_NAME = re.compile(r"^\.env|cred|token|secret|(?:^|[._-])auth[._-]", re.I)


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def program_path_refusal(
    spec: EngineSpec,
    path: str,
    *,
    source: Mapping[str, str] | None = None,
    platform: str | None = None,
) -> str | None:
    """Why ``path`` is never opened or started as ``spec``'s program, or None.

    Decided from the text of the path alone, before anything touches the file.

    Security invariant: OpenAlgo never opens, stats or runs a file in a CLI's
    own settings folder (``~/.codex``, ``CODEX_HOME`` and the like) or a file
    named like a secrets store, even when a trader pastes its path. The one
    exception is a folder of the spec's own ``known_folders`` that its vendor
    installs the program into, such as ``~/.grok/bin``.
    """
    source = os.environ if source is None else source
    platform = platform or current_platform()
    home = user_home(source)
    target = _norm(path)
    name = os.path.basename(target)
    asked = f"Enter the path to {spec.title}'s program itself."
    if _SECRET_FILE_NAME.search(name):
        return f"{path} is not a program. {asked}"
    if platform == "win32" and os.path.splitext(name)[1] not in WINDOWS_PROGRAM_SUFFIXES:
        return f"OpenAlgo starts only a program or a Node.js script, not {path}. {asked}"
    own_folders = [
        _norm(folder)
        for folder in (
            expand_folder(template, home=home, source=source)
            for template in spec.folders_for(platform)
        )
        if folder is not None
    ]
    if any(_inside(target, folder) for folder in own_folders):
        return None
    for owner in all_specs():
        homes = [home / folder_name for folder_name in owner.user_config_dirs]
        configured = _env_get(source, owner.home_env) if owner.home_env else None
        if configured and os.path.isabs(configured):
            homes.append(Path(configured))
        if any(_inside(target, _norm(folder)) for folder in homes):
            return (
                f"{path} is inside {owner.title}'s own settings folder, which OpenAlgo never "
                f"looks into. {asked}"
            )
    return None


def _check_cli_path(spec: EngineSpec, raw: str) -> CliPathCheck:
    path = raw.strip()
    if not path or len(path) > MAX_CLI_PATH_CHARS or "\0" in path or not os.path.isabs(path):
        return CliPathCheck(
            False, f"Enter the full path to {spec.title}'s program on this machine."
        )
    unavailable = unavailable_reason(spec)
    if unavailable is not None:
        return CliPathCheck(False, unavailable)
    refusal = program_path_refusal(spec, path)
    if refusal is not None:
        return CliPathCheck(False, refusal)
    candidate = Path(path)
    if not candidate.exists():
        return CliPathCheck(False, f"No program was found at {path}.")
    if not candidate.is_file():
        return CliPathCheck(False, f"{path} is a folder, not a program.")
    dirs = list(search_path())
    try:
        argv = resolve_command(candidate, dirs=dirs)
        cwd, tmp = probe_dirs()
        env = child_env(spec, "version", search_path=os.pathsep.join(dirs), tmp_dir=tmp)
    except CommandRefused as exc:
        return CliPathCheck(False, exc.sentence)
    except ScratchRootError as exc:
        return CliPathCheck(False, exc.sentence)
    check = probe_version(spec, argv, env=env, cwd=cwd, path=path)
    if check.outcome != "ok":
        return CliPathCheck(False, check.reason or f"{path} is not {spec.title}.")
    message = f"{spec.title} {check.version} found at {path}."
    if at_least(check.version, spec.min_version) is False:
        message += f" It is older than {spec.min_version}; update it before using it."
    return CliPathCheck(True, message, path=path, version=check.version)


def validate_cli_path(
    kind: str, cli_path: str, *, timeout: float = VALIDATE_TIMEOUT_S
) -> CliPathCheck:
    """Check a path before it is saved as ``ag_engine.cli_path``.

    Runs the version probe on the ``engine-probe`` thread, ahead of any queued
    refresh, and refuses a program whose ``--version`` does not match the
    spec's pattern (a pasted install line, another program). Safe to call
    from a request: the wait yields under eventlet.
    """
    spec = get_spec(kind)
    try:
        return probe_worker.call(lambda: _check_cli_path(spec, cli_path), timeout=timeout)
    except TimeoutError:
        return CliPathCheck(False, f"Checking {spec.title} took too long. Try again.")
