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

**Credentials.** Devices that read charts get every listed module's bytes, and
an indicator that calls ``/api/v1`` usually has the account's API key written
into it; an input or a comment can hold a broker token, a bot token or a
webhook address as easily. So each file's bytes are searched for every
credential the server holds for the account, and a file that holds one is
skipped as ``contains_credential`` with the kind of the credential found first
in it: never listed, never served.

This module reads no credential. The caller passes them as ``(kind, value)``
pairs, read with the chart sync credential reader, which raises rather than
answering a failed read or a value that does not decrypt as "none"; when it
raises, the caller asks for no listing at all. Importing no credential source
here is what keeps a reader that fails open out of reach (a test pins it).
Pairs that are not ``(kind, value)`` text, with a kind of
:data:`CREDENTIAL_KINDS`, are refused with ``ValueError`` rather than guessed
at: a swapped pair would otherwise put a value where the kind goes.

The answer is cached by the file's hash and a fingerprint of the whole set (the
first 16 hex of the SHA-256 of the sorted values joined by NUL), so a
regenerated key or a new broker token is searched for again and an unchanged
file is not. The cache holds the position of the match in the sorted values,
never a value or a kind. An empty set has nothing to search for and lists
every file. A file whose *name* holds a credential is left out of the listing
entirely, not even skipped by name, because its name would carry the value.
No value reaches a log line, an exception message, a ``repr`` or the manifest.
The search is for each value as written: one split up or encoded in a source
is not found, which the custom indicators guide says plainly.

**Hashing.** A file is hashed when it is first seen, and again only when its
size, modification time or change time moves: the hash cache is keyed by
``(path, size, mtime_ns, ctime_ns)``, so a listing of unchanged files reads
nothing. Files are read as bytes, at most one byte past the per-file limit, and
closed before the listing goes on.

**Serving.** :func:`read_module` answers a hash with bytes only when the current
listing names it, the file, read once, still hashes to it, and those bytes,
searched again as they are about to leave, hold none of the credentials; a
file edited after the listing is never sent under the old name, and bytes
holding a credential are never sent whatever the check cache said.
:func:`module_reply` turns that into the ``(status, headers, body)`` the route
returns, and never raises for what a caller sends: a hash that is not 64
lower-case hex, a file the listing leaves out (when its hash is known) and a
credential found while serving are a JSON 404 "not on OpenAlgo"; any other
miss is a JSON 404 "changed on OpenAlgo". It never calls ``abort()``, so a
device's 404 never reaches the app's browser 404 handler and is never counted
against the device's address.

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
from collections.abc import Sequence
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

#: One credential the server holds: ``(kind, value)``.
Credential = tuple[str, str]

#: The kinds of credential, as chart-sync.md "Credentials the server holds"
#: names them and in its order (a test pins both). When one value is passed
#: under several kinds, the first of these names it.
CREDENTIAL_KINDS = (
    "api_key",
    "broker_key",
    "broker_token",
    "telegram",
    "alert_channel",
    "server_secret",
)

# Skip reasons, as the device reads them.
TOO_LARGE = "too_large"
TOO_MANY = "too_many"
OUTSIDE_FOLDER = "outside_folder"
CONTAINS_CREDENTIAL = "contains_credential"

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

#: (file sha256, fingerprint of the credential set) -> the position, in the
#: set's sorted values, of the credential found first in the file, or
#: :data:`_CLEAN`. Never a value, never a kind.
_CHECK_CACHE = LockedTTLCache(maxsize=512, ttl=_DAY)

#: What the check cache holds for a file that holds no credential.
_CLEAN = -1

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
            or ``contains_credential``; the last also carries ``"credential"``,
            the kind of the credential found first in the file.
        digest: The SHA-256 of the sorted ``(kind, file, sha256)`` rows, a
            skipped file contributing ``skipped:<reason>`` (and ``:<kind>``
            for a credential) in place of a hash, so it changes whenever
            :meth:`as_json` would.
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


