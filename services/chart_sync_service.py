"""The chart setup store's rules: a save merged per part, and a device's view of it.

The web's /trading saves its setup (``PUT /chart-sync/api/state``); devices read
it. This module decides every part of a save from the head row and the rows
the body names, never from everything stored:

- **One transaction under the write lock.** ``save`` runs inside
  ``chart_sync_db.save_transaction`` (``BEGIN IMMEDIATE`` before the first
  read), reads the head and the named entries' metadata, decides, and writes
  with the head's compare-and-set as the guard. A lost compare-and-set decides
  again from a fresh read, three times, then answers 409.
- **The merge rules** of ``docs/prd/chart-sync.md`` ("Merge rules"), with the
  body's ``workspace_context`` applied first: ``replace``, ``first_run`` (which
  adds only what the store lacks, and after a restored backup puts back the
  newest acknowledged copy per instrument) and ``mirror``.
- **Budgets and pruning.** At most 2,000 non-empty documents per (context,
  pane) and 8 MiB of non-empty documents per user, counted with ``SUM(bytes)``
  inside the transaction; the oldest go first, never an entry of this body and
  never the current instrument of a pane on screen, and what still does not
  fit is skipped ``over_budget``. A drawings budget never refuses a workspace.
  Empty documents go 30 days after they became empty and contexts not seen for
  90 days go, alongside a save that changes something; ``grid`` and the
  context on screen are never pruned or dropped.
- **Nothing changed stores nothing** and keeps the revision.

``state_reply`` is a device's view of the store (``GET /chart-sync/api/state``,
for the web session or a device with Charts): the panes on
screen and their drawings within the device's budget, a content-addressed
ETag, a 304 read from metadata alone, rows stored under an older secrets rule
scrubbed again before anything is computed from them, every assembled reply
searched for every credential before it leaves, and gzip once per ETag. It
takes the module manifest and the credentials as arguments and reads neither.

The design is ``docs/prd/chart-sync.md``, "Store and data model" and
"Device read API".
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy.exc import OperationalError

from database import chart_sync_db
from utils.chart_sync.credentials import UNAVAILABLE_MESSAGE as CHECK_UNAVAILABLE_MESSAGE
from utils.chart_sync.document import (
    ACCEPTED_VERSIONS,
    FORMAT,
    LIMITS,
    MIN_SECRET_LENGTH,
    SCRUB_VERSION,
    ChartSetupError,
    Entry,
    SaveRequest,
    canonical_json,
    pane_instruments,
    scrub,
    scrub_ids,
    sha256_hex,
    workspace_fingerprint,
)
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

Key = tuple[str, str, str]
Status = Literal["taken", "same", "kept", "too_large", "invalid", "absent"]

#: Attempts at a save whose compare-and-set lost before answering 409.
ATTEMPTS = 3
#: An empty document is pruned this long after it became empty.
EMPTY_RETENTION = timedelta(days=30)
#: A context not on screen and carrying no entries for this long is pruned.
CONTEXT_RETENTION = timedelta(days=90)
#: How long, and how many, pruned or dropped contexts the summary reports.
PRUNED_RETENTION = timedelta(days=90)
PRUNED_MAX = 64
#: Items in a reply's ``removed``; the rest are counted in ``removed_more``.
REMOVED_MAX = 1_000
#: Empty documents pruned by one save at most; the rest go with the next.
PRUNE_BATCH = 1_000
#: Eviction candidates read per page.
EVICT_PAGE = 500
#: A save that changes nothing records ``contexts_seen`` at most this often.
TOUCH_EVERY = timedelta(days=1)

CONFLICT_MESSAGE = (
    "The chart setup was saved from another window at the same moment. "
    "It will be saved again with your next change."
)
UNAVAILABLE_MESSAGE = "Chart setup cannot be saved yet. Restart OpenAlgo to finish its update."

#: Log-once gates. ``setdefault`` runs under the cache's lock, so of several
#: callers at once exactly one logs; an entry expires with its period.
_unavailable_log = LockedTTLCache(maxsize=1, ttl=float("inf"))


def _first_time(gate: LockedTTLCache) -> bool:
    """True for the one caller that marks ``gate`` first in its period."""
    mark = object()
    return gate.setdefault("logged", mark) is mark


class ChartSyncUnavailable(Exception):
    """The store's tables (or a column of them) are missing: an unfinished update.

    The route answers 503 ``reason: "unavailable"`` with :attr:`message`.
    """

    reason = "unavailable"

    def __init__(self, message: str = UNAVAILABLE_MESSAGE):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class SaveResult:
    """What a save did, part by part, for the browser's bookkeeping."""

    store_id: str | None
    revision: int
    saved_at: datetime | None
    workspace: Status
    preferences: Status
    custom_ids: Status
    taken: list[Key]
    kept: list[Key]
    skipped: list[dict]
    removed: list[dict]
    removed_more: int
    removed_private: int
    removed_credentials: int

    def as_json(self) -> dict:
        """The reply's ``data``, without ``devices_reading`` (the route adds it)."""
        return {
            "store_id": self.store_id,
            "revision": self.revision,
            "saved_at": iso(self.saved_at),
            "workspace": self.workspace,
            "preferences": self.preferences,
            "custom_ids": self.custom_ids,
            "taken": [list(key) for key in self.taken],
            "kept": [list(key) for key in self.kept],
            "skipped": list(self.skipped),
            "removed": list(self.removed),
            "removed_more": self.removed_more,
            "removed_private": self.removed_private,
            "removed_credentials": self.removed_credentials,
        }


def iso(value: datetime | None) -> str | None:
    """A naive UTC time as ``2026-11-28T11:12:40Z``."""
    if value is None:
        return None
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _now(now: datetime | None) -> datetime:
    """Server time, naive UTC, to the second (as every stored time is)."""
    if now is None:
        now = datetime.now(UTC)
    if now.tzinfo is not None:
        now = now.astimezone(UTC).replace(tzinfo=None)
    return now.replace(microsecond=0)


