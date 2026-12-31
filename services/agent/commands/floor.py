"""The floor under every command level: a command that names one of OpenAlgo's
secrets is refused before anyone is asked.

The secrets are a ``.env`` file, OpenAlgo's database, its key vault, the
folders it keeps its AI engines in, and each AI engine's sign-in folder
(:data:`SIGN_IN_FOLDERS`, the ones the engines' own settings variables name,
and OpenCode's data folder). No level, saved command or approval unlocks them.

SECURITY: :func:`refusal` reads the words of a command, not what it does. It
reads each word as written, with the quotes and escapes a shell drops from
inside a word removed, and with variables and ``~`` filled in; it follows links
and short names, and finds a hard link to a secret file. A command that builds
a path while it runs (a variable it sets, joined strings, an encoded string, a
script that reads the path from a file, a wildcard) passes it, and so does
every command its engine runs without asking OpenAlgo. It narrows what a command
can reach by accident or by a plain request; the sandbox, where there is one,
is the boundary.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from database import agent_db, agent_vault
from services.agent.engines import procs, spec

SETTINGS = "a .env file"
DATABASE = "OpenAlgo's database"
VAULT = "OpenAlgo's key vault"
ENGINES = "the folders OpenAlgo keeps its AI engines in"
SIGN_INS = "an AI engine's sign-in folder"

SIGN_IN_FOLDERS = (".codex", ".claude", ".grok", ".gemini")
SIGN_IN_FILES = (".claude.json",)
#: The settings that name OpenAlgo's databases, and the file each names by default.
DATABASES: Mapping[str, str] = {
    "DATABASE_URL": "sqlite:///db/openalgo.db",
    "LOGS_DATABASE_URL": "sqlite:///db/logs.db",
    "LATENCY_DATABASE_URL": "sqlite:///db/latency.db",
    "HEALTH_DATABASE_URL": "sqlite:///db/health.db",
    "SANDBOX_DATABASE_URL": "sqlite:///db/sandbox.db",
    "HISTORIFY_DATABASE_URL": "db/historify.duckdb",
    "HISTORIFY_DATABASE_PATH": "db/historify.duckdb",
}
#: The folder OpenAlgo keeps its databases in by default, in its own folder.
DATABASE_FOLDER = "db"
SQLITE_SIDE_FILES = ("-wal", "-shm", "-journal")
PROJECT_ROOT = Path(__file__).resolve().parents[3]
#: Whether this computer's file systems ignore case by default.
CASELESS = sys.platform in ("win32", "darwin")

_SPLIT = re.compile(r"""[\s;|&<>()`'",=]+""")
_TOKENS = re.compile(r"[\s;|&<>()]+")
#: The quotes a shell drops from inside a word, and the escapes of cmd and PowerShell (a
#: caret, a backtick): ``.e""nv`` and ``.e^nv`` both name ``.env``.
_SHELL_QUOTING = re.compile(r"""["'^`]""")
_DRIVE = re.compile(r"^[a-z]:")
_QUOTED = re.compile(r""""([^"]*)"|'([^']*)'""")
_SEPARATORS = re.compile(r"[\\/]+")
_POWERSHELL_VARIABLE = re.compile(r"\$env:([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_CMD_VARIABLE = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")
_SHELL_VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_ENGINES_FOLDER = re.compile(r"openalgo-engines(-\d+)?")


def refusal(
    command: str, folder: str | None, source: Mapping[str, str] | None = None
) -> str | None:
    """The sentence refusing ``command``, run from ``folder``, because a word of it
    names one of OpenAlgo's secrets; None when no word does."""
    found = named(command, folder, os.environ if source is None else source)
    if found is None:
        return None
    return (
        f"OpenAlgo never runs a command that names {found}, at any command level, "
        "and no approval changes that."
    )


