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

**The API key.** Devices that read charts get every listed module's bytes, and
an indicator that calls ``/api/v1`` usually has the account's API key written
into it. So each file's bytes are searched for the key
(``database.auth_db.get_api_key_for_tradingview``), and a file that holds it is
``contains_api_key``: never listed, never served. The answer is cached by the
file's hash and a fingerprint of the key (the first 16 hex of its SHA-256), so a
regenerated key is searched for again and an unchanged file is not. An account
with no key has nothing to search for; a key that cannot be read lists nothing
(:class:`ModulesUnavailable`), because the reader answers a failed read the same
way as "no key". The key never reaches a log line, an exception message or the
manifest. The search is for the key as written: a key split up or encoded in a
source is not found, which the custom indicators guide says plainly.

**Hashing.** A file is hashed when it is first seen, and again only when its
size, modification time or change time moves: the hash cache is keyed by
``(path, size, mtime_ns, ctime_ns)``, so a listing of unchanged files reads
nothing. Files are read as bytes, at most one byte past the per-file limit, and
closed before the listing goes on.

**Serving.** :func:`read_module` answers a hash with bytes only when the current
listing names it and the file, read once, still hashes to it; a file edited
after the listing is never sent under the old name. :func:`module_reply` turns
that into the ``(status, headers, body)`` the route returns, and never raises
for what a caller sends: a hash that is not 64 lower-case hex is a JSON 404
"not on OpenAlgo", any other miss a JSON 404 "changed on OpenAlgo". It never
calls ``abort()``, so a device's 404 never reaches the app's browser 404
handler and is never counted against the device's address.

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

from database import auth_db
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
CONTAINS_API_KEY = "contains_api_key"

#: What a module is served as, by kind.
CONTENT_TYPES = {
    "indicator": "text/javascript; charset=utf-8",
    "openscript": "text/plain; charset=utf-8",
}

#: The sentences a device shows, in the API's error shape.
CHANGED_MESSAGE = "This indicator changed on OpenAlgo. Open the chart again to fetch it."
NOT_ON_OPENALGO_MESSAGE = "This indicator is not on OpenAlgo."
UNAVAILABLE_MESSAGE = "The chart setup could not be saved or read. Try again in a minute."

_MODULE_CACHE_CONTROL = "private, max-age=31536000, immutable"
_ERROR_HEADERS = {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}

_SHA256 = re.compile(r"[0-9a-f]{64}")

_DAY = 24 * 60 * 60

#: (resolved path, size, mtime_ns, ctime_ns) -> (sha256 hex, bytes read).
_HASH_CACHE = LockedTTLCache(maxsize=512, ttl=_DAY)

#: (file sha256, first 16 hex of the key's sha256) -> True when the file holds the key.
_KEY_CHECK_CACHE = LockedTTLCache(maxsize=512, ttl=_DAY)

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
            ``reason`` one of ``too_large``, ``too_many``, ``outside_folder``
            or ``contains_api_key``.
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


class ModulesUnavailable(RuntimeError):
    """The account's API key could not be read, so no module could be checked.

    Raised rather than listing unchecked bytes. The message never holds the key.
    """


class _AccountKey:
    """The account's API key, read at most once per call and only when a file needs it."""

    __slots__ = ("_loaded", "_username", "_value")

    def __init__(self, username: str) -> None:
        self._username = username
        self._loaded = False
        self._value: tuple[bytes, str] | None = None

    def __repr__(self) -> str:
        return "<account API key>"

    def get(self) -> tuple[bytes, str] | None:
        """``(key bytes, fingerprint)``, or None when the account has no key."""
        if not self._loaded:
            self._value = _read_account_key(self._username)
            self._loaded = True
        return self._value


def _read_account_key(username: str) -> tuple[bytes, str] | None:
    key = auth_db.get_api_key_for_tradingview(username)
    if isinstance(key, str) and key:
        data = key.encode("utf-8")
        return data, hashlib.sha256(data).hexdigest()[:16]
    # The reader returns None both for an account with no key and for a read
    # or a decryption that failed. Only a clear "no key" means nothing to find.
    if auth_db.get_api_key(username) is False:
        return None
    raise ModulesUnavailable(
        "The account's API key could not be read, so the chart modules were not listed."
    )