def _schema_missing(exc: BaseException) -> bool:
    """Whether a database error means the store's tables or columns are not there."""
    if not isinstance(exc, OperationalError):
        return False
    message = str(exc.orig).lower()
    return "chart_sync" in message and (
        "no such table" in message or "no such column" in message or "has no column" in message
    )


def _unavailable() -> ChartSyncUnavailable:
    if _first_time(_unavailable_log):
        logger.warning(
            "Chart setup cannot be saved or read: its tables are missing. "
            "Restart OpenAlgo to create them, or run upgrade/migrate_chart_sync.py."
        )
    return ChartSyncUnavailable()


#: How long the list of a user's devices holding Charts is trusted. A sign-out
#: counts at once all the same: each listed device is checked through device
#: sign-in's live grant, whose cache every sign-out invalidates.
DEVICES_READING_SECONDS = 30
_reading_devices = LockedTTLCache(maxsize=16, ttl=DEVICES_READING_SECONDS)
_devices_reading_log = LockedTTLCache(maxsize=1, ttl=3_600)


def _devices_with_charts(username: str) -> tuple[str, ...]:
    """The ids of the user's active devices whose grant holds ``read:charts``."""
    from services import device_auth_service
    from utils.device_auth.scopes import READ_CHARTS

    listed = device_auth_service.list_devices(username)
    return tuple(row["device_id"] for row in listed["active"] if READ_CHARTS in row["scopes"])


def devices_reading(username: str) -> bool:
    """Whether any live device grant of this user may read charts.

    True when a device of the user is signed in now (not signed out, within its
    lifetime) with ``read:charts``, read through device sign-in's own readers:
    its Connected devices list, trusted for :data:`DEVICES_READING_SECONDS`,
    and then each listed device's live grant, so a sign-out or a refresh that
    drops Charts counts at once while a device approved meanwhile shows within
    30 seconds. False while device sign-in is off or not ready, while its
    tables do not exist (no device has signed in), and when the devices cannot
    be read (logged once an hour); the web shows nothing about chart sync while
    it is False.
    """
    from utils.device_auth import device_auth_ready
    from utils.device_auth.scopes import READ_CHARTS, is_grantable

    if not isinstance(username, str) or not username:
        return False
    ready, _reason = device_auth_ready()
    if not ready or not is_grantable(READ_CHARTS):
        return False
    try:
        from services import device_auth_service

        listed = _reading_devices.get_or_load(username, lambda: _devices_with_charts(username))
        for device_id in listed:
            grant = device_auth_service.live_grant(device_id)
            if grant is not None and grant.username == username and READ_CHARTS in grant.scopes:
                return True
        return False
    except OperationalError as exc:
        if "no such table" in str(exc.orig).lower():
            return False
        if _first_time(_devices_reading_log):
            logger.exception("Could not tell whether a device reads the chart setup")
        return False
    except Exception:
        if _first_time(_devices_reading_log):
            logger.exception("Could not tell whether a device reads the chart setup")
        return False


# ---------------------------------------------------------------------------
# The save
# ---------------------------------------------------------------------------


@dataclass
class _Removals:
    """What a save deletes besides the body's own nulls, for the reply."""

    items: list[dict] = field(default_factory=list)

    def add(self, item: dict) -> None:
        self.items.append(item)

    def reply(self) -> tuple[list[dict], int]:
        return self.items[:REMOVED_MAX], max(0, len(self.items) - REMOVED_MAX)


@dataclass
class _Plan:
    result: SaveResult
    write: bool
    head: chart_sync_db.HeadWrite | None = None
    expected_revision: int = 0
    upserts: list = field(default_factory=list)
    deletes: list = field(default_factory=list)
    delete_contexts: list = field(default_factory=list)
    touch: tuple[int, str] | None = None


_LOST = object()


def save(
    username: str,
    request: SaveRequest,
    *,
    openalgo_version: str,
    now: datetime | None = None,
) -> SaveResult:
    """Merge one save into the store.

    Args:
        username: The session user.
        request: The parsed body (``utils.chart_sync.document.parse_save_request``).
        openalgo_version: Recorded as ``writer.openalgo``.
        now: Server time for this save (tests); defaults to now.

    Returns:
        What happened to each part.

    Raises:
        ChartSyncUnavailable: The tables are missing (logged once per process).
        ChartSetupError: 409 when three compare-and-sets in a row lost.
    """
    now = _now(now)
    try:
        for _attempt in range(ATTEMPTS):
            with chart_sync_db.save_transaction(username) as tx:
                plan = _decide(tx, username, request, now, openalgo_version)
                if plan.write:
                    written = chart_sync_db.write_save(
                        tx,
                        username,
                        plan.expected_revision,
                        head=plan.head,
                        upserts=plan.upserts,
                        deletes=plan.deletes,
                        delete_contexts=plan.delete_contexts,
                    )
                    if not written:
                        tx.rollback()
                        continue
                else:
                    tx.rollback()
            if plan.touch is not None:
                chart_sync_db.touch_context(username, *plan.touch)
            return plan.result
    except OperationalError as exc:
        if _schema_missing(exc):
            raise _unavailable() from None
        raise
    raise ChartSetupError(409, "conflict", CONFLICT_MESSAGE)


def _part_status(present: str, body_sha, stored_sha, keep_stored: bool) -> Status:
    if present != "present":
        return present
    if body_sha == stored_sha:
        return "same"
    if keep_stored and stored_sha is not None:
        return "kept"
    return "taken"


def _acked(entry: Entry, now: datetime) -> datetime | None:
    if entry.acked_at is None:
        return None
    return min(entry.acked_at, now)


