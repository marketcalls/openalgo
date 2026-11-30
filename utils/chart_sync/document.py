"""The checks a chart setup save passes before anything is stored.

The web's /trading saves its setup with ``PUT /chart-sync/api/state``: the
on-screen grid as openalgo-charts' ``WorkspacePayload``, the interval
favourites in the library's timeframe format, the id-to-file map of the custom
indicators it ran, and one drawings document per (context, pane, instrument).
``parse_save_request`` turns that body into a :class:`SaveRequest` whose texts
are ready to store and hash.

What it guarantees, whatever the browser sent:

- **Only the envelope refuses a save.** A body that is not JSON or not an
  object, an unknown mode, an envelope field of the wrong form, non-finite
  numbers or nesting deep enough to exhaust the parser are a 400; over 1 MiB,
  1,000 entries or 250,000 values a 413 ("split further"). Everything inside
  a valid envelope is decided per part: the workspace, the preferences, the
  custom ids and each drawings entry are taken or skipped with a reason
  (``invalid``, ``unsupported_version``, ``too_large``), and the rest of the
  save goes on.
- **Bounded work on the single worker.** The body is parsed once and walked
  once, iteratively, counting every value and the depth of each part (the
  part's own value is level 1, 64 at most).
- **No secrets** (rule version :data:`SCRUB_VERSION`). A member is removed
  when its name, normalised as the library normalises it, is in the library's
  list, contains ``token``, ``secret``, ``password``, ``passwd``,
  ``passphrase``, ``apikey``, ``privatekey``, ``credential`` or ``webhook``, or
  equals ``pin``, ``mpin``, ``totp``, ``otp``, ``jwt`` or ``bearer``. Every
  credential the server holds is searched for in every value (a string or
  number holding one becomes ``""``) and every member name (the member is
  removed), including the context, pane and instrument keys of the drawings
  (the entry is removed). Both are counted; no value is ever logged.
- **No view and no alerts.** ``alerts``, ``drawings``, ``viewport`` and
  ``barSpacing`` are removed from every pane's ``chart``.
- **Text that always stores.** Canonical JSON is sorted, compact and
  ``ensure_ascii=True``, so a lone surrogate (an emoji cut in half in a drawing
  label, valid JSON from a browser) is stored escaped, hashes and round-trips.

The design is ``docs/prd/chart-sync.md``, sections "The server format",
"Limits" and "Secrets never reach the store".
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

FORMAT = "openalgo.chart-setup"
VERSION = 1

#: The openalgo-charts the web is built with (``test/fixtures/chart_sync/versions.json``).
LIBRARY = "2.7.5"

#: The versions this server accepts, pinned to ``versions.json`` by a test and
#: that file to the installed library by the web's test, so a library bump
#: that adds a version fails CI until the server accepts it.
ACCEPTED_VERSIONS: dict[str, tuple[int, ...]] = {
    "envelope": (1,),
    "chart_state": (1, 2),
    "drawings": (2, 3),
    "timeframes": (1,),
}

#: The secrets rule stored rows record (``scrub_version``). A row scrubbed with
#: an older rule is scrubbed again before a device reads it.
SCRUB_VERSION = 2

LIMITS: dict[str, int] = {
    "request": 1_048_576,
    "entries": 1_000,
    "workspace": 524_288,
    "document": 524_288,
    "preferences": 65_536,
    "custom_ids": 512,
    "nodes": 250_000,
    "depth": 64,
    "contexts": 16,
    "panes": 16,
    "instruments": 2_000,
    "stored_drawings": 8_388_608,
}

#: openalgo-charts@2.7.5 src/workspace/json.ts:22-27, verbatim.
PRIVATE_NAMES: frozenset[str] = frozenset(
    {
        "__proto__",
        "prototype",
        "constructor",
        "apikey",
        "secret",
        "clientsecret",
        "apisecret",
        "password",
        "passwordhash",
        "token",
        "accesstoken",
        "refreshtoken",
        "authtoken",
        "authorization",
        "credentials",
        "credential",
        "auth",
        "armed",
        "oneclick",
        "orders",
        "positions",
        "balances",
        "balance",
        "accountbalance",
        "accountid",
        "account",
    }
)

#: A normalised name containing one of these is removed (the server's wider rule).
PRIVATE_CONTAINS: tuple[str, ...] = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "apikey",
    "privatekey",
    "credential",
    "webhook",
)

#: A normalised name equal to one of these is removed.
PRIVATE_EQUALS: frozenset[str] = frozenset({"pin", "mpin", "totp", "otp", "jwt", "bearer"})

# Matched with fullmatch(), so a trailing newline never slips past a "$".
CONTEXT_RE = re.compile(r"^(grid|draft|ws:[0-9a-f]{16})$")
PANE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
INSTRUMENT_RE = re.compile(r"^(?:[A-Za-z0-9\-_.!~*'()%]{1,100}:)?[A-Za-z0-9\-_.!~*'()%]{1,100}$")
INSTRUMENT_MAX = 200
WRITER_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
LIBRARY_RE = re.compile(r"^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,4}$")
STORE_ID_RE = re.compile(r"^[0-9a-f]{16}$")
CUSTOM_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
#: blueprints/custom_indicators.py ``_SAFE_NAME``, pinned equal by a test.
CUSTOM_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.js$")

MODES = ("replace", "first_run", "mirror")

#: Removed from every pane's ``chart``. Drawings are stored as their own
#: documents, alerts never sync, and the view is the web chart's own.
CHART_REMOVED_FIELDS = ("alerts", "drawings", "viewport", "barSpacing")

#: A credential shorter than this is not looked for: it cannot be told from
#: ordinary text, and an empty one would blank every string in the setup.
MIN_SECRET_LENGTH = 8

MALFORMED_MESSAGE = "The chart setup could not be read. Reload the page and try again."
TOO_LARGE_MESSAGE = "This change is too large to save at once. It will be saved in parts."

PartStatus = Literal["present", "too_large", "invalid", "absent"]
Key = tuple[str, str, str]


class ChartSetupError(Exception):
    """A save or read refused, with what a trader is shown.

    Attributes:
        status: The HTTP status the route answers with (400, 409 or 413).
        reason: A short machine word for clients ("malformed",
            "request_too_large", "conflict").
        message: A sentence for a trader: no status code, field name or
            exception class.
    """

    def __init__(self, status: int, reason: str, message: str):
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.message = message


@dataclass(frozen=True)
class Entry:
    """One drawings document of the save, or a delete (``text`` None)."""

    context: str
    pane: str
    instrument: str
    text: str | None
    sha256: str | None
    bytes: int
    empty: bool
    #: First run after a replacement only: when the old store had taken this
    #: browser's copy (naive UTC), or None.
    acked_at: datetime | None = None

    @property
    def key(self) -> Key:
        return (self.context, self.pane, self.instrument)


@dataclass(frozen=True)
class SaveRequest:
    """A save, checked and ready to merge."""

    mode: Literal["replace", "first_run", "mirror"]
    store_id: str | None
    base_revision: int | None
    writer: str
    library: str
    workspace: str | None
    workspace_sha: str | None
    workspace_context: str | None
    workspace_panes: list[dict]
    workspace_status: PartStatus
    preferences: str | None
    preferences_sha: str | None
    preferences_status: PartStatus
    custom_ids: str | None
    custom_ids_sha: str | None
    custom_ids_status: Literal["present", "invalid", "absent"]
    entries: list[Entry]
    skipped: list[dict]
    present: dict[str, dict[str, list[str]]]
    delete_contexts: list[str]
    removed_private: int
    removed_credentials: int


def canonical_json(value) -> str:
    """The one text a value is stored and hashed as.

    Sorted keys, no spaces, ASCII escapes for everything else (so a lone
    surrogate stores), and non-finite numbers refused with ``ValueError``.
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def sha256_hex(text: str) -> str:
    """SHA-256 of a text as 64 lower-case hex characters."""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def workspace_fingerprint(context: str | None, workspace: dict | None) -> str:
    """The change fingerprint of a workspace on screen in a context.

    SHA-256 of ``{"context": context, "workspace": <workspace without
    activePaneId>}``: selecting another pane is not a change, opening the same
    grid in another context is.
    """
    if isinstance(workspace, dict):
        workspace = {name: value for name, value in workspace.items() if name != "activePaneId"}
    return sha256_hex(canonical_json({"context": context, "workspace": workspace}))


