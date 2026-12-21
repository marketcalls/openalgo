"""The approval level columns reach every install, and leave every bot as it worked.

``upgrade/migrate_agent_approval_levels.py`` is run against a database built from
the agent schema with bots and chats in it, their command levels chosen, then
forced back to the schema before approval levels (the three columns dropped),
the way a trader's ``openalgo.db`` looks before the upgrade.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy.orm import Session

from database.agent_db import BUILTIN_BOT_ROW, AgBot, AgBuiltinBot, AgConversation, Base
from database.engine_factory import create_db_engine
from services.agent import approval_levels as al

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_agent_approval_levels.py"

sys.path.insert(0, str(ROOT / "upgrade"))

import migrate_agent_approval_levels as migration  # noqa: E402

PARTS = [
    "ag_bot.approval_level",
    "ag_builtin_bot.approval_level",
    "ag_conversation.approval_level",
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
    """A 2.0.4.4 install: bots with commands at each level, chats with and without
    their own command level, an unrelated table."""
    path = tmp_path / "openalgo.db"
    engine = create_db_engine(_url(path))
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            asking = AgBot(user_id="trader", name="Asking", may_trade=False, paper=True)
            full = AgBot(
                user_id="trader",
                name="Full",
                may_trade=True,
                paper=False,
                commands_on=True,
                command_level="full",
            )
            auto = AgBot(
                user_id="trader",
                name="Auto",
                may_trade=True,
                commands_on=True,
                command_level="auto",
            )
            session.add_all(
                [
                    asking,
                    full,
                    auto,
                    AgBuiltinBot(id=BUILTIN_BOT_ROW, name="Desk", may_trade=True),
                ]
            )
            session.flush()
            session.add_all(
                [
                    AgConversation(user_id="trader", title="Built-in chat", bot_id=None),
                    AgConversation(user_id="trader", title="Asking chat", bot_id=asking.id),
                    AgConversation(
                        user_id="trader", title="Full chat", bot_id=full.id, command_level="ask"
                    ),
                    AgConversation(user_id="trader", title="Auto chat", bot_id=auto.id),
                ]
            )
            session.commit()
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE auth (id INTEGER PRIMARY KEY, name TEXT)")
            connection.exec_driver_sql("INSERT INTO auth VALUES (1, 'keep-me')")
            for table in ("ag_bot", "ag_builtin_bot", "ag_conversation"):
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN approval_level")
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
        "bots": _rows(
            path,
            "SELECT id, user_id, name, may_trade, paper, commands_on, command_level "
            "FROM ag_bot ORDER BY id",
        ),
        "built-in bot": _rows(
            path, "SELECT id, name, may_trade, command_level FROM ag_builtin_bot"
        ),
        "chats": _rows(
            path, "SELECT id, title, bot_id, command_level FROM ag_conversation ORDER BY id"
        ),
        "auth": _rows(path, "SELECT id, name FROM auth"),
    }


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def _levels_now(path: Path) -> list[al.Levels]:
    """What each chat's tools ask at after the upgrade, read as the app reads them."""
    rows = _rows(
        path,
        "SELECT c.bot_id, b.approval_level, b.command_level, c.approval_level, c.command_level "
        "FROM ag_conversation c LEFT JOIN ag_bot b ON b.id = c.bot_id ORDER BY c.id",
    )
    built_in = _rows(path, "SELECT approval_level, command_level FROM ag_builtin_bot")[0]
    levels: list[al.Levels] = []
    for bot_id, bot_level, bot_commands, chat_level, chat_commands in rows:
        bot = built_in if bot_id is None else (bot_level, bot_commands)
        levels.append(
            al.resolve(_text(bot[0]), str(bot[1]), _text(chat_level), _text(chat_commands))
        )
    return levels


@pytest.fixture
def old_db(tmp_path: Path) -> Path:
    return _old_database(tmp_path)


def test_the_status_lists_every_missing_column_and_changes_nothing(old_db: Path) -> None:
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


def test_a_run_adds_empty_columns_and_every_chat_asks_as_it_did(old_db: Path) -> None:
    before = _kept(old_db)

    result = _run(_url(old_db))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Migration complete." in result.stdout
    assert _kept(old_db) == before
    assert _rows(old_db, "SELECT approval_level FROM ag_bot") == [(None,)] * 3
    assert _rows(old_db, "SELECT approval_level FROM ag_builtin_bot") == [(None,)]
    assert _rows(old_db, "SELECT approval_level FROM ag_conversation") == [(None,)] * 4
    assert _levels_now(old_db) == [
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.AUTO),
    ]


def test_the_agent_migration_s_drift_repair_adds_empty_columns_and_changes_nothing(
    old_db: Path,
) -> None:
    import migrate_agent

    before = _kept(old_db)
    engine = create_db_engine(_url(old_db))
    try:
        columns, indexes, rebuilds = migrate_agent.schema_drift(engine)
        assert sorted(f"{table}.{name}" for table, name, _clause in columns) == PARTS
        assert (indexes, rebuilds) == ([], [])
        assert migrate_agent.apply_drift(engine, columns, indexes)
        assert migrate_agent.schema_drift(engine) == ([], [], [])
        assert migration.missing_parts(engine) == []
    finally:
        engine.dispose()

    assert _kept(old_db) == before
    assert _rows(old_db, "SELECT approval_level FROM ag_bot") == [(None,)] * 3
    assert _rows(old_db, "SELECT approval_level FROM ag_builtin_bot") == [(None,)]
    assert _rows(old_db, "SELECT approval_level FROM ag_conversation") == [(None,)] * 4
    assert _levels_now(old_db) == [
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.ASK),
        al.Levels(al.ASK, al.AUTO),
    ]


def test_a_second_run_changes_nothing_and_keeps_a_level_chosen_since(old_db: Path) -> None:
    first = _run(_url(old_db))
    assert first.returncode == 0, first.stdout + first.stderr
    engine = create_db_engine(_url(old_db))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE ag_bot SET approval_level = 'full', command_level = 'full' "
                "WHERE name = 'Asking'"
            )
    finally:
        engine.dispose()
    after_first = _kept(old_db)
    chosen = _rows(old_db, "SELECT id, approval_level FROM ag_bot ORDER BY id")

    second = _run(_url(old_db))

    assert second.returncode == 0, second.stdout + second.stderr
    assert "[SKIP]" in second.stdout
    assert _kept(old_db) == after_first
    assert _rows(old_db, "SELECT id, approval_level FROM ag_bot ORDER BY id") == chosen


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


def test_no_database_yet_creates_no_file(tmp_path: Path) -> None:
    missing = tmp_path / "nothing.db"

    result = _run(_url(missing))

    assert result.returncode == 0, result.stdout + result.stderr
    assert "No database yet" in result.stdout
    assert not missing.exists()


def test_migrate_all_runs_it_after_commands_and_requires_it() -> None:
    sys.path.insert(0, str(ROOT))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    scripts = [script for script, _label in migrate_all.MIGRATIONS]
    assert scripts.count("migrate_agent_approval_levels.py") == 1
    assert scripts.index("migrate_agent_approval_levels.py") > scripts.index(
        "migrate_agent_commands.py"
    )
    assert "migrate_agent_approval_levels.py" in migrate_all.REQUIRED_MIGRATIONS