def _decide(tx, username: str, request: SaveRequest, now: datetime, openalgo: str) -> _Plan:
    head = chart_sync_db.read_head(username, conn=tx)
    stored_revision = head.revision if head else 0
    stored_context = head.workspace_context if head else None
    has_setup = head is not None and head.workspace_sha is not None
    onto_setup = request.mode == "first_run" and has_setup
    if head is not None and request.store_id is not None:
        if request.store_id != head.store_id or request.base_revision != head.revision:
            logger.info("Chart setup save from a browser that last saw another copy of the store")

    # -- the head's parts, the body's context first ---------------------------
    workspace_status = _part_status(
        request.workspace_status,
        request.workspace_sha,
        head.workspace_sha if head else None,
        onto_setup,
    )
    preferences_status = _part_status(
        request.preferences_status,
        request.preferences_sha,
        head.preferences_sha if head else None,
        onto_setup,
    )
    custom_ids_status = _part_status(
        request.custom_ids_status,
        request.custom_ids_sha,
        head.custom_ids_sha if head else None,
        onto_setup,
    )
    if onto_setup or request.workspace_context is None:
        context = stored_context
    else:
        context = request.workspace_context
    context_changed = context != stored_context
    workspace_sha = None
    if workspace_status == "taken":
        workspace_sha = request.workspace_sha
    elif context_changed and has_setup:
        # The fingerprint covers the context: recompute it over the stored
        # workspace, read only for this (a context change with no workspace).
        stored = chart_sync_db.read_head(username, with_texts=True, conn=tx)
        workspace_sha = workspace_fingerprint(context, json.loads(stored.workspace))
    if workspace_status == "taken":
        panes = request.workspace_panes
    else:
        panes = head.workspace_panes if head else []

    # -- the entries -------------------------------------------------------------
    body_keys = {entry.key for entry in request.entries}
    body_keys.update(
        (item["context"], item["pane"], item["instrument"]) for item in request.skipped
    )
    stored_meta = {
        meta.key: meta
        for meta in chart_sync_db.read_entry_meta(
            username, keys=[entry.key for entry in request.entries], conn=tx
        )
    }
    upserts: dict[Key, chart_sync_db.EntryWrite] = {}
    deletes: dict[Key, object] = {}
    taken: list[Key] = []
    kept: list[Key] = []
    skipped: list[dict] = list(request.skipped)
    for entry in request.entries:
        old = stored_meta.get(entry.key)
        if entry.text is None:
            if request.mode == "first_run" and has_setup:
                (kept if old is not None else taken).append(entry.key)
            else:
                if old is not None:
                    deletes[entry.key] = old
                taken.append(entry.key)
            continue
        if old is not None and old.sha256 == entry.sha256:
            taken.append(entry.key)
            continue
        acked = _acked(entry, now) if request.mode == "first_run" else None
        if onto_setup and old is not None and (acked is None or not old.changed_at < acked):
            kept.append(entry.key)
            continue
        upserts[entry.key] = chart_sync_db.EntryWrite(
            context=entry.context,
            pane=entry.pane,
            instrument=entry.instrument,
            document=entry.text,
            sha256=entry.sha256,
            bytes=entry.bytes,
            empty=entry.empty,
            changed_at=acked or now,
        )
        taken.append(entry.key)

    # -- context deletes and mirror -------------------------------------------
    seen = dict(head.contexts_seen) if head else {}
    protected_contexts = {"grid", context}
    removals = _Removals()
    removed_contexts: list[str] = []
    candidates = [c for c in request.delete_contexts if c not in protected_contexts]
    totals = chart_sync_db.context_totals(tx, username, candidates)
    for name in candidates:
        if name in totals or name in seen:
            removed_contexts.append(name)
            removals.add({"context": name, "reason": "deleted_context"})

    if request.mode == "mirror":
        for name, listed_panes in request.present.items():
            if name in removed_contexts:
                continue
            for pane, listed in listed_panes.items():
                wanted = set(listed)
                for meta in chart_sync_db.read_entry_meta(
                    username, contexts=[name], panes=[pane], conn=tx
                ):
                    if meta.instrument in wanted or meta.key in body_keys or meta.key in deletes:
                        continue
                    deletes[meta.key] = meta
                    removals.add(
                        {
                            "context": name,
                            "pane": pane,
                            "instrument": meta.instrument,
                            "reason": "mirror",
                        }
                    )

    seen_now = {entry.context for entry in request.entries}
    if context is not None:
        seen_now.add(context)

    def changed() -> bool:
        return (
            "taken" in (workspace_status, preferences_status, custom_ids_status)
            or context_changed
            or bool(upserts)
            or bool(deletes)
            or bool(removed_contexts)
        )

    def unchanged() -> _Plan:
        """Store nothing and keep the revision; at most note the contexts seen."""
        result = SaveResult(
            store_id=head.store_id if head else None,
            revision=stored_revision,
            saved_at=head.saved_at if head else None,
            workspace=workspace_status,
            preferences=preferences_status,
            custom_ids=custom_ids_status,
            taken=taken,
            kept=kept,
            skipped=skipped,
            removed=[],
            removed_more=0,
            removed_private=request.removed_private,
            removed_credentials=request.removed_credentials,
        )
        touch = None
        if head is not None:
            # From the head as read: pruning below changes ``seen`` in place.
            noted = dict(head.contexts_seen)
            stale = [
                name
                for name in seen_now
                if (_parse_iso(noted.get(name)) or datetime.min) < now - TOUCH_EVERY
            ]
            if stale:
                for name in stale:
                    noted[name] = iso(now)
                touch = (stored_revision, canonical_json(_capped_seen(noted, context)))
        return _Plan(result=result, write=False, touch=touch)

    if not changed():
        return unchanged()

    # -- pruning, alongside a change ---------------------------------------------
    pruned = {
        name: when
        for name, when in (head.contexts_pruned if head else {}).items()
        if (_parse_iso(when) or datetime.min) >= now - PRUNED_RETENTION
    }
    cutoff = now - CONTEXT_RETENTION
    for name, when in list(seen.items()):
        if name in protected_contexts or name in seen_now or name in removed_contexts:
            continue
        if (_parse_iso(when) or datetime.min) < cutoff:
            removed_contexts.append(name)
            pruned[name] = iso(now)
            removals.add({"context": name, "reason": "pruned_context"})
    for name in seen_now:
        seen[name] = iso(now)
    for name in removed_contexts:
        seen.pop(name, None)
    while len(seen) > LIMITS["contexts"]:
        droppable = sorted(
            (name for name in seen if name not in protected_contexts),
            key=lambda name: (_parse_iso(seen[name]) or datetime.min, name),
        )
        if not droppable:
            break
        name = droppable[0]
        seen.pop(name)
        removed_contexts.append(name)
        pruned[name] = iso(now)
        removals.add({"context": name, "reason": "dropped_context"})
        for key in [key for key in upserts if key[0] == name]:
            _skip(key, "over_budget", upserts, taken, skipped)

    gone = set(removed_contexts)
    for meta in chart_sync_db.read_entry_meta(
        username,
        empty_only=True,
        changed_before=now - EMPTY_RETENTION,
        oldest_first=True,
        limit=PRUNE_BATCH,
        conn=tx,
    ):
        if meta.key in body_keys or meta.key in deletes or meta.context in gone:
            continue
        deletes[meta.key] = meta
        removals.add(
            {
                "context": meta.context,
                "pane": meta.pane,
                "instrument": meta.instrument,
                "reason": "pruned_empty",
            }
        )

    # -- budgets ---------------------------------------------------------------------
    protected_keys = set()
    for pane in panes:
        instrument = pane.get("instrument") if isinstance(pane, dict) else None
        if instrument:
            for name in protected_contexts:
                if name is not None:
                    protected_keys.add((name, pane.get("id"), instrument))
    budget = _Budget(
        tx=tx,
        username=username,
        stored=stored_meta,
        upserts=upserts,
        deletes=deletes,
        gone=gone,
        body_keys=body_keys,
        protected=protected_keys,
        removals=removals,
        taken=taken,
        skipped=skipped,
    )
    budget.per_pane()
    budget.overall()
    # The budgets may have skipped every upsert and evicted nothing, leaving
    # no change at all: that stores nothing and keeps the revision too.
    if not changed():
        return unchanged()

    # -- the write ----------------------------------------------------------------------
    head_write = chart_sync_db.HeadWrite(
        saved_at=now,
        contexts_seen=canonical_json(_capped_seen(seen, context)),
        contexts_pruned=canonical_json(_capped_pruned(pruned)),
        writer_id=request.writer,
        writer_library=request.library,
        writer_openalgo=(openalgo or "")[:16] or None,
        store_id=None if head else chart_sync_db.new_store_id(),
        workspace=request.workspace if workspace_status == "taken" else None,
        workspace_panes=(
            canonical_json(request.workspace_panes) if workspace_status == "taken" else None
        ),
        workspace_sha=workspace_sha,
        workspace_context=context if (context_changed or workspace_status == "taken") else None,
        preferences=(
            chart_sync_db.PartWrite(request.preferences, request.preferences_sha)
            if preferences_status == "taken"
            else None
        ),
        custom_ids=(
            chart_sync_db.PartWrite(request.custom_ids, request.custom_ids_sha)
            if custom_ids_status == "taken"
            else None
        ),
    )
    removed, removed_more = removals.reply()
    result = SaveResult(
        store_id=head.store_id if head else head_write.store_id,
        revision=stored_revision + 1,
        saved_at=now,
        workspace=workspace_status,
        preferences=preferences_status,
        custom_ids=custom_ids_status,
        taken=taken,
        kept=kept,
        skipped=skipped,
        removed=removed,
        removed_more=removed_more,
        removed_private=request.removed_private,
        removed_credentials=request.removed_credentials,
    )
    return _Plan(
        result=result,
        write=True,
        head=head_write,
        expected_revision=stored_revision,
        upserts=list(upserts.values()),
        deletes=[key for key in deletes if key[0] not in gone],
        delete_contexts=list(dict.fromkeys(removed_contexts)),
    )


