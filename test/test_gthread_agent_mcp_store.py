"""MCP connector rows under real threads: a switch and an edit that cross.

Under gthread two settings requests run on real threads together. Switching a
connector on reads its row, checks the test passed against what is saved, and
writes; an edit that lands between the check and the write must win, so the
connector stays off with its test cleared. The other order matters too: an
edit that read the row before a switch-on committed must still leave it off,
since the ORM writes only the columns it saw change.

Each thread uses its own scoped session on one scratch SQLite file.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from database import agent_db
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import registry, store

URL = "https://mcp.acme.example/mcp"
EDITED_URL = "https://mcp.acme.example/v2/mcp"


@pytest.fixture
def rows(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'agent.db').as_posix()}", poolclass=NullPool)
    agent_db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db, "engine", engine)
    monkeypatch.setattr(mcp_modules, "loaded_modules", lambda: ())
    registry.invalidate()
    row = store.create_custom(
        key="acme", title="Acme", url=URL, description="", use_for="", headers={}
    )
    store.record_test(
        "acme", rev=row.config_rev, ok=True, message="ok", tools=[{"name": "search_notes"}]
    )
    session.remove()
    yield session
    session.remove()
    registry.invalidate()
    engine.dispose()


def _on_another_thread(work) -> None:
    """Run ``work`` as another request on its own thread; its exception fails the test."""

    def run() -> None:
        try:
            work()
        finally:
            agent_db.db_session.remove()

    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="other-request")
    try:
        request = pool.submit(run)
        finished, _pending = wait([request], timeout=30)
        assert finished, "the other request did not finish"
        request.result()
    finally:
        pool.shutdown(wait=False)


def _edit() -> None:
    store.update_custom(
        "acme", title="Acme", url=EDITED_URL, description="", use_for="", headers={}
    )


def _saved(session) -> store.ConnectorRow:
    session.remove()
    row = store.get_row("acme")
    assert row is not None
    return row


def test_an_edit_landing_between_the_check_and_the_switch_keeps_it_off(monkeypatch, rows):
    real = store._compare_and_set
    landed: list[int] = []

    def edit_lands_first(key, rev, values, **kwargs):
        if values.get("enabled") and not landed:
            landed.append(1)
            _on_another_thread(_edit)
        return real(key, rev, values, **kwargs)

    monkeypatch.setattr(store, "_compare_and_set", edit_lands_first)

    with pytest.raises(store.StoreError) as caught:
        store.set_enabled("acme", True)

    assert landed == [1]
    assert caught.value.status == 409
    row = _saved(rows)
    assert row.url == EDITED_URL
    assert row.enabled is False and row.test_current is False


def test_a_switch_on_landing_while_an_edit_is_being_saved_is_undone(monkeypatch, rows):
    real = store._commit
    landed: list[int] = []

    def switch_lands_first(action, key):
        if action == "edit" and not landed:
            landed.append(1)
            _on_another_thread(lambda: store.set_enabled("acme", True))
        return real(action, key)

    monkeypatch.setattr(store, "_commit", switch_lands_first)

    store.update_custom(
        "acme", title="Acme", url=EDITED_URL, description="", use_for="", headers={}
    )

    assert landed == [1]
    row = _saved(rows)
    assert row.url == EDITED_URL
    assert row.enabled is False and row.test_current is False


def test_a_test_that_finished_after_an_edit_is_not_recorded(monkeypatch, rows):
    row = store.get_row("acme")
    assert row is not None
    rev = row.config_rev
    rows.remove()
    _on_another_thread(_edit)

    assert store.record_test("acme", rev=rev, ok=True, message="ok", tools=[]) is None
    row = _saved(rows)
    assert row.test_current is False and row.last_test_ok is None