def _holds_key(data: bytes, key: bytes) -> bool:
    return key in data


def _forget_hash(path: Path) -> None:
    """Drop the cached hash of ``path``, whatever size and times it was cached under.

    Called when bytes read from the file disagree with its cached hash. An edit
    normally moves the file's times and so its cache key; on a filesystem that
    keeps times coarsely it may not, and without this the listing would go on
    naming bytes no read can return until the entry expires.
    """
    target = str(path)
    _HASH_CACHE.invalidate_where(lambda key: key[0] == target)


def _key_check(sha256: str, path: Path, data: bytes | None, account: _AccountKey) -> bool | None:
    """True when the file holds the account's key, False when not, None when unknown.

    ``data`` is the file's bytes when this call has just read them; otherwise
    the file is read again, and an answer is given only for bytes that still
    hash to ``sha256``. Bytes that do not (the file changed while it was being
    listed) give None, which is never cached.
    """
    held = account.get()
    if held is None:
        return False
    key, fingerprint = held

    def load() -> bool | None:
        body = data if data is not None else _read_bytes(path)
        if body is None or len(body) > MAX_FILE_BYTES:
            return None
        if hashlib.sha256(body).hexdigest() != sha256:
            _forget_hash(path)
            return None
        return _holds_key(body, key)

    return _KEY_CHECK_CACHE.get_or_load(
        (sha256, fingerprint), load, should_cache=lambda value: value is not None
    )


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
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode):
                return None
            # Where the open cannot refuse a link (no O_NOFOLLOW), the name must
            # still be the regular file that was opened.
            named = os.lstat(path)
            if stat.S_ISLNK(named.st_mode) or not os.path.samestat(opened, named):
                return None
            return handle.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError:
        logger.exception("Could not read the chart module %s", path.name)
        return None


def _hash_file(path: Path, st: os.stat_result) -> tuple[str, int, bytes | None] | None:
    """``(sha256 hex, bytes read, the bytes)`` for the file ``st`` describes.

    The hash and size are cached; the bytes come back only when this call read
    them, so the key check can use them instead of reading the file again. A
    read whose length is not the measured size means the file changed in
    between: its hash is returned for this listing and not cached under a key
    that describes other bytes.
    """
    read: list[bytes] = []

    def load() -> tuple[str, int] | None:
        data = _read_bytes(path)
        if data is None:
            return None
        read.append(data)
        return hashlib.sha256(data).hexdigest(), len(data)

    key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    value = _HASH_CACHE.get_or_load(
        key, load, should_cache=lambda value: value is not None and value[1] == st.st_size
    )
    if value is None:
        return None
    return value[0], value[1], read[0] if read else None


def _inside(directory: Path, name: str, path: Path) -> bool:
    """True when ``path``'s real path is ``directory``'s own file ``name``."""
    real = os.path.realpath(path)
    return os.path.dirname(real) == str(directory) and os.path.basename(real) == name


