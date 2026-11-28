# database/chart_sync_db.py
"""The chart setup store: what the web's /trading last saved, for devices to read.

Two tables in ``openalgo.db``:

- ``chart_sync_state``, one row per user (the head): the on-screen workspace as
  canonical JSON with its fingerprint, the on-screen context and its panes, the
  preferences, the custom indicator ids, the revision and the store id, and
  the bookkeeping a save needs (which contexts were on screen when, which were
  pruned, the secrets rule the texts were scrubbed with).
- ``chart_sync_drawings``, one row per drawings document, keyed by user,
  context, pane and instrument.

**A save holds the write lock from its first read to its commit.**
:func:`save_transaction` turns the driver's own transaction handling off and
emits ``BEGIN IMMEDIATE`` on SQLite (``SELECT ... FOR UPDATE`` of the head on
other dialects) before anything is read, so two saves in one process queue
instead of one losing. The wait goes through the cooperative retry of
``database/__init__.py``, which yields to eventlet. Taking the lock first also
avoids the deferred transaction that read and then cannot write
(``SQLITE_BUSY_SNAPSHOT``), which that retry would spin on for its whole
budget. The head's compare-and-set (:func:`write_save`) stays as a guard.

**A save costs what it names.** The entries are written with one Core
executemany upsert; every reader a save or a device's 304 needs selects named
columns and never a stored text; ``drawings_bytes`` is copied from a ``SUM``
taken after the writes, for diagnostics only.

Every function that is not handed a connection opens one of its own and closes
it before returning (NullPool), so nothing here holds a descriptor past the
call. ``db_session`` is kept for ``Base.query`` and is registered in
``utils/db_sessions`` for the app teardown.

Nothing here is secret: private names and every credential the server holds
are removed before storage (``utils/chart_sync/document.py``), so no column is
encrypted and the pepper rotations do not touch these tables.
"""

from __future__ import annotations

import json
import os
import secrets
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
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
    case,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.chart_sync.document import SCRUB_VERSION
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
    custom_ids = Column(Text, nullable=True)
    custom_ids_sha = Column(String(64), nullable=True)
    # A row written before the column existed was scrubbed with rule 1.
    scrub_version = Column(Integer, nullable=False, default=SCRUB_VERSION, server_default="1")
    contexts_seen = Column(Text, nullable=False, default="{}")
    contexts_pruned = Column(Text, nullable=False, default="{}", server_default="{}")
    drawings_bytes = Column(Integer, nullable=False, default=0)
    writer_id = Column(String(32), nullable=True)
    writer_library = Column(String(16), nullable=True)
    writer_openalgo = Column(String(16), nullable=True)
    saved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=True)


class ChartSyncDrawing(Base):
    """One drawings document of one instrument, in one pane of one context."""

    __tablename__ = "chart_sync_drawings"
    __table_args__ = (
        Index("ix_chart_sync_drawings_user_changed", "username", "changed_at"),
        # Serves SELECT SUM(bytes) ... WHERE username = ? AND NOT empty from the index alone.
        Index("ix_chart_sync_drawings_user_empty_bytes", "username", "empty", "bytes"),
    )

    username = Column(String(255), primary_key=True)
    context = Column(String(24), primary_key=True)
    pane = Column(String(32), primary_key=True)
    instrument = Column(String(200), primary_key=True)
    document = Column(Text, nullable=False)
    sha256 = Column(String(64), nullable=False)
    bytes = Column(Integer, nullable=False)
    empty = Column(Boolean, nullable=False)
    scrub_version = Column(Integer, nullable=False, default=SCRUB_VERSION, server_default="1")
    changed_at = Column(DateTime, nullable=False)


@dataclass(frozen=True)
class Head:
    """The head row. The texts only when asked for."""

    username: str
    store_id: str
    revision: int
    workspace_sha: str | None
    workspace_context: str | None
    workspace_panes: list[dict]
    preferences_sha: str | None
    custom_ids_sha: str | None
    scrub_version: int
    contexts_seen: dict[str, str]
    contexts_pruned: dict[str, str]
    drawings_bytes: int
    writer_id: str | None
    writer_library: str | None
    writer_openalgo: str | None
    saved_at: datetime | None
    created_at: datetime | None
    workspace: str | None = None
    preferences: str | None = None
    custom_ids: str | None = None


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
    scrub_version: int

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
    scrub_version: int = SCRUB_VERSION

    @property
    def key(self) -> Key:
        return (self.context, self.pane, self.instrument)


