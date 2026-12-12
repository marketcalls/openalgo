"""The migration that adds the device sign-in tables.

Run against a populated database forced back to the old schema (with and
without Remote MCP's tables), twice, and with ``--status``.
"""

import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_TABLES = {
    "device_authorizations",
    "device_grants",
    "device_refresh_tokens",
    "device_auth_settings",
}


def _migration():
    sys.path.insert(0, str(REPO_ROOT / "upgrade"))
    try:
        import migrate_device_auth as migration
    finally:
        sys.path.remove(str(REPO_ROOT / "upgrade"))
    return migration


def _run(monkeypatch, db_file: Path, *args: str) -> int:
    migration = _migration()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(sys, "argv", ["migrate_device_auth.py", *args])
    return migration.main()


def _old_database(path: Path, *, with_mcp: bool) -> None:
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
        db.execute("INSERT INTO users (username) VALUES ('trader')")
        db.execute(
            "CREATE TABLE api_keys (id INTEGER PRIMARY KEY, user_id TEXT, api_key_hash TEXT)"
        )
        db.execute("INSERT INTO api_keys (user_id, api_key_hash) VALUES ('trader', 'h')")
        db.execute("CREATE TABLE auth (id INTEGER PRIMARY KEY, name TEXT, broker TEXT)")
        db.executemany(
            "INSERT INTO auth (name, broker) VALUES (?, ?)",
            [("trader", "zerodha"), ("other", "dhan")],
        )
        if with_mcp:
            db.execute(
                "CREATE TABLE oauth_signing_keys (id INTEGER PRIMARY KEY, kid VARCHAR(64) "
                "NOT NULL UNIQUE, algorithm VARCHAR(16) NOT NULL, public_jwk TEXT NOT NULL, "
                "private_path VARCHAR(512) NOT NULL, is_active BOOLEAN NOT NULL, "
                "created_at DATETIME NOT NULL, rotated_at DATETIME)"
            )
            db.execute(
                "INSERT INTO oauth_signing_keys (kid, algorithm, public_jwk, private_path, "
                "is_active, created_at) VALUES ('mcpkid', 'RS256', '{}', '/keys/x.pem', 1, "
                "'2026-01-01 00:00:00')"
            )
            db.execute("CREATE TABLE oauth_clients (id INTEGER PRIMARY KEY, client_id TEXT)")
            db.execute("INSERT INTO oauth_clients (client_id) VALUES ('claude')")


def _tables(path: Path) -> set:
    with sqlite3.connect(path) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _indexes(path: Path) -> set:
    with sqlite3.connect(path) as db:
        return {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")
            if not r[0].startswith("sqlite_autoindex")
        }


def _counts(path: Path, tables) -> dict:
    with sqlite3.connect(path) as db:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}


@pytest.mark.parametrize("with_mcp", [False, True])
def test_creates_the_tables_and_keeps_every_other_row(tmp_path, monkeypatch, capsys, with_mcp):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=with_mcp)
    before_tables = _tables(db_file)
    before = _counts(db_file, before_tables)

    assert _run(monkeypatch, db_file) == 0
    out = capsys.readouterr().out
    after_tables = _tables(db_file)
    assert DEVICE_TABLES <= after_tables
    assert "oauth_signing_keys" in after_tables
    assert _counts(db_file, before_tables) == before
    assert "[OK]" in out
    # The partial unique index on the pending user code exists.
    assert "uq_device_authorizations_pending_user_code" in _indexes(db_file)
    # The migration never generates a key.
    assert _counts(db_file, ["oauth_signing_keys"])["oauth_signing_keys"] == (1 if with_mcp else 0)


def test_an_existing_signing_key_row_is_kept(tmp_path, monkeypatch):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=True)
    assert _run(monkeypatch, db_file) == 0
    with sqlite3.connect(db_file) as db:
        rows = db.execute(
            "SELECT kid, public_jwk, private_path, is_active FROM oauth_signing_keys"
        ).fetchall()
    assert rows == [("mcpkid", "{}", "/keys/x.pem", 1)]


def test_a_second_run_changes_nothing(tmp_path, monkeypatch, capsys):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    assert _run(monkeypatch, db_file) == 0
    capsys.readouterr()
    with sqlite3.connect(db_file) as db:
        schema = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert _run(monkeypatch, db_file) == 0
    out = capsys.readouterr().out
    assert "[SKIP]" in out
    assert "[OK]" not in out
    with sqlite3.connect(db_file) as db:
        assert (
            db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
            == schema
        )