def _capped_seen(seen: dict[str, str], on_screen: str | None) -> dict[str, str]:
    """At most the context limit, keeping grid, the one on screen, then the newest."""
    if len(seen) <= LIMITS["contexts"]:
        return seen
    kept = [name for name in seen if name in ("grid", on_screen)]
    newest = sorted(
        (name for name in seen if name not in kept),
        key=lambda name: _parse_iso(seen[name]) or datetime.min,
        reverse=True,
    )
    keep = kept + newest[: max(0, LIMITS["contexts"] - len(kept))]
    return {name: seen[name] for name in keep}


def _capped_pruned(pruned: dict[str, str]) -> dict[str, str]:
    newest = sorted(pruned, key=lambda name: pruned[name], reverse=True)[:PRUNED_MAX]
    return {name: pruned[name] for name in sorted(newest)}


def _skip(key: Key, reason: str, upserts: dict, taken: list, skipped: list) -> None:
    upserts.pop(key, None)
    if key in taken:
        taken.remove(key)
    skipped.append({"context": key[0], "pane": key[1], "instrument": key[2], "reason": reason})


@dataclass
class _Budget:
    """The drawings budgets of one save, decided inside its transaction."""

    tx: object
    username: str
    stored: dict
    upserts: dict
    deletes: dict
    gone: set
    body_keys: set
    protected: set
    removals: _Removals
    taken: list
    skipped: list

    def _old_bytes(self, key: Key) -> int:
        old = self.stored.get(key)
        if old is None or old.empty or key[0] in self.gone:
            return 0
        return old.bytes

    def _growth(self, key: Key) -> int:
        entry = self.upserts[key]
        return (0 if entry.empty else entry.bytes) - self._old_bytes(key)

    def _adds_one(self, key: Key) -> bool:
        """Whether an upsert adds a non-empty document where there was none."""
        return not self.upserts[key].empty and self._old_bytes(key) == 0

    def _evictable(self, meta) -> bool:
        return (
            meta.key not in self.body_keys
            and meta.key not in self.protected
            and meta.key not in self.deletes
            and meta.context not in self.gone
        )

    def _evict(self, meta) -> None:
        self.deletes[meta.key] = meta
        self.removals.add(
            {
                "context": meta.context,
                "pane": meta.pane,
                "instrument": meta.instrument,
                "reason": "evicted",
            }
        )

    def _candidates(self, *, need, measure, contexts=None, panes=None) -> list:
        """The oldest evictable documents, until ``need`` is covered or none are left."""
        found: list = []
        covered = 0
        offset = 0
        while covered < need:
            page = chart_sync_db.read_entry_meta(
                self.username,
                contexts=contexts,
                panes=panes,
                non_empty_only=True,
                oldest_first=True,
                limit=EVICT_PAGE,
                offset=offset,
                conn=self.tx,
            )
            if not page:
                break
            offset += len(page)
            for meta in page:
                if self._evictable(meta):
                    found.append(meta)
                    covered += measure(meta)
                    if covered >= need:
                        break
        return found

    def _settle(self, excess: int, candidates: list, measure, growth, keys: list) -> None:
        """Skip the body's additions that cannot fit, then evict what is still needed."""
        available = sum(measure(meta) for meta in candidates)
        for key in reversed(keys):
            if excess <= available:
                break
            excess -= growth(key)
            _skip(key, "over_budget", self.upserts, self.taken, self.skipped)
        for meta in candidates:
            if excess <= 0:
                break
            self._evict(meta)
            excess -= measure(meta)

    def per_pane(self) -> None:
        """At most 2,000 non-empty documents in one (context, pane)."""
        limit = LIMITS["instruments"]
        panes: dict[tuple[str, str], list[Key]] = {}
        for key in self.upserts:
            if self._adds_one(key):
                panes.setdefault((key[0], key[1]), []).append(key)
        for (context, pane), added in panes.items():
            if context in self.gone:
                count = 0
            else:
                count = chart_sync_db.count_non_empty(self.tx, self.username, context, pane)
            for key, old in self.deletes.items():
                if key[:2] == (context, pane) and not old.empty:
                    count -= 1
            for key, entry in self.upserts.items():
                if key[:2] == (context, pane) and entry.empty and self._old_bytes(key):
                    count -= 1
            excess = count + len(added) - limit
            if excess <= 0:
                continue
            candidates = self._candidates(
                need=excess, measure=lambda meta: 1, contexts=[context], panes=[pane]
            )
            self._settle(excess, candidates, lambda meta: 1, lambda key: 1, added)

    def overall(self) -> None:
        """At most 8 MiB of non-empty documents per user."""
        total = chart_sync_db.non_empty_bytes(self.tx, self.username)
        if self.gone:
            totals = chart_sync_db.context_totals(self.tx, self.username, sorted(self.gone))
            total -= sum(non_empty for _rows, non_empty in totals.values())
        for key, old in self.deletes.items():
            if key[0] not in self.gone and not old.empty:
                total -= old.bytes
        for key in self.upserts:
            total += self._growth(key)
        excess = total - LIMITS["stored_drawings"]
        if excess <= 0:
            return
        growing = [key for key in self.upserts if self._growth(key) > 0]
        candidates = self._candidates(need=excess, measure=lambda meta: meta.bytes)
        self._settle(excess, candidates, lambda meta: meta.bytes, self._growth, growing)


