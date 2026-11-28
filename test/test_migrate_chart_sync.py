"""The chart setup tables reach an existing install through upgrade/.

An install that upgrades with ``git pull`` and ``migrate_all.py`` gets the two
tables and their index from ``upgrade/migrate_chart_sync.py``; the app also
creates them at startup. Tested against a database holding other tables and
rows, the way a trader's ``openalgo.db`` does, because a migration that works
on an empty file and fails on a populated one is the usual failure.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_chart_sync.py"

sys.path.insert(0, str(ROOT / "upgrade"))
import migrate_all  # noqa: E402

#: Tables an existing openalgo.db holds, with rows, none of them chart sync's.
OLD_SCHEMA = """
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

TABLES = ("chart_sync_state", "chart_sync_drawings")
INDEX = "ix_chart_sync_drawings_user_changed"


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


@pytest.fixture
def old_db(tmp_path):
    path = tmp_path / "openalgo.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.commit()
    conn.close()
    return path


def test_the_script_creates_both_tables_and_the_index_and_touches_nothing_else(old_db):
    before = _others(old_db)

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration complete" in result.stdout
    tables = {
        row[0] for row in _query(old_db, "SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(TABLES) <= tables
    indexes = _query(old_db, f"SELECT tbl_name FROM sqlite_master WHERE name = '{INDEX}'")
    assert indexes == [("chart_sync_drawings",)]
    assert _others(old_db) == before


def test_the_tables_have_the_models_columns(old_db):
    from database.chart_sync_db import ChartSyncDrawing, ChartSyncState

    assert _run(_url(old_db)).returncode == 0

    for model in (ChartSyncState, ChartSyncDrawing):
        columns = [row[1] for row in _query(old_db, f"PRAGMA table_info({model.__tablename__})")]
        assert columns == [column.name for column in model.__table__.columns]
    primary = [
        row[1]
        for row in sorted(
            _query(old_db, "PRAGMA table_info(chart_sync_drawings)"), key=lambda r: r[5]
        )
        if row[5]
    ]
    assert primary == ["username", "context", "pane", "instrument"]


def test_a_second_run_changes_nothing_and_succeeds(old_db):
    assert _run(_url(old_db)).returncode == 0
    schema = _schema(old_db)

    again = _run(_url(old_db))

    assert again.returncode == 0, again.stdout + again.stderr
    assert "[SKIP]" in again.stdout
    assert _schema(old_db) == schema


def test_status_reports_each_part_and_changes_nothing(old_db):
    schema = _schema(old_db)

    status = _run(_url(old_db), "--status")

    assert status.returncode == 0, status.stdout + status.stderr
    for name in (*TABLES, INDEX):
        assert f"{name}" in status.stdout
    assert status.stdout.count("missing") == 3
    assert _schema(old_db) == schema

    assert _run(_url(old_db)).returncode == 0
    status = _run(_url(old_db), "--status")
    assert status.stdout.count("present") == 3
    assert "Nothing to change." in status.stdout


def test_a_missing_index_is_added_to_tables_that_exist(old_db):
    assert _run(_url(old_db)).returncode == 0
    conn = sqlite3.connect(old_db)
    conn.execute(f"DROP INDEX {INDEX}")
    conn.commit()
    conn.close()

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert _query(old_db, f"SELECT name FROM sqlite_master WHERE name = '{INDEX}'") == [(INDEX,)]


def test_no_database_yet_creates_no_file(tmp_path):
    path = tmp_path / "db" / "openalgo.db"

    result = _run(_url(path))

    assert result.returncode == 0, result.stdout + result.stderr
    assert not path.exists()


def test_migrate_all_runs_it_once_last_and_requires_it():
    names = [script for script, _description in migrate_all.MIGRATIONS]

    assert names.count("migrate_chart_sync.py") == 1
    assert names[-1] == "migrate_chart_sync.py"
    assert "migrate_chart_sync.py" in migrate_all.REQUIRED_MIGRATIONS
    assert SCRIPT.is_file()
