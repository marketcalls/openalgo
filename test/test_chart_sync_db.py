"""The chart setup store: a head row per user and a row per drawings document.

A save is one transaction that starts with the head's compare-and-set, so a
write that lost the race changes nothing in either table, and the reads a save
or a device's 304 needs select hashes and sizes, never a stored text.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.chart_sync.document import canonical_json, sha256_hex

USER = "trader"
T0 = datetime(2026, 11, 28, 11, 12, 40)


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


def _entry(db, context, pane, instrument, text, when=T0):
    return db.EntryWrite(
        context=context,
        pane=pane,
        instrument=instrument,
        document=text,
        sha256=sha256_hex(text),
        bytes=len(text),
        empty=json.loads(text)["drawings"] == [],
        changed_at=when,
    )


def _head(db, *, when=T0, workspace=None, preferences=None, seen=None, drawings_bytes=0):
    return db.HeadWrite(
        saved_at=when,
        contexts_seen=canonical_json(seen or {"grid": "2026-11-28T11:12:40Z"}),
        drawings_bytes=drawings_bytes,
        writer_id="q2Jx0bE1n9wYxk3a",
        writer_library="2.7.5",
        writer_openalgo="2.0.3.7",
        workspace=workspace,
        preferences=preferences,
    )


def _workspace(db, text='{"activePaneId":"p0","panes":[]}', context="grid"):
    return db.WorkspaceWrite(
        text=text,
        sha=sha256_hex(text),
        context=context,
        panes=canonical_json([{"id": "p0", "instrument": "NSE:INFY"}]),
    )


def _dump(db):
    """Every row of both tables, for comparing before and after."""
    session = db.db_session
    state = [tuple(row) for row in session.execute(select(db.ChartSyncState.__table__)).all()]
    drawings = sorted(
        tuple(row) for row in session.execute(select(db.ChartSyncDrawing.__table__)).all()
    )
    return state, drawings


def _first_save(db):
    assert db.write_save(
        USER,
        0,
        head=_head(db, workspace=_workspace(db), drawings_bytes=len(_doc("d1"))),
        upserts=[
            _entry(db, "grid", "p0", "NSE:INFY", _doc("d1")),
            _entry(db, "grid", "p0", "NSE:SBIN", _doc()),
        ],
        deletes=[],
        delete_contexts=[],
    )


def test_a_first_save_inserts_the_head_with_a_new_store_id(db):
    assert db.read_head(USER) is None

    _first_save(db)

    head = db.read_head(USER)
    assert re.fullmatch(r"[0-9a-f]{16}", head.store_id)
    assert head.revision == 1
    assert head.workspace_context == "grid"
    assert head.workspace_panes == [{"id": "p0", "instrument": "NSE:INFY"}]
    assert head.workspace_sha == sha256_hex('{"activePaneId":"p0","panes":[]}')
    assert head.preferences_sha is None
    assert head.contexts_seen == {"grid": "2026-11-28T11:12:40Z"}
    assert head.drawings_bytes == len(_doc("d1"))
    assert head.writer_id == "q2Jx0bE1n9wYxk3a"
    assert head.writer_library == "2.7.5"
    assert head.writer_openalgo == "2.0.3.7"
    assert head.saved_at == T0
    assert head.created_at == T0
    assert head.workspace is None and head.preferences is None

    metas = {m.key: m for m in db.read_entry_meta(USER)}
    assert metas[("grid", "p0", "NSE:SBIN")].empty is True
    assert metas[("grid", "p0", "NSE:INFY")].bytes == len(_doc("d1"))
    assert metas[("grid", "p0", "NSE:INFY")].changed_at == T0


def test_two_heads_cannot_be_inserted_and_the_loser_writes_nothing(db):
    _first_save(db)
    before = _dump(db)

    assert not db.write_save(
        USER,
        0,
        head=_head(db, workspace=_workspace(db, '{"other":1}')),
        upserts=[_entry(db, "grid", "p1", "NSE:TCS", _doc("d9"))],
        deletes=[],
        delete_contexts=[],
    )

    assert _dump(db) == before


def test_an_update_at_the_stored_revision_moves_it_by_one_and_lands_the_rows(db):
    _first_save(db)
    store_id = db.read_head(USER).store_id
    later = T0 + timedelta(minutes=5)

    assert db.write_save(
        USER,
        1,
        head=_head(db, when=later, drawings_bytes=len(_doc("d1", "d2")) + len(_doc("d3"))),
        upserts=[
            _entry(db, "grid", "p0", "NSE:INFY", _doc("d1", "d2"), later),
            _entry(db, "grid", "p1", "NSE:TCS", _doc("d3"), later),
        ],
        deletes=[("grid", "p0", "NSE:SBIN")],
        delete_contexts=[],
    )

    head = db.read_head(USER)
    assert head.revision == 2
    assert head.store_id == store_id
    assert head.saved_at == later
    assert head.created_at == T0
    # Fields the write did not name keep what is stored.
    assert head.workspace_sha == sha256_hex('{"activePaneId":"p0","panes":[]}')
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


def test_a_write_that_loses_the_compare_and_set_changes_no_row_in_either_table(db):
    _first_save(db)
    assert db.write_save(USER, 1, head=_head(db), upserts=[], deletes=[], delete_contexts=[])
    before = _dump(db)

    assert not db.write_save(
        USER,
        1,
        head=_head(db, workspace=_workspace(db, '{"stale":true}')),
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
    db.read_entry_shas(USER, [("grid", "p0", "NSE:INFY")])
    db.count_non_empty(USER, "grid", "p0")
    db.read_empty_before(USER, T0 + timedelta(days=31))

    assert len(statements) == 7
    text_column = re.compile(
        r"\b(chart_sync_state\.(workspace|preferences)|chart_sync_drawings\.document)\b(?!_)"
    )
    for statement in statements:
        assert statement.lstrip().upper().startswith("SELECT")
        assert not text_column.search(statement), statement

    statements.clear()
    head = db.read_head(USER, with_texts=True)
    assert head.workspace == '{"activePaneId":"p0","panes":[]}'
    assert any(text_column.search(s) for s in statements)


def test_a_context_delete_removes_that_context_only(db):
    _first_save(db)
    assert db.write_save(
        USER,
        1,
        head=_head(db),
        upserts=[
            _entry(db, "ws:0c4e7d21a9b3f655", "p0", "NSE:TCS", _doc("w1")),
            _entry(db, "ws:0c4e7d21a9b3f655", "p1", "NSE:TCS", _doc("w2")),
            _entry(db, "ws:5b1d00e7c2aa9f13", "p0", "NSE:TCS", _doc("w3")),
        ],
        deletes=[],
        delete_contexts=[],
    )

    assert db.write_save(
        USER,
        2,
        head=_head(db),
        upserts=[],
        deletes=[],
        delete_contexts=["ws:0c4e7d21a9b3f655"],
    )

    assert sorted(m.key for m in db.read_entry_meta(USER)) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE:SBIN"),
        ("ws:5b1d00e7c2aa9f13", "p0", "NSE:TCS"),
    ]
    assert sorted(
        m.context for m in db.read_entry_meta(USER, contexts=["ws:5b1d00e7c2aa9f13"])
    ) == ["ws:5b1d00e7c2aa9f13"]


def test_a_canonical_text_with_escapes_round_trips_byte_for_byte(db):
    text = canonical_json(
        {"version": 2, "drawings": [{"id": "t1", "text": {"value": "Breakout \ud83d ₹"}}]}
    )
    assert text.isascii() and "\\ud83d" in text
    assert db.write_save(
        USER,
        0,
        head=_head(db, preferences=db.PreferencesWrite(text='{"timeframes":{}}', sha="0" * 64)),
        upserts=[_entry(db, "grid", "p0", "NSE:INFY", text)],
        deletes=[],
        delete_contexts=[],
    )

    stored = db.read_entry_texts(USER, [("grid", "p0", "NSE:INFY")])[("grid", "p0", "NSE:INFY")]
    assert stored == text
    assert (
        sha256_hex(stored)
        == db.read_entry_shas(USER, [("grid", "p0", "NSE:INFY")])[("grid", "p0", "NSE:INFY")]
    )
    assert db.read_head(USER, with_texts=True).preferences == '{"timeframes":{}}'


def test_counts_and_stale_empties_read_from_the_index(db):
    old = T0 - timedelta(days=31)
    assert db.write_save(
        USER,
        0,
        head=_head(db),
        upserts=[
            _entry(db, "grid", "p0", "NSE:A", _doc("a")),
            _entry(db, "grid", "p0", "NSE:B", _doc("b")),
            _entry(db, "grid", "p0", "NSE:OLD", _doc(), old),
            _entry(db, "grid", "p0", "NSE:NEW", _doc()),
            _entry(db, "grid", "p1", "NSE:C", _doc("c")),
        ],
        deletes=[],
        delete_contexts=[],
    )

    assert db.count_non_empty(USER, "grid", "p0") == 2
    assert db.count_non_empty(USER, "grid", "p1") == 1
    assert db.count_non_empty(USER, "ws:0c4e7d21a9b3f655", "p0") == 0
    assert [m.key for m in db.read_empty_before(USER, T0 - timedelta(days=30))] == [
        ("grid", "p0", "NSE:OLD")
    ]
    assert [m.instrument for m in db.read_entry_meta(USER, non_empty_only=True, panes=["p0"])] == [
        "NSE:A",
        "NSE:B",
    ]
    assert db.read_entry_meta("someone-else") == []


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


def test_many_keys_are_read_in_chunks(db):
    upserts = [_entry(db, "grid", "p0", f"NSE:S{i}", _doc(f"d{i}")) for i in range(1200)]
    assert db.write_save(USER, 0, head=_head(db), upserts=upserts, deletes=[], delete_contexts=[])

    keys = [("grid", "p0", f"NSE:S{i}") for i in range(1200)] + [("grid", "p0", "NSE:MISSING")]
    assert len(db.read_entry_shas(USER, keys)) == 1200
    assert len(db.read_entry_texts(USER, keys)) == 1200
    assert db.write_save(
        USER, 1, head=_head(db), upserts=[], deletes=keys[:1100], delete_contexts=[]
    )
    count = db.db_session.execute(select(func.count()).select_from(db.ChartSyncDrawing)).scalar()
    assert count == 100


def test_the_session_is_released_by_the_app_teardown(db, monkeypatch):
    from utils import db_sessions

    assert ("database.chart_sync_db", "db_session") in db_sessions.SCOPED_SESSION_MODULES

    released = []
    monkeypatch.setattr(db.db_session, "remove", lambda: released.append(True))
    db_sessions.remove_all_scoped_sessions()
    assert released == [True]


def test_the_engine_is_the_shared_nullpool_one():
    from sqlalchemy.pool import NullPool

    from database import chart_sync_db

    assert isinstance(chart_sync_db.engine.pool, NullPool)
    indexes = {
        index.name: [c.name for c in index.columns]
        for index in chart_sync_db.ChartSyncDrawing.__table__.indexes
    }
    assert indexes == {"ix_chart_sync_drawings_user_changed": ["username", "changed_at"]}
    assert [c.name for c in chart_sync_db.ChartSyncDrawing.__table__.primary_key.columns] == [
        "username",
        "context",
        "pane",
        "instrument",
    ]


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

    assert not db.write_save(
        USER,
        1,
        head=_head(db, workspace=_workspace(db, '{"half":true}')),
        upserts=[_entry(db, "grid", "p0", "NSE:INFY", _doc("x")), broken],
        deletes=[("grid", "p0", "NSE:SBIN")],
        delete_contexts=[],
    )

    assert _dump(db) == before
    assert db.read_head(USER).revision == 1
