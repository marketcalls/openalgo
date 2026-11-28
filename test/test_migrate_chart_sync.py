"""The chart setup tables reach every install, and never block an upgrade.

The app creates the two tables, the columns added since and their indexes at
startup (``("Chart Sync DB", ...)`` in ``app.py``'s ``db_init_functions``), so
``install.sh``, ``install-multi.sh`` and a plain ``git pull`` and restart get
them. ``upgrade/migrate_chart_sync.py`` does the same for an install that runs
``migrate_all.py``, and is deliberately not a required migration: a failure
there must not stop an upgrade or a Docker start for a feature traders without
a device never use.

Tested against a database holding other tables and rows, the way a trader's
``openalgo.db`` does, and against tables the first build of this feature
created (forced back to that schema with rows in them), because a migration
that works on an empty file and fails on a populated one is the usual failure.
"""

from __future__ import annotations

import ast
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_chart_sync.py"

#: Tables an existing openalgo.db holds, with rows, none of them chart sync's.
OTHER_TABLES = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username VARCHAR(80) UNIQUE NOT NULL,
    email VARCHAR(120) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    is_admin BOOLEAN
);
CREATE TABLE api_keys (
    id INTEGER PRIMARY KEY,
    user_id VARCHAR(80) UNIQUE NOT NULL,
    api_key_hash TEXT NOT NULL,
    api_key_encrypted TEXT NOT NULL,
    created_at DATETIME
);
CREATE TABLE chart_preferences (
    user_id VARCHAR(80) NOT NULL,
    key VARCHAR(50) NOT NULL,
    value TEXT,
    updated_at DATETIME,
    PRIMARY KEY (user_id, key)
);
CREATE INDEX ix_api_keys_user ON api_keys (user_id);
INSERT INTO users VALUES (1, 'trader', 'trader@example.com', 'argon2-hash', 1);
INSERT INTO api_keys VALUES (1, 'trader', 'hash', 'ciphertext', '2026-10-01 09:00:00');
INSERT INTO chart_preferences VALUES ('trader', 'theme', 'dark', '2026-11-01 10:00:00');
INSERT INTO chart_preferences VALUES ('trader', 'layout', '{"a":1}', '2026-11-02 10:00:00');
"""

#: The schema the first build (13e6b0b9c) created, with a saved setup in it.
FIRST_BUILD = """
CREATE TABLE chart_sync_state (
    username VARCHAR(255) NOT NULL,
    store_id VARCHAR(16) NOT NULL,
    revision INTEGER NOT NULL,
    workspace TEXT,
    workspace_sha VARCHAR(64),
    workspace_context VARCHAR(24),
    workspace_panes TEXT,
    preferences TEXT,
    preferences_sha VARCHAR(64),
    contexts_seen TEXT NOT NULL,
    drawings_bytes INTEGER NOT NULL,
    writer_id VARCHAR(32),
    writer_library VARCHAR(16),
    writer_openalgo VARCHAR(16),
    saved_at DATETIME,
    created_at DATETIME,
    PRIMARY KEY (username)
);
CREATE TABLE chart_sync_drawings (
    username VARCHAR(255) NOT NULL,
    context VARCHAR(24) NOT NULL,
    pane VARCHAR(32) NOT NULL,
    instrument VARCHAR(200) NOT NULL,
    document TEXT NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    bytes INTEGER NOT NULL,
    empty BOOLEAN NOT NULL,
    changed_at DATETIME NOT NULL,
    PRIMARY KEY (username, context, pane, instrument)
);
CREATE INDEX ix_chart_sync_drawings_user_changed ON chart_sync_drawings (username, changed_at);
INSERT INTO chart_sync_state VALUES ('trader', '7f3a9c01b2d4e6f8', 4, '{"panes":[]}', 'aa',
    'grid', '[]', NULL, NULL, '{"grid":"2026-11-20T04:01:13Z"}', 42, 'q2Jx0bE1n9wYxk3a',
    '2.7.5', '2.0.3.7', '2026-11-20 04:01:13', '2026-11-19 10:00:00');
INSERT INTO chart_sync_drawings VALUES ('trader', 'grid', 'p0', 'NSE:INFY',
    '{"drawings":[{"id":"d1"}],"version":2}', 'bb', 42, 0, '2026-11-20 04:01:13');