@dataclass(frozen=True)
class PartWrite:
    """A new text for one head part, with its SHA-256."""

    text: str
    sha: str


@dataclass(frozen=True)
class HeadWrite:
    """What a stored change writes to the head. A field left None keeps what is stored.

    ``store_id`` is used only when the head is inserted.
    """

    saved_at: datetime
    contexts_seen: str
    contexts_pruned: str
    writer_id: str | None
    writer_library: str | None
    writer_openalgo: str | None
    store_id: str | None = None
    workspace: str | None = None
    workspace_panes: str | None = None
    workspace_sha: str | None = None
    workspace_context: str | None = None
    preferences: PartWrite | None = None
    custom_ids: PartWrite | None = None


@dataclass(frozen=True)
class RescrubWrite:
    """A drawings row scrubbed again, written only if it still holds ``old_sha256``."""

    context: str
    pane: str
    instrument: str
    old_sha256: str
    document: str
    sha256: str
    bytes: int
    empty: bool


@dataclass(frozen=True)
class HeadRescrub:
    """The head's texts scrubbed again, written only if nothing saved since."""

    revision: int
    old_workspace_sha: str | None
    old_preferences_sha: str | None
    old_custom_ids_sha: str | None
    workspace: str | None
    workspace_sha: str | None
    workspace_panes: str | None
    preferences: str | None
    preferences_sha: str | None
    custom_ids: str | None
    custom_ids_sha: str | None


#: Columns added after the first build of these tables, and how each is added to
#: a table that already has rows: a row written before ``scrub_version``
#: existed records rule 1, so it is scrubbed again on its next read.
ADDED_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "chart_sync_state": (
        ("custom_ids", "TEXT"),
        ("custom_ids_sha", "VARCHAR(64)"),
        ("scrub_version", "INTEGER NOT NULL DEFAULT 1"),
        ("contexts_pruned", "TEXT NOT NULL DEFAULT '{}'"),
    ),
    "chart_sync_drawings": (("scrub_version", "INTEGER NOT NULL DEFAULT 1"),),
}


def schema_parts(target_engine=None) -> dict[str, bool]:
    """Each table, added column and index of the store, True when it is missing.

    Read from the database's own catalogue (``sqlite_master`` and
    ``PRAGMA table_info`` on SQLite), never from the models.
    """
    from sqlalchemy import inspect

    inspector = inspect(target_engine or engine)
    tables = set(inspector.get_table_names())
    missing: dict[str, bool] = {}
    for table in (ChartSyncState.__table__, ChartSyncDrawing.__table__):
        present = table.name in tables
        missing[table.name] = not present
        columns = (
            {column["name"] for column in inspector.get_columns(table.name)} if present else set()
        )
        for name, _ddl in ADDED_COLUMNS[table.name]:
            missing[f"{table.name}.{name}"] = name not in columns
        indexes = (
            {index["name"] for index in inspector.get_indexes(table.name)} if present else set()
        )
        for index in sorted(table.indexes, key=lambda item: item.name):
            missing[index.name] = index.name not in indexes
    return missing


def ensure_schema(target_engine=None) -> list[str]:
    """Create what is missing: the tables, the columns added since, the indexes.

    Idempotent. Used at startup (:func:`init_db`) and by
    ``upgrade/migrate_chart_sync.py``, so an install that never runs the
    migration still gets every part, and one that does gets the same.

    Returns:
        The names of the parts it created, in :func:`schema_parts` order.
    """
    from sqlalchemy import text

    target = target_engine or engine
    missing = schema_parts(target)
    created = [name for name, absent in missing.items() if absent]
    if not created:
        return []
    for table in (ChartSyncState.__table__, ChartSyncDrawing.__table__):
        if missing[table.name]:
            table.create(target, checkfirst=True)
            continue
        with target.begin() as conn:
            for name, ddl in ADDED_COLUMNS[table.name]:
                if missing[f"{table.name}.{name}"]:
                    conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {name} {ddl}"))
        for index in table.indexes:
            if missing[index.name]:
                index.create(target, checkfirst=True)
    return created


