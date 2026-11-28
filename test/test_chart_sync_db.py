"""The chart setup store: a head row per user and a row per drawings document.

A save runs inside ``save_transaction``, which takes SQLite's write lock with
``BEGIN IMMEDIATE`` before it reads anything, so saves queue instead of
losing; the head's compare-and-set stays as a guard, and a write that loses
it changes no row in either table. The entries are written with one
executemany upsert, ``drawings_bytes`` is copied from a ``SUM`` after every
write, and the reads a save or a device's 304 needs select hashes and sizes,
never a stored text.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.chart_sync.document import SCRUB_VERSION, canonical_json, sha256_hex

USER = "trader"
T0 = datetime(2026, 11, 28, 11, 12, 40)
TEXT_COLUMN = re.compile(
    r"\b(chart_sync_state\.(workspace|preferences|custom_ids)|chart_sync_drawings\.document)\b(?!_)"
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    from database import chart_sync_db

    engine = create_db_engine(f"sqlite:///{tmp_path / 'openalgo.db'}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    chart_sync_db.init_db()
    yield chart_sync_db
    session.remove()
    engine.dispose()


@pytest.fixture
def statements(db):
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    yield seen
    event.remove(db.engine, "before_cursor_execute", record)


def _doc(*ids: str) -> str:
    return canonical_json({"version": 2, "drawings": [{"id": i, "tool": "trendline"} for i in ids]})


def _entry(db, context, pane, instrument, text, when=T0, scrub_version=SCRUB_VERSION):
    return db.EntryWrite(
        context=context,
        pane=pane,
        instrument=instrument,
        document=text,
        sha256=sha256_hex(text),
        bytes=len(text),
        empty=json.loads(text)["drawings"] == [],
        changed_at=when,
        scrub_version=scrub_version,
    )


WORKSPACE = '{"activePaneId":"p0","panes":[]}'


def _head(db, *, when=T0, workspace=None, context=None, preferences=None, custom_ids=None):
    return db.HeadWrite(
        saved_at=when,
        contexts_seen=canonical_json({"grid": "2026-11-28T11:12:40Z"}),
        contexts_pruned="{}",
        writer_id="q2Jx0bE1n9wYxk3a",
        writer_library="2.7.5",
        writer_openalgo="2.0.3.7",
        store_id="7f3a9c01b2d4e6f8",
        workspace=workspace,
        workspace_panes=(
            canonical_json([{"id": "p0", "instrument": "NSE:INFY"}]) if workspace else None
        ),
        workspace_sha=sha256_hex(workspace) if workspace else None,
        workspace_context=context or ("grid" if workspace else None),
        preferences=preferences,
        custom_ids=custom_ids,
    )


def _save(db, expected, *, head=None, upserts=(), deletes=(), delete_contexts=()):
    with db.save_transaction(USER) as tx:
        ok = db.write_save(
            tx,
            USER,
            expected,
            head=head or _head(db),
            upserts=list(upserts),
            deletes=list(deletes),
            delete_contexts=list(delete_contexts),
        )
        if not ok:
            tx.rollback()
    return ok


def _dump(db):
    """Every row of both tables, for comparing before and after."""
    with db.engine.connect() as conn:
        state = [tuple(row) for row in conn.execute(select(db.ChartSyncState.__table__)).all()]
        drawings = sorted(
            tuple(row) for row in conn.execute(select(db.ChartSyncDrawing.__table__)).all()
        )
    return state, drawings


def _sum(db) -> int:
    with db.engine.connect() as conn:
        return db.non_empty_bytes(conn, USER)


def _first_save(db):
    assert _save(
        db,
        0,
        head=_head(db, workspace=WORKSPACE),
        upserts=[
            _entry(db, "grid", "p0", "NSE:INFY", _doc("d1")),
            _entry(db, "grid", "p0", "NSE:SBIN", _doc()),
        ],
    )


def test_a_first_save_inserts_the_head_with_its_store_id(db):
    assert db.read_head(USER) is None

    _first_save(db)

    head = db.read_head(USER)
    assert head.store_id == "7f3a9c01b2d4e6f8"
    assert head.revision == 1
    assert head.workspace_context == "grid"
    assert head.workspace_panes == [{"id": "p0", "instrument": "NSE:INFY"}]
    assert head.workspace_sha == sha256_hex(WORKSPACE)
    assert head.preferences_sha is None
    assert head.custom_ids_sha is None
    assert head.scrub_version == SCRUB_VERSION
    assert head.contexts_seen == {"grid": "2026-11-28T11:12:40Z"}
    assert head.contexts_pruned == {}
    assert head.drawings_bytes == len(_doc("d1"))
    assert head.writer_id == "q2Jx0bE1n9wYxk3a"
    assert head.writer_library == "2.7.5"
    assert head.writer_openalgo == "2.0.3.7"
    assert head.saved_at == T0
    assert head.created_at == T0
    assert head.workspace is None and head.preferences is None and head.custom_ids is None

    metas = {m.key: m for m in db.read_entry_meta(USER)}
    assert metas[("grid", "p0", "NSE:SBIN")].empty is True
    assert metas[("grid", "p0", "NSE:INFY")].bytes == len(_doc("d1"))
    assert metas[("grid", "p0", "NSE:INFY")].changed_at == T0
    assert metas[("grid", "p0", "NSE:INFY")].scrub_version == SCRUB_VERSION


def test_new_store_ids_are_sixteen_random_hex_characters(db):
    ids = {db.new_store_id() for _ in range(50)}
    assert len(ids) == 50
    assert all(re.fullmatch(r"[0-9a-f]{16}", value) for value in ids)


def test_two_heads_cannot_be_inserted_and_the_loser_writes_nothing(db):
    _first_save(db)
    before = _dump(db)

    assert not _save(
        db,
        0,
        head=_head(db, workspace='{"other":1}'),
        upserts=[_entry(db, "grid", "p1", "NSE:TCS", _doc("d9"))],
    )

    assert _dump(db) == before


def test_an_update_at_the_stored_revision_moves_it_by_one_and_lands_the_rows(db):
    _first_save(db)
    later = T0 + timedelta(minutes=5)

    assert _save(
        db,
        1,
        head=_head(db, when=later),
        upserts=[
            _entry(db, "grid", "p0", "NSE:INFY", _doc("d1", "d2"), later),
            _entry(db, "grid", "p1", "NSE:TCS", _doc("d3"), later),
        ],
        deletes=[("grid", "p0", "NSE:SBIN")],
    )

    head = db.read_head(USER)
    assert head.revision == 2
    assert head.store_id == "7f3a9c01b2d4e6f8"
    assert head.saved_at == later
    assert head.created_at == T0
    # Fields the write did not name keep what is stored.
    assert head.workspace_sha == sha256_hex(WORKSPACE)
    assert head.workspace_context == "grid"
    texts = db.read_entry_texts(
        USER, [("grid", "p0", "NSE:INFY"), ("grid", "p1", "NSE:TCS"), ("grid", "p0", "NSE:SBIN")]
    )
    assert texts == {
        ("grid", "p0", "NSE:INFY"): _doc("d1", "d2"),
        ("grid", "p1", "NSE:TCS"): _doc("d3"),
    }
    assert {m.key: m.changed_at for m in db.read_entry_meta(USER)}[("grid", "p0", "NSE:INFY")] == (
        later
    )
    assert head.drawings_bytes == len(_doc("d1", "d2")) + len(_doc("d3"))


def test_a_context_change_alone_writes_the_context_and_its_fingerprint(db):
    _first_save(db)
    head = _head(db, context="ws:0c4e7d21a9b3f655")
    head = db.HeadWrite(**{**head.__dict__, "workspace_sha": "f" * 64})

    assert _save(db, 1, head=head)

    stored = db.read_head(USER, with_texts=True)
    assert stored.workspace_context == "ws:0c4e7d21a9b3f655"
    assert stored.workspace_sha == "f" * 64
    assert stored.workspace == WORKSPACE
    assert stored.workspace_panes == [{"id": "p0", "instrument": "NSE:INFY"}]


def test_a_write_that_loses_the_compare_and_set_changes_no_row_in_either_table(db):
    _first_save(db)
    assert _save(db, 1)
    before = _dump(db)

    assert not _save(
        db,
        1,
        head=_head(db, workspace='{"stale":true}'),
        upserts=[
            _entry(db, "grid", "p0", "NSE:INFY", _doc("stale")),
            _entry(db, "grid", "p3", "NSE:NEW", _doc("stale")),
        ],
        deletes=[("grid", "p0", "NSE:SBIN")],
        delete_contexts=["grid"],
    )

    assert _dump(db) == before
    assert db.read_head(USER).revision == 2


def test_reads_that_need_only_hashes_select_no_text_column(db, statements):
    _first_save(db)
    statements.clear()

    db.read_head(USER)
    db.read_entry_meta(USER)
    db.read_entry_meta(USER, contexts=["grid"], panes=["p0"])
    db.read_entry_meta(USER, keys=[("grid", "p0", "NSE:INFY")])
    db.read_entry_meta(USER, non_empty_only=True, oldest_first=True, limit=10)
    db.read_entry_meta(USER, empty_only=True, changed_before=T0 + timedelta(days=31))
    with db.engine.connect() as conn:
        db.non_empty_bytes(conn, USER)
        db.count_non_empty(conn, USER, "grid", "p0")
        db.context_totals(conn, USER, ["grid"])

    assert len(statements) == 9
    for statement in statements:
        assert statement.lstrip().upper().startswith("SELECT")
        assert not TEXT_COLUMN.search(statement), statement

    statements.clear()
    head = db.read_head(USER, with_texts=True)
    assert head.workspace == WORKSPACE
    assert any(TEXT_COLUMN.search(s) for s in statements)


def test_a_save_runs_one_upsert_statement_for_a_thousand_entries(db, statements):
    _first_save(db)
    upserts = [_entry(db, "grid", "p1", f"NSE:S{i}", _doc(f"d{i}")) for i in range(1_000)]
    statements.clear()

    started = time.perf_counter()
    assert _save(db, 1, upserts=upserts)
    elapsed = time.perf_counter() - started

    upsert_statements = [s for s in statements if "ON CONFLICT" in s.upper()]
    assert len(upsert_statements) == 1
    assert upsert_statements[0].lstrip().upper().startswith("INSERT")
    assert not any(
        s.lstrip().upper().startswith("INSERT") for s in statements if s not in upsert_statements
    )
    # Measured at about 18 ms; the ceiling catches a row-by-row write.
    assert elapsed < 0.5, elapsed
    assert len(db.read_entry_meta(USER, contexts=["grid"], panes=["p1"])) == 1_000

    # The same upsert replaces rows that exist.
    changed = [_entry(db, "grid", "p1", f"NSE:S{i}", _doc("x", f"d{i}")) for i in range(3)]
    assert _save(db, 2, upserts=changed)
    texts = db.read_entry_texts(USER, [("grid", "p1", "NSE:S0")])
    assert texts[("grid", "p1", "NSE:S0")] == _doc("x", "d0")


def test_the_lock_is_taken_before_the_read_and_readers_are_not_blocked(db):
    _first_save(db)
    inside = threading.Event()
    release = threading.Event()
    second_in = threading.Event()
    order: list[str] = []
    errors: list[BaseException] = []

    def first():
        try:
            with db.save_transaction(USER) as tx:
                head = db.read_head(USER, conn=tx)
                inside.set()
                release.wait(5)
                assert db.write_save(
                    tx,
                    USER,
                    head.revision,
                    head=_head(db),
                    upserts=[_entry(db, "grid", "p0", "NSE:A", _doc("a"))],
                    deletes=[],
                    delete_contexts=[],
                )
                order.append("first committed")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    def second():
        try:
            inside.wait(5)
            with db.save_transaction(USER) as tx:
                second_in.set()
                order.append("second read")
                head = db.read_head(USER, conn=tx)
                assert head.revision == 2
                assert db.write_save(
                    tx,
                    USER,
                    head.revision,
                    head=_head(db),
                    upserts=[_entry(db, "grid", "p0", "NSE:B", _doc("b"))],
                    deletes=[],
                    delete_contexts=[],
                )
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    one = threading.Thread(target=first, name="chart-sync-test-first")
    two = threading.Thread(target=second, name="chart-sync-test-second")
    one.start()
    two.start()
    assert inside.wait(5)
    # The second save waits at BEGIN IMMEDIATE, before it has read anything.
    assert not second_in.wait(0.4)
    # A plain reader is not held up by the write lock (WAL).
    started = time.perf_counter()
    assert db.read_head(USER).revision == 1
    assert time.perf_counter() - started < 0.3
    release.set()
    one.join(10)
    two.join(10)

    assert errors == []
    assert order == ["first committed", "second read"]
    assert db.read_head(USER).revision == 3
    assert {m.instrument for m in db.read_entry_meta(USER)} >= {"NSE:A", "NSE:B"}


def test_drawings_bytes_equals_the_sum_of_non_empty_rows_after_every_write(db):
    _first_save(db)
    assert db.read_head(USER).drawings_bytes == _sum(db) == len(_doc("d1"))

    # An insert.
    assert _save(db, 1, upserts=[_entry(db, "ws:0c4e7d21a9b3f655", "p0", "NSE:T", _doc("t"))])
    assert db.read_head(USER).drawings_bytes == _sum(db) == len(_doc("d1")) + len(_doc("t"))

    # An update that empties a document.
    assert _save(db, 2, upserts=[_entry(db, "grid", "p0", "NSE:INFY", _doc())])
    assert db.read_head(USER).drawings_bytes == _sum(db) == len(_doc("t"))

    # A delete.
    assert _save(db, 3, upserts=[_entry(db, "grid", "p1", "NSE:Q", _doc("q", "r"))])
    assert _save(db, 4, deletes=[("grid", "p1", "NSE:Q")])
    assert db.read_head(USER).drawings_bytes == _sum(db) == len(_doc("t"))

    # A context delete.
    assert _save(db, 5, delete_contexts=["ws:0c4e7d21a9b3f655"])
    assert db.read_head(USER).drawings_bytes == _sum(db) == 0

    # A rescrub that changes a document's size.
    assert _save(db, 6, upserts=[_entry(db, "grid", "p0", "NSE:L", _doc("long-id"))])
    meta = db.read_entry_meta(USER, keys=[("grid", "p0", "NSE:L")])[0]
    assert db.rescrub_rows(
        USER,
        [
            db.RescrubWrite(
                "grid",
                "p0",
                "NSE:L",
                meta.sha256,
                _doc("s"),
                sha256_hex(_doc("s")),
                len(_doc("s")),
                False,
            )
        ],
        None,
    )
    assert db.read_head(USER).drawings_bytes == _sum(db) == len(_doc("s"))


def test_context_totals_count_rows_and_non_empty_bytes(db):
    _first_save(db)
    assert _save(
        db,
        1,
        upserts=[
            _entry(db, "ws:0c4e7d21a9b3f655", "p0", "NSE:T", _doc("t")),
            _entry(db, "ws:0c4e7d21a9b3f655", "p1", "NSE:E", _doc()),
        ],
    )
    with db.engine.connect() as conn:
        totals = db.context_totals(conn, USER, ["grid", "ws:0c4e7d21a9b3f655", "draft"])
    assert totals == {
        "grid": (2, len(_doc("d1"))),
        "ws:0c4e7d21a9b3f655": (2, len(_doc("t"))),
    }


def test_a_context_delete_removes_that_context_only(db):
    _first_save(db)
    assert _save(
        db,
        1,
        upserts=[
            _entry(db, "ws:0c4e7d21a9b3f655", "p0", "NSE:TCS", _doc("w1")),
            _entry(db, "ws:0c4e7d21a9b3f655", "p1", "NSE:TCS", _doc("w2")),
            _entry(db, "ws:5b1d00e7c2aa9f13", "p0", "NSE:TCS", _doc("w3")),
        ],
    )

    assert _save(db, 2, delete_contexts=["ws:0c4e7d21a9b3f655"])

    assert sorted(m.key for m in db.read_entry_meta(USER)) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE:SBIN"),
        ("ws:5b1d00e7c2aa9f13", "p0", "NSE:TCS"),
    ]


def test_eviction_and_pruning_candidates_come_oldest_first(db):
    old = T0 - timedelta(days=31)
    assert _save(
        db,
        0,
        head=_head(db),
        upserts=[
            _entry(db, "grid", "p0", "NSE:A", _doc("a"), T0 - timedelta(days=3)),
            _entry(db, "grid", "p0", "NSE:B", _doc("b"), T0 - timedelta(days=5)),
            _entry(db, "grid", "p0", "NSE:OLD", _doc(), old),
            _entry(db, "grid", "p0", "NSE:NEW", _doc()),
            _entry(db, "grid", "p1", "NSE:C", _doc("c"), T0 - timedelta(days=4)),
        ],
    )

    with db.engine.connect() as conn:
        assert db.count_non_empty(conn, USER, "grid", "p0") == 2
        assert db.count_non_empty(conn, USER, "grid", "p1") == 1
        assert db.count_non_empty(conn, USER, "draft", "p0") == 0
    oldest = db.read_entry_meta(USER, non_empty_only=True, oldest_first=True)
    assert [m.instrument for m in oldest] == ["NSE:B", "NSE:C", "NSE:A"]
    assert [
        m.instrument
        for m in db.read_entry_meta(USER, non_empty_only=True, oldest_first=True, limit=1)
    ] == ["NSE:B"]
    in_pane = db.read_entry_meta(
        USER, contexts=["grid"], panes=["p0"], non_empty_only=True, oldest_first=True
    )
    assert [m.instrument for m in in_pane] == ["NSE:B", "NSE:A"]
    stale = db.read_entry_meta(USER, empty_only=True, changed_before=T0 - timedelta(days=30))
    assert [m.key for m in stale] == [("grid", "p0", "NSE:OLD")]
    assert db.read_entry_meta("someone-else") == []


def test_a_canonical_text_with_escapes_round_trips_byte_for_byte(db):
    text = canonical_json(
        {"version": 2, "drawings": [{"id": "t1", "text": {"value": "Breakout \ud83d ₹"}}]}
    )
    assert text.isascii() and "\\ud83d" in text
    assert _save(
        db,
        0,
        head=_head(
            db,
            preferences=db.PartWrite(text='{"timeframes":{}}', sha="0" * 64),
            custom_ids=db.PartWrite(text='{"ema":"my_ema.js"}', sha="1" * 64),
        ),
        upserts=[_entry(db, "grid", "p0", "NSE:INFY", text)],
    )

    stored = db.read_entry_texts(USER, [("grid", "p0", "NSE:INFY")])[("grid", "p0", "NSE:INFY")]
    assert stored == text
    assert sha256_hex(stored) == db.read_entry_meta(USER)[0].sha256
    head = db.read_head(USER, with_texts=True)
    assert head.preferences == '{"timeframes":{}}'
    assert head.preferences_sha == "0" * 64
    assert head.custom_ids == '{"ema":"my_ema.js"}'
    assert head.custom_ids_sha == "1" * 64


def test_touching_the_context_keeps_the_revision(db):
    _first_save(db)
    seen = canonical_json({"grid": "2026-11-29T09:00:00Z"})

    assert db.touch_context(USER, 1, seen)
    head = db.read_head(USER)
    assert head.revision == 1
    assert head.contexts_seen == {"grid": "2026-11-29T09:00:00Z"}
    assert head.saved_at == T0

    assert not db.touch_context(USER, 7, canonical_json({}))
    assert db.read_head(USER).contexts_seen == {"grid": "2026-11-29T09:00:00Z"}


def test_rescrub_rewrites_text_hash_and_version_and_keeps_the_revision(db):
    old_doc = _doc("botToken")
    assert _save(
        db,
        0,
        head=_head(
            db,
            workspace=WORKSPACE,
            preferences=db.PartWrite(text='{"a":1}', sha=sha256_hex('{"a":1}')),
        ),
        upserts=[_entry(db, "grid", "p0", "NSE:INFY", old_doc, scrub_version=1)],
    )
    head = db.read_head(USER)
    meta = db.read_entry_meta(USER)[0]
    assert meta.scrub_version == 1
    new_doc = _doc("clean")

    assert db.rescrub_rows(
        USER,
        [
            db.RescrubWrite(
                "grid",
                "p0",
                "NSE:INFY",
                meta.sha256,
                new_doc,
                sha256_hex(new_doc),
                len(new_doc),
                False,
            )
        ],
        db.HeadRescrub(
            revision=head.revision,
            old_workspace_sha=head.workspace_sha,
            old_preferences_sha=head.preferences_sha,
            old_custom_ids_sha=head.custom_ids_sha,
            workspace='{"activePaneId":"p0","panes":[],"x":1}',
            workspace_sha="a" * 64,
            workspace_panes="[]",
            preferences='{"a":2}',
            preferences_sha="b" * 64,
            custom_ids=None,
            custom_ids_sha=None,
        ),
    )

    after = db.read_head(USER, with_texts=True)
    assert after.revision == head.revision
    assert after.saved_at == head.saved_at
    assert after.scrub_version == SCRUB_VERSION
    assert after.workspace == '{"activePaneId":"p0","panes":[],"x":1}'
    assert after.workspace_sha == "a" * 64
    assert after.workspace_panes == []
    assert after.preferences == '{"a":2}'
    row = db.read_entry_meta(USER)[0]
    assert row.sha256 == sha256_hex(new_doc)
    assert row.scrub_version == SCRUB_VERSION
    assert row.changed_at == meta.changed_at
    assert db.read_entry_texts(USER, [row.key]) == {row.key: new_doc}


def test_a_rescrub_that_lost_to_a_save_writes_nothing(db):
    _first_save(db)
    meta = db.read_entry_meta(USER, keys=[("grid", "p0", "NSE:INFY")])[0]
    head = db.read_head(USER)
    assert _save(db, 1, upserts=[_entry(db, "grid", "p0", "NSE:INFY", _doc("newer"))])
    before = _dump(db)

    assert not db.rescrub_rows(
        USER,
        [
            db.RescrubWrite(
                "grid", "p0", "NSE:INFY", meta.sha256, _doc(), sha256_hex(_doc()), len(_doc()), True
            )
        ],
        db.HeadRescrub(
            revision=head.revision,
            old_workspace_sha=head.workspace_sha,
            old_preferences_sha=None,
            old_custom_ids_sha=None,
            workspace="{}",
            workspace_sha="c" * 64,
            workspace_panes="[]",
            preferences=None,
            preferences_sha=None,
            custom_ids=None,
            custom_ids_sha=None,
        ),
    )

    assert _dump(db) == before


def test_many_keys_are_read_in_chunks(db):
    upserts = [_entry(db, "grid", "p0", f"NSE:S{i}", _doc(f"d{i}")) for i in range(1_200)]
    assert _save(db, 0, upserts=upserts)

    keys = [("grid", "p0", f"NSE:S{i}") for i in range(1_200)] + [("grid", "p0", "NSE:MISSING")]
    assert len(db.read_entry_meta(USER, keys=keys)) == 1_200
    assert len(db.read_entry_texts(USER, keys)) == 1_200
    assert _save(db, 1, deletes=keys[:1_100])
    with db.engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(db.ChartSyncDrawing)).scalar()
    assert count == 100


def test_the_session_is_released_by_the_app_teardown(db, monkeypatch):
    from utils import db_sessions

    assert ("database.chart_sync_db", "db_session") in db_sessions.SCOPED_SESSION_MODULES

    released = []
    monkeypatch.setattr(db.db_session, "remove", lambda: released.append(True))
    db_sessions.remove_all_scoped_sessions()
    assert released == [True]


def test_every_connection_a_save_or_read_opens_is_closed(db):
    opened: list[int] = []
    closed: list[int] = []
    event.listen(db.engine, "checkout", lambda *a: opened.append(1))
    event.listen(db.engine, "checkin", lambda *a: closed.append(1))

    _first_save(db)
    assert not _save(db, 0)
    db.read_head(USER, with_texts=True)
    db.read_entry_meta(USER)
    db.read_entry_texts(USER, [("grid", "p0", "NSE:INFY")])
    db.touch_context(USER, 1, "{}")
    with pytest.raises(RuntimeError):
        with db.save_transaction(USER):
            raise RuntimeError("boom")

    assert opened and len(opened) == len(closed)


def test_the_engine_is_the_shared_nullpool_one_with_the_designs_indexes():
    from sqlalchemy.pool import NullPool

    from database import chart_sync_db

    assert isinstance(chart_sync_db.engine.pool, NullPool)
    indexes = {
        index.name: [c.name for c in index.columns]
        for index in chart_sync_db.ChartSyncDrawing.__table__.indexes
    }
    assert indexes == {
        "ix_chart_sync_drawings_user_changed": ["username", "changed_at"],
        "ix_chart_sync_drawings_user_empty_bytes": ["username", "empty", "bytes"],
    }
    assert [c.name for c in chart_sync_db.ChartSyncDrawing.__table__.primary_key.columns] == [
        "username",
        "context",
        "pane",
        "instrument",
    ]
    state = {c.name for c in chart_sync_db.ChartSyncState.__table__.columns}
    assert {"custom_ids", "custom_ids_sha", "scrub_version", "contexts_pruned"} <= state
    assert "scrub_version" in {c.name for c in chart_sync_db.ChartSyncDrawing.__table__.columns}


def test_a_save_that_fails_after_its_compare_and_set_rolls_the_head_back_too(db):
    _first_save(db)
    before = _dump(db)
    broken = db.EntryWrite(
        context="grid",
        pane="p0",
        instrument="NSE:BROKEN",
        document=None,  # NOT NULL: fails after the head's UPDATE has run
        sha256="0" * 64,
        bytes=0,
        empty=True,
        changed_at=T0,
    )

    with pytest.raises(Exception):  # noqa: B017 - the driver's own integrity error
        _save(
            db,
            1,
            head=_head(db, workspace='{"half":true}'),
            upserts=[_entry(db, "grid", "p0", "NSE:INFY", _doc("x")), broken],
            deletes=[("grid", "p0", "NSE:SBIN")],
        )

    assert _dump(db) == before
    assert db.read_head(USER).revision == 1