class _Search:
    """The credentials one call searches for, prepared once. Never shows a value.

    Values are deduplicated and sorted, so the order the pairs come in changes
    neither the fingerprint nor which credential a match names.
    """

    __slots__ = ("_kinds", "fingerprint", "patterns", "texts")

    def __init__(self, texts: tuple[str, ...], kinds: tuple[str, ...]) -> None:
        self.texts = texts
        self._kinds = kinds
        self.patterns = tuple(text.encode("utf-8", "surrogatepass") for text in texts)
        joined = "\0".join(texts).encode("utf-8", "surrogatepass")
        self.fingerprint = hashlib.sha256(joined).hexdigest()[:16]

    def __bool__(self) -> bool:
        return bool(self.texts)

    def __repr__(self) -> str:
        counts = {kind: self._kinds.count(kind) for kind in CREDENTIAL_KINDS if kind in self._kinds}
        return f"<chart module credential search: {counts}>"

    def kind(self, position: int) -> str:
        """The kind of the value at ``position`` in the sorted values."""
        return self._kinds[position]

    def in_name(self, name: str) -> bool:
        """True when the file name ``name`` holds one of the values."""
        return any(text in name for text in self.texts)


_REFUSED_CREDENTIALS = (
    "The credentials to check chart modules for must be (kind, value) pairs of text, "
    "each kind one of the chart sync credential kinds and each value not empty."
)


def _search_for(credentials: object) -> _Search:
    """``credentials`` checked and prepared for searching.

    Raises:
        ValueError: ``credentials`` is not a sequence of ``(kind, value)``
            pairs of text with a known kind and a value that is not empty and
            holds no NUL. The message never holds a value.
    """
    if isinstance(credentials, (str, bytes, bytearray)) or not isinstance(credentials, Sequence):
        raise ValueError(_REFUSED_CREDENTIALS)
    rank = {kind: n for n, kind in enumerate(CREDENTIAL_KINDS)}
    kind_of: dict[str, str] = {}
    for pair in credentials:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise ValueError(_REFUSED_CREDENTIALS)
        kind, value = pair
        # A NUL would make the fingerprint's join ambiguous; no credential holds one.
        if (
            not isinstance(kind, str)
            or kind not in rank
            or not isinstance(value, str)
            or not value
            or "\0" in value
        ):
            raise ValueError(_REFUSED_CREDENTIALS)
        held = kind_of.get(value)
        if held is None or rank[kind] < rank[held]:
            kind_of[value] = kind
    texts = tuple(sorted(kind_of))
    return _Search(texts, tuple(kind_of[text] for text in texts))


def _first_match(data: bytes, patterns: tuple[bytes, ...]) -> int | None:
    """The position in ``patterns`` of the one found earliest in ``data``, or None.

    On a tie (one value a prefix of another) the earlier position wins.
    """
    best = None
    best_at = len(data) + 1
    for position, pattern in enumerate(patterns):
        at = data.find(pattern, 0, best_at + len(pattern))
        if 0 <= at < best_at:
            best, best_at = position, at
    return best


def _forget_hash(path: Path) -> None:
    """Drop the cached hash of ``path``, whatever size and times it was cached under.

    Called when bytes read from the file disagree with its cached hash. An edit
    normally moves the file's times and so its cache key; on a filesystem that
    keeps times coarsely it may not, and without this the listing would go on
    naming bytes no read can return until the entry expires.
    """
    target = str(path)
    _HASH_CACHE.invalidate_where(lambda key: key[0] == target)