def init_db() -> None:
    """Create the two tables, the columns added since and the indexes when missing.

    Runs at startup from ``app.py``'s ``db_init_functions`` ("Chart Sync DB"),
    so ``install.sh``, ``install-multi.sh`` and a plain ``git pull`` and
    restart, none of which runs ``migrate_all.py``, still get them.
    """
    from database.db_init_helper import init_db_with_logging

    init_db_with_logging(Base, engine, "Chart Sync DB", logger)
    added = ensure_schema(engine)
    if added:
        logger.info(f"Chart Sync DB: added {', '.join(added)}")


def new_store_id() -> str:
    """A fresh store id: 16 random hex characters."""
    return secrets.token_hex(8)


@contextmanager
def _connection(conn: Connection | None) -> Iterator[Connection]:
    """The caller's connection, or one of our own closed on the way out."""
    if conn is not None:
        yield conn
        return
    with engine.connect() as own:
        yield own


@contextmanager
def save_transaction(username: str) -> Iterator[Connection]:
    """One save's transaction, holding the write lock from its first read.

    On SQLite the driver's own transaction handling is turned off for this
    connection and ``BEGIN IMMEDIATE`` is emitted at once, so the reads that
    follow already hold the write lock; the wait for it goes through the
    cooperative retry. On another dialect the head row is read ``FOR UPDATE``.

    The transaction commits when the block ends normally (unless the caller
    rolled it back) and rolls back on an exception. The connection is closed
    either way.

    Yields:
        The connection every read and write of the save runs on.
    """
    conn = engine.connect()
    try:
        if conn.dialect.name == "sqlite":
            conn.connection.driver_connection.isolation_level = None
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.execute(
                select(ChartSyncState.username)
                .where(ChartSyncState.username == username)
                .with_for_update()
            )
        yield conn
        if conn.in_transaction():
            conn.commit()
    except BaseException:
        if conn.in_transaction():
            conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def read_snapshot() -> Iterator[Connection]:
    """Several reads that see one committed state (a read transaction).

    A device's reply reads the head, the chosen entries' metadata and then
    their texts; between two plain reads a save could land, and the texts
    would no longer be the ones the ETag names. On SQLite this is a deferred
    ``BEGIN`` that only ever reads, so it never asks for the write lock and
    never holds one. It is always rolled back.

    Yields:
        The connection to read on.
    """
    conn = engine.connect()
    try:
        if conn.dialect.name == "sqlite":
            conn.connection.driver_connection.isolation_level = None
            conn.exec_driver_sql("BEGIN")
        yield conn
    finally:
        try:
            if conn.in_transaction():
                conn.rollback()
        finally:
            conn.close()


_HEAD_COLUMNS = (
    ChartSyncState.username,
    ChartSyncState.store_id,
    ChartSyncState.revision,
    ChartSyncState.workspace_sha,
    ChartSyncState.workspace_context,
    ChartSyncState.workspace_panes,
    ChartSyncState.preferences_sha,
    ChartSyncState.custom_ids_sha,
    ChartSyncState.scrub_version,
    ChartSyncState.contexts_seen,
    ChartSyncState.contexts_pruned,
    ChartSyncState.drawings_bytes,
    ChartSyncState.writer_id,
    ChartSyncState.writer_library,
    ChartSyncState.writer_openalgo,
    ChartSyncState.saved_at,
    ChartSyncState.created_at,
)

_TEXT_COLUMNS = (ChartSyncState.workspace, ChartSyncState.preferences, ChartSyncState.custom_ids)

_META_COLUMNS = (
    ChartSyncDrawing.context,
    ChartSyncDrawing.pane,
    ChartSyncDrawing.instrument,
    ChartSyncDrawing.sha256,
    ChartSyncDrawing.bytes,
    ChartSyncDrawing.empty,
    ChartSyncDrawing.changed_at,
    ChartSyncDrawing.scrub_version,
)