def _encode_uri_component(value: str) -> str:
    # encodeURIComponent leaves letters, digits and - _ . ! ~ * ' ( ) alone;
    # quote() always leaves letters, digits and _ . - ~ alone.
    return quote(value, safe="!*'()", encoding="utf-8", errors="strict")


def _trim(value: str) -> str:
    # JavaScript's trim() also removes the byte order mark, str.strip() does not.
    return value.strip().strip("﻿").strip()


def instrument_key(exchange: str, symbol: str) -> str:
    """The library's ``instrumentDrawingsKey``: ``<exchange>:<symbol>``, each URI-encoded.

    Both parts are trimmed; an empty exchange leaves the symbol alone, and an
    empty symbol has no key (``""``). A lone surrogate cannot be encoded, as in
    the browser, and raises ``ValueError``.
    """
    sym = _trim(symbol or "")
    if not sym:
        return ""
    exch = _trim(exchange or "")
    if not exch:
        return _encode_uri_component(sym)
    return f"{_encode_uri_component(exch)}:{_encode_uri_component(sym)}"


def valid_instrument(key: object) -> bool:
    """Whether ``key`` is an instrument key as the library writes them."""
    return (
        isinstance(key, str) and len(key) <= INSTRUMENT_MAX and bool(INSTRUMENT_RE.fullmatch(key))
    )


