"""The checks a chart setup save passes before anything is stored.

The web's /trading saves its setup with ``PUT /chart-sync/api/state``: the
on-screen grid as openalgo-charts' ``WorkspacePayload``, the interval
favourites in the library's timeframe format, and one drawings document per
(context, pane, instrument). ``parse_save_request`` turns that body into a
:class:`SaveRequest` whose texts are ready to store and hash, or refuses it
with a :class:`ChartSetupError` carrying a sentence a trader can read.

What it guarantees, whatever the browser sent:

- **Bounded work on the single worker.** A body over 1 MiB is refused before
  it is parsed; the tree is walked once, iteratively, counting every value
  (250,000 at most) and its depth (64 at most, the root object being level 1),
  so nesting deep enough to exhaust the interpreter is a 400, never a 500.
- **Finite JSON numbers only.** Python's ``json`` reads ``NaN``, ``Infinity``
  and an overflowing ``1e400`` unless told otherwise; all are refused.
- **No secrets.** Private field names are removed at any depth of the
  workspace, the preferences and every drawings document, compared as the
  library compares them (lower case, everything outside ``[a-z0-9_]`` dropped,
  then underscores dropped) with the library's own list. Any string holding the
  account's API key becomes ``""``. Mapping keys of the envelope (contexts,
  panes, instrument keys) are names of things, not settings, and are matched
  against their patterns instead.
- **No view and no alerts.** ``alerts``, ``drawings``, ``viewport`` and
  ``barSpacing`` are removed from every pane's ``chart``: drawings travel as
  their own documents, alerts never sync, and the phone opens on its own view.
- **Text that always stores.** Canonical JSON is sorted, compact and
  ``ensure_ascii=True``, so a lone surrogate (an emoji cut in half in a drawing
  label, valid JSON from a browser) is stored escaped, hashes and round-trips.
- **Oversize parts are skipped, not refused.** A workspace over 512 KiB is
  dropped and reported (``workspace_too_large``); a drawings document over
  512 KiB is listed in ``skipped``; the rest of the save goes on.

The design is ``docs/prd/chart-sync.md``, sections "The server format" and
"Limits".
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

FORMAT = "openalgo.chart-setup"
VERSION = 1

LIMITS: dict[str, int] = {
    "request": 1_048_576,
    "workspace": 524_288,
    "document": 524_288,
    "preferences": 65_536,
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

# Matched with fullmatch(), so a trailing newline never slips past a "$".
CONTEXT_RE = re.compile(r"^(grid|draft|ws:[0-9a-f]{16})$")
PANE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
INSTRUMENT_RE = re.compile(r"^(?:[A-Za-z0-9\-_.!~*'()%]{1,100}:)?[A-Za-z0-9\-_.!~*'()%]{1,100}$")
INSTRUMENT_MAX = 200
WRITER_RE = re.compile(r"^[A-Za-z0-9_-]{8,32}$")
LIBRARY_RE = re.compile(r"^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,4}$")
STORE_ID_RE = re.compile(r"^[0-9a-f]{16}$")

MODES = ("replace", "first_run", "mirror")

#: Removed from every pane's ``chart``. Drawings are stored as their own
#: documents, alerts never sync, and the view is the web chart's own.
CHART_REMOVED_FIELDS = ("alerts", "drawings", "viewport", "barSpacing")

#: A secret shorter than this is not looked for: an empty or one-character
#: "key" would blank every string in the setup.
MIN_SECRET_LENGTH = 8

MALFORMED_MESSAGE = "The chart setup could not be read. Reload the page and try again."
TOO_LARGE_MESSAGE = "This change is too large to save at once. It will be saved in parts."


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

    @property
    def key(self) -> tuple[str, str, str]:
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
    workspace_too_large: bool
    preferences: str | None
    preferences_sha: str | None
    entries: list[Entry]
    skipped: list[dict]
    present: dict[str, dict[str, list[str]]]
    delete_contexts: list[str]
    removed_private: int
    removed_api_key: int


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
    """Whether a field name is one the library never lets into a workspace.

    Memoised: a setup repeats the same few hundred names thousands of times.
    """
    return name in PRIVATE_NAMES or _normalised(name) in PRIVATE_NAMES


def _malformed() -> ChartSetupError:
    return ChartSetupError(400, "malformed", MALFORMED_MESSAGE)


def _refuse_constant(name: str):
    raise ValueError(f"non-finite number {name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


# Roles of a node in the save's tree: only content is cleaned of private names
# and secrets; the envelope's own keys are checked against their patterns.
_ROOT, _OTHER, _CONTENT, _DRAWINGS, _CONTEXT, _PANE = range(6)
_NEXT_ROLE = {_DRAWINGS: _CONTEXT, _CONTEXT: _PANE, _PANE: _CONTENT}
_ROOT_ROLES = {"workspace": _CONTENT, "preferences": _CONTENT, "drawings": _DRAWINGS}


def _secrets_to_scan(source: str, secrets: tuple[str, ...]) -> tuple[str, ...]:
    """The secrets that could be in some string of the parsed body.

    A browser writes a letter or a digit as itself, so a key made of them that
    is absent from the JSON source is in no string, unless the source spells
    characters as \\u escapes, which then needs the full scan. Skipping the
    scan is what keeps the usual save, which holds no key, cheap.
    """
    if "\\u" in source:
        return secrets
    return tuple(
        secret
        for secret in secrets
        if secret in source or not secret.isascii() or not secret.isalnum()
    )


def _walk(root: dict, secrets: tuple[str, ...]) -> tuple[int, int]:
    """Count and clean the tree in one iterative pass.

    Every value counts as a node, the root object being one at level 1; a
    private name and its value are removed before they are counted, as the
    library does.

    Returns:
        (private names removed, strings or names holding a secret removed).

    Raises:
        ChartSetupError: More values than the node limit, or a value deeper
            than the depth limit.
    """
    max_nodes = LIMITS["nodes"]
    max_depth = LIMITS["depth"]
    removed_private = 0
    removed_secret = 0
    nodes = 1
    stack: list[tuple[dict | list, int, int]] = [(root, 1, _ROOT)]
    while stack:
        node, depth, role = stack.pop()
        if not node:
            continue
        child_depth = depth + 1
        content = role == _CONTENT
        if type(node) is dict:
            if content:
                private = [key for key in node if is_private_name(key)]
                for key in private:
                    del node[key]
                removed_private += len(private)
                if secrets:
                    held = [key for key in node if _holds(key, secrets)]
                    for key in held:
                        del node[key]
                    removed_secret += len(held)
                if not node:
                    continue
            if child_depth > max_depth:
                raise _malformed()
            nodes += len(node)
            if nodes > max_nodes:
                raise _malformed()
            if role == _ROOT:
                for key, value in node.items():
                    if type(value) is dict or type(value) is list:
                        stack.append((value, child_depth, _ROOT_ROLES.get(key, _OTHER)))
                continue
            child_role = _NEXT_ROLE.get(role, role)
            for key, value in node.items():
                kind = type(value)
                if kind is dict or kind is list:
                    stack.append((value, child_depth, child_role))
                elif content and secrets and kind is str and _holds(value, secrets):
                    node[key] = ""
                    removed_secret += 1
        else:
            if child_depth > max_depth:
                raise _malformed()
            nodes += len(node)
            if nodes > max_nodes:
                raise _malformed()
            for index, value in enumerate(node):
                kind = type(value)
                if kind is dict or kind is list:
                    stack.append((value, child_depth, role))
                elif content and secrets and kind is str and _holds(value, secrets):
                    node[index] = ""
                    removed_secret += 1
    return removed_private, removed_secret


def _holds(value: str, secrets: tuple[str, ...]) -> bool:
    for secret in secrets:
        if secret in value:
            return True
    return False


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


def _read_workspace(body: dict) -> dict:
    """The workspace's texts and fingerprint, or what was skipped."""
    workspace = body.get("workspace")
    context = body.get("workspace_context")
    if context is not None and not _pattern(context, CONTEXT_RE):
        raise _malformed()
    result = {
        "workspace": None,
        "workspace_sha": None,
        "workspace_context": context,
        "workspace_panes": [],
        "workspace_too_large": False,
    }
    if workspace is None:
        return result
    if type(workspace) is not dict or context is None:
        raise _malformed()
    panes = workspace.get("panes")
    if type(panes) is not list or not 1 <= len(panes) <= LIMITS["panes"]:
        raise _malformed()
    ids: set[str] = set()
    for pane in panes:
        if type(pane) is not dict:
            raise _malformed()
        pane_id = pane.get("id")
        if not _pattern(pane_id, PANE_RE) or pane_id in ids:
            raise _malformed()
        ids.add(pane_id)
        chart = pane.get("chart")
        if type(chart) is dict:
            for name in CHART_REMOVED_FIELDS:
                chart.pop(name, None)
    if workspace.get("activePaneId") not in ids:
        raise _malformed()
    if type(workspace.get("layout")) is not dict or type(workspace.get("sync")) is not dict:
        raise _malformed()

    text = canonical_json(workspace)
    if len(text) > LIMITS["workspace"]:
        result["workspace_too_large"] = True
        return result
    fingerprint = {name: value for name, value in workspace.items() if name != "activePaneId"}
    result.update(
        workspace=text,
        workspace_sha=sha256_hex(canonical_json(fingerprint)),
        workspace_panes=[
            {"id": pane["id"], "instrument": _pane_instrument(pane)} for pane in panes
        ],
    )
    return result


