"""The Needs you migration: the Bot reports group renamed, routines given its channels, run chats marked.

Each step runs twice; the second run changes nothing, and a channel a trader
later removes from a routine stays removed.
"""

import sqlite3
import sys
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import agent_db
from database.alert_channels_db import AlertChannelRow
from database.engine_factory import create_db_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_agent_needs_you as migration

USER = "trader"
NOW = agent_db.utcnow()


@pytest.fixture
def engine(tmp_path):
    made = create_db_engine(f"sqlite:///{(tmp_path / 'needs_you.db').as_posix()}")
    agent_db.Base.metadata.create_all(made)
    AlertChannelRow.__table__.create(made)
    with made.begin() as connection:
        connection.execute(text("CREATE TABLE bot_config (id INTEGER PRIMARY KEY, token TEXT)"))
        connection.execute(
            text("CREATE TABLE whatsapp_config (id INTEGER PRIMARY KEY, is_paired BOOLEAN)")
        )
    yield made
    made.dispose()


def channel(session, name, categories, *, enabled=True, webhook=None):
    session.add(
        AlertChannelRow(
            channel=name,
            enabled=enabled,
            categories=",".join(categories),
            webhook_url=webhook,
            updated_at=NOW,
        )
    )


def routine(session, name="Scan", options=None):
    row = agent_db.AgRoutine(
        user_id=USER,
        name=name,
        task="Scan",
        schedule={"kind": "daily", "at": "09:20", "days": "12345"},
        options=options if options is not None else {"web_search": True},
    )
    session.add(row)
    session.flush()
    return row.id


def run_chat(session, routine_id, *, report=None, minutes=0):
    chat = agent_db.AgConversation(user_id=USER, title="Scan, Mon 7 Dec 09:20")
    session.add(chat)
    session.flush()
    run = agent_db.AgRoutineRun(
        routine_id=routine_id,
        user_id=USER,
        scheduled_for=NOW + timedelta(minutes=minutes),
        status="started",
        conversation_id=chat.id,
        report=report,
    )
    session.add(run)
    session.flush()
    return chat.id, run.id


def got(session: Session, model: Any, key: Any) -> Any:
    found = session.get(model, key)
    assert found is not None
    return found


def dumped(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


def migrate(engine):
    with Session(engine) as session:
        planned = migration.plan(session, engine)
        migration.apply(session, planned)
        return planned


def test_bot_reports_becomes_needs_you_and_routines_get_its_channels(engine):
    with Session(engine) as session:
        channel(session, "telegram", ["orders_placed", "bot_reports"])
        channel(session, "slack", ["bot_reports"], webhook="enc:url")
        channel(session, "discord", ["orders_placed"], webhook="enc:url")
        session.execute(text("INSERT INTO bot_config (id, token) VALUES (1, 'enc:token')"))
        first = routine(session)
        chosen = routine(session, "Chosen", {"send_to": ["discord"]})
        session.commit()

    migrate(engine)

    with Session(engine) as session:
        stored = {row.channel: row.categories for row in session.query(AlertChannelRow).all()}
        assert stored == {
            "telegram": "orders_placed,needs_you",
            "slack": "needs_you",
            "discord": "orders_placed",
        }
        options = {row.id: row.options for row in session.query(agent_db.AgRoutine).all()}
    assert options[first]["send_to"] == ["telegram", "slack"]
    assert options[chosen]["send_to"] == ["discord"]


def test_a_channel_nobody_changed_counts_only_when_it_is_set_up(engine):
    with Session(engine) as session:
        session.execute(text("INSERT INTO whatsapp_config (id, is_paired) VALUES (1, 1)"))
        made = routine(session)
        session.commit()

    planned = migrate(engine)

    assert planned["send_to"] == ["whatsapp"]
    with Session(engine) as session:
        assert got(session, agent_db.AgRoutine, made).options["send_to"] == ["whatsapp"]


def test_a_channel_that_was_off_is_not_given(engine):
    with Session(engine) as session:
        channel(session, "slack", ["bot_reports"], enabled=False, webhook="enc:url")
        made = routine(session)
        session.commit()

    migrate(engine)

    with Session(engine) as session:
        assert got(session, agent_db.AgRoutine, made).options["send_to"] == []
        assert got(session, AlertChannelRow, "slack").categories == "needs_you"


def test_run_chats_are_marked_and_old_runs_never_report(engine):
    with Session(engine) as session:
        made = routine(session)
        chat, run = run_chat(session, made)
        _other_chat, reported = run_chat(session, made, report="posted", minutes=5)
        plain = agent_db.AgConversation(user_id=USER, title="A chat")
        session.add(plain)
        session.commit()
        plain_id = plain.id

    migrate(engine)

    with Session(engine) as session:
        marked = got(session, agent_db.AgConversation, chat)
        assert (marked.kind, marked.routine_id) == ("run", made)
        assert got(session, agent_db.AgConversation, plain_id).kind is None
        assert got(session, agent_db.AgRoutineRun, run).report == "none"
        assert got(session, agent_db.AgRoutineRun, reported).report == "posted"


def test_a_second_run_changes_nothing_and_a_removed_channel_stays_removed(engine):
    with Session(engine) as session:
        channel(session, "telegram", ["bot_reports"])
        session.execute(text("INSERT INTO bot_config (id, token) VALUES (1, 'enc:token')"))
        made = routine(session)
        run_chat(session, made)
        session.commit()
    migrate(engine)
    with Session(engine) as session:
        row = got(session, agent_db.AgRoutine, made)
        row.options = {**row.options, "send_to": []}
        session.commit()

    planned = migrate(engine)

    assert (planned["groups"], planned["routines"], planned["run_chats"], planned["runs"]) == (
        [],
        [],
        {},
        [],
    )
    with Session(engine) as session:
        assert got(session, agent_db.AgRoutine, made).options["send_to"] == []


def test_a_second_run_of_the_script_says_nothing_to_do_and_changes_nothing(
    engine, tmp_path, monkeypatch, capsys
):
    with Session(engine) as session:
        channel(session, "telegram", ["bot_reports"])
        run_chat(session, routine(session))
        session.commit()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'needs_you.db').as_posix()}")
    monkeypatch.setattr(sys, "argv", ["migrate_agent_needs_you.py"])
    assert migration.main() == 0
    assert "[OK] Applied" in capsys.readouterr().out
    before = dumped(tmp_path / "needs_you.db")

    assert migration.main() == 0

    second = capsys.readouterr().out
    assert "Nothing to do" in second
    assert "[OK] Applied" not in second
    assert dumped(tmp_path / "needs_you.db") == before


def test_a_database_without_the_new_columns_is_told_to_run_migrate_agent_first(tmp_path):
    bare = create_db_engine(f"sqlite:///{(tmp_path / 'bare.db').as_posix()}")
    try:
        assert "ag_inbox.state" in migration.missing_columns(bare)
    finally:
        bare.dispose()


def test_the_migration_runs_once_after_the_agent_and_alert_channel_migrations():
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _description in migrate_all.MIGRATIONS]

    assert names.count("migrate_agent_needs_you.py") == 1
    assert names.index("migrate_agent_needs_you.py") > names.index("migrate_agent.py")
    assert names.index("migrate_agent_needs_you.py") > names.index("migrate_alert_channels.py")