def _normalised(name: str) -> str:
    return re.sub(r"[^a-z0-9_]", "", name.lower()).replace("_", "")


@functools.lru_cache(maxsize=4096)
def is_private_name(name: str) -> bool:
    """Whether a field name is one that never reaches the store.

    The library's exact list (matched on the name and on its normalised form,
    as the library does), plus the server's wider rule on the normalised name.
    Memoised: a setup repeats the same few hundred names thousands of times.
    """
    if name in PRIVATE_NAMES:
        return True
    normal = _normalised(name)
    if normal in PRIVATE_NAMES or normal in PRIVATE_EQUALS:
        return True
    return any(part in normal for part in PRIVATE_CONTAINS)


def _malformed() -> ChartSetupError:
    return ChartSetupError(400, "malformed", MALFORMED_MESSAGE)


def _too_large() -> ChartSetupError:
    return ChartSetupError(413, "request_too_large", TOO_LARGE_MESSAGE)


def _refuse_constant(name: str):
    raise ValueError(f"non-finite number {name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------

_NUMERIC_RE = re.compile(r"^[0-9.eE+-]+$")


@dataclass(frozen=True)
class _Secrets:
    """The credentials to look for: all of them, and those a number can spell."""

    all: tuple[str, ...]
    numeric: tuple[str, ...]

    def __bool__(self) -> bool:
        return bool(self.all)


def _usable(secrets: Sequence[str]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            secret
            for secret in secrets
            if isinstance(secret, str) and len(secret) >= MIN_SECRET_LENGTH
        )
    )


def _prepared(secrets: tuple[str, ...]) -> _Secrets:
    return _Secrets(secrets, tuple(s for s in secrets if _NUMERIC_RE.fullmatch(s)))


def _secrets_to_scan(source: str, secrets: tuple[str, ...]) -> tuple[str, ...]:
    """The secrets that could be in some string or name of the parsed body.

    A browser writes a letter or a digit in a string or a name as itself, so
    a key made of them that is absent from the JSON source is in no string or
    name, unless the source spells characters as \\u escapes, which then needs
    the full scan. A number is not stored as it was written: ``1.2345678e7``
    and ``12345677.99999999999`` are both stored as ``12345678.0``, so a key a
    number can spell is always looked for, as the outgoing check does.
    Skipping the scan is what keeps the usual save, which holds no key, cheap.
    """
    if "\\u" in source:
        return secrets
    return tuple(
        secret
        for secret in secrets
        if secret in source
        or not secret.isascii()
        or not secret.isalnum()
        or _NUMERIC_RE.fullmatch(secret)
    )


def _holds(value: str, secrets: tuple[str, ...]) -> bool:
    for secret in secrets:
        if secret in value:
            return True
    return False


def _scalar_holds(value, secrets: _Secrets) -> bool:
    kind = type(value)
    if kind is str:
        return _holds(value, secrets.all)
    if secrets.numeric and (kind is int or kind is float):
        # The text canonical JSON stores: for an int and a finite float (no
        # other number is parsed) ``repr`` is what ``json.dumps`` writes.
        return _holds(repr(value), secrets.numeric)
    return False


