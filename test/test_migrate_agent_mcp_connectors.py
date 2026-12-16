"""The MCP connectors migration, in every order it can meet an installation.

``ag_mcp_server`` and its rows arrive by three paths: the app's own ``init_db``
at start, ``migrate_agent.py`` (which builds every agent table from the
metadata, with no rows) and ``migrate_agent_mcp_connectors.py``. Each order
must end with the same table and the same rows, and a run that finds the work
already done must change nothing. A trader's own changes to a row survive every
later run.
"""

import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy.orm import scoped_session, sessionmaker

from database import agent_db
from database.engine_factory import create_db_engine
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_agent  # noqa: E402
import migrate_agent_mcp_connectors as migration  # noqa: E402

NSE_ROWS = [
    ("nse_bhavcopy", "builtin", "nse", 1, "[]"),
    ("nse_cm_market", "builtin", "nse", 1, "[]"),
]


def _engine(tmp_path, name):
    return create_db_engine(f"sqlite:///{(tmp_path / name).as_posix()}")


def _rows(engine):
    with engine.connect() as connection:
        return [
            tuple(row)
            for row in connection.exec_driver_sql(
                "SELECT key, source, module_slug, enabled, header_names FROM ag_mcp_server "
                "ORDER BY key"
            ).all()
        ]


def _schema(engine):
    with engine.connect() as connection:
        return tuple(
            tuple(row)
            for row in connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_master WHERE tbl_name = 'ag_mcp_server' "
                "ORDER BY type, name"
            ).all()
        )


def _secrets(engine):
    with engine.connect() as connection:
        return [row[0] for row in connection.exec_driver_sql("SELECT name FROM ag_secret").all()]


def _app_start(monkeypatch, engine):
    """What ``ensure_agent_tables_exists`` does at start, on ``engine``."""
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "engine", engine)
    monkeypatch.setattr(agent_db, "db_session", session)
    agent_db.init_db()
    return True


@pytest.fixture(autouse=True)
def _shipped_modules(monkeypatch):
    """The modules shipped in this release, read from disk once."""
    shipped = mcp_modules.load_modules()
    monkeypatch.setattr(mcp_modules, "loaded_modules", lambda: shipped)


def test_a_fresh_database_gets_the_table_and_nse_and_a_second_run_is_a_no_op(tmp_path, capsys):
    engine = _engine(tmp_path, "fresh.db")
    try:
        assert migration.apply(engine)
        first = _schema(engine)
        assert _rows(engine) == NSE_ROWS
        capsys.readouterr()

        assert migration.apply(engine)

        assert _schema(engine) == first
        assert _rows(engine) == NSE_ROWS
        assert "Nothing to do" in capsys.readouterr().out
        assert migration.status(engine, "postgresql://x") is True
    finally:
        engine.dispose()


def test_every_order_ends_with_the_same_table_and_rows(tmp_path, monkeypatch):
    def app(engine):
        return _app_start(monkeypatch, engine)

    orders = {
        "migration-only.db": (migration.apply,),
        "app-first.db": (app, migration.apply),
        "agent-first.db": (migrate_agent.apply, migration.apply),
        "migration-then-app.db": (migration.apply, app),
        "agent-then-app.db": (migrate_agent.apply, app),
    }
    outcomes = {}
    for name, order in orders.items():
        engine = _engine(tmp_path, name)
        try:
            for step in order:
                assert step(engine), f"{getattr(step, '__module__', step)} failed in {name}"
            assert migration.missing_tables(engine) == []
            assert migrate_agent.schema_drift(engine, migration.CONNECTOR_TABLES) == ([], [], [])
            outcomes[name] = (_schema(engine), _rows(engine))
        finally:
            engine.dispose()

    assert all(rows == NSE_ROWS for _schema_rows, rows in outcomes.values())
    assert len({schema_rows for schema_rows, _rows_ in outcomes.values()}) == 1


def test_a_trader_who_switched_nse_off_keeps_it_off(tmp_path):
    engine = _engine(tmp_path, "switched-off.db")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE ag_mcp_server SET enabled = 0 WHERE key = 'nse_bhavcopy'"
            )

        assert migration.apply(engine)

        assert _rows(engine)[0] == ("nse_bhavcopy", "builtin", "nse", 0, "[]")
    finally:
        engine.dispose()


def _vendor(slug: str, key: str) -> mcp_modules.ConnectorModule:
    nse = next(module for module in mcp_modules.load_modules() if module.slug == "nse")
    server = nse.servers[0]
    vendor_server = replace(
        server,
        slug=slug,
        key=key,
        auth=mcp_modules.ModuleAuth(
            kind=mcp_modules.AUTH_HEADER, header_name="X-API-Key", label="API key", help=""
        ),
    )
    return replace(nse, slug=slug, default_enabled=False, servers=(vendor_server,))


