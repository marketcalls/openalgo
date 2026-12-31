"""The short-option margin setting reaches an existing install cleanly.

The old ``option_sell_leverage`` setting meant a short option blocked only its
premium. The replacement is ``option_sell_margin_percent`` on the underlying
notional. An install that upgrades through migrate_all.py must get the new
setting, lose the retired key, and keep every other setting as it saved it.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_sandbox_option_margin.py"

OLD_SCHEMA = """
CREATE TABLE sandbox_config (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    config_key VARCHAR(100) UNIQUE NOT NULL,
    config_value TEXT NOT NULL,
    description TEXT,
    updated_at DATETIME NOT NULL
);
"""

OLD_ROWS = """
INSERT INTO sandbox_config (config_key, config_value, description, updated_at)
VALUES
    ('starting_capital', '10000000.00', 'Starting capital', '2026-10-01 00:00:00'),
    ('equity_mis_leverage', '8', 'Leverage the trader changed', '2026-10-05 00:00:00'),
    ('option_sell_leverage', '1', 'Leverage for selling options', '2026-10-01 00:00:00');
"""


def _url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _old_database(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.executescript(OLD_ROWS)
    conn.commit()
    conn.close()
    return path


def _rows(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _run(database_url: str, *args: str):
    env = dict(os.environ)
    env["SANDBOX_DATABASE_URL"] = database_url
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


@pytest.fixture
def old_db(tmp_path):
    return _old_database(tmp_path / "sandbox.db")


def test_replaces_legacy_key_and_keeps_other_settings(old_db):
    before = _rows(
        old_db,
        "SELECT config_key, config_value FROM sandbox_config "
        "WHERE config_key <> 'option_sell_leverage' ORDER BY config_key",
    )

    result = _run(_url(old_db))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration complete" in result.stdout

    rows = dict(
        _rows(old_db, "SELECT config_key, config_value FROM sandbox_config ORDER BY config_key")
    )
    assert "option_sell_leverage" not in rows
    assert rows["option_sell_margin_percent"] == "11.5"
    for key, value in before:
        assert rows[key] == value, key


def test_is_idempotent_and_status_describes_what_changes(old_db):
    status_before = _run(_url(old_db), "--status")
    assert status_before.returncode == 0
    assert "add default 11.5" in status_before.stdout
    assert "remove" in status_before.stdout
    assert (
        _rows(
            old_db,
            "SELECT config_key FROM sandbox_config WHERE config_key = 'option_sell_margin_percent'",
        )
        == []
    )

    first = _run(_url(old_db))
    assert first.returncode == 0
    after_first = _rows(
        old_db,
        "SELECT config_key, config_value, description FROM sandbox_config ORDER BY config_key",
    )

    second = _run(_url(old_db))
    assert second.returncode == 0
    assert "SKIP" in second.stdout
    assert (
        _rows(
            old_db,
            "SELECT config_key, config_value, description FROM sandbox_config ORDER BY config_key",
        )
        == after_first
    )

    status_after = _run(_url(old_db), "--status")
    assert status_after.returncode == 0
    assert "Nothing to change." in status_after.stdout


def test_keeps_a_percentage_the_trader_already_saved(old_db):
    conn = sqlite3.connect(old_db)
    conn.execute(
        "INSERT INTO sandbox_config (config_key, config_value, description, updated_at) "
        "VALUES ('option_sell_margin_percent', '13.5', 'customised', '2026-11-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    result = _run(_url(old_db))
    assert result.returncode == 0, result.stdout + result.stderr
    rows = _rows(
        old_db,
        "SELECT config_key, config_value, description FROM sandbox_config "
        "WHERE config_key IN ('option_sell_margin_percent', 'option_sell_leverage')",
    )
    assert rows == [("option_sell_margin_percent", "13.5", "customised")]
