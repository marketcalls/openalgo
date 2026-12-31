"""Chart setup saves racing under real threads lose nothing and never conflict.

Under the gthread worker two browser tabs (or a first run split into several
requests and a later save) can reach ``PUT /chart-sync/api/state`` at the same
moment on two real threads. A save that read the head and then tried its
compare-and-set would see the same revision as its rival, and one of them
would lose (the second design review's model of that failed 4 runs in 20); in
WAL mode a deferred transaction that read first cannot write at all
(``SQLITE_BUSY_SNAPSHOT``). ``save_transaction`` takes the write lock with
``BEGIN IMMEDIATE`` before the first read, so the saves queue: every one is
stored, the revision moves once per save, and none answers 409. Each case is
run twenty times in this one test run.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from sqlalchemy import event

from database import chart_sync_db
from database.engine_factory import create_db_engine
from services import chart_sync_service
from utils.chart_sync.document import ChartSetupError, parse_save_request

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chart_sync"
USER = "trader"
SAVERS = 8
REPETITIONS = 20
THREAD_PREFIX = "chart-sync-race-"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _request(body: dict):
    return parse_save_request(json.dumps(body).encode("utf-8"))


def _doc(name: str) -> dict:
    return {"version": 2, "drawings": [{"id": name, "tool": "trendline"}]}


@pytest.fixture
def fresh_store(tmp_path, monkeypatch):
    """A function that points the store at a new database file."""
    engines = []

    def make(index: int):
        engine = create_db_engine(f"sqlite:///{(tmp_path / f'race-{index}.db').as_posix()}")
        engines.append(engine)
        monkeypatch.setattr(chart_sync_db, "engine", engine)
        chart_sync_db.init_db()
        return engine

    yield make
    for engine in engines:
        engine.dispose()


def _race(target) -> list:
    """Run ``target(i)`` on SAVERS real threads released together by a barrier."""
    barrier = threading.Barrier(SAVERS)
    results: list = [None] * SAVERS
    errors: list[BaseException] = []

    def runner(index: int) -> None:
        try:
            barrier.wait(10)
            results[index] = target(index)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=runner, args=(i,), name=f"{THREAD_PREFIX}{i}")
        for i in range(SAVERS)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not [t.name for t in threads if t.is_alive()], "a save hung"
    assert not [t for t in threading.enumerate() if t.name.startswith(THREAD_PREFIX)]
    conflicts = [exc for exc in errors if isinstance(exc, ChartSetupError) and exc.status == 409]
    assert conflicts == [], "a save answered 409"
    assert errors == [], errors[:3]
    return results


def _first_statements(engine) -> dict[str, str]:
    """The first statement each racing thread ran, by thread name."""
    first: dict[str, str] = {}

    def record(conn, cursor, statement, parameters, context, executemany):
        name = threading.current_thread().name
        if name.startswith(THREAD_PREFIX):
            first.setdefault(name, statement)

    event.listen(engine, "before_cursor_execute", record)
    return first


def test_eight_saves_of_different_instruments_all_land(fresh_store):
    for repetition in range(REPETITIONS):
        engine = fresh_store(repetition)
        chart_sync_service.save(
            USER, _request(_fixture("put_first_run.json")), openalgo_version="2.0.3.7"
        )
        start = chart_sync_db.read_head(USER).revision
        first = _first_statements(engine)

        def save(index: int):
            body = {
                "mode": "replace",
                "writer": f"browserTab{index:06d}",
                "library": "2.7.5",
                "drawings": {"grid": {"p0": {f"NSE:RACE{index}": _doc(f"r{index}")}}},
            }
            return chart_sync_service.save(USER, _request(body), openalgo_version="2.0.3.7")

        results = _race(save)

        head = chart_sync_db.read_head(USER)
        assert head.revision == start + SAVERS, f"repetition {repetition}"
        assert sorted(r.revision for r in results) == list(range(start + 1, start + SAVERS + 1))
        stored = {m.instrument for m in chart_sync_db.read_entry_meta(USER, contexts=["grid"])}
        assert {f"NSE:RACE{i}" for i in range(SAVERS)} <= stored, f"repetition {repetition}"
        with engine.connect() as conn:
            assert head.drawings_bytes == chart_sync_db.non_empty_bytes(conn, USER)
        # Every save took the write lock before it read anything.
        assert len(first) == SAVERS
        assert all(s.strip().upper() == "BEGIN IMMEDIATE" for s in first.values()), first


def test_eight_first_runs_on_an_empty_store_leave_one_workspace_and_every_instrument(
    fresh_store,
):
    for repetition in range(REPETITIONS):
        fresh_store(100 + repetition)

        def first_run(index: int):
            body = _fixture("put_first_run.json")
            body["writer"] = f"browserTab{index:06d}"
            body["workspace"]["panes"][0]["interval"] = f"{index + 1}m"
            body["drawings"]["grid"]["p1"][f"NSE:OWN{index}"] = _doc(f"own{index}")
            return chart_sync_service.save(USER, _request(body), openalgo_version="2.0.3.7")

        results = _race(first_run)

        statuses = sorted(r.workspace for r in results)
        assert statuses == ["kept"] * (SAVERS - 1) + ["taken"], f"repetition {repetition}"
        assert len({r.store_id for r in results}) == 1
        head = chart_sync_db.read_head(USER, with_texts=True)
        assert head.store_id == results[0].store_id
        winner = next(i for i, r in enumerate(results) if r.workspace == "taken")
        assert json.loads(head.workspace)["panes"][0]["interval"] == f"{winner + 1}m"
        stored = {m.instrument for m in chart_sync_db.read_entry_meta(USER, contexts=["grid"])}
        assert {f"NSE:OWN{i}" for i in range(SAVERS)} <= stored, f"repetition {repetition}"
        assert head.revision == SAVERS
