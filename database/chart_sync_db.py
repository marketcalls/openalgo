# database/chart_sync_db.py
"""The chart setup store: what the web's /trading last saved, for devices to read.

Two tables in ``openalgo.db``:

- ``chart_sync_state``, one row per user (the head): the on-screen workspace as
  canonical JSON with its fingerprint, the on-screen context and its panes, the
  preferences, the revision and the store id, and the bookkeeping a save needs
  (which contexts were on screen when, the size of the stored drawings).
- ``chart_sync_drawings``, one row per drawings document, keyed by user,
  context, pane and instrument.

A save is one transaction whose first statement is the head's compare-and-set
(an ``UPDATE ... WHERE revision = :expected``, or the ``INSERT`` that mints the
store id), so the write lock is taken by the statement that decides whether the
save may write at all, and a save that lost the race rolls back before any
drawings row changed. Every reader that needs only hashes selects named
columns and never a stored text, so a save or a device's 304 costs what it
names, never the size of the store.

Nothing here is secret: private names and the API key are removed before
storage (``utils/chart_sync/document.py``), so no column is encrypted and the
pepper rotations do not touch these tables.
"""

from __future__ import annotations

import json
import os
import secrets
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.logging import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

engine = create_db_engine(DATABASE_URL)
db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
Base.query = db_session.query_property()

#: Keys per IN list, well under every SQLite build's variable limit.
_CHUNK = 500

Key = tuple[str, str, str]


class ChartSyncState(Base):
    """One user's head row: the workspace, preferences, revision and store id."""

    __tablename__ = "chart_sync_state"

    username = Column(String(255), primary_key=True)
    store_id = Column(String(16), nullable=False)
    revision = Column(Integer, nullable=False)
    workspace = Column(Text, nullable=True)
    workspace_sha = Column(String(64), nullable=True)
    workspace_context = Column(String(24), nullable=True)
    workspace_panes = Column(Text, nullable=True)
    preferences = Column(Text, nullable=True)
    preferences_sha = Column(String(64), nullable=True)
    contexts_seen = Column(Text, nullable=False, default="{}")
    drawings_bytes = Column(Integer, nullable=False, default=0)
    writer_id = Column(String(32), nullable=True)
    writer_library = Column(String(16), nullable=True)
    writer_openalgo = Column(String(16), nullable=True)
    saved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=True)


class ChartSyncDrawing(Base):
    """One drawings document of one instrument, in one pane of one context."""

    __tablename__ = "chart_sync_drawings"
    __table_args__ = (Index("ix_chart_sync_drawings_user_changed", "username", "changed_at"),)

    username = Column(String(255), primary_key=True)
    context = Column(String(24), primary_key=True)
    pane = Column(String(32), primary_key=True)
    instrument = Column(String(200), primary_key=True)
    document = Column(Text, nullable=False)
    sha256 = Column(String(64), nullable=False)
    bytes = Column(Integer, nullable=False)
    empty = Column(Boolean, nullable=False)
    changed_at = Column(DateTime, nullable=False)


@dataclass(frozen=True)
class Head:
    """The head row. ``workspace`` and ``preferences`` only when asked for."""

    username: str
    store_id: str
    revision: int
    workspace_sha: str | None
    workspace_context: str | None
    workspace_panes: list[dict]
    preferences_sha: str | None
    contexts_seen: dict[str, str]
    drawings_bytes: int
    writer_id: str | None
    writer_library: str | None
    writer_openalgo: str | None
    saved_at: datetime | None
    created_at: datetime | None
    workspace: str | None = None
    preferences: str | None = None


@dataclass(frozen=True)
class EntryMeta:
    """A drawings row without its document."""

    context: str
    pane: str
    instrument: str
    sha256: str
    bytes: int
    empty: bool
    changed_at: datetime

    @property
    def key(self) -> Key:
        return (self.context, self.pane, self.instrument)