# ---------------------------------------------------------------------------
# The summary
# ---------------------------------------------------------------------------


def summary(username: str, *, now: datetime | None = None) -> dict:
    """The web's own bookkeeping: identity, revision and pruned contexts.

    ``pruned_contexts`` lists the contexts pruned or dropped in the last 90
    days, with when, so every browser forgets what it believed the server held
    for them.

    Raises:
        ChartSyncUnavailable: The tables are missing.
    """
    try:
        head = chart_sync_db.read_head(username)
    except OperationalError as exc:
        if _schema_missing(exc):
            raise _unavailable() from None
        raise
    if head is None:
        return {
            "store_id": None,
            "revision": 0,
            "saved_at": None,
            "writer_id": None,
            "devices_reading": devices_reading(username),
            "pruned_contexts": {},
        }
    cutoff = _now(now) - PRUNED_RETENTION
    return {
        "store_id": head.store_id,
        "revision": head.revision,
        "saved_at": iso(head.saved_at),
        "writer_id": head.writer_id,
        "devices_reading": devices_reading(username),
        "pruned_contexts": {
            name: when
            for name, when in head.contexts_pruned.items()
            if (_parse_iso(when) or datetime.min) >= cutoff
        },
    }


# ---------------------------------------------------------------------------
# A device's view: GET /chart-sync/api/state
# ---------------------------------------------------------------------------

#: The budget a device gets when it names none (the phone's), and the most.
DEFAULT_BUDGET = 1_200_000
MAX_BUDGET = 8_388_608
#: Replies this large or larger are compressed for a device that accepts gzip.
GZIP_MIN_BYTES = 1_024
GZIP_LEVEL = 5
#: Reads of the store before a reply gives up on rows a save keeps rewriting.
VIEW_ATTEMPTS = 4
#: How often the outgoing check's refusal is logged.
CHECK_LOG_EVERY_S = 3_600