def _read_preferences(body: dict) -> tuple[str | None, str | None]:
    preferences = body.get("preferences")
    if preferences is None:
        return None, None
    if type(preferences) is not dict or set(preferences) - {"timeframes"}:
        raise _malformed()
    timeframes = preferences.get("timeframes")
    if timeframes is not None:
        if (
            type(timeframes) is not dict
            or type(timeframes.get("version")) is not int
            or timeframes.get("version") != 1
            or type(timeframes.get("favorites")) is not list
            or type(timeframes.get("custom")) is not list
        ):
            raise _malformed()
    text = canonical_json(preferences)
    if len(text) > LIMITS["preferences"]:
        raise _malformed()
    return text, sha256_hex(text)


def _read_drawings(body: dict) -> tuple[list[Entry], list[dict]]:
    drawings = body.get("drawings")
    if drawings is None:
        return [], []
    if type(drawings) is not dict or len(drawings) > LIMITS["contexts"]:
        raise _malformed()
    entries: list[Entry] = []
    skipped: list[dict] = []
    for context, panes in drawings.items():
        if not _pattern(context, CONTEXT_RE) or type(panes) is not dict:
            raise _malformed()
        if len(panes) > LIMITS["panes"]:
            raise _malformed()
        for pane, instruments in panes.items():
            if not _pattern(pane, PANE_RE) or type(instruments) is not dict:
                raise _malformed()
            for instrument, doc in instruments.items():
                if not valid_instrument(instrument):
                    raise _malformed()
                if doc is None:
                    entries.append(Entry(context, pane, instrument, None, None, 0, False))
                    continue
                version = doc.get("version") if type(doc) is dict else None
                if type(version) is not int or version not in (2, 3):
                    raise _malformed()
                if type(doc.get("drawings")) is not list:
                    raise _malformed()
                text = canonical_json(doc)
                if len(text) > LIMITS["document"]:
                    skipped.append(
                        {
                            "context": context,
                            "pane": pane,
                            "instrument": instrument,
                            "reason": "too_large",
                        }
                    )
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
                    )
                )
    return entries, skipped


