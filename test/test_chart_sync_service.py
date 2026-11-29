"""A chart setup save, merged per part under the write lock.

``services.chart_sync_service.save`` decides every part of a save from the
head row and the rows the body names: the merge rules of each mode (replace,
first_run, mirror), the on-screen context applied first, the drawings
budgets with eviction, the pruning that never touches ``grid``, the store's
identity, and a revision that moves by exactly one with every stored change
and not at all when nothing changed. The bodies come from the design's
fixtures where they can.
"""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.chart_sync.document import (
    LIMITS,
    ChartSetupError,
    canonical_json,
    parse_save_request,
    workspace_fingerprint,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chart_sync"
USER = "trader"
T0 = datetime(2026, 11, 28, 11, 12, 40)
WRITER = "q2Jx0bE1n9wYxk3a"
WS_A = "ws:0c4e7d21a9b3f655"
WS_B = "ws:5b1d00e7c2aa9f13"


@pytest.fixture
def db(tmp_path, monkeypatch):
    from database import chart_sync_db
    from services import chart_sync_service

    engine = create_db_engine(f"sqlite:///{tmp_path / 'openalgo.db'}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    chart_sync_service._unavailable_log.clear()
    chart_sync_db.init_db()
    yield chart_sync_db
    session.remove()
    engine.dispose()


@pytest.fixture
def service(db):
    from services import chart_sync_service

    return chart_sync_service


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _workspace() -> dict:
    return _fixture("put_first_run.json")["workspace"]


def _doc(*ids: str) -> dict:
    return {"version": 2, "drawings": [{"id": i, "tool": "trendline"} for i in ids]}


EMPTY = {"version": 2, "drawings": []}


def _body(mode="replace", **parts) -> dict:
    body = {"mode": mode, "writer": WRITER, "library": "2.7.5"}
    body.update(parts)
    return body


def _request(body: dict, secrets=()):
    return parse_save_request(json.dumps(body).encode("utf-8"), secrets=secrets)


def _save(service, body: dict, when=T0, user=USER):
    return service.save(user, _request(body), openalgo_version="2.0.3.7", now=when)


def _rows(db) -> dict:
    with db.engine.connect() as conn:
        rows = conn.execute(
            select(
                db.ChartSyncDrawing.context,
                db.ChartSyncDrawing.pane,
                db.ChartSyncDrawing.instrument,
                db.ChartSyncDrawing.document,
                db.ChartSyncDrawing.changed_at,
            ).where(db.ChartSyncDrawing.username == USER)
        ).all()
    return {(r[0], r[1], r[2]): (json.loads(r[3]), r[4]) for r in rows}


def _sum(db) -> int:
    with db.engine.connect() as conn:
        return db.non_empty_bytes(conn, USER)


def _bytes_hold(db):
    head = db.read_head(USER)
    assert head.drawings_bytes == _sum(db)


def _first_run(service, when=T0):
    return _save(service, _fixture("put_first_run.json"), when)


def _no_write(monkeypatch, db):
    def refuse(*args, **kwargs):
        raise AssertionError("a save that changes nothing must write nothing")

    monkeypatch.setattr(db, "write_save", refuse)


# ---------------------------------------------------------------------------
# replace and identity
# ---------------------------------------------------------------------------


def test_the_first_run_fixture_on_an_empty_store_stores_everything(db, service):
    result = _first_run(service)

    assert re.fullmatch(r"[0-9a-f]{16}", result.store_id)
    assert result.revision == 1
    assert result.saved_at == T0
    assert result.workspace == "taken"
    assert result.preferences == "taken"
    assert result.custom_ids == "absent"
    assert sorted(result.taken) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    assert result.kept == [] and result.skipped == [] and result.removed == []
    assert sorted(_rows(db)) == sorted(result.taken)
    head = db.read_head(USER, with_texts=True)
    assert head.store_id == result.store_id
    assert head.workspace_context == "grid"
    assert json.loads(head.workspace) == _workspace()
    assert head.workspace_panes == [
        {"id": "p0", "instrument": "NSE_INDEX:NIFTY"},
        {"id": "p1", "instrument": "NSE:M%26M"},
    ]
    assert head.writer_id == WRITER
    assert head.writer_library == "2.7.5"
    assert head.writer_openalgo == "2.0.3.7"
    assert head.contexts_seen == {"grid": "2026-11-28T11:12:40Z"}
    _bytes_hold(db)
    assert result.as_json()["taken"] == [list(key) for key in result.taken]


def test_the_same_body_again_stores_nothing_and_keeps_the_revision(db, service, monkeypatch):
    first = _first_run(service)
    _no_write(monkeypatch, db)

    again = _first_run(service, T0 + timedelta(minutes=1))

    assert again.revision == 1
    assert again.store_id == first.store_id
    assert again.saved_at == T0
    assert again.workspace == "same"
    assert again.preferences == "same"
    assert sorted(again.taken) == sorted(first.taken)
    assert again.kept == []


def test_another_selected_pane_is_the_same_and_another_context_is_a_change(
    db, service, monkeypatch
):
    _first_run(service)
    body = _fixture("put_first_run.json")
    body["mode"] = "replace"
    body["workspace"]["activePaneId"] = "p1"
    with monkeypatch.context() as patch:
        _no_write(patch, db)
        assert _save(service, body).workspace == "same"

    body["workspace_context"] = "draft"
    result = _save(service, body, T0 + timedelta(minutes=1))

    assert result.workspace == "taken"
    assert result.revision == 2
    head = db.read_head(USER)
    assert head.workspace_context == "draft"
    assert head.workspace_sha == workspace_fingerprint("draft", body["workspace"])


def test_a_context_alone_is_a_stored_change_with_a_new_fingerprint(db, service):
    _first_run(service)

    result = _save(service, _body(workspace_context=WS_A), T0 + timedelta(minutes=1))

    assert result.workspace == "absent"
    assert result.revision == 2
    head = db.read_head(USER, with_texts=True)
    assert head.workspace_context == WS_A
    assert json.loads(head.workspace) == _workspace()
    assert head.workspace_sha == workspace_fingerprint(WS_A, _workspace())
    assert WS_A in head.contexts_seen

    # And a skipped workspace still carries its context.
    body = _body(workspace_context="draft", workspace={"panes": "not a list"})
    result = _save(service, body, T0 + timedelta(minutes=2))
    assert result.workspace == "invalid"
    assert result.revision == 3
    assert db.read_head(USER).workspace_context == "draft"


def test_the_replace_fixture_updates_deletes_adds_and_keeps(db, service):
    _first_run(service)
    _save(
        service,
        _body(
            workspace_context="grid",
            drawings={
                "grid": {"p0": {"NSE:SBIN": _doc("s1")}},
                WS_B: {"p0": {"NSE:TCS": _doc("b1")}, "p1": {"NSE:A": _doc("b2")}},
            },
        ),
        T0 + timedelta(minutes=1),
    )
    head = db.read_head(USER)
    assert head.revision == 2

    replace = _fixture("put_replace.json")
    assert replace["store_id"] != head.store_id and replace["base_revision"] != head.revision
    result = _save(service, replace, T0 + timedelta(minutes=2))

    assert result.revision == 3
    assert result.store_id == head.store_id
    assert sorted(result.taken) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE:SBIN"),
        (WS_A, "p0", "NSE:TCS"),
    ]
    assert result.removed == [{"context": WS_B, "reason": "deleted_context"}]
    rows = _rows(db)
    assert sorted(rows) == [
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
        (WS_A, "p0", "NSE:TCS"),
    ]
    assert rows[("grid", "p0", "NSE:INFY")][0]["drawings"][0]["text"]["value"] == "Breakout \ud83d"
    # The workspace and the context were not in the body, so they are kept.
    assert db.read_head(USER).workspace_context == "grid"
    assert WS_B not in db.read_head(USER).contexts_seen
    _bytes_hold(db)


def test_delete_contexts_is_checked_against_the_bodys_context(db, service):
    _save(
        service,
        _body(
            workspace_context=WS_A,
            workspace=_workspace(),
            drawings={WS_A: {"p0": {"NSE:TCS": _doc("w")}}},
        ),
    )

    # The context on screen after this body is "draft", so the stored one goes.
    result = _save(
        service,
        _body(workspace_context="draft", delete_contexts=[WS_A]),
        T0 + timedelta(minutes=1),
    )
    assert result.removed == [{"context": WS_A, "reason": "deleted_context"}]
    assert _rows(db) == {}

    # The context on screen after the body is never deleted, nor is grid.
    _save(
        service,
        _body(
            drawings={"draft": {"p0": {"NSE:X": _doc("x")}}, "grid": {"p0": {"NSE:G": _doc("g")}}}
        ),
        T0 + timedelta(minutes=2),
    )
    result = _save(
        service,
        _body(workspace_context="draft", delete_contexts=["draft", "grid"]),
        T0 + timedelta(minutes=3),
    )
    assert result.removed == []
    assert sorted(_rows(db)) == [("draft", "p0", "NSE:X"), ("grid", "p0", "NSE:G")]


def test_changed_at_moves_only_when_the_content_changes(db, service):
    _first_run(service)
    later = T0 + timedelta(hours=1)
    body = _body(
        drawings={
            "grid": {
                "p0": {
                    "NSE_INDEX:NIFTY": _fixture("put_first_run.json")["drawings"]["grid"]["p0"][
                        "NSE_INDEX:NIFTY"
                    ],
                    "NSE:INFY": _doc("i"),
                }
            }
        }
    )

    _save(service, body, later)

    rows = _rows(db)
    assert rows[("grid", "p0", "NSE_INDEX:NIFTY")][1] == T0
    assert rows[("grid", "p0", "NSE:INFY")][1] == later


def test_the_revision_grows_by_exactly_one_per_stored_change(db, service):
    revisions = [_first_run(service).revision]
    for minute in range(1, 6):
        body = _body(drawings={"grid": {"p0": {"NSE:INFY": _doc(f"d{minute}")}}})
        revisions.append(_save(service, body, T0 + timedelta(minutes=minute)).revision)
        revisions.append(_save(service, body, T0 + timedelta(minutes=minute, seconds=30)).revision)
    assert revisions == [1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6]


def test_a_null_deletes_and_entries_the_body_does_not_name_are_kept(db, service):
    _first_run(service)

    result = _save(service, _body(drawings={"grid": {"p0": {"NSE:INFY": None, "NSE:NEVER": None}}}))

    assert result.revision == 2
    assert sorted(result.taken) == [("grid", "p0", "NSE:INFY"), ("grid", "p0", "NSE:NEVER")]
    assert sorted(_rows(db)) == [("grid", "p0", "NSE_INDEX:NIFTY"), ("grid", "p1", "NSE:M%26M")]

    # A null for an entry the store does not hold changes nothing.
    assert _save(service, _body(drawings={"grid": {"p0": {"NSE:NEVER": None}}})).revision == 2


def test_skipped_parts_and_entries_are_reported_and_the_rest_stores(db, service):
    body = _fixture("put_first_run.json")
    body["preferences"] = {"theme": "dark"}
    body["drawings"]["grid"]["p0"]["NSE:V4"] = {"version": 4, "drawings": []}

    result = _save(service, body)

    assert result.workspace == "taken"
    assert result.preferences == "invalid"
    assert result.skipped == [
        {"context": "grid", "pane": "p0", "instrument": "NSE:V4", "reason": "unsupported_version"}
    ]
    assert len(result.taken) == 3


# ---------------------------------------------------------------------------
# first_run
# ---------------------------------------------------------------------------


def test_a_first_run_onto_a_stored_setup_adds_only_what_the_store_lacks(db, service):
    _first_run(service)
    stored = db.read_head(USER, with_texts=True)

    other = _fixture("put_first_run.json")
    other["writer"] = "anotherBrowser01"
    other["workspace"]["panes"][0]["interval"] = "1h"
    other["preferences"]["timeframes"]["favorites"] = ["D"]
    other["custom_ids"] = {"ema": "my_ema.js"}
    nifty = other["drawings"]["grid"]["p0"]["NSE_INDEX:NIFTY"]
    nifty["drawings"][0]["style"]["color"] = "#000000"
    other["drawings"]["grid"]["p0"]["NSE:SBIN"] = _doc("new")
    other["drawings"]["grid"]["p0"]["NSE:GONE"] = None

    result = _save(service, other, T0 + timedelta(minutes=5))

    assert result.workspace == "kept"
    assert result.preferences == "kept"
    # The store had no custom ids: what the store lacks is added.
    assert result.custom_ids == "taken"
    assert sorted(result.taken) == [
        ("grid", "p0", "NSE:GONE"),
        ("grid", "p0", "NSE:INFY"),
        ("grid", "p0", "NSE:SBIN"),
        ("grid", "p1", "NSE:M%26M"),
    ]
    assert result.kept == [("grid", "p0", "NSE_INDEX:NIFTY")]
    head = db.read_head(USER, with_texts=True)
    assert head.workspace == stored.workspace
    assert head.workspace_context == stored.workspace_context
    assert head.preferences == stored.preferences
    assert json.loads(head.custom_ids) == {"ema": "my_ema.js"}
    rows = _rows(db)
    assert rows[("grid", "p0", "NSE_INDEX:NIFTY")][0]["drawings"][0]["style"]["color"] == "#f23645"
    assert ("grid", "p0", "NSE:SBIN") in rows


def _restore_body(color: str, acked: str) -> dict:
    return _body(
        "first_run",
        workspace_context="grid",
        workspace=_workspace(),
        drawings={"grid": {"p0": {"NSE:INFY": _doc(color)}}},
        acked_at={"grid": {"p0": {"NSE:INFY": acked}}},
    )


def test_acked_at_newer_than_the_stored_copy_replaces_it_and_keeps_that_time(db, service):
    _save(
        service,
        _body(drawings={"grid": {"p0": {"NSE:INFY": _doc("stored")}}}),
        T0 - timedelta(days=2),
    )
    _save(
        service,
        _body("replace", workspace_context="grid", workspace=_workspace()),
        T0 - timedelta(days=2),
    )

    newer = _save(service, _restore_body("restored", "2026-11-27T09:00:00Z"), T0)
    assert newer.taken == [("grid", "p0", "NSE:INFY")]
    doc, changed_at = _rows(db)[("grid", "p0", "NSE:INFY")]
    assert doc == _doc("restored")
    assert changed_at == datetime(2026, 11, 27, 9, 0, 0)

    older = _save(
        service, _restore_body("older", "2026-11-26T09:00:00Z"), T0 + timedelta(minutes=1)
    )
    assert older.kept == [("grid", "p0", "NSE:INFY")]
    assert _rows(db)[("grid", "p0", "NSE:INFY")][0] == _doc("restored")


@pytest.mark.parametrize("order", ["newer last", "newer first"])
def test_two_browsers_restoring_end_with_the_newer_acknowledged_copy(db, service, order):
    one = _restore_body("browser-one", "2026-11-25T10:00:00Z")
    two = _restore_body("browser-two", "2026-11-26T10:00:00Z")
    bodies = [one, two] if order == "newer last" else [two, one]

    for index, body in enumerate(bodies):
        _save(service, body, T0 + timedelta(minutes=index))

    doc, changed_at = _rows(db)[("grid", "p0", "NSE:INFY")]
    assert doc == _doc("browser-two")
    assert changed_at == datetime(2026, 11, 26, 10, 0, 0)


def test_an_acknowledgement_from_the_future_is_taken_as_now(db, service):
    _save(service, _restore_body("x", "2027-01-01T00:00:00Z"), T0)
    assert _rows(db)[("grid", "p0", "NSE:INFY")][1] == T0


# ---------------------------------------------------------------------------
# mirror
# ---------------------------------------------------------------------------


def test_mirror_deletes_what_present_does_not_list_in_that_pane_only(db, service):
    _first_run(service)
    _save(
        service,
        _body(
            drawings={
                "grid": {"p0": {"NSE:OLD": _doc("o")}, "p1": {"NSE:OTHER": _doc("p")}},
                WS_A: {"p0": {"NSE:W": _doc("w")}},
            }
        ),
        T0 + timedelta(minutes=1),
    )

    result = _save(
        service,
        _body(
            "mirror",
            drawings={"grid": {"p0": {"NSE:NEW": _doc("n")}}},
            present={"grid": {"p0": ["NSE_INDEX:NIFTY", "NSE:NEW"]}},
        ),
        T0 + timedelta(minutes=2),
    )

    assert sorted(result.removed, key=lambda item: item["instrument"]) == [
        {"context": "grid", "pane": "p0", "instrument": "NSE:INFY", "reason": "mirror"},
        {"context": "grid", "pane": "p0", "instrument": "NSE:OLD", "reason": "mirror"},
    ]
    assert sorted(_rows(db)) == [
        ("grid", "p0", "NSE:NEW"),
        ("grid", "p0", "NSE_INDEX:NIFTY"),
        ("grid", "p1", "NSE:M%26M"),
        ("grid", "p1", "NSE:OTHER"),
        (WS_A, "p0", "NSE:W"),
    ]
    _bytes_hold(db)


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------


def _fill_pane(service, count: int, start: datetime, prefix="S"):
    """count non-empty instruments in grid/p2, oldest first, at most 1,000 per save."""
    for offset in range(0, count, 1_000):
        batch = range(offset, min(count, offset + 1_000))
        body = _body(drawings={"grid": {"p2": {f"NSE:{prefix}{i}": _doc(f"d{i}") for i in batch}}})
        _save(service, body, start + timedelta(minutes=offset // 1_000))


def test_the_two_thousand_and_first_instrument_evicts_the_oldest(db, service):
    _fill_pane(service, 2_000, T0)
    # An empty document does not count.
    _save(service, _body(drawings={"grid": {"p2": {"NSE:EMPTY": EMPTY}}}), T0 + timedelta(hours=1))
    assert len(_rows(db)) == 2_001

    result = _save(
        service, _body(drawings={"grid": {"p2": {"NSE:NEXT": _doc("n")}}}), T0 + timedelta(hours=2)
    )

    assert result.taken == [("grid", "p2", "NSE:NEXT")]
    assert result.removed == [
        {"context": "grid", "pane": "p2", "instrument": "NSE:S0", "reason": "evicted"}
    ]
    rows = _rows(db)
    assert ("grid", "p2", "NSE:S0") not in rows
    assert ("grid", "p2", "NSE:EMPTY") in rows
    with db.engine.connect() as conn:
        assert db.count_non_empty(conn, USER, "grid", "p2") == 2_000
    _bytes_hold(db)


def _size(doc: dict) -> int:
    return len(canonical_json(doc))


def test_past_the_stored_budget_the_oldest_go_but_never_a_pane_on_screen(db, service, monkeypatch):
    _first_run(service)
    protected = _sum(db)
    unit = _size(_doc("x0001"))
    monkeypatch.setitem(LIMITS, "stored_drawings", protected + 2 * unit)
    _save(
        service,
        _body(drawings={"grid": {"p3": {"NSE:X1": _doc("x0001")}}}),
        T0 + timedelta(minutes=1),
    )
    _save(
        service,
        _body(drawings={"grid": {"p3": {"NSE:X2": _doc("x0002")}}}),
        T0 + timedelta(minutes=2),
    )
    assert _sum(db) == protected + 2 * unit

    workspace = _workspace()
    workspace["panes"][1]["interval"] = "1h"
    result = _save(
        service,
        _body(
            workspace_context="grid",
            workspace=workspace,
            drawings={"grid": {"p3": {"NSE:X3": _doc("x0003")}}},
        ),
        T0 + timedelta(minutes=3),
    )

    assert result.workspace == "taken"
    assert result.taken == [("grid", "p3", "NSE:X3")]
    # The first-run entries are older but are each pane's current instrument.
    assert result.removed == [
        {"context": "grid", "pane": "p3", "instrument": "NSE:X1", "reason": "evicted"}
    ]
    assert _sum(db) == protected + 2 * unit
    _bytes_hold(db)


def test_with_nothing_left_to_evict_the_new_entries_are_over_budget(db, service, monkeypatch):
    _first_run(service)
    protected = _sum(db)
    monkeypatch.setitem(LIMITS, "stored_drawings", protected + 10)

    workspace = _workspace()
    workspace["panes"][0]["interval"] = "1h"
    result = _save(
        service,
        _body(
            workspace_context="grid",
            workspace=workspace,
            drawings={
                "grid": {"p3": {"NSE:BIG": _doc("too-big-to-fit")}, "p0": {"NSE:INFY": _doc("i")}}
            },
        ),
        T0 + timedelta(minutes=1),
    )

    assert result.workspace == "taken"
    assert result.revision == 2
    assert result.removed == []
    skipped = {(s["context"], s["pane"], s["instrument"]): s["reason"] for s in result.skipped}
    assert skipped == {
        ("grid", "p0", "NSE:INFY"): "over_budget",
        ("grid", "p3", "NSE:BIG"): "over_budget",
    }
    assert ("grid", "p3", "NSE:BIG") not in _rows(db)
    assert _sum(db) == protected
    _bytes_hold(db)


@pytest.mark.parametrize("budget", ["stored_drawings", "instruments"])
def test_a_save_whose_every_entry_is_over_budget_stores_nothing_and_keeps_the_revision(
    db, service, monkeypatch, budget
):
    first = _first_run(service)
    if budget == "stored_drawings":
        # Bigger than everything stored, so no eviction could make room.
        key, doc = ("grid", "p3", "NSE:BIG"), _doc("h" * _sum(db))
        monkeypatch.setitem(LIMITS, budget, _sum(db))
    else:
        # p1 holds one document, its current instrument, which is never evicted.
        key, doc = ("grid", "p1", "NSE:NEW"), _doc("n")
        monkeypatch.setitem(LIMITS, budget, 1)
    rows = _rows(db)
    _no_write(monkeypatch, db)

    result = _save(
        service,
        _body(drawings={key[0]: {key[1]: {key[2]: doc}}}),
        T0 + timedelta(minutes=1),
    )

    assert result.revision == first.revision == 1
    assert result.store_id == first.store_id
    assert result.saved_at == T0
    assert result.taken == [] and result.kept == [] and result.removed == []
    assert result.skipped == [
        {"context": key[0], "pane": key[1], "instrument": key[2], "reason": "over_budget"}
    ]
    head = db.read_head(USER)
    assert (head.revision, head.saved_at) == (1, T0)
    assert _rows(db) == rows
    _bytes_hold(db)


def test_evictions_are_not_spent_on_an_entry_that_cannot_fit_anyway(db, service, monkeypatch):
    _first_run(service)
    protected = _sum(db)
    small = _size(_doc("s"))
    monkeypatch.setitem(LIMITS, "stored_drawings", protected + small)
    _save(
        service,
        _body(drawings={"grid": {"p3": {"NSE:SMALL": _doc("s")}}}),
        T0 + timedelta(minutes=1),
    )

    result = _save(
        service,
        _body(
            drawings={
                "grid": {"p3": {"NSE:HUGE": _doc("h" * 200)}},
                "draft": {"p0": {"NSE:T": EMPTY}},
            }
        ),
        T0 + timedelta(minutes=2),
    )

    assert result.skipped == [
        {"context": "grid", "pane": "p3", "instrument": "NSE:HUGE", "reason": "over_budget"}
    ]
    assert result.removed == []
    assert ("grid", "p3", "NSE:SMALL") in _rows(db)


# ---------------------------------------------------------------------------
# Pruning
# ---------------------------------------------------------------------------


def test_an_empty_document_is_pruned_thirty_days_after_it_became_empty(db, service):
    _save(
        service,
        _body(drawings={"grid": {"p0": {"NSE:OLD": EMPTY}}}),
        T0 - timedelta(days=31),
    )
    _save(service, _body(drawings={"grid": {"p0": {"NSE:RECENT": EMPTY}}}), T0 - timedelta(days=29))

    result = _save(service, _body(drawings={"grid": {"p1": {"NSE:A": _doc("a")}}}), T0)

    assert result.removed == [
        {"context": "grid", "pane": "p0", "instrument": "NSE:OLD", "reason": "pruned_empty"}
    ]
    assert sorted(_rows(db)) == [("grid", "p0", "NSE:RECENT"), ("grid", "p1", "NSE:A")]


def test_a_context_not_seen_for_ninety_days_is_pruned_but_never_grid(db, service):
    # grid is on screen 400 days ago and never again.
    _save(
        service,
        _body(
            workspace_context="grid",
            workspace=_workspace(),
            drawings={"grid": {"p0": {"NSE:G": _doc("g")}}},
        ),
        T0 - timedelta(days=400),
    )
    _save(service, _body(workspace_context="draft"), T0 - timedelta(days=399))
    # WS_B only ever carries entries, which is enough to count as seen.
    _save(service, _body(drawings={WS_B: {"p0": {"NSE:B": _doc("b")}}}), T0 - timedelta(days=95))
    # WS_A is on screen 91 days ago, then never again.
    _save(
        service,
        _body(workspace_context=WS_A, drawings={WS_A: {"p0": {"NSE:W": _doc("w")}}}),
        T0 - timedelta(days=91),
    )
    _save(
        service,
        _body(workspace_context="draft", drawings={WS_B: {"p0": {"NSE:B2": _doc("b2")}}}),
        T0 - timedelta(days=2),
    )

    result = _save(
        service,
        _body(workspace_context="draft", drawings={"draft": {"p0": {"NSE:D": _doc("d")}}}),
        T0,
    )

    assert result.removed == [{"context": WS_A, "reason": "pruned_context"}]
    contexts = {key[0] for key in _rows(db)}
    assert contexts == {"grid", WS_B, "draft"}
    summary = service.summary(USER, now=T0)
    assert summary["pruned_contexts"] == {WS_A: "2026-11-28T11:12:40Z"}
    assert service.summary(USER, now=T0 + timedelta(days=91))["pruned_contexts"] == {}
    assert WS_A not in db.read_head(USER).contexts_seen
    _bytes_hold(db)


def test_the_seventeenth_context_drops_the_one_seen_least_recently(db, service):
    _save(
        service,
        _body(
            workspace_context="grid",
            workspace=_workspace(),
            drawings={"grid": {"p0": {"NSE:G": _doc("g")}}},
        ),
        T0 - timedelta(days=60),
    )
    contexts = [f"ws:{i:016x}" for i in range(16)]
    for index, context in enumerate(contexts[:15]):
        _save(
            service,
            _body(drawings={context: {"p0": {"NSE:A": _doc(context)}}}),
            T0 - timedelta(days=50 - index),
        )
    assert len(db.read_head(USER).contexts_seen) == 16

    result = _save(service, _body(drawings={contexts[15]: {"p0": {"NSE:A": _doc("new")}}}), T0)

    assert result.removed == [{"context": contexts[0], "reason": "dropped_context"}]
    seen = db.read_head(USER).contexts_seen
    assert len(seen) == 16
    assert "grid" in seen and contexts[0] not in seen
    assert service.summary(USER, now=T0)["pruned_contexts"] == {contexts[0]: "2026-11-28T11:12:40Z"}
    _bytes_hold(db)


def test_the_removed_list_is_capped_and_counts_the_rest(db, service, monkeypatch):
    from services import chart_sync_service

    monkeypatch.setattr(chart_sync_service, "REMOVED_MAX", 2)
    _save(
        service,
        _body(drawings={"grid": {"p0": {f"NSE:E{i}": EMPTY for i in range(5)}}}),
        T0 - timedelta(days=40),
    )

    result = _save(service, _body(drawings={"grid": {"p1": {"NSE:A": _doc("a")}}}), T0)

    assert len(result.removed) == 2
    assert result.removed_more == 3
    assert len(_rows(db)) == 1


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------


def test_a_thousand_entries_run_one_upsert_statement(db, service):
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        body = _body(drawings={"grid": {"p0": {f"NSE:S{i}": _doc(f"d{i}") for i in range(1_000)}}})
        result = _save(service, body)
    finally:
        event.remove(db.engine, "before_cursor_execute", record)

    assert len(result.taken) == 1_000
    assert len([s for s in seen if "ON CONFLICT" in s.upper()]) == 1
    assert not [
        s
        for s in seen
        if s.lstrip().upper().startswith("INSERT INTO CHART_SYNC_DRAWINGS")
        and "ON CONFLICT" not in s.upper()
    ]


def test_drawings_bytes_equals_the_sum_after_every_mode(db, service):
    _first_run(service)
    _bytes_hold(db)
    _save(service, _fixture("put_replace.json"), T0 + timedelta(minutes=1))
    _bytes_hold(db)
    _save(
        service,
        _body(
            "mirror",
            drawings={"grid": {"p0": {"NSE:N": _doc("n")}}},
            present={"grid": {"p0": ["NSE:N"]}},
        ),
        T0 + timedelta(minutes=2),
    )
    _bytes_hold(db)
    other = _fixture("put_first_run.json")
    other["drawings"]["grid"]["p1"]["NSE:NEW"] = _doc("q")
    _save(service, other, T0 + timedelta(minutes=3))
    _bytes_hold(db)


def test_a_lost_compare_and_set_decides_again_and_three_in_a_row_are_a_conflict(
    db, service, monkeypatch
):
    from services import chart_sync_service

    _first_run(service)
    real = db.read_head
    stale_reads = {"left": 1}

    def stale(username, **kwargs):
        head = real(username, **kwargs)
        if kwargs.get("conn") is not None and stale_reads["left"] > 0 and head is not None:
            stale_reads["left"] -= 1
            return dataclasses.replace(head, revision=head.revision - 1)
        return head

    monkeypatch.setattr(db, "read_head", stale)
    body = _body(drawings={"grid": {"p0": {"NSE:INFY": _doc("after-a-race")}}})
    result = _save(service, body, T0 + timedelta(minutes=1))
    assert result.revision == 2
    assert stale_reads["left"] == 0

    stale_reads["left"] = 3
    with pytest.raises(ChartSetupError) as caught:
        _save(
            service,
            _body(drawings={"grid": {"p0": {"NSE:INFY": _doc("lost")}}}),
            T0 + timedelta(minutes=2),
        )
    assert caught.value.status == 409
    assert caught.value.reason == "conflict"
    assert caught.value.message == chart_sync_service.CONFLICT_MESSAGE
    assert db.read_head(USER).revision == 2
    assert _rows(db)[("grid", "p0", "NSE:INFY")][0] == _doc("after-a-race")


def test_missing_tables_are_unavailable_and_logged_once(db, service, monkeypatch):
    from services import chart_sync_service

    with db.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE chart_sync_drawings")
        conn.exec_driver_sql("DROP TABLE chart_sync_state")
    warnings: list[str] = []
    monkeypatch.setattr(
        chart_sync_service.logger, "warning", lambda message, *a: warnings.append(message)
    )
    monkeypatch.setattr(
        chart_sync_service.logger,
        "exception",
        lambda *a, **k: pytest.fail("a missing table is not an exception to log"),
    )

    for _ in range(2):
        with pytest.raises(chart_sync_service.ChartSyncUnavailable) as caught:
            _first_run(service)
        assert caught.value.reason == "unavailable"
        assert caught.value.message == (
            "Chart setup cannot be saved yet. Restart OpenAlgo to finish its update."
        )
    with pytest.raises(chart_sync_service.ChartSyncUnavailable):
        service.summary(USER)

    assert len(warnings) == 1


def test_a_missing_column_is_unavailable_too(db, service):
    from services import chart_sync_service

    with db.engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE chart_sync_drawings DROP COLUMN scrub_version")

    with pytest.raises(chart_sync_service.ChartSyncUnavailable):
        _first_run(service)


# ---------------------------------------------------------------------------
# The summary and the devices seam
# ---------------------------------------------------------------------------


def test_the_summary_before_anything_is_saved(db, service):
    assert service.summary(USER) == {
        "store_id": None,
        "revision": 0,
        "saved_at": None,
        "writer_id": None,
        "devices_reading": False,
        "pruned_contexts": {},
    }


def test_the_summary_after_a_save(db, service):
    result = _first_run(service)

    assert service.summary(USER, now=T0) == {
        "store_id": result.store_id,
        "revision": 1,
        "saved_at": "2026-11-28T11:12:40Z",
        "writer_id": WRITER,
        "devices_reading": False,
        "pruned_contexts": {},
    }


def test_no_device_reads_charts_until_device_sign_in_wires_it(db, service):
    assert service.devices_reading(USER) is False


def test_saves_of_two_accounts_never_meet(db, service):
    _first_run(service)
    other = _save(service, _fixture("put_first_run.json"), user="other-account")
    assert other.revision == 1
    assert other.store_id != db.read_head(USER).store_id
    with db.engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(db.ChartSyncDrawing)).scalar() == 6


def test_the_seen_contexts_are_capped_keeping_grid_the_one_on_screen_and_the_newest(service):
    seen = {f"ws:{i:016x}": f"2026-11-{i + 1:02d}T00:00:00Z" for i in range(20)}
    seen["grid"] = "not a time"
    seen["draft"] = "2020-01-01T00:00:00Z"

    capped = service._capped_seen(seen, "draft")

    assert len(capped) == LIMITS["contexts"]
    assert "grid" in capped and "draft" in capped
    assert f"ws:{19:016x}" in capped and f"ws:{0:016x}" not in capped