@dataclass(frozen=True)
class EntryWrite:
    """A drawings row to insert or replace."""

    context: str
    pane: str
    instrument: str
    document: str
    sha256: str
    bytes: int
    empty: bool
    changed_at: datetime

    @property
    def key(self) -> Key:
        return (self.context, self.pane, self.instrument)


@dataclass(frozen=True)
class WorkspaceWrite:
    """A new workspace: its text, fingerprint, context and panes (JSON text)."""

    text: str
    sha: str
    context: str
    panes: str


@dataclass(frozen=True)
class PreferencesWrite:
    text: str
    sha: str


@dataclass(frozen=True)
class HeadWrite:
    """What a stored change writes to the head. A part left None keeps what is stored."""

    saved_at: datetime
    contexts_seen: str
    drawings_bytes: int
    writer_id: str | None
    writer_library: str | None
    writer_openalgo: str | None
    workspace: WorkspaceWrite | None = None
    preferences: PreferencesWrite | None = None


def init_db() -> None:
    """Create the two tables and their index when they are missing."""
    from database.db_init_helper import init_db_with_logging

    init_db_with_logging(Base, engine, "Chart Sync DB", logger)


_HEAD_COLUMNS = (
    ChartSyncState.username,
    ChartSyncState.store_id,
    ChartSyncState.revision,
    ChartSyncState.workspace_sha,
    ChartSyncState.workspace_context,
    ChartSyncState.workspace_panes,
    ChartSyncState.preferences_sha,
    ChartSyncState.contexts_seen,
    ChartSyncState.drawings_bytes,
    ChartSyncState.writer_id,
    ChartSyncState.writer_library,
    ChartSyncState.writer_openalgo,
    ChartSyncState.saved_at,
    ChartSyncState.created_at,
)

_META_COLUMNS = (
    ChartSyncDrawing.context,
    ChartSyncDrawing.pane,
    ChartSyncDrawing.instrument,
    ChartSyncDrawing.sha256,
    ChartSyncDrawing.bytes,
    ChartSyncDrawing.empty,
    ChartSyncDrawing.changed_at,
)