def test_status_reports_and_changes_nothing(tmp_path, monkeypatch, capsys):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    before = _tables(db_file)
    assert _run(monkeypatch, db_file, "--status") == 0
    out = capsys.readouterr().out
    for table in DEVICE_TABLES | {"oauth_signing_keys"}:
        assert table in out
    assert "missing" in out
    assert _tables(db_file) == before

    assert _run(monkeypatch, db_file) == 0
    capsys.readouterr()
    assert _run(monkeypatch, db_file, "--status") == 0
    assert "Nothing to change." in capsys.readouterr().out


def test_a_missing_index_on_an_existing_table_is_added(tmp_path, monkeypatch):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    assert _run(monkeypatch, db_file) == 0
    with sqlite3.connect(db_file) as db:
        db.execute("DROP INDEX uq_device_authorizations_pending_user_code")
    assert _run(monkeypatch, db_file) == 0
    assert "uq_device_authorizations_pending_user_code" in _indexes(db_file)


def test_a_missing_database_is_left_alone(tmp_path, monkeypatch):
    db_file = tmp_path / "not-there.db"
    assert _run(monkeypatch, db_file) == 0
    assert not db_file.exists()


def test_registered_and_required_in_migrate_all():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sys, "platform", "test")
        from upgrade import migrate_all

    names = [name for name, _ in migrate_all.MIGRATIONS]
    assert names.count("migrate_device_auth.py") == 1
    assert "migrate_device_auth.py" in migrate_all.REQUIRED_MIGRATIONS


def _stored_settings(monkeypatch, db_file: Path):
    """What the app reads from this database, through its own reader."""
    from database import device_auth_db
    from database.engine_factory import create_db_engine
    from utils.device_auth import settings

    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setattr(device_auth_db, "engine", engine)
    settings._reset_for_tests()
    try:
        return settings.current(fresh=True)
    finally:
        engine.dispose()


def test_a_migrated_database_has_device_sign_in_off_with_trading_allowed(tmp_path, monkeypatch):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    # An old .env that still sets the retired keys: nothing is imported from it.
    monkeypatch.setenv("DEVICE_AUTH_ENABLED", "True")
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    monkeypatch.setenv("DEVICE_AUTH_TRUSTED_PROXIES", "local,docker_gateway")

    assert _run(monkeypatch, db_file) == 0

    assert _counts(db_file, ["device_auth_settings"]) == {"device_auth_settings": 0}
    stored = _stored_settings(monkeypatch, db_file)
    assert stored.values() == {
        "enabled": False,
        "write_enabled": True,
        "trusted_proxies": "local",
        "client_ip_header": "X-Real-IP",
    }


def test_an_install_that_ran_the_earlier_migration_gets_the_settings_table(
    tmp_path, monkeypatch, capsys
):
    from sqlalchemy import create_engine

    from database import device_auth_db

    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    # The device tables an earlier build of this migration made, without the settings.
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    for table in device_auth_db.TABLES:
        if table.name != "device_auth_settings":
            table.create(engine, checkfirst=True)
    engine.dispose()
    assert "device_auth_settings" not in _tables(db_file)

    assert _run(monkeypatch, db_file) == 0

    assert "[OK] Created device_auth_settings" in capsys.readouterr().out
    assert DEVICE_TABLES <= _tables(db_file)
    assert _stored_settings(monkeypatch, db_file).enabled is False
    # A second run has nothing left to do.
    assert _run(monkeypatch, db_file) == 0
    assert "[SKIP]" in capsys.readouterr().out


def test_a_setting_the_admin_saved_survives_a_second_run(tmp_path, monkeypatch):
    db_file = tmp_path / "old.db"
    _old_database(db_file, with_mcp=False)
    assert _run(monkeypatch, db_file) == 0
    with sqlite3.connect(db_file) as db:
        db.execute(
            "INSERT INTO device_auth_settings (id, enabled, write_enabled, trusted_proxies, "
            "client_ip_header) VALUES (1, 1, 0, 'local,docker_gateway', 'X-Forwarded-For')"
        )

    assert _run(monkeypatch, db_file) == 0

    stored = _stored_settings(monkeypatch, db_file)
    assert (stored.enabled, stored.write_enabled) == (True, False)
    assert stored.trusted_proxies == "local,docker_gateway"