def _read_present(body: dict, mode: str) -> dict[str, dict[str, list[str]]]:
    present = body.get("present")
    if present is None:
        return {}
    if mode != "mirror" or type(present) is not dict or len(present) > LIMITS["contexts"]:
        raise _malformed()
    result: dict[str, dict[str, list[str]]] = {}
    for context, panes in present.items():
        if not _pattern(context, CONTEXT_RE) or type(panes) is not dict:
            raise _malformed()
        if len(panes) > LIMITS["panes"]:
            raise _malformed()
        result[context] = {}
        for pane, instruments in panes.items():
            if not _pattern(pane, PANE_RE) or type(instruments) is not list:
                raise _malformed()
            if not all(valid_instrument(instrument) for instrument in instruments):
                raise _malformed()
            result[context][pane] = list(dict.fromkeys(instruments))
    return result


def _read_delete_contexts(body: dict, on_screen: str | None) -> list[str]:
    contexts = body.get("delete_contexts")
    if contexts is None:
        return []
    if type(contexts) is not list:
        raise _malformed()
    for context in contexts:
        if not _pattern(context, CONTEXT_RE) or context == on_screen:
            raise _malformed()
    return list(dict.fromkeys(contexts))


def parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest:
    """Read and check one save's body.

    Args:
        raw: The request body as received, at most 1 MiB.
        secrets: Values no stored string may contain (the account's API key).
            Each string holding one is replaced with ``""`` and counted.

    Returns:
        The save, with canonical texts and their SHA-256 fingerprints.

    Raises:
        ChartSetupError: 413 ``request_too_large`` over 1 MiB, before parsing;
            400 ``malformed`` for anything that is not a save.
    """
    if len(raw) > LIMITS["request"]:
        raise ChartSetupError(413, "request_too_large", TOO_LARGE_MESSAGE)
    try:
        source = raw.decode("utf-8")
        body = json.loads(source, parse_constant=_refuse_constant, parse_float=_finite_float)
    except (RecursionError, ValueError):
        raise _malformed() from None
    if type(body) is not dict:
        raise _malformed()

    usable = tuple(
        secret for secret in secrets if isinstance(secret, str) and len(secret) >= MIN_SECRET_LENGTH
    )
    removed_private, removed_api_key = _walk(body, _secrets_to_scan(source, usable))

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

    workspace = _read_workspace(body)
    preferences, preferences_sha = _read_preferences(body)
    entries, skipped = _read_drawings(body)
    present = _read_present(body, mode)
    delete_contexts = _read_delete_contexts(body, workspace["workspace_context"])

    return SaveRequest(
        mode=mode,
        store_id=store_id,
        base_revision=base_revision,
        writer=writer,
        library=library,
        workspace=workspace["workspace"],
        workspace_sha=workspace["workspace_sha"],
        workspace_context=workspace["workspace_context"],
        workspace_panes=workspace["workspace_panes"],
        workspace_too_large=workspace["workspace_too_large"],
        preferences=preferences,
        preferences_sha=preferences_sha,
        entries=entries,
        skipped=skipped,
        present=present,
        delete_contexts=delete_contexts,
        removed_private=removed_private,
        removed_api_key=removed_api_key,
    )