def _json_or(text: str | None, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        logger.warning("A stored chart setup field could not be read and was treated as empty")
        return default


def read_head(username: str, *, with_texts: bool = False) -> Head | None:
    """The head row, or None before the first stored change.

    Args:
        username: The account.
        with_texts: Also read the workspace and preferences texts. Without it
            the query names hash and bookkeeping columns only.
    """
    columns = _HEAD_COLUMNS
    if with_texts:
        columns = columns + (ChartSyncState.workspace, ChartSyncState.preferences)
    row = db_session.execute(select(*columns).where(ChartSyncState.username == username)).first()
    if row is None:
        return None
    return Head(
        username=row.username,
        store_id=row.store_id,
        revision=row.revision,
        workspace_sha=row.workspace_sha,
        workspace_context=row.workspace_context,
        workspace_panes=_json_or(row.workspace_panes, []),
        preferences_sha=row.preferences_sha,
        contexts_seen=_json_or(row.contexts_seen, {}),
        drawings_bytes=row.drawings_bytes or 0,
        writer_id=row.writer_id,
        writer_library=row.writer_library,
        writer_openalgo=row.writer_openalgo,
        saved_at=row.saved_at,
        created_at=row.created_at,
        workspace=row.workspace if with_texts else None,
        preferences=row.preferences if with_texts else None,
    )


def _meta(row) -> EntryMeta:
    return EntryMeta(
        context=row.context,
        pane=row.pane,
        instrument=row.instrument,
        sha256=row.sha256,
        bytes=row.bytes,
        empty=bool(row.empty),
        changed_at=row.changed_at,
    )


def _by_pane(keys: Iterable[Key]) -> dict[tuple[str, str], list[str]]:
    grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
    for context, pane, instrument in dict.fromkeys(keys):
        grouped[(context, pane)].append(instrument)
    return grouped


def _chunks(items: list[str]) -> Iterable[list[str]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


def read_entry_meta(
    username: str,
    *,
    contexts: Iterable[str] | None = None,
    panes: Iterable[str] | None = None,
    keys: Iterable[Key] | None = None,
    non_empty_only: bool = False,
) -> list[EntryMeta]:
    """Drawings rows without their documents, in key order.

    Args:
        username: The account.
        contexts: Only these contexts.
        panes: Only these pane ids.
        keys: Only these (context, pane, instrument) keys, read with one IN
            query per (context, pane).
        non_empty_only: Leave out empty documents.
    """
    base = select(*_META_COLUMNS).where(ChartSyncDrawing.username == username)
    if contexts is not None:
        base = base.where(ChartSyncDrawing.context.in_(list(contexts)))
    if panes is not None:
        base = base.where(ChartSyncDrawing.pane.in_(list(panes)))
    if non_empty_only:
        base = base.where(ChartSyncDrawing.empty.is_(False))
    order = (ChartSyncDrawing.context, ChartSyncDrawing.pane, ChartSyncDrawing.instrument)
    if keys is None:
        return [_meta(row) for row in db_session.execute(base.order_by(*order)).all()]
    found: list[EntryMeta] = []
    for (context, pane), instruments in _by_pane(keys).items():
        for chunk in _chunks(instruments):
            statement = base.where(
                ChartSyncDrawing.context == context,
                ChartSyncDrawing.pane == pane,
                ChartSyncDrawing.instrument.in_(chunk),
            )
            found.extend(_meta(row) for row in db_session.execute(statement).all())
    return found


def read_entry_shas(username: str, keys: Iterable[Key]) -> dict[Key, str]:
    """The stored SHA-256 of each named entry that exists."""
    return {meta.key: meta.sha256 for meta in read_entry_meta(username, keys=keys)}


def read_entry_texts(username: str, keys: Iterable[Key]) -> dict[Key, str]:
    """The stored documents of the named entries that exist."""
    texts: dict[Key, str] = {}
    for (context, pane), instruments in _by_pane(keys).items():
        for chunk in _chunks(instruments):
            statement = select(ChartSyncDrawing.instrument, ChartSyncDrawing.document).where(
                ChartSyncDrawing.username == username,
                ChartSyncDrawing.context == context,
                ChartSyncDrawing.pane == pane,
                ChartSyncDrawing.instrument.in_(chunk),
            )
            for row in db_session.execute(statement).all():
                texts[(context, pane, row.instrument)] = row.document
    return texts


def count_non_empty(username: str, context: str, pane: str) -> int:
    """How many non-empty documents one (context, pane) holds."""
    statement = (
        select(func.count())
        .select_from(ChartSyncDrawing)
        .where(
            ChartSyncDrawing.username == username,
            ChartSyncDrawing.context == context,
            ChartSyncDrawing.pane == pane,
            ChartSyncDrawing.empty.is_(False),
        )
    )
    return int(db_session.execute(statement).scalar() or 0)


def read_empty_before(username: str, before: datetime) -> list[EntryMeta]:
    """Empty documents unchanged since before ``before``, through the (username, changed_at) index."""
    statement = select(*_META_COLUMNS).where(
        ChartSyncDrawing.username == username,
        ChartSyncDrawing.changed_at < before,
        ChartSyncDrawing.empty.is_(True),
    )
    return [
        _meta(row)
        for row in db_session.execute(statement.order_by(ChartSyncDrawing.changed_at)).all()
    ]


def _head_values(head: HeadWrite) -> dict:
    values = {
        "contexts_seen": head.contexts_seen,
        "drawings_bytes": head.drawings_bytes,
        "writer_id": head.writer_id,
        "writer_library": head.writer_library,
        "writer_openalgo": head.writer_openalgo,
        "saved_at": head.saved_at,
    }
    if head.workspace is not None:
        values.update(
            workspace=head.workspace.text,
            workspace_sha=head.workspace.sha,
            workspace_context=head.workspace.context,
            workspace_panes=head.workspace.panes,
        )
    if head.preferences is not None:
        values.update(preferences=head.preferences.text, preferences_sha=head.preferences.sha)
    return values


def _drawing_key(username: str, context: str, pane: str):
    return (
        ChartSyncDrawing.username == username,
        ChartSyncDrawing.context == context,
        ChartSyncDrawing.pane == pane,
    )


def write_save(
    username: str,
    expected_revision: int,
    *,
    head: HeadWrite,
    upserts: list[EntryWrite],
    deletes: list[Key],
    delete_contexts: list[str],
) -> bool:
    """Store one save in one transaction, if the head is still at ``expected_revision``.

    The head's compare-and-set runs first: an ``INSERT`` with a new store id
    when ``expected_revision`` is 0 (its ``IntegrityError`` is a lost race),
    otherwise ``UPDATE ... SET revision = revision + 1 WHERE revision =
    :expected``. Then the context deletes, the deletes and the upserts, then
    the commit. Every writer of these rows passes the same compare-and-set
    first, so what the caller read before it still holds while it writes.

    Returns:
        True when the save was stored at ``expected_revision + 1``; False when
        another save got there first, in which case nothing was changed.
    """
    session = db_session
    values = _head_values(head)
    no_sync = {"synchronize_session": False}
    try:
        if expected_revision == 0:
            session.execute(
                insert(ChartSyncState).values(
                    username=username,
                    store_id=secrets.token_hex(8),
                    revision=1,
                    created_at=head.saved_at,
                    **values,
                )
            )
        else:
            result = session.execute(
                update(ChartSyncState)
                .where(
                    ChartSyncState.username == username,
                    ChartSyncState.revision == expected_revision,
                )
                .values(revision=ChartSyncState.revision + 1, **values)
                .execution_options(**no_sync)
            )
            if result.rowcount != 1:
                session.rollback()
                return False

        contexts = list(dict.fromkeys(delete_contexts))
        if contexts:
            session.execute(
                delete(ChartSyncDrawing)
                .where(
                    ChartSyncDrawing.username == username, ChartSyncDrawing.context.in_(contexts)
                )
                .execution_options(**no_sync)
            )
        for (context, pane), instruments in _by_pane(deletes).items():
            for chunk in _chunks(instruments):
                session.execute(
                    delete(ChartSyncDrawing)
                    .where(
                        *_drawing_key(username, context, pane),
                        ChartSyncDrawing.instrument.in_(chunk),
                    )
                    .execution_options(**no_sync)
                )
        for entry in upserts:
            columns = {
                "document": entry.document,
                "sha256": entry.sha256,
                "bytes": entry.bytes,
                "empty": entry.empty,
                "changed_at": entry.changed_at,
            }
            result = session.execute(
                update(ChartSyncDrawing)
                .where(
                    *_drawing_key(username, entry.context, entry.pane),
                    ChartSyncDrawing.instrument == entry.instrument,
                )
                .values(**columns)
                .execution_options(**no_sync)
            )
            if result.rowcount == 0:
                session.execute(
                    insert(ChartSyncDrawing).values(
                        username=username,
                        context=entry.context,
                        pane=entry.pane,
                        instrument=entry.instrument,
                        **columns,
                    )
                )
        session.commit()
        return True
    except IntegrityError:
        # Another save inserted the head (or a row) first: a lost race, retried
        # by the caller from a fresh read.
        session.rollback()
        return False
    except Exception:
        session.rollback()
        raise


def touch_context(username: str, revision: int, contexts_seen: str) -> bool:
    """Record when contexts were on screen, keeping the revision.

    Returns:
        False when the head moved on (or does not exist) and nothing was written.
    """
    session = db_session
    try:
        result = session.execute(
            update(ChartSyncState)
            .where(ChartSyncState.username == username, ChartSyncState.revision == revision)
            .values(contexts_seen=contexts_seen)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            session.rollback()
            return False
        session.commit()
        return True
    except Exception:
        session.rollback()
        raise