def _clean_dict(node: dict, secrets: _Secrets) -> tuple[int, int]:
    """Remove private names and names holding a credential; blank held values."""
    removed_private = 0
    removed_credentials = 0
    private = [key for key in node if is_private_name(key)]
    for key in private:
        del node[key]
    removed_private += len(private)
    if secrets:
        held = [key for key in node if _holds(key, secrets.all)]
        for key in held:
            del node[key]
        removed_credentials += len(held)
        for key, value in node.items():
            if _scalar_holds(value, secrets):
                node[key] = ""
                removed_credentials += 1
    return removed_private, removed_credentials


def _clean_list(node: list, secrets: _Secrets) -> int:
    removed = 0
    if secrets:
        for index, value in enumerate(node):
            if _scalar_holds(value, secrets):
                node[index] = ""
                removed += 1
    return removed


def scrub(value, secrets: Sequence[str]) -> tuple[object, int, int]:
    """Apply the secrets rule to one stored part, at any depth, iteratively.

    Used to scrub a stored row again when the rule changes or a reply was
    found to hold a credential. ``value`` is changed in place.

    Args:
        value: A parsed workspace, preferences or drawings document.
        secrets: Every credential the server holds for the account.

    Returns:
        (the scrubbed value, private names removed, credentials removed).
    """
    prepared = _prepared(_usable(secrets))
    if type(value) is not dict and type(value) is not list:
        if _scalar_holds(value, prepared):
            return "", 0, 1
        return value, 0, 0
    removed_private = 0
    removed_credentials = 0
    stack: list = [value]
    while stack:
        node = stack.pop()
        if type(node) is dict:
            private, credentials = _clean_dict(node, prepared)
            removed_private += private
            removed_credentials += credentials
            children = node.values()
        else:
            removed_credentials += _clean_list(node, prepared)
            children = node
        stack.extend(child for child in children if type(child) is dict or type(child) is list)
    return value, removed_private, removed_credentials


def scrub_ids(mapping: dict, secrets: Sequence[str]) -> tuple[dict, int]:
    """Remove every custom id whose id or file holds a credential.

    Ids and files are names of things, so the private-name rule does not
    apply to them; a credential does.

    Returns:
        (the map, ids removed).
    """
    usable = _usable(secrets)
    if not usable:
        return mapping, 0
    held = [
        key
        for key, file in mapping.items()
        if _holds(key, usable) or (type(file) is str and _holds(file, usable))
    ]
    for key in held:
        del mapping[key]
    return mapping, len(held)


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------

# Roles of a node in the save's tree. Content (the workspace, the preferences,
# each drawings document) is cleaned of private names and credentials; the
# custom ids of credentials only; the keys of the drawings envelope (contexts,
# panes, instruments) are names of things, matched against their patterns
# later, but an entry whose key holds a credential is removed here.
_ROOT, _OTHER, _CONTENT, _IDS, _DRAWINGS, _CONTEXT, _PANE = range(7)
_NEXT_ROLE = {_DRAWINGS: _CONTEXT, _CONTEXT: _PANE}


@dataclass
class _WalkResult:
    removed_private: int = 0
    removed_credentials: int = 0
    too_deep: set | None = None