def _json_or(text: str | None, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        logger.warning("A stored chart setup field could not be read and was treated as empty")
        return default


def read_head(
    username: str, *, with_texts: bool = False, conn: Connection | None = None
) -> Head | None:
    """The head row, or None before the first stored change.

    Args:
        username: The account.
        with_texts: Also read the workspace, preferences and custom ids texts.
            Without it the query names hash and bookkeeping columns only.
        conn: Read on this connection (a save's transaction); otherwise on a
            connection of its own.
    """
    columns = _HEAD_COLUMNS + (_TEXT_COLUMNS if with_texts else ())
    with _connection(conn) as c:
        row = c.execute(select(*columns).where(ChartSyncState.username == username)).first()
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
        custom_ids_sha=row.custom_ids_sha,
        scrub_version=int(row.scrub_version or 1),
        contexts_seen=_json_or(row.contexts_seen, {}),
        contexts_pruned=_json_or(row.contexts_pruned, {}),
        drawings_bytes=row.drawings_bytes or 0,
        writer_id=row.writer_id,
        writer_library=row.writer_library,
        writer_openalgo=row.writer_openalgo,
        saved_at=row.saved_at,
        created_at=row.created_at,
        workspace=row.workspace if with_texts else None,
        preferences=row.preferences if with_texts else None,
        custom_ids=row.custom_ids if with_texts else None,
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
        scrub_version=int(row.scrub_version or 1),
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
    keys: Iterable[Key] | None = None,
    contexts: Iterable[str] | None = None,
    panes: Iterable[str] | None = None,
    non_empty_only: bool = False,
    empty_only: bool = False,
    changed_before: datetime | None = None,
    oldest_first: bool = False,
    limit: int | None = None,
    offset: int = 0,
    conn: Connection | None = None,
) -> list[EntryMeta]:
    """Drawings rows without their documents.

    Args:
        username: The account.
        keys: Only these (context, pane, instrument) keys, read with one IN
            query per (context, pane).
        contexts: Only these contexts.
        panes: Only these pane ids.
        non_empty_only: Leave out empty documents.
        empty_only: Only empty documents.
        changed_before: Only rows whose content last changed before this.
        oldest_first: Oldest ``changed_at`` first (then key order), for
            eviction and pruning; otherwise key order.
        limit: At most this many rows (not with ``keys``).
        offset: Skip this many rows first, to page through candidates.
        conn: Read on this connection; otherwise on one of its own.
    """
    base = select(*_META_COLUMNS).where(ChartSyncDrawing.username == username)
    if contexts is not None:
        base = base.where(ChartSyncDrawing.context.in_(list(contexts)))
    if panes is not None:
        base = base.where(ChartSyncDrawing.pane.in_(list(panes)))
    if non_empty_only:
        base = base.where(ChartSyncDrawing.empty.is_(False))
    if empty_only:
        base = base.where(ChartSyncDrawing.empty.is_(True))
    if changed_before is not None:
        base = base.where(ChartSyncDrawing.changed_at < changed_before)
    order = (ChartSyncDrawing.context, ChartSyncDrawing.pane, ChartSyncDrawing.instrument)
    if oldest_first:
        order = (ChartSyncDrawing.changed_at, *order)
    with _connection(conn) as c:
        if keys is None:
            statement = base.order_by(*order)
            if limit is not None:
                statement = statement.limit(limit)
            if offset:
                statement = statement.offset(offset)
            return [_meta(row) for row in c.execute(statement).all()]
        found: list[EntryMeta] = []
        for (context, pane), instruments in _by_pane(keys).items():
            for chunk in _chunks(instruments):
                statement = base.where(
                    ChartSyncDrawing.context == context,
                    ChartSyncDrawing.pane == pane,
                    ChartSyncDrawing.instrument.in_(chunk),
                )
                found.extend(_meta(row) for row in c.execute(statement).all())
        return found


def read_entry_texts(
    username: str, keys: Iterable[Key], *, conn: Connection | None = None
) -> dict[Key, str]:
    """The stored documents of the named entries that exist."""
    texts: dict[Key, str] = {}
    with _connection(conn) as c:
        for (context, pane), instruments in _by_pane(keys).items():
            for chunk in _chunks(instruments):
                statement = select(ChartSyncDrawing.instrument, ChartSyncDrawing.document).where(
                    ChartSyncDrawing.username == username,
                    ChartSyncDrawing.context == context,
                    ChartSyncDrawing.pane == pane,
                    ChartSyncDrawing.instrument.in_(chunk),
                )
                for row in c.execute(statement).all():
                    texts[(context, pane, row.instrument)] = row.document
    return texts


def _non_empty_sum(username: str):
    return (
        select(func.coalesce(func.sum(ChartSyncDrawing.bytes), 0))
        .where(ChartSyncDrawing.username == username, ChartSyncDrawing.empty.is_(False))
        .scalar_subquery()
    )


