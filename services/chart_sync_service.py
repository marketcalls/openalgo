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

The design is ``docs/prd/chart-sync.md``, "Store and data model".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy.exc import OperationalError

from database import chart_sync_db
from utils.chart_sync.document import (
    LIMITS,
    ChartSetupError,
    Entry,
    SaveRequest,
    canonical_json,
    workspace_fingerprint,
)
from utils.logging import get_logger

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

_unavailable_logged = False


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
    global _unavailable_logged
    if not _unavailable_logged:
        _unavailable_logged = True
        logger.warning(
            "Chart setup cannot be saved or read: its tables are missing. "
            "Restart OpenAlgo to create them, or run upgrade/migrate_chart_sync.py."
        )
    return ChartSyncUnavailable()


def devices_reading(username: str) -> bool:
    """Whether any live device grant of this user may read charts.

    Hard-wired False until device sign-in is merged (deferred task D3); the web
    shows nothing about chart sync while it is False.
    """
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

    changed = (
        "taken" in (workspace_status, preferences_status, custom_ids_status)
        or context_changed
        or bool(upserts)
        or bool(deletes)
        or bool(removed_contexts)
    )
    seen_now = {entry.context for entry in request.entries}
    if context is not None:
        seen_now.add(context)

    if not changed:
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
            stale = [
                name
                for name in seen_now
                if (_parse_iso(seen.get(name)) or datetime.min) < now - TOUCH_EVERY
            ]
            if stale:
                for name in stale:
                    seen[name] = iso(now)
                touch = (stored_revision, canonical_json(_capped_seen(seen, context)))
        return _Plan(result=result, write=False, touch=touch)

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
    keep = sorted(
        seen,
        key=lambda name: (
            name not in ("grid", on_screen),
            -(_parse_iso(seen[name]) or datetime.min).timestamp(),
        ),
    )[: LIMITS["contexts"]]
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
