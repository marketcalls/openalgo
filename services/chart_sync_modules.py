"""The trader's chart modules, listed by content hash for devices that read charts.

A device that reads the trader's chart setup also needs the code behind it: the
custom JavaScript indicators in ``strategies/indicators/*.js`` and the
OpenScript sources in ``strategies/openscript/*.oscript``. It downloads each by
the SHA-256 of its bytes, so a version is fetched once and the device can prove
it got the bytes listed. This module computes that listing (the manifest) from
the files on disk; nothing about a module is stored.

**Name rules.** The two patterns below are copies of the web routes' own
(``blueprints/custom_indicators._SAFE_NAME`` and
``services/openscript_store.SAFE_NAME``), pinned equal by a test, because a
service must not import a blueprint. A compiled program
(``<name>.oscript.program.json``) never matches, so it is never listed: a device
compiles from source as the web does.

**Links.** The web routes follow a link that stays inside its folder; this
listing follows none. A symbolic link, or a name whose real path is not that
folder's own file, is listed in ``skipped`` as ``outside_folder``.

**Limits.** 64 files per kind, 256 KiB per file (OpenScript's own source limit),
4 MiB in all, taken in name order, indicators first. A file past the per-file
limit is ``too_large``; one past the count or past the total is ``too_many``.
A skipped file never uses up the allowance of the files after it.

**Hashing.** A file is hashed when it is first seen, and again only when its
size, modification time or change time moves: the hash cache is keyed by
``(path, size, mtime_ns, ctime_ns)``, so a listing of unchanged files reads
nothing. Files are read as bytes, at most one byte past the per-file limit, and
closed before the listing goes on.

**Runtime.** No ``asyncio``, no threads, no executors; local reads of at most
256 KiB each. The caches are ``LockedTTLCache``\\ s, so the module is correct
under eventlet, gthread and the development server alike.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

#: The custom indicators folder, relative to the app's working directory, as
#: ``blueprints/custom_indicators.INDICATORS_DIR``.
INDICATORS_DIR = Path("strategies") / "indicators"

#: The OpenScript folder, relative to the app's working directory, as
#: ``services/openscript_store.SCRIPTS_DIR``.
OPENSCRIPT_DIR = Path("strategies") / "openscript"

#: ``blueprints/custom_indicators._SAFE_NAME``, copied; a test pins them equal.
INDICATOR_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.js$")

#: ``services/openscript_store.SAFE_NAME``, copied; a test pins them equal.
OPENSCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.oscript$")

#: The prefix the chart registers an OpenScript study under
#: (``frontend/src/lib/trading/openscriptFiles.ts:idForScript``).
OPENSCRIPT_ID_PREFIX = "openscript:"

MAX_FILES_PER_KIND = 64
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024

Kind = Literal["indicator", "openscript"]

# Skip reasons, as the device reads them.
TOO_LARGE = "too_large"
TOO_MANY = "too_many"
OUTSIDE_FOLDER = "outside_folder"

_DAY = 24 * 60 * 60

#: (resolved path, size, mtime_ns, ctime_ns) -> (sha256 hex, bytes read).
_HASH_CACHE = LockedTTLCache(maxsize=512, ttl=_DAY)

# Open without following a link, and without waiting on a FIFO a name may have
# been swapped for since it was measured. Both are zero where the platform has
# no such flag; the lstat before every read covers Windows.
_OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


@dataclass(frozen=True)
class ModuleEntry:
    """One listed module.

    Attributes:
        kind: ``"indicator"`` or ``"openscript"``.
        file: The file name inside its folder.
        sha256: The SHA-256 of its bytes, 64 lower-case hex characters.
        bytes: Its size in bytes.
        id: The indicator id the chart registers an OpenScript study under,
            ``openscript:<stem>``; None for a JavaScript indicator, whose ids
            are whatever its code registers.
    """

    kind: Kind
    file: str
    sha256: str
    bytes: int
    id: str | None


@dataclass(frozen=True)
class Manifest:
    """What a device may download, computed from the folders on each call.

    Attributes:
        indicators: Listed JavaScript indicators, by name.
        openscript: Listed OpenScript sources, by name.
        skipped: ``{"file", "reason"}`` for each module left out, with
            ``reason`` one of ``too_large``, ``too_many`` or ``outside_folder``.
        digest: The SHA-256 of the sorted ``(kind, file, sha256)`` rows, a
            skipped file contributing ``skipped:<reason>`` in place of a hash,
            so it changes whenever :meth:`as_json` would.
    """

    indicators: tuple[ModuleEntry, ...]
    openscript: tuple[ModuleEntry, ...]
    skipped: tuple[dict, ...]
    digest: str

    def as_json(self) -> dict:
        """The manifest as the chart sync document carries it."""
        return {
            "indicators": [
                {"file": entry.file, "sha256": entry.sha256, "bytes": entry.bytes}
                for entry in self.indicators
            ],
            "openscript": [
                {"file": entry.file, "id": entry.id, "sha256": entry.sha256, "bytes": entry.bytes}
                for entry in self.openscript
            ],
            "skipped": [dict(item) for item in self.skipped],
        }


def _folder(kind: Kind) -> Path:
    """The kind's folder, resolved against the working directory at call time."""
    return (INDICATORS_DIR if kind == "indicator" else OPENSCRIPT_DIR).resolve()