"""

TABLES = ("chart_sync_state", "chart_sync_drawings")
COLUMNS = (
    "chart_sync_state.custom_ids",
    "chart_sync_state.custom_ids_sha",
    "chart_sync_state.scrub_version",
    "chart_sync_state.contexts_pruned",
    "chart_sync_drawings.scrub_version",
)
INDEXES = ("ix_chart_sync_drawings_user_changed", "ix_chart_sync_drawings_user_empty_bytes")
PARTS = (*TABLES, *COLUMNS, *INDEXES)


def _url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _run(database_url: str, *args: str):
    """Run the real script from the project root, as migrate_all.py runs it.

    The test settings put logs in a relative LOG_DIR, which from upgrade/
    would point at a directory a fresh checkout does not have.
    """
    env = dict(os.environ)
    env["DATABASE_URL"] = database_url
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


def _query(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _schema(path: Path) -> list[tuple]:
    return _query(path, "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name")


def _columns(path: Path, table: str) -> list[str]:
    return [row[1] for row in _query(path, f"PRAGMA table_info({table})")]


def _others(path: Path) -> dict:
    """The schema and rows of every table chart sync does not own."""
    names = [
        row[0]
        for row in _query(path, "SELECT name FROM sqlite_master WHERE type = 'table'")
        if not row[0].startswith("chart_sync_")
    ]
    schema = [row for row in _schema(path) if not row[2].startswith("chart_sync_")]
    return {
        "schema": schema,
        "rows": {name: _query(path, f'SELECT * FROM "{name}" ORDER BY 1') for name in names},
    }


def _database(tmp_path: Path, *scripts: str) -> Path:
    path = tmp_path / "openalgo.db"
    conn = sqlite3.connect(path)
    for script in scripts:
        conn.executescript(script)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def old_db(tmp_path):
    return _database(tmp_path, OTHER_TABLES)


@pytest.fixture
def first_build_db(tmp_path):
    return _database(tmp_path, OTHER_TABLES, FIRST_BUILD)


def test_the_script_creates_every_part_and_touches_nothing_else(old_db):
    before = _others(old_db)

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration complete" in result.stdout
    tables = {
        row[0] for row in _query(old_db, "SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(TABLES) <= tables
    for index in INDEXES:
        found = _query(old_db, f"SELECT tbl_name FROM sqlite_master WHERE name = '{index}'")
        assert found == [("chart_sync_drawings",)], index
    assert _others(old_db) == before


def test_the_tables_have_the_models_columns(old_db):
    from database.chart_sync_db import ChartSyncDrawing, ChartSyncState

    assert _run(_url(old_db)).returncode == 0

    for model in (ChartSyncState, ChartSyncDrawing):
        assert _columns(old_db, model.__tablename__) == [c.name for c in model.__table__.columns]
    primary = [
        row[1]
        for row in sorted(
            _query(old_db, "PRAGMA table_info(chart_sync_drawings)"), key=lambda r: r[5]
        )
        if row[5]
    ]
    assert primary == ["username", "context", "pane", "instrument"]


def test_tables_of_the_first_build_gain_the_columns_with_their_defaults(first_build_db):
    from database.chart_sync_db import ChartSyncDrawing, ChartSyncState

    before = _others(first_build_db)
    rows_before = (
        _query(first_build_db, "SELECT COUNT(*) FROM chart_sync_state"),
        _query(first_build_db, "SELECT COUNT(*) FROM chart_sync_drawings"),
    )

    result = _run(_url(first_build_db))

    assert result.returncode == 0, result.stdout + result.stderr
    for name in (*COLUMNS, "ix_chart_sync_drawings_user_empty_bytes"):
        assert f"[OK] Created {name}" in result.stdout
    for model in (ChartSyncState, ChartSyncDrawing):
        assert set(_columns(first_build_db, model.__tablename__)) == {
            c.name for c in model.__table__.columns
        }
    # The saved setup is still there, and records the old rule so that it is
    # scrubbed again before a device reads it.
    assert _query(
        first_build_db,
        "SELECT revision, store_id, scrub_version, contexts_pruned, custom_ids, custom_ids_sha "
        "FROM chart_sync_state",
    ) == [(4, "7f3a9c01b2d4e6f8", 1, "{}", None, None)]
    assert _query(first_build_db, "SELECT instrument, scrub_version FROM chart_sync_drawings") == [
        ("NSE:INFY", 1)
    ]
    assert (
        _query(first_build_db, "SELECT COUNT(*) FROM chart_sync_state"),
        _query(first_build_db, "SELECT COUNT(*) FROM chart_sync_drawings"),
    ) == rows_before
    assert _others(first_build_db) == before

    schema = _schema(first_build_db)
    again = _run(_url(first_build_db))
    assert again.returncode == 0, again.stdout + again.stderr
    assert "[SKIP]" in again.stdout
    assert _schema(first_build_db) == schema


def test_a_second_run_changes_nothing_and_succeeds(old_db):
    assert _run(_url(old_db)).returncode == 0
    schema = _schema(old_db)

    again = _run(_url(old_db))

    assert again.returncode == 0, again.stdout + again.stderr
    assert "[SKIP]" in again.stdout
    assert _schema(old_db) == schema


def test_status_reports_each_part_and_changes_nothing(first_build_db):
    schema = _schema(first_build_db)

    status = _run(_url(first_build_db), "--status")

    assert status.returncode == 0, status.stdout + status.stderr
    lines = {line.split()[0]: line.split()[1] for line in status.stdout.splitlines()[2:-1]}
    assert lines == {
        "chart_sync_state": "present",
        "chart_sync_state.custom_ids": "missing",
        "chart_sync_state.custom_ids_sha": "missing",
        "chart_sync_state.scrub_version": "missing",
        "chart_sync_state.contexts_pruned": "missing",
        "chart_sync_drawings": "present",
        "chart_sync_drawings.scrub_version": "missing",
        "ix_chart_sync_drawings_user_changed": "present",
        "ix_chart_sync_drawings_user_empty_bytes": "missing",
    }
    assert "Would create 6 part(s)." in status.stdout
    assert _schema(first_build_db) == schema

    assert _run(_url(first_build_db)).returncode == 0
    status = _run(_url(first_build_db), "--status")
    assert status.stdout.count("present") == len(PARTS)
    assert "Nothing to change." in status.stdout


def test_a_missing_index_is_added_to_tables_that_exist(old_db):
    assert _run(_url(old_db)).returncode == 0
    conn = sqlite3.connect(old_db)
    conn.execute("DROP INDEX ix_chart_sync_drawings_user_empty_bytes")
    conn.commit()
    conn.close()

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert _query(
        old_db,
        "SELECT name FROM sqlite_master WHERE name = 'ix_chart_sync_drawings_user_empty_bytes'",
    ) == [("ix_chart_sync_drawings_user_empty_bytes",)]


def test_no_database_yet_creates_no_file(tmp_path):
    path = tmp_path / "db" / "openalgo.db"

    result = _run(_url(path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert not path.exists()


def test_startup_creation_adds_the_same_parts(first_build_db, monkeypatch):
    from database import chart_sync_db
    from database.engine_factory import create_db_engine

    engine = create_db_engine(_url(first_build_db))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    try:
        chart_sync_db.init_db()
        assert not any(chart_sync_db.schema_parts(engine).values())
        chart_sync_db.init_db()
    finally:
        engine.dispose()
    assert _query(first_build_db, "SELECT scrub_version FROM chart_sync_drawings") == [(1,)]


def _assignments(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }


def test_migrate_all_runs_it_once_last_and_does_not_require_it():
    # Read, not imported: migrate_all replaces sys.stdout at import on Windows.
    assigned = _assignments(ROOT / "upgrade" / "migrate_all.py")
    names = [script for script, _description in ast.literal_eval(assigned["MIGRATIONS"])]
    required = ast.literal_eval(assigned["REQUIRED_MIGRATIONS"].args[0])

    assert names.count("migrate_chart_sync.py") == 1
    assert names[-1] == "migrate_chart_sync.py"
    assert "migrate_chart_sync.py" not in required
    assert SCRIPT.is_file()


def test_the_app_creates_the_tables_at_startup():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    imports = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "database.chart_sync_db"
    ]
    assert [(alias.name, alias.asname) for node in imports for alias in node.names] == [
        ("init_db", "ensure_chart_sync_tables_exists")
    ]
    entries = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Tuple)
        and len(node.elts) == 2
        and isinstance(node.elts[0], ast.Constant)
        and node.elts[0].value == "Chart Sync DB"
    ]
    assert len(entries) == 1
    assert isinstance(entries[0].elts[1], ast.Name)
    assert entries[0].elts[1].id == "ensure_chart_sync_tables_exists"
    lists = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(getattr(t, "id", None) == "db_init_functions" for t in node.targets)
    ]
    assert len(lists) == 1 and entries[0] in lists[0].value.elts