def test_a_vendor_module_is_added_off_and_removed_with_its_key_when_its_folder_goes(tmp_path):
    engine = _engine(tmp_path, "vendor.db")
    modules_dir = tmp_path / "mcp_connectors"
    (modules_dir / "exampledata").mkdir(parents=True)
    shipped = (*mcp_modules.load_modules(), _vendor("exampledata", "exampledata_eod"))
    try:
        assert migration.apply(engine, modules=shipped)
        assert ("exampledata_eod", "module", "exampledata", 0, '["X-API-Key"]') in _rows(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ag_secret (name, ciphertext, fingerprint) VALUES "
                "('mcp:exampledata_eod:header:X-API-Key', 'x', '')"
            )

        still_on_disk = mcp_modules.load_modules()
        report = store.seed_connector_rows(engine, still_on_disk, modules_dir=modules_dir)
        assert report.removed == ()
        assert "exampledata_eod" in [row[0] for row in _rows(engine)]

        (modules_dir / "exampledata").rmdir()
        report = store.seed_connector_rows(engine, still_on_disk, modules_dir=modules_dir)

        assert report.removed == ("exampledata_eod",)
        assert _rows(engine) == NSE_ROWS
        assert _secrets(engine) == []
    finally:
        engine.dispose()


def test_a_custom_row_is_never_removed_by_seeding(tmp_path):
    engine = _engine(tmp_path, "custom.db")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ag_mcp_server (key, source, title, url, enabled, header_names, "
                "trusted_tools, config_rev, created_at, updated_at) VALUES ('acme', 'custom', "
                "'Acme', 'https://mcp.acme.example/mcp', 0, '[]', '[]', 0, '2026-12-01', "
                "'2026-12-01')"
            )

        assert store.seed_connector_rows(engine, ()).removed == ()
        assert "acme" in [row[0] for row in _rows(engine)]
    finally:
        engine.dispose()


def test_status_does_not_create_a_missing_sqlite_file(tmp_path, capsys):
    target = tmp_path / "absent.db"
    url = f"sqlite:///{target.as_posix()}"
    engine = create_db_engine(url)
    try:
        assert migration.status(engine, url) is False

        assert "--status changes nothing" in capsys.readouterr().out
        assert not target.exists()
    finally:
        engine.dispose()


def test_status_previews_the_table_and_rows_without_writing(tmp_path, capsys):
    engine = _engine(tmp_path, "preview.db")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE auth (id INTEGER PRIMARY KEY)")
        capsys.readouterr()

        assert migration.status(engine, "postgresql://x") is False

        out = capsys.readouterr().out
        assert "Would create 2 table(s)" in out
        assert "nse_bhavcopy (builtin, on)" in out
        assert migration.missing_tables(engine) == ["ag_secret", "ag_mcp_server"]
    finally:
        engine.dispose()


def test_status_previews_missing_rows_when_only_the_table_exists(tmp_path, capsys):
    engine = _engine(tmp_path, "rows-pending.db")
    try:
        assert migrate_agent.apply(engine)
        capsys.readouterr()

        assert migration.status(engine, "postgresql://x") is False

        assert "Would add 2 connector row(s)" in capsys.readouterr().out
        assert _rows(engine) == []
    finally:
        engine.dispose()


def test_the_table_is_in_the_agent_table_list():
    assert set(migration.CONNECTOR_TABLES) <= set(migrate_agent.TABLES)


def test_the_migration_runs_once_and_after_the_agent_migration():
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _description in migrate_all.MIGRATIONS]

    assert names.count("migrate_agent_mcp_connectors.py") == 1
    assert names.index("migrate_agent_mcp_connectors.py") > names.index("migrate_agent.py")


def _legacy_row(engine, key, trusted, tested):
    import json

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO ag_mcp_server (key, source, title, url, enabled, header_names, "
            "trusted_tools, last_test_tools, config_rev, created_at, updated_at) VALUES "
            "(?, 'custom', 'Acme', 'https://mcp.acme.example/mcp', 0, '[]', ?, ?, 0, "
            "'2026-12-01', '2026-12-01')",
            (key, json.dumps(trusted), json.dumps([{"name": name} for name in tested])),
        )


def _permissions(engine):
    import json

    with engine.connect() as connection:
        return {
            key: json.loads(value) if value is not None else None
            for key, value in connection.exec_driver_sql(
                "SELECT key, tool_permissions FROM ag_mcp_server ORDER BY key"
            ).all()
        }


def _defaults(engine):
    with engine.connect() as connection:
        return dict(
            connection.exec_driver_sql("SELECT key, default_permission FROM ag_mcp_server").all()
        )