def named(command: str, folder: str | None, source: Mapping[str, str]) -> str | None:
    """Which secret a word of ``command`` names: by its name, or by where it leads
    from ``folder`` once its variables are filled in and its links followed."""
    secrets: Protected | None = None
    for word in words(command, source):
        found = by_name(word, source)
        if found is not None:
            return found
        if secrets is None:
            secrets = protected(source)
        found = by_place(word, folder, secrets, source)
        if found is not None:
            return found
    return None


def words(command: str, source: Mapping[str, str]) -> Iterator[str]:
    """Each quoted string and each word of ``command``: as written, as a shell reads it
    once the quotes and escapes inside it are gone, and each with its variables and ``~``
    filled in from ``source``."""
    pieces = [match.group(1) or match.group(2) or "" for match in _QUOTED.finditer(command)]
    pieces += _SPLIT.split(command)
    for token in _TOKENS.split(command):
        unquoted = _SHELL_QUOTING.sub("", token)
        pieces += [unquoted, unquoted.replace("\\", "")]
    seen: set[str] = set()
    for piece in pieces:
        for word in (piece.strip(), filled(piece.strip(), source)):
            if word and word not in seen:
                seen.add(word)
                yield word


def filled(word: str, source: Mapping[str, str]) -> str:
    """``word`` with ``$NAME``, ``${NAME}``, ``%NAME%``, ``$env:NAME`` and a leading
    ``~`` replaced from ``source``; a variable it lacks is left as written."""

    def value(match: re.Match[str]) -> str:
        name = next(group for group in match.groups() if group)
        found = _variable(source, name)
        return match.group(0) if found is None else found

    word = _POWERSHELL_VARIABLE.sub(value, word)
    word = _CMD_VARIABLE.sub(value, word)
    word = _SHELL_VARIABLE.sub(value, word)
    if word == "~" or word.startswith(("~/", "~\\")):
        word = str(procs.user_home(source)) + word[1:]
    return word


def by_name(word: str, source: Mapping[str, str]) -> str | None:
    """The secret one of ``word``'s folder or file names names, in any case, without a
    drive or an NTFS stream suffix (``.env::$DATA``)."""
    parts = [
        bare
        for part in _SEPARATORS.split(word.casefold())
        if (bare := _DRIVE.sub("", part).split(":", 1)[0])
    ]
    for part in parts:
        if part == ".env" or part.startswith(".env."):
            return SETTINGS
        if part in SIGN_IN_FOLDERS or part in SIGN_IN_FILES:
            return SIGN_INS
        if part == agent_vault.FOLDER_NAME:
            return VAULT
        if _ENGINES_FOLDER.fullmatch(part):
            return ENGINES
    for pair in zip(parts, parts[1:], strict=False):
        if pair == ("openalgo", "engines"):
            return ENGINES
        if pair == ("share", "opencode"):
            return SIGN_INS
    if parts and parts[-1] in database_names(source):
        return DATABASE
    return None


def by_place(
    word: str, folder: str | None, secrets: Protected, source: Mapping[str, str]
) -> str | None:
    """The secret ``word`` leads into from ``folder``, links and short names followed, the
    one their target names, and the secret file it is a hard link to."""
    if not os.path.isabs(word):
        if folder is None:
            return None
        word = os.path.join(folder, word)
    try:
        written, real = os.path.normpath(word), os.path.realpath(word)
    except (OSError, ValueError):
        return None
    if _key(real) != _key(written):
        found = by_name(real, source)
        if found is not None:
            return found
    identity = _identity(real)
    if identity is not None and identity in secrets.files:
        return secrets.files[identity]
    candidates = {_key(written), _key(real)}
    for what, place in secrets.places:
        if any(
            path == place or path.startswith(place.rstrip(os.sep) + os.sep) for path in candidates
        ):
            return what
    return None