def _digest(rows: list[list[str]]) -> str:
    text = json.dumps(sorted(rows), separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _build(account: _AccountKey) -> Manifest:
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
            sha256, size, data = hashed
            if size > MAX_FILE_BYTES:
                skipped.append((kind, name, TOO_LARGE))
                continue
            if total + size > MAX_TOTAL_BYTES:
                skipped.append((kind, name, TOO_MANY))
                continue
            holds_key = _key_check(sha256, path, data, account)
            if holds_key is None:
                logger.info(
                    "Chart module %s changed while it was listed; it is listed next time", name
                )
                continue
            if holds_key:
                skipped.append((kind, name, CONTAINS_API_KEY))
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
        username: The signed-in user the listing is for; their API key is
            what no listed module may hold.

    Returns:
        The manifest, computed from the folders now.

    Raises:
        ValueError: ``username`` is not a non-empty string.
        ModulesUnavailable: The account's API key could not be read.
    """
    return _build(_AccountKey(_require_username(username)))


def _require_username(username: object) -> str:
    # An empty name would read as an account with no key and skip the check.
    if not isinstance(username, str) or not username:
        raise ValueError("A chart module listing needs the signed-in username.")
    return username


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and _SHA256.fullmatch(value) is not None


def read_module(username: str, sha256: str) -> tuple[bytes, str] | None:
    """The bytes of the listed module named by ``sha256``, and their content type.

    Args:
        username: The signed-in user, whose API key no served module may hold.
        sha256: Exactly 64 lower-case hex characters, as the manifest lists it.

    Returns:
        ``(bytes, content type)`` when the current listing names the hash and
        the file, read once, still hashes to it; None for anything else: a
        malformed or unknown hash, a skipped or compiled file, or a file edited
        since it was listed.

    Raises:
        ValueError: ``username`` is not a non-empty string.
        ModulesUnavailable: The account's API key could not be read.
    """
    if not _is_sha256(sha256):
        return None
    account = _AccountKey(_require_username(username))
    listing = _build(account)
    entry = next(
        (e for e in (*listing.indicators, *listing.openscript) if e.sha256 == sha256),
        None,
    )
    if entry is None:
        return None
    path = _folder(entry.kind) / entry.file
    data = _read_bytes(path)
    if data is None or len(data) > MAX_FILE_BYTES:
        return None
    if hashlib.sha256(data).hexdigest() != sha256:
        _forget_hash(path)
        return None
    # The listing checked these bytes already; asking again with them in hand
    # is a cache hit, and holds even if the cache was emptied in between.
    if _key_check(sha256, path, data, account) is not False:
        return None
    return data, CONTENT_TYPES[entry.kind]


def _error_reply(status: int, message: str) -> tuple[int, dict[str, str], bytes]:
    body = json.dumps({"status": "error", "message": message}).encode("utf-8")
    return status, dict(_ERROR_HEADERS), body


def module_reply(username: str, sha256: str) -> tuple[int, dict[str, str], bytes]:
    """The reply to a device asking for a module by its content hash.

    Args:
        username: The signed-in user the device reads charts for.
        sha256: Whatever the caller sent as the hash; anything is accepted.

    Returns:
        ``(status, headers, body)``. 200 with the module's bytes, its content
        type, ``Cache-Control: private, max-age=31536000, immutable``, the ETag
        ``"<sha256>"`` and ``nosniff``; otherwise a JSON body
        ``{"status": "error", "message": ...}``: 404 for a malformed hash ("not
        on OpenAlgo") or one the current listing does not serve ("changed on
        OpenAlgo"), 500 when something inside failed. Never raises.
    """
    if not _is_sha256(sha256):
        return _error_reply(404, NOT_ON_OPENALGO_MESSAGE)
    try:
        found = read_module(username, sha256)
    except Exception:
        logger.exception("Could not serve a chart module to a device")
        return _error_reply(500, UNAVAILABLE_MESSAGE)
    if found is None:
        return _error_reply(404, CHANGED_MESSAGE)
    data, content_type = found
    headers = {
        "Content-Type": content_type,
        "Cache-Control": _MODULE_CACHE_CONTROL,
        "ETag": f'"{sha256}"',
        "X-Content-Type-Options": "nosniff",
    }
    return 200, headers, data


__all__ = [
    "CHANGED_MESSAGE",
    "CONTENT_TYPES",
    "INDICATORS_DIR",
    "INDICATOR_NAME",
    "MAX_FILES_PER_KIND",
    "MAX_FILE_BYTES",
    "MAX_TOTAL_BYTES",
    "NOT_ON_OPENALGO_MESSAGE",
    "OPENSCRIPT_DIR",
    "OPENSCRIPT_NAME",
    "Manifest",
    "ModuleEntry",
    "ModulesUnavailable",
    "UNAVAILABLE_MESSAGE",
    "manifest",
    "module_reply",
    "read_module",
]