VERSION_MESSAGE = "The chart setup could not be read. Update the app and try again."

#: One compressed body per (account, ETag): the ETag names the exact content.
_gzip_cache = LockedTTLCache(maxsize=8, ttl=600)
_check_failure_log = LockedTTLCache(maxsize=1, ttl=CHECK_LOG_EVERY_S)

_HEADERS = {
    "Cache-Control": "private, no-cache",
    "Vary": "Authorization, Cookie, Accept-Encoding",
    "X-Content-Type-Options": "nosniff",
}


def negotiate_version(value: str | None) -> int:
    """The envelope version to write for a reader that knows up to ``value``.

    The highest version this server writes that is not above it; 1 when the
    reader names none.

    Raises:
        ChartSetupError: 400 when ``value`` is not a positive integer.
    """
    written = ACCEPTED_VERSIONS["envelope"]
    if value is None:
        return min(written)
    if not re.fullmatch(r"[0-9]{1,18}", value) or int(value) <= 0:
        raise ChartSetupError(400, "malformed", VERSION_MESSAGE)
    known = [version for version in written if version <= int(value)]
    return max(known) if known else min(written)


def parse_budget(value: str | None) -> int:
    """The drawings budget a device asked for, in bytes (0 to 8 MiB).

    Raises:
        ChartSetupError: 400 for anything else.
    """
    if value is None:
        return DEFAULT_BUDGET
    if not re.fullmatch(r"[0-9]{1,8}", value) or int(value) > MAX_BUDGET:
        raise ChartSetupError(400, "malformed", VERSION_MESSAGE)
    return int(value)


_ETAG_RE = re.compile(r'(?:W/)?"([^"]*)"')


def etag_matches(header: str | None, current: str) -> bool:
    """Whether ``If-None-Match`` names the current entity tag (RFC 9110, GET).

    A list of entity tags compared weakly (``W/`` ignored on both sides), or
    ``*``, which matches any current representation.
    """
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = _ETAG_RE.fullmatch(current.strip())
    opaque = wanted.group(1) if wanted else current.strip().strip('"')
    return any(match.group(1) == opaque for match in _ETAG_RE.finditer(header))


def _accepts_gzip(header: str | None) -> bool:
    for item in (header or "").split(","):
        name, _, params = item.partition(";")
        if name.strip().lower() not in ("gzip", "*"):
            continue
        quality = 1.0
        for param in params.split(";"):
            key, _, number = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(number)
                except ValueError:
                    quality = 0.0
        if quality > 0:
            return True
    return False


def _patterns(credentials: Sequence[str]) -> tuple[str, ...]:
    """Each credential, as it is and as JSON writes it inside a string."""
    found: dict[str, None] = {}
    for value in credentials:
        if isinstance(value, str) and len(value) >= MIN_SECRET_LENGTH:
            found[value] = None
            found[json.dumps(value, ensure_ascii=True)[1:-1]] = None
    return tuple(found)


def _holds_credential(body: str, patterns: tuple[str, ...]) -> bool:
    return any(pattern in body for pattern in patterns)


@dataclass(frozen=True)
class _View:
    head: chart_sync_db.Head | None
    candidates: list
    chosen: list
    omitted: int
    stale: bool


def _choose(panes: list[dict], context: str, metas: list, budget: int) -> tuple[list, int]:
    """The entries of a reply, in the design's order, within the budget."""
    by_key = {meta.key: meta for meta in metas}
    order: list = []
    current = [
        (pane["id"], pane["instrument"]) for pane in panes if pane.get("instrument") is not None
    ]
    for pane, instrument in current:
        order.append((context, pane, instrument))
    if context != "grid":
        for pane, instrument in current:
            order.append(("grid", pane, instrument))
    first = {key for key in order if key in by_key}
    rest = sorted((meta for meta in metas if meta.key not in first), key=lambda meta: meta.key)
    rest.sort(key=lambda meta: meta.changed_at, reverse=True)
    chosen: list = []
    seen: set = set()
    left = budget
    for meta in [by_key[key] for key in order if key in by_key] + rest:
        if meta.key in seen:
            continue
        seen.add(meta.key)
        if meta.bytes <= left:
            chosen.append(meta)
            left -= meta.bytes
    return chosen, len(metas) - len(chosen)


def _read_view(username: str, budget: int, conn) -> _View:
    head = chart_sync_db.read_head(username, conn=conn)
    if head is None:
        return _View(None, [], [], 0, False)
    context = head.workspace_context or "grid"
    panes = [
        pane
        for pane in head.workspace_panes
        if isinstance(pane, dict) and isinstance(pane.get("id"), str)
    ]
    pane_ids = list(dict.fromkeys(pane["id"] for pane in panes))
    metas = []
    if pane_ids:
        metas = chart_sync_db.read_entry_meta(
            username, contexts=list(dict.fromkeys([context, "grid"])), panes=pane_ids, conn=conn
        )
    stale = head.scrub_version < SCRUB_VERSION or any(
        meta.scrub_version < SCRUB_VERSION for meta in metas
    )
    chosen, omitted = _choose(panes, context, metas, budget)
    return _View(head, metas, chosen, omitted, stale)