def _names(directory: Path, pattern: re.Pattern) -> list[str]:
    """The names in ``directory`` its pattern accepts, sorted."""
    try:
        with os.scandir(directory) as entries:
            names = [entry.name for entry in entries if pattern.fullmatch(entry.name)]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        logger.exception("Could not list the chart modules in %s", directory.name)
        return []
    return sorted(names)


def _open_no_follow(path: str, flags: int) -> int:
    return os.open(path, flags | _OPEN_FLAGS)


def _read_bytes(path: Path) -> bytes | None:
    """At most one byte past the per-file limit, from a regular file.

    Returns None when the file vanished, became a link or something other than
    a regular file, or could not be read. The handle is closed on every path.
    """
    try:
        with open(path, "rb", opener=_open_no_follow) as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            return handle.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError:
        logger.exception("Could not read the chart module %s", path.name)
        return None


def _hash_file(path: Path, st: os.stat_result) -> tuple[str, int] | None:
    """``(sha256 hex, bytes read)`` for the file ``st`` describes, cached.

    A read whose length is not the measured size means the file changed in
    between; its hash is returned for this listing and not cached under a key
    that describes other bytes.
    """

    def load() -> tuple[str, int] | None:
        data = _read_bytes(path)
        if data is None:
            return None
        return hashlib.sha256(data).hexdigest(), len(data)

    key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    return _HASH_CACHE.get_or_load(
        key, load, should_cache=lambda value: value is not None and value[1] == st.st_size
    )


def _inside(directory: Path, name: str, path: Path) -> bool:
    """True when ``path``'s real path is ``directory``'s own file ``name``."""
    real = os.path.realpath(path)
    return os.path.dirname(real) == str(directory) and os.path.basename(real) == name


def _digest(rows: list[list[str]]) -> str:
    text = json.dumps(sorted(rows), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _build() -> Manifest:
    listed: dict[str, list[ModuleEntry]] = {"indicator": [], "openscript": []}
    skipped: list[tuple[str, str, str]] = []
    total = 0

    for kind, pattern in (("indicator", INDICATOR_NAME), ("openscript", OPENSCRIPT_NAME)):
        directory = _folder(kind)
        for name in _names(directory, pattern):
            path = directory / name
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                logger.exception("Could not read the chart module %s", name)
                continue
            if stat.S_ISLNK(st.st_mode):
                skipped.append((kind, name, OUTSIDE_FOLDER))
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if not _inside(directory, name, path):
                skipped.append((kind, name, OUTSIDE_FOLDER))
                continue
            if st.st_size > MAX_FILE_BYTES:
                skipped.append((kind, name, TOO_LARGE))
                continue
            if len(listed[kind]) >= MAX_FILES_PER_KIND or total + st.st_size > MAX_TOTAL_BYTES:
                skipped.append((kind, name, TOO_MANY))
                continue

            hashed = _hash_file(path, st)
            if hashed is None:
                continue
            sha256, size = hashed
            if size > MAX_FILE_BYTES:
                skipped.append((kind, name, TOO_LARGE))
                continue
            if total + size > MAX_TOTAL_BYTES:
                skipped.append((kind, name, TOO_MANY))
                continue

            ident = (
                OPENSCRIPT_ID_PREFIX + name.removesuffix(".oscript")
                if kind == "openscript"
                else None
            )
            listed[kind].append(
                ModuleEntry(kind=kind, file=name, sha256=sha256, bytes=size, id=ident)
            )
            total += size

    rows = [
        [entry.kind, entry.file, entry.sha256] for entries in listed.values() for entry in entries
    ]
    rows.extend([kind, name, f"skipped:{reason}"] for kind, name, reason in skipped)
    return Manifest(
        indicators=tuple(listed["indicator"]),
        openscript=tuple(listed["openscript"]),
        skipped=tuple({"file": name, "reason": reason} for _, name, reason in skipped),
        digest=_digest(rows),
    )


def manifest(username: str) -> Manifest:
    """The modules a device reading ``username``'s charts may download.

    Args:
        username: The signed-in user the listing is for.

    Returns:
        The manifest, computed from the folders now.
    """
    return _build()


__all__ = [
    "INDICATORS_DIR",
    "INDICATOR_NAME",
    "MAX_FILES_PER_KIND",
    "MAX_FILE_BYTES",
    "MAX_TOTAL_BYTES",
    "OPENSCRIPT_DIR",
    "OPENSCRIPT_NAME",
    "Manifest",
    "ModuleEntry",
    "manifest",
]