@dataclass(frozen=True)
class Protected:
    """OpenAlgo's secrets on this computer, as :func:`by_place` compares a word with them.

    Attributes:
        places: Each secret folder or file, as :func:`_key` writes it, and the links to
            it resolved.
        files: What each secret file, and each file directly in a secret folder, is, by
            its identity on its volume.
    """

    places: list[tuple[str, str]]
    files: dict[tuple[int, int], str]


def protected(source: Mapping[str, str]) -> Protected:
    """OpenAlgo's secrets, with the settings and home folders ``source`` names."""
    home = procs.user_home(source)
    places: list[tuple[str, Path]] = [(DATABASE, PROJECT_ROOT / DATABASE_FOLDER)]
    places += [(SETTINGS, path) for path in PROJECT_ROOT.glob(".env*")]
    for path in database_files(source):
        places.append((DATABASE, path))
        places += [(DATABASE, path.with_name(path.name + side)) for side in SQLITE_SIDE_FILES]
        if path.parent.name.casefold() == DATABASE_FOLDER:
            places.append((DATABASE, path.parent))
    vault = agent_vault.folder_for(agent_db.engine.url)
    places.append((VAULT, vault.parent if vault.parent.name == agent_vault.FOLDER_NAME else vault))
    places.append((ENGINES, procs.scratch_root_path(source)))
    places.append((ENGINES, home / ".local" / "state" / "openalgo" / "engines"))
    places += [(SIGN_INS, home / name) for name in (*SIGN_IN_FOLDERS, *SIGN_IN_FILES)]
    for each in spec.all_specs():
        configured = _variable(source, each.home_env) if each.home_env else None
        if configured and os.path.isabs(configured):
            places.append((SIGN_INS, Path(configured)))
    data = _variable(source, "XDG_DATA_HOME") or str(home / ".local" / "share")
    places.append((SIGN_INS, Path(data) / "opencode"))
    keyed: list[tuple[str, str]] = []
    files: dict[tuple[int, int], str] = {}
    for what, path in places:
        absolute = path if path.is_absolute() else Path.cwd() / path
        for written in {os.path.normpath(absolute), _real(absolute)}:
            keyed.append((what, _key(written)))
        for file in _files_at(absolute):
            identity = _identity(file)
            if identity is not None:
                files.setdefault(identity, what)
    return Protected(places=keyed, files=files)


def _files_at(path: Path) -> list[str]:
    try:
        if path.is_file():
            return [str(path)]
        with os.scandir(path) as entries:
            return [entry.path for entry in entries if entry.is_file()]
    except OSError:
        return []


def _identity(path: str) -> tuple[int, int] | None:
    try:
        found = os.stat(path)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(found.st_mode) or not found.st_ino:
        return None
    return found.st_dev, found.st_ino


def database_files(source: Mapping[str, str]) -> list[Path]:
    """The files OpenAlgo's database settings name in ``source``, and their defaults."""
    files: list[Path] = []
    for name, default in DATABASES.items():
        for value in {_variable(source, name) or default, default}:
            path = _database_file(value)
            if path is not None:
                files.append(path)
    return files


def database_names(source: Mapping[str, str]) -> set[str]:
    """The names of OpenAlgo's database files and of the files SQLite keeps beside them."""
    names = {path.name.casefold() for path in database_files(source)}
    return names | {f"{name}{suffix}" for name in names for suffix in SQLITE_SIDE_FILES}


def _database_file(value: str) -> Path | None:
    if "://" not in value:
        return Path(value) if value.strip() else None
    try:
        url = make_url(value)
    except ArgumentError:
        return None
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return None
    return Path(url.database)


def _variable(source: Mapping[str, str], name: str) -> str | None:
    if name in source:
        return source[name]
    if os.name == "nt":
        wanted = name.casefold()
        return next((value for key, value in source.items() if key.casefold() == wanted), None)
    return None


def _real(path: Path) -> str:
    try:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return os.path.normpath(path)


def _key(path: str) -> str:
    written = os.path.normcase(path)
    return written.casefold() if CASELESS else written