def _walk(root: dict, secrets: _Secrets) -> _WalkResult:
    """Count and clean the tree in one iterative pass.

    Every value counts as a node, the root object being one; a private name
    and its value are removed before they are counted, as the library does.
    Each part's depth is counted from its own value (level 1); a part deeper
    than the limit is recorded and not walked further.

    Raises:
        ChartSetupError: 413 over the node or entry limit.
    """
    max_nodes = LIMITS["nodes"]
    max_depth = LIMITS["depth"]
    max_entries = LIMITS["entries"]
    result = _WalkResult(too_deep=set())
    nodes = 1
    entries = 0
    # (node, depth within its part, role, part)
    stack: list[tuple[dict | list, int, int, object]] = [(root, 0, _ROOT, None)]
    while stack:
        node, depth, role, part = stack.pop()
        if not node:
            continue
        is_dict = type(node) is dict
        if is_dict and role == _CONTENT:
            private, credentials = _clean_dict(node, secrets)
            result.removed_private += private
            result.removed_credentials += credentials
        elif is_dict and role == _IDS:
            if secrets:
                _, removed = scrub_ids(node, secrets.all)
                result.removed_credentials += removed
        elif is_dict and role in (_DRAWINGS, _CONTEXT, _PANE):
            if secrets:
                held = [key for key in node if _holds(key, secrets.all)]
                for key in held:
                    del node[key]
                result.removed_credentials += len(held)
            if role == _PANE:
                entries += len(node)
                if entries > max_entries:
                    raise _too_large()
        elif not is_dict and role == _CONTENT:
            result.removed_credentials += _clean_list(node, secrets)
        if not node:
            continue

        nodes += len(node)
        if nodes > max_nodes:
            raise _too_large()
        if part is not None and depth + 1 > max_depth:
            result.too_deep.add(part)
            continue

        children = node.items() if is_dict else enumerate(node)
        if role == _ROOT:
            for key, value in children:
                if type(value) is not dict and type(value) is not list:
                    continue
                if key in ("workspace", "preferences"):
                    stack.append((value, 1, _CONTENT, key))
                elif key == "custom_ids":
                    stack.append((value, 1, _IDS if type(value) is dict else _OTHER, key))
                elif key == "drawings":
                    stack.append((value, 0, _DRAWINGS if type(value) is dict else _OTHER, None))
                else:
                    stack.append((value, 0, _OTHER, None))
        elif role in (_DRAWINGS, _CONTEXT) and is_dict:
            # The keys walked so far ride along: (context,), then (context, pane).
            next_role = _NEXT_ROLE[role]
            above = () if role == _DRAWINGS else part
            for key, value in children:
                if type(value) is dict:
                    stack.append((value, 0, next_role, (*above, key)))
                elif type(value) is list:
                    stack.append((value, 0, _OTHER, None))
        elif role == _PANE and is_dict:
            for key, value in children:
                if type(value) is dict or type(value) is list:
                    stack.append((value, 1, _CONTENT, ("entry", *part, key)))
        else:
            child_role = _CONTENT if role in (_CONTENT, _IDS) else _OTHER
            child_depth = depth + 1 if part is not None else 0
            for _, value in children:
                if type(value) is dict or type(value) is list:
                    stack.append((value, child_depth, child_role, part))
    return result


# ---------------------------------------------------------------------------
# The parts
# ---------------------------------------------------------------------------