def _etag(version: int, view: _View, budget: int, manifest_digest: str) -> str:
    head = view.head
    payload = canonical_json(
        [
            version,
            head.store_id if head else None,
            head.revision if head else 0,
            head.workspace_sha if head else None,
            head.preferences_sha if head else None,
            head.custom_ids_sha if head else None,
            head.workspace_context if head else None,
            budget,
            manifest_digest,
            [
                [meta.context, meta.pane, meta.instrument, meta.sha256, iso(meta.changed_at)]
                for meta in view.chosen
            ],
        ]
    )
    return f'"cs1-{sha256_hex(payload)[:32]}"'


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _nested(chosen: list, value_of) -> str:
    """``{context: {pane: {instrument: <value>}}}`` in the order chosen, as text."""
    tree: dict = {}
    for meta in chosen:
        value = value_of(meta)
        if value is not None:
            tree.setdefault(meta.context, {}).setdefault(meta.pane, []).append(
                (meta.instrument, value)
            )
    return (
        "{"
        + ",".join(
            _text(context)
            + ":{"
            + ",".join(
                _text(pane)
                + ":{"
                + ",".join(_text(key) + ":" + value for key, value in items)
                + "}"
                for pane, items in panes.items()
            )
            + "}"
            for context, panes in tree.items()
        )
        + "}"
    )


def _assemble(username: str, view: _View, version: int, manifest: dict, conn) -> str:
    """The reply joined from the stored texts, which are never parsed."""
    head = view.head
    modules = canonical_json(manifest)
    if head is None:
        fields = [
            ("format", _text(FORMAT)),
            ("version", _text(version)),
            ("store_id", "null"),
            ("revision", "0"),
            ("saved_at", "null"),
            ("writer", "null"),
            ("workspace_context", "null"),
            ("workspace", "null"),
            ("drawings", "{}"),
            ("drawings_changed", "{}"),
            ("drawings_omitted", "0"),
            ("preferences", "{}"),
            ("custom_ids", "{}"),
            ("modules", modules),
        ]
    else:
        texts = chart_sync_db.read_head(username, with_texts=True, conn=conn)
        documents = chart_sync_db.read_entry_texts(
            username, [meta.key for meta in view.chosen], conn=conn
        )
        fields = [
            ("format", _text(FORMAT)),
            ("version", _text(version)),
            ("store_id", _text(head.store_id)),
            ("revision", _text(head.revision)),
            ("saved_at", _text(iso(head.saved_at))),
            (
                "writer",
                _text({"library": head.writer_library, "openalgo": head.writer_openalgo}),
            ),
            ("workspace_context", _text(head.workspace_context)),
            ("workspace", texts.workspace or "null"),
            ("drawings", _nested(view.chosen, lambda meta: documents.get(meta.key))),
            (
                "drawings_changed",
                _nested(
                    view.chosen,
                    lambda meta: _text(iso(meta.changed_at)) if meta.key in documents else None,
                ),
            ),
            ("drawings_omitted", _text(view.omitted)),
            ("preferences", texts.preferences or "{}"),
            ("custom_ids", texts.custom_ids or "{}"),
            ("modules", modules),
        ]
    data = ",".join(_text(name) + ":" + value for name, value in fields)
    return '{"status":"success","data":{' + data + "}}"


def _scrubbed_text(text: str, secrets: Sequence[str]) -> str:
    value, _private, _credentials = scrub(json.loads(text), secrets)
    return canonical_json(value)


def _rescrub(username: str, view: _View, secrets: Sequence[str], *, everything: bool) -> None:
    """Scrub the reply's rows again with the current rule and write them back.

    Only the rows below the current rule, or with ``everything`` (a reply that
    was found to hold a credential) the head and every chosen row.
    """
    head = view.head
    if head is None:
        return
    rows = (
        view.chosen
        if everything
        else [m for m in view.candidates if m.scrub_version < SCRUB_VERSION]
    )
    head_write = None
    if everything or head.scrub_version < SCRUB_VERSION:
        stored = chart_sync_db.read_head(username, with_texts=True)
        if stored is None:
            return
        workspace = workspace_sha = panes = None
        if stored.workspace:
            value, _p, _c = scrub(json.loads(stored.workspace), secrets)
            workspace = canonical_json(value)
            workspace_sha = workspace_fingerprint(stored.workspace_context, value)
            panes = canonical_json(pane_instruments(value))
        preferences = preferences_sha = None
        if stored.preferences:
            preferences = _scrubbed_text(stored.preferences, secrets)
            preferences_sha = sha256_hex(preferences)
        custom_ids = custom_ids_sha = None
        if stored.custom_ids:
            ids, _removed = scrub_ids(json.loads(stored.custom_ids), secrets)
            custom_ids = canonical_json(ids)
            custom_ids_sha = sha256_hex(custom_ids)
        head_write = chart_sync_db.HeadRescrub(
            revision=stored.revision,
            old_workspace_sha=stored.workspace_sha,
            old_preferences_sha=stored.preferences_sha,
            old_custom_ids_sha=stored.custom_ids_sha,
            workspace=workspace,
            workspace_sha=workspace_sha,
            workspace_panes=panes,
            preferences=preferences,
            preferences_sha=preferences_sha,
            custom_ids=custom_ids,
            custom_ids_sha=custom_ids_sha,
        )
    writes = []
    if rows:
        texts = chart_sync_db.read_entry_texts(username, [meta.key for meta in rows])
        for meta in rows:
            text = texts.get(meta.key)
            if text is None:
                continue
            value, _p, _c = scrub(json.loads(text), secrets)
            document = canonical_json(value)
            drawings = value.get("drawings") if isinstance(value, dict) else None
            writes.append(
                chart_sync_db.RescrubWrite(
                    context=meta.context,
                    pane=meta.pane,
                    instrument=meta.instrument,
                    old_sha256=meta.sha256,
                    document=document,
                    sha256=sha256_hex(document),
                    bytes=len(document),
                    empty=isinstance(drawings, list) and len(drawings) == 0,
                )
            )
    chart_sync_db.rescrub_rows(username, writes, head_write)


_REFUSED_HELD = (
    "Chart setup was not sent to a device: a saved key or token is still in it after it "
    "was checked again. Look for a custom indicator file name or a setting that holds one."
)
_REFUSED_BUSY = (
    "Chart setup was not sent to a device: it changed on every read while its saved keys "
    "were being checked. The device will ask again when it next opens."
)


