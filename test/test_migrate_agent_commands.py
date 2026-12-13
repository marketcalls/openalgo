"""The columns and tables bots need to run commands reach every install.

``upgrade/migrate_agent_commands.py`` is run against a database built from the
agent schema with bots, chats and other rows in it, then forced back to the
schema before commands (the seven columns dropped, the two tables gone), the
way a trader's ``openalgo.db`` looks before the upgrade.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from database.agent_db import BUILTIN_BOT_ROW, AgBot, AgBuiltinBot, AgConversation, Base
from database.engine_factory import create_db_engine

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_agent_commands.py"

sys.path.insert(0, str(ROOT / "upgrade"))

import migrate_agent_commands as migration  # noqa: E402

PARTS = [
    "ag_bot.commands_on",
    "ag_bot.command_level",
    "ag_bot.command_folder",
    "ag_builtin_bot.commands_on",
    "ag_builtin_bot.command_level",
    "ag_builtin_bot.command_folder",
    "ag_conversation.command_level",
    "ag_command_rule",
    "ag_command_run",
]


def _url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _run(database_url: str, *args: str) -> subprocess.CompletedProcess[str]:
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
        check=False,
    )


def _old_database(tmp_path: Path) -> Path:
    """An install from before commands: the built-in bot, two bots, three chats, an
    unrelated table."""
    path = tmp_path / "openalgo.db"
    engine = create_db_engine(_url(path))
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            careful = AgBot(user_id="trader", name="Careful", may_trade=False, paper=True)
            trading = AgBot(user_id="trader", name="Trader", may_trade=True, paper=False)
            session.add_all(
                [careful, trading, AgBuiltinBot(id=BUILTIN_BOT_ROW, name="Desk", may_trade=True)]
            )
            session.flush()
            session.add_all(
                [
                    AgConversation(user_id="trader", title="Built-in chat", bot_id=None),
                    AgConversation(user_id="trader", title="Careful chat", bot_id=careful.id),
                    AgConversation(user_id="trader", title="Trader chat", bot_id=trading.id),
                ]
            )
            session.commit()
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE auth (id INTEGER PRIMARY KEY, name TEXT)")
            connection.exec_driver_sql("INSERT INTO auth VALUES (1, 'keep-me')")
            for table in ("ag_bot", "ag_builtin_bot"):
                for column in ("commands_on", "command_level", "command_folder"):
                    connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {column}")
            connection.exec_driver_sql("ALTER TABLE ag_conversation DROP COLUMN command_level")
            connection.exec_driver_sql("DROP TABLE ag_command_rule")
            connection.exec_driver_sql("DROP TABLE ag_command_run")
    finally:
        engine.dispose()
    return path


def _rows(path: Path, sql: str) -> list[tuple[object, ...]]:
    engine = create_db_engine(_url(path))
    try:
        with engine.connect() as connection:
            return [tuple(row) for row in connection.exec_driver_sql(sql).all()]
    finally:
        engine.dispose()


def _kept(path: Path) -> dict[str, list[tuple[object, ...]]]:
    return {
        "bots": _rows(path, "SELECT id, user_id, name, may_trade, paper FROM ag_bot ORDER BY id"),
        "built-in bot": _rows(path, "SELECT id, name, may_trade FROM ag_builtin_bot"),
        "chats": _rows(path, "SELECT id, title, bot_id FROM ag_conversation ORDER BY id"),
        "auth": _rows(path, "SELECT id, name FROM auth"),
    }


@pytest.fixture
def old_db(tmp_path: Path) -> Path:
    return _old_database(tmp_path)


def test_the_status_lists_every_missing_part_and_changes_nothing(old_db: Path) -> None:
    before = _kept(old_db)

    result = _run(_url(old_db), "--status")

    assert result.returncode == 0, result.stdout + result.stderr
    for part in PARTS:
        assert part in result.stdout
    assert f"Would add {len(PARTS)} part(s)." in result.stdout
    engine = create_db_engine(_url(old_db))
    try:
        assert migration.missing_parts(engine) == PARTS
    finally:
        engine.dispose()
    assert _kept(old_db) == before


def test_a_run_adds_every_part_with_commands_off_and_keeps_every_row(old_db: Path) -> None:
    before = _kept(old_db)

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration complete." in result.stdout
    assert _kept(old_db) == before
    assert _rows(
        old_db, "SELECT commands_on, command_level, command_folder FROM ag_bot ORDER BY id"
    ) == [(0, "full", None), (0, "full", None)]
    assert _rows(
        old_db, "SELECT commands_on, command_level, command_folder FROM ag_builtin_bot"
    ) == [(0, "full", None)]
    assert _rows(old_db, "SELECT command_level FROM ag_conversation") == [(None,)] * 3
    engine = create_db_engine(_url(old_db))
    try:
        tables = set(inspect(engine).get_table_names())
        assert {"ag_command_rule", "ag_command_run"} <= tables
        for table in ("ag_command_rule", "ag_command_run"):
            model = {column.name for column in Base.metadata.tables[table].columns}
            found = {column["name"] for column in inspect(engine).get_columns(table)}
            assert found == model
        assert migration.missing_parts(engine) == []
    finally:
        engine.dispose()


def test_a_second_run_changes_nothing_and_succeeds(old_db: Path) -> None:
    first = _run(_url(old_db))
    assert first.returncode == 0, first.stdout + first.stderr
    engine = create_db_engine(_url(old_db))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE ag_bot SET commands_on = 1, command_level = 'ask', "
                "command_folder = '/srv/work' WHERE name = 'Careful'"
            )
    finally:
        engine.dispose()
    after_first = _kept(old_db)
    chosen = _rows(old_db, "SELECT commands_on, command_level, command_folder FROM ag_bot")

    second = _run(_url(old_db))

    assert second.returncode == 0, second.stdout + second.stderr
    assert "[SKIP]" in second.stdout
    assert _kept(old_db) == after_first
    assert _rows(old_db, "SELECT commands_on, command_level, command_folder FROM ag_bot") == chosen


def test_an_install_without_the_built_in_bot_table_leaves_it_to_the_app(old_db: Path) -> None:
    engine = create_db_engine(_url(old_db))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE ag_builtin_bot")
        assert migration.missing_parts(engine) == [
            part for part in PARTS if not part.startswith("ag_builtin_bot.")
        ]
    finally:
        engine.dispose()

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    engine = create_db_engine(_url(old_db))
    try:
        assert "ag_builtin_bot" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_no_database_yet_creates_no_file(tmp_path: Path) -> None:
    missing = tmp_path / "nothing.db"

    result = _run(_url(missing))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "No database yet" in result.stdout
    assert not missing.exists()


def test_migrate_all_runs_it_and_requires_it() -> None:
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    sys.path.insert(0, str(ROOT))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    scripts = [script for script, _label in migrate_all.MIGRATIONS]
    assert scripts.count("migrate_agent_commands.py") == 1
    assert scripts.index("migrate_agent_commands.py") > scripts.index("migrate_agent.py")
    assert scripts.index("migrate_agent_commands.py") > scripts.index(
        "migrate_agent_builtin_bot.py"
    )
    assert "migrate_agent_commands.py" in migrate_all.REQUIRED_MIGRATIONS