def _pattern(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _pane_instrument(pane: dict) -> str | None:
    symbol = pane.get("symbol")
    exchange = pane.get("exchange")
    if not isinstance(symbol, str):
        return None
    try:
        key = instrument_key(exchange if isinstance(exchange, str) else "", symbol)
    except ValueError:
        return None
    return key or None


def pane_instruments(workspace: dict) -> list[dict]:
    """``[{"id", "instrument"}]`` of a workspace's panes, as the head stores them.

    So a read can choose each pane's drawings without parsing the workspace.
    A pane without a symbol has no current instrument (None).
    """
    panes = workspace.get("panes") if isinstance(workspace, dict) else None
    return [
        {"id": pane.get("id"), "instrument": _pane_instrument(pane)}
        for pane in panes or ()
        if isinstance(pane, dict)
    ]


def _read_workspace(body: dict, context: str | None, too_deep: set) -> dict:
    """The workspace's text and fingerprint, or why it was skipped."""
    result = {
        "workspace": None,
        "workspace_sha": None,
        "workspace_panes": [],
        "workspace_status": "absent",
    }
    workspace = body.get("workspace")
    if workspace is None:
        return result
    result["workspace_status"] = "invalid"
    if type(workspace) is not dict or "workspace" in too_deep or context is None:
        return result
    panes = workspace.get("panes")
    if type(panes) is not list or not 1 <= len(panes) <= LIMITS["panes"]:
        return result
    ids: set[str] = set()
    for pane in panes:
        if type(pane) is not dict:
            return result
        pane_id = pane.get("id")
        if not _pattern(pane_id, PANE_RE) or pane_id in ids:
            return result
        ids.add(pane_id)
    if workspace.get("activePaneId") not in ids:
        return result
    if type(workspace.get("layout")) is not dict or type(workspace.get("sync")) is not dict:
        return result
    for pane in panes:
        chart = pane.get("chart")
        if type(chart) is dict:
            for name in CHART_REMOVED_FIELDS:
                chart.pop(name, None)

    text = canonical_json(workspace)
    if len(text) > LIMITS["workspace"]:
        result["workspace_status"] = "too_large"
        return result
    result.update(
        workspace=text,
        workspace_sha=workspace_fingerprint(context, workspace),
        workspace_panes=pane_instruments(workspace),
        workspace_status="present",
    )
    return result


def _read_preferences(body: dict, too_deep: set) -> tuple[str | None, str | None, str]:
    preferences = body.get("preferences")
    if preferences is None:
        return None, None, "absent"
    if type(preferences) is not dict or set(preferences) - {"timeframes"}:
        return None, None, "invalid"
    if "preferences" in too_deep:
        return None, None, "invalid"
    timeframes = preferences.get("timeframes")
    if timeframes is not None:
        version = timeframes.get("version") if type(timeframes) is dict else None
        if (
            type(version) is not int
            or version not in ACCEPTED_VERSIONS["timeframes"]
            or type(timeframes.get("favorites")) is not list
            or type(timeframes.get("custom")) is not list
        ):
            return None, None, "invalid"
    text = canonical_json(preferences)
    if len(text) > LIMITS["preferences"]:
        return None, None, "too_large"
    return text, sha256_hex(text), "present"


def _read_custom_ids(body: dict) -> tuple[str | None, str | None, str]:
    ids = body.get("custom_ids")
    if ids is None:
        return None, None, "absent"
    if type(ids) is not dict or len(ids) > LIMITS["custom_ids"]:
        return None, None, "invalid"
    for key, file in ids.items():
        if not _pattern(key, CUSTOM_ID_RE) or not _pattern(file, CUSTOM_FILE_RE):
            return None, None, "invalid"
    text = canonical_json(ids)
    return text, sha256_hex(text), "present"


def _object_of_objects(value, levels: int) -> bool:
    """Whether ``value`` is an object whose values are objects, ``levels`` deep."""
    if type(value) is not dict:
        return False
    if levels == 1:
        return True
    return all(_object_of_objects(child, levels - 1) for child in value.values())


def _parse_time(value) -> datetime | None:
    """An ISO 8601 time with an offset as naive UTC, or None."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _read_acked_at(body: dict, mode: str) -> dict[Key, datetime | None]:
    acked = body.get("acked_at")
    if acked is None:
        return {}
    if mode != "first_run" or not _object_of_objects(acked, 3):
        raise _malformed()
    return {
        (context, pane, instrument): _parse_time(value)
        for context, panes in acked.items()
        for pane, instruments in panes.items()
        for instrument, value in instruments.items()
    }


def _read_drawings(
    body: dict, acked: dict[Key, datetime | None], too_deep: set
) -> tuple[list[Entry], list[dict]]:
    drawings = body.get("drawings")
    if drawings is None:
        return [], []
    if not _object_of_objects(drawings, 3):
        raise _malformed()
    entries: list[Entry] = []
    skipped: list[dict] = []
    contexts: list[str] = []
    for context, panes in drawings.items():
        context_ok = _pattern(context, CONTEXT_RE)
        if context_ok and context not in contexts:
            if len(contexts) >= LIMITS["contexts"]:
                context_ok = False
            else:
                contexts.append(context)
        for pane_index, (pane, instruments) in enumerate(panes.items()):
            pane_ok = context_ok and _pattern(pane, PANE_RE) and pane_index < LIMITS["panes"]
            for instrument, doc in instruments.items():
                key = (context, pane, instrument)

                def skip(reason: str, key=key) -> None:
                    skipped.append(
                        {"context": key[0], "pane": key[1], "instrument": key[2], "reason": reason}
                    )

                if not pane_ok or not valid_instrument(instrument):
                    skip("invalid")
                    continue
                if doc is None:
                    entries.append(Entry(context, pane, instrument, None, None, 0, False))
                    continue
                if type(doc) is not dict or ("entry", *key) in too_deep:
                    skip("invalid")
                    continue
                version = doc.get("version")
                if type(version) is not int:
                    skip("invalid")
                    continue
                if version not in ACCEPTED_VERSIONS["drawings"]:
                    skip("unsupported_version")
                    continue
                if type(doc.get("drawings")) is not list:
                    skip("invalid")
                    continue
                text = canonical_json(doc)
                if len(text) > LIMITS["document"]:
                    skip("too_large")
                    continue
                entries.append(
                    Entry(
                        context,
                        pane,
                        instrument,
                        text,
                        sha256_hex(text),
                        len(text),
                        len(doc["drawings"]) == 0,
                        acked.get(key),
                    )
                )
    return entries, skipped


def _read_present(body: dict, mode: str) -> dict[str, dict[str, list[str]]]:
    present = body.get("present")
    if present is None:
        return {}
    if mode != "mirror" or not _object_of_objects(present, 2):
        raise _malformed()
    result: dict[str, dict[str, list[str]]] = {}
    for context, panes in present.items():
        for pane, instruments in panes.items():
            if type(instruments) is not list:
                raise _malformed()
            if not _pattern(context, CONTEXT_RE) or not _pattern(pane, PANE_RE):
                # Names no stored entry can have: nothing to delete there.
                continue
            listed = [key for key in instruments if valid_instrument(key)]
            result.setdefault(context, {})[pane] = list(dict.fromkeys(listed))
    return result


def _read_delete_contexts(body: dict) -> list[str]:
    contexts = body.get("delete_contexts")
    if contexts is None:
        return []
    if type(contexts) is not list:
        raise _malformed()
    for context in contexts:
        if not _pattern(context, CONTEXT_RE):
            raise _malformed()
    return list(dict.fromkeys(contexts))


def parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest:
    """Read and check one save's body.

    Args:
        raw: The request body as received, at most 1 MiB.
        secrets: Every credential the server holds for the account
            (``Credentials.values()``). Each value or name holding one is
            removed and counted.

    Returns:
        The save, with canonical texts and their SHA-256 fingerprints, and
        what was skipped with its reason.

    Raises:
        ChartSetupError: 413 ``request_too_large`` over 1 MiB (before parsing),
            1,000 entries or 250,000 values; 400 ``malformed`` for an envelope
            that is not a save.
    """
    if len(raw) > LIMITS["request"]:
        raise _too_large()
    try:
        source = raw.decode("utf-8")
        body = json.loads(source, parse_constant=_refuse_constant, parse_float=_finite_float)
    except (RecursionError, ValueError):
        raise _malformed() from None
    if type(body) is not dict:
        raise _malformed()

    usable = _usable(secrets)
    walked = _walk(body, _prepared(_secrets_to_scan(source, usable)))
    removed_credentials = walked.removed_credentials

    mode = body.get("mode")
    if mode not in MODES:
        raise _malformed()
    store_id = body.get("store_id")
    if store_id is not None and not _pattern(store_id, STORE_ID_RE):
        raise _malformed()
    base_revision = body.get("base_revision")
    if base_revision is not None and (type(base_revision) is not int or base_revision < 0):
        raise _malformed()
    writer = body.get("writer")
    library = body.get("library")
    if not _pattern(writer, WRITER_RE) or not _pattern(library, LIBRARY_RE):
        raise _malformed()
    context = body.get("workspace_context")
    if context is not None and not _pattern(context, CONTEXT_RE):
        raise _malformed()
    if context is not None and _holds(context, usable):
        removed_credentials += 1
        context = None

    acked = _read_acked_at(body, mode)
    entries, skipped = _read_drawings(body, acked, walked.too_deep)
    present = _read_present(body, mode)
    delete_contexts = _read_delete_contexts(body)
    workspace = _read_workspace(body, context, walked.too_deep)
    preferences, preferences_sha, preferences_status = _read_preferences(body, walked.too_deep)
    custom_ids, custom_ids_sha, custom_ids_status = _read_custom_ids(body)

    return SaveRequest(
        mode=mode,
        store_id=store_id,
        base_revision=base_revision,
        writer=writer,
        library=library,
        workspace=workspace["workspace"],
        workspace_sha=workspace["workspace_sha"],
        workspace_context=context,
        workspace_panes=workspace["workspace_panes"],
        workspace_status=workspace["workspace_status"],
        preferences=preferences,
        preferences_sha=preferences_sha,
        preferences_status=preferences_status,
        custom_ids=custom_ids,
        custom_ids_sha=custom_ids_sha,
        custom_ids_status=custom_ids_status,
        entries=entries,
        skipped=skipped,
        present=present,
        delete_contexts=delete_contexts,
        removed_private=walked.removed_private,
        removed_credentials=removed_credentials,
    )