def test_a_custom_connector_keeps_asking_except_for_the_tools_it_ticked(tmp_path, capsys):
    engine = _engine(tmp_path, "legacy.db")
    try:
        assert migration.apply(engine)
        _legacy_row(engine, "acme", ["search_notes"], ["search_notes", "save_note"])
        _legacy_row(engine, "plain", [], ["search_notes", "save_note"])
        capsys.readouterr()

        assert migration.status(engine, "postgresql://x") is False
        out = capsys.readouterr().out
        assert "Would write the per-tool permissions of 2 connector(s)" in out

        assert migration.apply(engine)
        permissions = _permissions(engine)
        defaults = _defaults(engine)
        assert permissions["acme"] == {"search_notes": "allow"}
        assert defaults["acme"] == "ask"
        assert permissions["plain"] == {}
        assert defaults["plain"] == "ask"
        assert permissions["nse_bhavcopy"] == {}
        assert defaults["nse_bhavcopy"] is None

        capsys.readouterr()
        assert migration.apply(engine)
        assert "Nothing to do" in capsys.readouterr().out
        assert _permissions(engine) == permissions
        assert _defaults(engine) == defaults
        assert migration.status(engine, "postgresql://x") is True
    finally:
        engine.dispose()


def test_a_trader_setting_is_never_rewritten_from_the_ticks(tmp_path):
    engine = _engine(tmp_path, "kept.db")
    try:
        assert migration.apply(engine)
        _legacy_row(engine, "acme", ["search_notes"], ["search_notes", "save_note"])
        with engine.begin() as connection:
            connection.exec_driver_sql(
                'UPDATE ag_mcp_server SET tool_permissions = \'{"search_notes": "block"}\' '
                "WHERE key = 'acme'"
            )

        assert store.seed_connector_rows(engine, ()).converted == ()
        assert _permissions(engine)["acme"] == {"search_notes": "block"}
    finally:
        engine.dispose()


def test_a_table_from_before_the_permissions_gains_them_and_keeps_the_ticks(tmp_path):
    engine = _engine(tmp_path, "older.db")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            for column in ("tool_permissions", "default_permission", "server_info", "auth_method"):
                connection.exec_driver_sql(f"ALTER TABLE ag_mcp_server DROP COLUMN {column}")
        _legacy_row(engine, "acme", ["search_notes"], ["search_notes", "save_note"])

        assert sorted(store.legacy_permission_keys(engine)) == ["acme", *[r[0] for r in NSE_ROWS]]
        assert store.seed_connector_rows(engine, ()).converted == ()

        assert migration.apply(engine)
        assert _permissions(engine)["acme"] == {"search_notes": "allow"}
        assert _defaults(engine)["acme"] == "ask"
        assert store.legacy_permission_keys(engine) == []
    finally:
        engine.dispose()


def test_a_conversion_that_cannot_run_fails_the_migration(tmp_path, capsys):
    from sqlalchemy.exc import OperationalError

    engine = _engine(tmp_path, "unconverted.db")
    try:
        assert migration.apply(engine)
        _legacy_row(engine, "acme", ["search_notes"], ["search_notes", "save_note"])
        capsys.readouterr()

        def locked(engine):
            raise OperationalError("UPDATE ag_mcp_server", {}, Exception("database is locked"))

        with patch.object(store, "convert_legacy_permissions", locked):
            assert store.seed_connector_rows(engine, ()).unconverted is True
            assert migration.apply(engine) is False
        out = capsys.readouterr().out
        assert "[FAIL] Could not write the per-tool permissions" in out
        assert "Nothing to do" not in out

        assert migration.apply(engine) is True
        assert _defaults(engine)["acme"] == "ask"
    finally:
        engine.dispose()


def test_a_table_from_before_views_gains_the_switch_and_every_row_shows_them(tmp_path, monkeypatch):
    engine = _engine(tmp_path, "before-views.db")
    try:
        assert migration.apply(engine)
        _legacy_row(engine, "acme", ["search_notes"], ["search_notes"])
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE ag_mcp_server DROP COLUMN show_views")
        before = _rows(engine)

        assert migration.apply(engine)
        schema = _schema(engine)
        assert migration.apply(engine)

        assert _schema(engine) == schema and _rows(engine) == before
        with engine.connect() as connection:
            shown = connection.exec_driver_sql("SELECT key, show_views FROM ag_mcp_server").all()
        assert dict(shown) == {key: None for key, *_ in before}
        session = scoped_session(sessionmaker(bind=engine))
        monkeypatch.setattr(agent_db, "db_session", session)
        try:
            assert [row.show_views for row in store.read_rows()] == [True] * len(before)
        finally:
            session.remove()
    finally:
        engine.dispose()