def non_empty_bytes(conn: Connection, username: str) -> int:
    """``SUM(bytes)`` of the user's non-empty documents, read on ``conn``.

    Inside a save's transaction this is exact for the decision the save makes.
    """
    return int(conn.execute(select(_non_empty_sum(username))).scalar() or 0)


def count_non_empty(conn: Connection, username: str, context: str, pane: str) -> int:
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
    return int(conn.execute(statement).scalar() or 0)


def context_totals(
    conn: Connection, username: str, contexts: Sequence[str]
) -> dict[str, tuple[int, int]]:
    """Per context that has rows: (rows, bytes of its non-empty documents)."""
    if not contexts:
        return {}
    statement = (
        select(
            ChartSyncDrawing.context,
            func.count(),
            func.coalesce(
                func.sum(
                    case((ChartSyncDrawing.empty.is_(False), ChartSyncDrawing.bytes), else_=0)
                ),
                0,
            ),
        )
        .where(
            ChartSyncDrawing.username == username,
            ChartSyncDrawing.context.in_(list(contexts)),
        )
        .group_by(ChartSyncDrawing.context)
    )
    return {row[0]: (int(row[1]), int(row[2])) for row in conn.execute(statement).all()}


def _upsert_statement(conn: Connection):
    """One INSERT ... ON CONFLICT DO UPDATE for every row, chosen by dialect."""
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    else:
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    statement = dialect_insert(ChartSyncDrawing.__table__)
    replaced = ("document", "sha256", "bytes", "empty", "scrub_version", "changed_at")
    return statement.on_conflict_do_update(
        index_elements=["username", "context", "pane", "instrument"],
        set_={name: statement.excluded[name] for name in replaced},
    )


def _head_values(head: HeadWrite) -> dict:
    values = {
        "contexts_seen": head.contexts_seen,
        "contexts_pruned": head.contexts_pruned,
        "writer_id": head.writer_id,
        "writer_library": head.writer_library,
        "writer_openalgo": head.writer_openalgo,
        "saved_at": head.saved_at,
    }
    if head.workspace is not None:
        values.update(workspace=head.workspace, workspace_panes=head.workspace_panes)
    if head.workspace_sha is not None:
        values["workspace_sha"] = head.workspace_sha
    if head.workspace_context is not None:
        values["workspace_context"] = head.workspace_context
    if head.preferences is not None:
        values.update(preferences=head.preferences.text, preferences_sha=head.preferences.sha)
    if head.custom_ids is not None:
        values.update(custom_ids=head.custom_ids.text, custom_ids_sha=head.custom_ids.sha)
    return values


def _delete_keys(conn: Connection, username: str, keys: Iterable[Key]) -> None:
    for (context, pane), instruments in _by_pane(keys).items():
        for chunk in _chunks(instruments):
            conn.execute(
                delete(ChartSyncDrawing).where(
                    ChartSyncDrawing.username == username,
                    ChartSyncDrawing.context == context,
                    ChartSyncDrawing.pane == pane,
                    ChartSyncDrawing.instrument.in_(chunk),
                )
            )


def _refresh_drawings_bytes(conn: Connection, username: str) -> None:
    conn.execute(
        update(ChartSyncState)
        .where(ChartSyncState.username == username)
        .values(drawings_bytes=_non_empty_sum(username))
    )


