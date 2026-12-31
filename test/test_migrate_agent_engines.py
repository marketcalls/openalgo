"""The Agent Engines migration, in every order it can meet an installation.

``ag_engine`` and ``ag_engine_session`` are created by three paths: the app's
own ``init_db`` at start, ``migrate_agent.py`` (which builds every agent table
from the metadata) and ``migrate_agent_engines.py``. Each must leave the same
tables, and a run that finds the work already done must change nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import inspect

from database.engine_factory import create_db_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_agent
import migrate_agent_engines as migration


def _engine(tmp_path, name):
    return create_db_engine(f"sqlite:///{(tmp_path / name).as_posix()}")


TABLES = ("ag_engine", "ag_engine_session")


def _columns(engine, table="ag_engine"):
    return {column["name"] for column in inspect(engine).get_columns(table)}


def _declared(table="ag_engine"):
    return {column.name for column in migrate_agent.load_metadata().tables[table].columns}


def _schema(engine):
    with engine.connect() as connection:
        return connection.exec_driver_sql(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE tbl_name IN ('ag_engine', 'ag_engine_session') ORDER BY type, name"
        ).all()


def test_a_fresh_database_gets_the_table_and_a_second_run_is_a_no_op(tmp_path, capsys):
    engine = _engine(tmp_path, "fresh.db")
    try:
        assert migration.apply(engine)
        first = _schema(engine)
        capsys.readouterr()

        assert migration.apply(engine)

        for table in TABLES:
            assert _columns(engine, table) == _declared(table)
        assert _schema(engine) == first
        assert "Nothing to do" in capsys.readouterr().out
        assert migration.status(engine, "postgresql://x") is True
    finally:
        engine.dispose()


def test_after_the_app_created_it_there_is_nothing_to_do(tmp_path, capsys):
    engine = _engine(tmp_path, "app-first.db")
    try:
        migrate_agent.load_metadata().create_all(bind=engine)
        first = _schema(engine)
        capsys.readouterr()

        assert migration.apply(engine)

        assert "Nothing to do" in capsys.readouterr().out
        assert _schema(engine) == first
    finally:
        engine.dispose()


def test_either_agent_migration_may_run_first(tmp_path):
    for name, order in (
        ("agent-first.db", (migrate_agent.apply, migration.apply)),
        ("engines-first.db", (migration.apply, migrate_agent.apply)),
    ):
        engine = _engine(tmp_path, name)
        try:
            for step in order:
                assert step(engine), f"{step.__module__} failed in {name}"
            for table in TABLES:
                assert _columns(engine, table) == _declared(table)
            assert migrate_agent.missing_tables(engine) == []
            assert migrate_agent.schema_drift(engine) == ([], [], [])
        finally:
            engine.dispose()


def test_a_table_that_predates_a_column_gets_it_and_keeps_its_rows(tmp_path):
    engine = _engine(tmp_path, "drifted.db")
    try:
        assert migration.apply(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ag_engine (kind, enabled, cli_path, confinement, created_at, "
                "updated_at) VALUES ('codex', 0, '/opt/codex', 'untested', "
                "'2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
            connection.exec_driver_sql("ALTER TABLE ag_engine DROP COLUMN confined_at")

        assert migration.status(engine, "postgresql://x") is False
        assert migration.apply(engine)

        assert _columns(engine) == _declared()
        with engine.connect() as connection:
            kept = connection.exec_driver_sql("SELECT kind, cli_path FROM ag_engine").all()
        assert kept == [("codex", "/opt/codex")]
    finally:
        engine.dispose()


def test_every_order_leaves_the_same_schema(tmp_path):
    schemas = []
    for name, order in (
        ("app.db", (lambda engine: migrate_agent.load_metadata().create_all(bind=engine) or True,)),
        ("engines.db", (migration.apply,)),
        ("agent-then-engines.db", (migrate_agent.apply, migration.apply)),
        ("engines-then-agent.db", (migration.apply, migrate_agent.apply)),
    ):
        engine = _engine(tmp_path, name)
        try:
            for step in order:
                assert step(engine), name
            schemas.append(_schema(engine))
        finally:
            engine.dispose()

    assert all(schema == schemas[0] for schema in schemas)
    unique = [sql for kind, name, sql in schemas[0] if name == "uq_ag_engine_session_conversation"]
    assert unique and "CREATE UNIQUE INDEX" in unique[0]


def test_an_engine_table_alone_gets_its_session_table(tmp_path):
    engine = _engine(tmp_path, "m2.db")
    try:
        metadata = migrate_agent.load_metadata()
        metadata.create_all(bind=engine, tables=[metadata.tables["ag_engine"]])
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ag_engine (kind, enabled, confinement, created_at, updated_at) "
                "VALUES ('claude_code', 1, 'untested', '2026-12-01 00:00:00', "
                "'2026-12-01 00:00:00')"
            )

        assert migration.missing_tables(engine) == ["ag_engine_session"]
        assert migration.apply(engine)

        assert _columns(engine, "ag_engine_session") == _declared("ag_engine_session")
        with engine.connect() as connection:
            kept = connection.exec_driver_sql("SELECT kind, enabled FROM ag_engine").all()
        assert kept == [("claude_code", 1)]
    finally:
        engine.dispose()


def test_alone_on_an_empty_database_it_creates_the_conversation_table_first(tmp_path, capsys):
    engine = _engine(tmp_path, "standalone.db")
    try:
        assert migration.apply(engine)

        out = capsys.readouterr().out
        assert out.index("Created ag_conversation") < out.index("Created ag_engine_session")
        assert {"ag_conversation", *TABLES} <= set(inspect(engine).get_table_names())
        assert migration.tables_to_create(
            migrate_agent.load_metadata(), ["ag_engine_session"], set()
        ) == ["ag_conversation", "ag_engine_session"]
        assert migrate_agent.apply(engine)
        assert migrate_agent.schema_drift(engine) == ([], [], [])
    finally:
        engine.dispose()


def test_a_session_table_from_before_one_engine_per_conversation_is_brought_up_to_date(
    tmp_path,
):
    engine = _engine(tmp_path, "pair-unique.db")
    try:
        metadata = migrate_agent.load_metadata()
        metadata.create_all(
            bind=engine,
            tables=[metadata.tables[name] for name in ("ag_conversation", "ag_engine")],
        )
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE ag_engine_session (id INTEGER NOT NULL PRIMARY KEY, "
                "conversation_id INTEGER NOT NULL REFERENCES ag_conversation (id) "
                "ON DELETE CASCADE, engine_kind VARCHAR(32) NOT NULL, "
                "engine_session_id VARCHAR(128), created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL, CONSTRAINT uq_ag_engine_session_conversation_kind "
                "UNIQUE (conversation_id, engine_kind))"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_ag_engine_session_conversation_id "
                "ON ag_engine_session (conversation_id)"
            )

        assert migration.status(engine, "postgresql://x") is False
        assert migration.apply(engine)
        assert migration.apply(engine)

        unique = [
            index
            for index in inspect(engine).get_indexes("ag_engine_session")
            if index["name"] == "uq_ag_engine_session_conversation"
        ]
        assert unique and unique[0]["unique"] and unique[0]["column_names"] == ["conversation_id"]
        assert _columns(engine, "ag_engine_session") == _declared("ag_engine_session")
        assert migration.status(engine, "postgresql://x") is True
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


def test_status_previews_a_missing_table_without_creating_it(tmp_path, capsys):
    engine = _engine(tmp_path, "preview.db")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE auth (id INTEGER PRIMARY KEY)")
        capsys.readouterr()

        assert migration.status(engine, "postgresql://x") is False

        out = capsys.readouterr().out
        assert "Would create 3 table(s)" in out and "ag_conversation" in out
        assert migration.missing_tables(engine) == ["ag_engine", "ag_engine_session"]
        assert set(inspect(engine).get_table_names()) == {"auth"}
    finally:
        engine.dispose()


def test_the_tables_are_in_the_agent_table_list():
    assert set(migration.ENGINE_TABLES) == set(TABLES)
    assert set(migration.ENGINE_TABLES) <= set(migrate_agent.TABLES)


def test_the_migration_runs_once_and_after_the_agent_migration():
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _description in migrate_all.MIGRATIONS]

    assert names.count("migrate_agent_engines.py") == 1
    assert names.index("migrate_agent_engines.py") > names.index("migrate_agent.py")