def _credential_check(sha256: str, path: Path, data: bytes | None, search: _Search) -> int | None:
    """Which credential the file holds: a position in ``search``, :data:`_CLEAN`, or None.

    ``data`` is the file's bytes when this call has just read them; otherwise
    the file is read again, and an answer is given only for bytes that still
    hash to ``sha256``. Bytes that do not (the file changed while it was being
    listed) give None, which is never cached.
    """
    if not search:
        return _CLEAN

    def load() -> int | None:
        body = data if data is not None else _read_bytes(path)
        if body is None or len(body) > MAX_FILE_BYTES:
            return None
        if hashlib.sha256(body).hexdigest() != sha256:
            _forget_hash(path)
            return None
        found = _first_match(body, search.patterns)
        return _CLEAN if found is None else found

    return _CHECK_CACHE.get_or_load(
        (sha256, search.fingerprint), load, should_cache=lambda value: value is not None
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


def _hash_key(path: Path, st: os.stat_result) -> tuple[str, int, int, int]:
    return (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _hash_file(path: Path, st: os.stat_result) -> tuple[str, int, bytes | None] | None:
    """``(sha256 hex, bytes read, the bytes)`` for the file ``st`` describes.

    The hash and size are cached; the bytes come back only when this call read
    them, so the credential check can use them instead of reading the file again. A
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

    value = _HASH_CACHE.get_or_load(
        _hash_key(path, st),
        load,
        should_cache=lambda value: value is not None and value[1] == st.st_size,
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


def _build(search: _Search) -> tuple[Manifest, frozenset[str]]:
    """The manifest, and the hashes of left-out files whose bytes are known.

    The second part is what lets a download of a file the listing leaves out
    say "not on OpenAlgo" rather than "changed": the hash of a file that holds
    a credential, and of one past the count whose hash is already cached (it
    was listed before something pushed it out). A file is never read only to
    learn that; a file never read (too large, past the count and never
    listed, a link) gives no hash, and a download naming one is "changed".
    """
    listed: dict[str, list[ModuleEntry]] = {"indicator": [], "openscript": []}
    skipped: list[tuple[str, str, str, str | None]] = []
    withheld: set[str] = set()
    total = 0
    unnamed = 0

    for kind, pattern in (("indicator", INDICATOR_NAME), ("openscript", OPENSCRIPT_NAME)):
        directory = _folder(kind)
        for name in _names(directory, pattern):
            # Before anything logs or lists the name: it would carry the value.
            if search and search.in_name(name):
                unnamed += 1
                continue
            path = directory / name
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                logger.exception("Could not read the chart module %s", name)
                continue
            if stat.S_ISLNK(st.st_mode):
                skipped.append((kind, name, OUTSIDE_FOLDER, None))
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if not _inside(directory, name, path):
                skipped.append((kind, name, OUTSIDE_FOLDER, None))
                continue
            if st.st_size > MAX_FILE_BYTES:
                skipped.append((kind, name, TOO_LARGE, None))
                continue
            if len(listed[kind]) >= MAX_FILES_PER_KIND or total + st.st_size > MAX_TOTAL_BYTES:
                skipped.append((kind, name, TOO_MANY, None))
                cached = _HASH_CACHE.get(_hash_key(path, st))
                if cached is not None:
                    withheld.add(cached[0])
                continue

            hashed = _hash_file(path, st)
            if hashed is None:
                continue
            sha256, size, data = hashed
            if size > MAX_FILE_BYTES:
                skipped.append((kind, name, TOO_LARGE, None))
                continue
            if total + size > MAX_TOTAL_BYTES:
                skipped.append((kind, name, TOO_MANY, None))
                withheld.add(sha256)
                continue
            found = _credential_check(sha256, path, data, search)
            if found is None:
                logger.info(
                    "Chart module %s changed while it was listed; it is listed next time", name
                )
                continue
            if found != _CLEAN:
                skipped.append((kind, name, CONTAINS_CREDENTIAL, search.kind(found)))
                withheld.add(sha256)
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

    if unnamed:
        logger.warning(
            "%d chart module file name(s) hold one of the saved keys or tokens, so those "
            "files are not listed for devices. Rename them.",
            unnamed,
        )

    rows = [
        [entry.kind, entry.file, entry.sha256] for entries in listed.values() for entry in entries
    ]
    rows.extend(
        [kind, name, f"skipped:{reason}" + (f":{credential}" if credential else "")]
        for kind, name, reason, credential in skipped
    )
    listing = Manifest(
        indicators=tuple(listed["indicator"]),
        openscript=tuple(listed["openscript"]),
        skipped=tuple(
            {"file": name, "reason": reason, **({"credential": credential} if credential else {})}
            for _, name, reason, credential in skipped
        ),
        digest=_digest(rows),
    )
    return listing, frozenset(withheld)


def manifest(username: str, *, credentials: Sequence[Credential]) -> Manifest:
    """The modules a device reading ``username``'s charts may download.

    Args:
        username: The signed-in user the listing is for.
        credentials: Every credential the server holds for the account, as
            ``(kind, value)`` pairs; no listed module's bytes hold any of them.
            Empty when the account holds none, never a stand-in for "could
            not be read": the caller asks for no listing then.

    Returns:
        The manifest, computed from the folders now.

    Raises:
        ValueError: ``username`` is not a non-empty string, or
            ``credentials`` are not ``(kind, value)`` pairs of text. The
            message never holds a value.
    """
    return _build(_prepare(username, credentials))[0]


def _prepare(username: object, credentials: object) -> _Search:
    if not isinstance(username, str) or not username:
        raise ValueError("A chart module listing needs the signed-in username.")
    return _search_for(credentials)


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and _SHA256.fullmatch(value) is not None


def read_module(
    username: str, sha256: str, *, credentials: Sequence[Credential]
) -> tuple[bytes, str] | None:
    """The bytes of the listed module named by ``sha256``, and their content type.

    Args:
        username: The signed-in user the device reads charts for.
        sha256: Exactly 64 lower-case hex characters, as the manifest lists it.
        credentials: Every credential the server holds for the account, as
            ``(kind, value)`` pairs, as :func:`manifest` takes them.

    Returns:
        ``(bytes, content type)`` when the current listing names the hash, the
        file, read once, still hashes to it, and those bytes hold none of the
        credentials; None for anything else: a malformed or unknown hash, a
        skipped or compiled file, a file edited since it was listed, or bytes
        that hold a credential whatever the check cache said.

    Raises:
        ValueError: ``username`` is not a non-empty string, or
            ``credentials`` are not ``(kind, value)`` pairs of text.
    """
    found = _serve(username, sha256, credentials)
    return None if isinstance(found, str) else found


def _serve(username: object, sha256: object, credentials: object) -> tuple[bytes, str] | str:
    """The module's bytes and content type, or the sentence that says why not."""
    if not _is_sha256(sha256):
        return NOT_ON_OPENALGO_MESSAGE
    search = _prepare(username, credentials)
    listing, withheld = _build(search)
    entry = next(
        (e for e in (*listing.indicators, *listing.openscript) if e.sha256 == sha256),
        None,
    )
    if entry is None:
        return NOT_ON_OPENALGO_MESSAGE if sha256 in withheld else CHANGED_MESSAGE
    path = _folder(entry.kind) / entry.file
    data = _read_bytes(path)
    if data is None or len(data) > MAX_FILE_BYTES:
        return CHANGED_MESSAGE
    if hashlib.sha256(data).hexdigest() != sha256:
        _forget_hash(path)
        return CHANGED_MESSAGE
    # These are the bytes that leave, so they are searched here, whatever the
    # check cache answered for the listing.
    if search and _first_match(data, search.patterns) is not None:
        _CHECK_CACHE.invalidate((sha256, search.fingerprint))
        logger.warning(
            "The chart module %s holds one of the saved keys or tokens, so it was not sent "
            "to a device.",
            entry.file,
        )
        return NOT_ON_OPENALGO_MESSAGE
    return data, CONTENT_TYPES[entry.kind]


def _error_reply(status: int, message: str) -> tuple[int, dict[str, str], bytes]:
    body = json.dumps({"status": "error", "message": message}).encode("utf-8")
    return status, dict(_ERROR_HEADERS), body


def module_reply(
    username: str, sha256: str, *, credentials: Sequence[Credential]
) -> tuple[int, dict[str, str], bytes]:
    """The reply to a device asking for a module by its content hash.

    Args:
        username: The signed-in user the device reads charts for.
        sha256: Whatever the caller sent as the hash; anything is accepted.
        credentials: Every credential the server holds for the account, as
            ``(kind, value)`` pairs, as :func:`manifest` takes them.

    Returns:
        ``(status, headers, body)``. 200 with the module's bytes, its content
        type, ``Cache-Control: private, max-age=31536000, immutable``, the ETag
        ``"<sha256>"`` and ``nosniff``; otherwise a JSON body
        ``{"status": "error", "message": ...}`` with ``no-store``: 404 "not on
        OpenAlgo" for a malformed hash, a file the listing leaves out, or
        bytes found to hold a credential as they were about to be sent; 404
        "changed on OpenAlgo" for a hash the listing does not name or a file
        edited since; 500 when something inside failed. Never raises.
    """
    if not _is_sha256(sha256):
        return _error_reply(404, NOT_ON_OPENALGO_MESSAGE)
    try:
        found = _serve(username, sha256, credentials)
    except Exception:
        logger.exception("Could not serve a chart module to a device")
        return _error_reply(500, UNAVAILABLE_MESSAGE)
    if isinstance(found, str):
        return _error_reply(404, found)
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
    "CREDENTIAL_KINDS",
    "Credential",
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
    "UNAVAILABLE_MESSAGE",
    "manifest",
    "module_reply",
    "read_module",
]