def write_save(
    conn: Connection,
    username: str,
    expected_revision: int,
    *,
    head: HeadWrite,
    upserts: Sequence[EntryWrite],
    deletes: Sequence[Key],
    delete_contexts: Sequence[str],
) -> bool:
    """Write one save inside :func:`save_transaction`, if the head is still at ``expected_revision``.

    The head's compare-and-set runs first: an ``INSERT`` with ``head.store_id``
    when ``expected_revision`` is 0 (its ``IntegrityError`` is a lost race),
    otherwise ``UPDATE ... SET revision = revision + 1 WHERE revision =
    :expected``. Then the context deletes, the key deletes, the upserts as one
    executemany statement, and ``drawings_bytes`` from a ``SUM`` taken after
    them. Nothing is committed here; the transaction does that.

    Returns:
        True when the save is written at ``expected_revision + 1``; False when
        the compare-and-set found another revision, in which case nothing was
        written and the caller rolls back.
    """
    values = _head_values(head)
    if expected_revision == 0:
        try:
            conn.execute(
                insert(ChartSyncState).values(
                    username=username,
                    store_id=head.store_id or new_store_id(),
                    revision=1,
                    scrub_version=SCRUB_VERSION,
                    drawings_bytes=0,
                    created_at=head.saved_at,
                    **values,
                )
            )
        except IntegrityError:
            return False
    else:
        result = conn.execute(
            update(ChartSyncState)
            .where(
                ChartSyncState.username == username,
                ChartSyncState.revision == expected_revision,
            )
            .values(revision=ChartSyncState.revision + 1, **values)
        )
        if result.rowcount != 1:
            return False

    contexts = list(dict.fromkeys(delete_contexts))
    if contexts:
        conn.execute(
            delete(ChartSyncDrawing).where(
                ChartSyncDrawing.username == username, ChartSyncDrawing.context.in_(contexts)
            )
        )
    _delete_keys(conn, username, deletes)
    if upserts:
        conn.execute(
            _upsert_statement(conn),
            [
                {
                    "username": username,
                    "context": entry.context,
                    "pane": entry.pane,
                    "instrument": entry.instrument,
                    "document": entry.document,
                    "sha256": entry.sha256,
                    "bytes": entry.bytes,
                    "empty": entry.empty,
                    "scrub_version": entry.scrub_version,
                    "changed_at": entry.changed_at,
                }
                for entry in upserts
            ],
        )
    _refresh_drawings_bytes(conn, username)
    return True


def touch_context(username: str, revision: int, contexts_seen: str) -> bool:
    """Record when contexts were on screen, keeping the revision.

    Returns:
        False when the head moved on (or does not exist) and nothing was written.
    """
    with engine.begin() as conn:
        result = conn.execute(
            update(ChartSyncState)
            .where(ChartSyncState.username == username, ChartSyncState.revision == revision)
            .values(contexts_seen=contexts_seen)
        )
        return result.rowcount == 1


def rescrub_rows(username: str, rows: Sequence[RescrubWrite], head: HeadRescrub | None) -> bool:
    """Write texts scrubbed with the current rule, keeping the revision.

    One short transaction of its own, under the write lock like a save. Each
    row is written only if it still holds the text that was scrubbed
    (``old_sha256``), and the head only if no save landed since, so a rescrub
    never overwrites a newer save. Every written row and the head record
    :data:`SCRUB_VERSION`; ``changed_at`` is unchanged.

    Returns:
        True when every row and the head were written; False when a save got
        there first for any of them (those were left as the save wrote them).
    """
    complete = True
    with save_transaction(username) as conn:
        for row in rows:
            result = conn.execute(
                update(ChartSyncDrawing)
                .where(
                    ChartSyncDrawing.username == username,
                    ChartSyncDrawing.context == row.context,
                    ChartSyncDrawing.pane == row.pane,
                    ChartSyncDrawing.instrument == row.instrument,
                    ChartSyncDrawing.sha256 == row.old_sha256,
                )
                .values(
                    document=row.document,
                    sha256=row.sha256,
                    bytes=row.bytes,
                    empty=row.empty,
                    scrub_version=SCRUB_VERSION,
                )
            )
            complete = complete and result.rowcount == 1
        if head is not None:
            result = conn.execute(
                update(ChartSyncState)
                .where(
                    ChartSyncState.username == username,
                    ChartSyncState.revision == head.revision,
                    ChartSyncState.workspace_sha.is_not_distinct_from(head.old_workspace_sha),
                    ChartSyncState.preferences_sha.is_not_distinct_from(head.old_preferences_sha),
                    ChartSyncState.custom_ids_sha.is_not_distinct_from(head.old_custom_ids_sha),
                )
                .values(
                    workspace=head.workspace,
                    workspace_sha=head.workspace_sha,
                    workspace_panes=head.workspace_panes,
                    preferences=head.preferences,
                    preferences_sha=head.preferences_sha,
                    custom_ids=head.custom_ids,
                    custom_ids_sha=head.custom_ids_sha,
                    scrub_version=SCRUB_VERSION,
                )
            )
            complete = complete and result.rowcount == 1
        _refresh_drawings_bytes(conn, username)
    return complete