def _refused(reason: str) -> tuple[int, dict[str, str], bytes]:
    """503 ``check_unavailable``: nothing is served that could not be checked."""
    if _first_time(_check_failure_log):
        logger.error(reason)
    body = _text(
        {"status": "error", "message": CHECK_UNAVAILABLE_MESSAGE, "reason": "check_unavailable"}
    ).encode("ascii")
    return 503, {"Content-Type": "application/json", **_HEADERS}, body


def state_reply(
    username: str,
    *,
    manifest: dict,
    manifest_digest: str,
    credentials: Sequence[str],
    version: int,
    budget: int | None,
    if_none_match: str | None,
    accept_encoding: str | None,
) -> tuple[int, dict[str, str], bytes]:
    """A device's view of the chart setup, as (status, headers, body).

    Args:
        username: The account (the session user or the device token's subject).
        manifest: The module manifest's JSON, served as ``modules``.
        manifest_digest: Its digest, part of the ETag.
        credentials: Every credential the server holds for the account.
        version: The negotiated envelope version (:func:`negotiate_version`).
        budget: Bytes of drawings the device takes (None: the phone's default).
        if_none_match: The request's ``If-None-Match``.
        accept_encoding: The request's ``Accept-Encoding``.

    Returns:
        200 with the document, 304 with no body, or 503 ``check_unavailable``
        when a credential is still in the reply after the rows were scrubbed
        again.

    Raises:
        ChartSyncUnavailable: The tables are missing.
    """
    version = negotiate_version(str(version)) if version else min(ACCEPTED_VERSIONS["envelope"])
    budget = DEFAULT_BUDGET if budget is None else max(0, min(int(budget), MAX_BUDGET))
    patterns = _patterns(credentials)
    checked_again = False
    try:
        for _attempt in range(VIEW_ATTEMPTS):
            body = None
            with chart_sync_db.read_snapshot() as conn:
                view = _read_view(username, budget, conn)
                if not view.stale:
                    etag = _etag(version, view, budget, manifest_digest)
                    if etag_matches(if_none_match, etag):
                        return 304, {"ETag": etag, **_HEADERS}, b""
                    body = _assemble(username, view, version, manifest, conn)
            if body is None:
                _rescrub(username, view, credentials, everything=False)
                continue
            if _holds_credential(body, patterns):
                if checked_again:
                    return _refused(_REFUSED_HELD)
                checked_again = True
                _rescrub(username, view, credentials, everything=True)
                continue
            return _ok(username, etag, body, accept_encoding)
    except OperationalError as exc:
        if _schema_missing(exc):
            raise _unavailable() from None
        raise
    return _refused(_REFUSED_BUSY)


#: The skip reason a device's manifest gives each custom JavaScript indicator.
NOT_ON_DEVICES = "not_on_devices"


def device_manifest(manifest: dict) -> tuple[dict, str]:
    """The module manifest a device gets, and its digest.

    **No custom JavaScript indicator is offered to a device in this release**
    (OpenAlgo 2.0.3.7 with app 0.2.0, owner decision): on a phone one must run
    in a worker the app does not ship yet. So ``indicators`` is empty and each
    indicator the listing offers moves to ``skipped`` as ``{"file", "reason":
    "not_on_devices"}``, next to the listing's own skips (``contains_credential``
    and the rest, kept as they are), sorted by file. The phone drops each study
    whose id ``custom_ids`` names, says it is not supported on this phone yet,
    and still gets built-ins, OpenScript studies, settings and drawings.
    OpenScript entries are as listed.

    The digest is the SHA-256 of this manifest's canonical JSON: it changes
    whenever what a device reads does, and editing an indicator file leaves a
    device's ETag as it was.

    Args:
        manifest: ``Manifest.as_json()`` of the account's listing.

    Returns:
        ``(manifest for a device, its digest)``.
    """
    skipped = [dict(item) for item in manifest.get("skipped", ())]
    skipped.extend(
        {"file": entry["file"], "reason": NOT_ON_DEVICES}
        for entry in manifest.get("indicators", ())
    )
    skipped.sort(key=lambda item: item["file"])
    view = {
        "indicators": [],
        "openscript": [dict(entry) for entry in manifest.get("openscript", ())],
        "skipped": skipped,
    }
    return view, sha256_hex(canonical_json(view))


_REFUSED_FACTS = (
    "Instrument details were not sent to a device: a saved key or token was in them. "
    "Look for a symbol or a setting that holds one."
)


def checked_reply(payload: dict, credentials: Sequence[str]) -> tuple[int, dict[str, str], bytes]:
    """Any other JSON reply to a device, searched for every credential before it leaves.

    Args:
        payload: The reply.
        credentials: Every credential the server holds for the account.

    Returns:
        200 with the payload as ASCII JSON, or 503 ``check_unavailable`` (logged
        once an hour at ERROR, never the value) when it holds one, raw or as
        JSON writes it.
    """
    body = _text(payload)
    if _holds_credential(body, _patterns(credentials)):
        return _refused(_REFUSED_FACTS)
    return 200, {"Content-Type": "application/json", **_HEADERS}, body.encode("ascii")


def _ok(username: str, etag: str, body: str, accept_encoding: str | None):
    raw = body.encode("ascii")
    headers = {"Content-Type": "application/json", "ETag": etag, **_HEADERS}
    if len(raw) >= GZIP_MIN_BYTES and _accepts_gzip(accept_encoding):
        raw = _gzip_cache.get_or_load(
            (username, etag), lambda: gzip.compress(raw, compresslevel=GZIP_LEVEL, mtime=0)
        )
        headers["Content-Encoding"] = "gzip"
    return 200, headers, raw
