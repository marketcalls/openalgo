"""The upgrade records where a saved Also send to Slack or Discord goes: the alert channel it
always went to, the direct message for a trader paired there, and nothing where it cannot tell."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from database import agent_db
from database.engine_factory import create_db_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "upgrade"))

import migrate_agent_send_places as migration  # noqa: E402

BOTH = {"send_to": ["telegram", "slack", "discord"], "web_search": True}


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    made = create_db_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    agent_db.Base.metadata.create_all(made)
    yield made
    made.dispose()


def add_routine(engine: Engine, user: str, options: Any, undo: Any = None) -> int:
    with Session(engine) as session:
        row = agent_db.AgRoutine(
            user_id=user,
            name="Desk",
            task="Check",
            trigger="schedule",
            schedule={"kind": "daily", "at": "09:20"},
            options=options,
            undo=undo,
        )
        session.add(row)
        session.commit()
        return int(row.id)


def saved(engine: Engine, row_id: int, field: str) -> Any:
    with Session(engine) as session:
        return getattr(session.get(agent_db.AgRoutine, row_id), field)


def options_of(engine: Engine, row_id: int) -> Any:
    return saved(engine, row_id, "options")


def test_a_released_install_keeps_every_routine_on_its_webhook(engine: Engine) -> None:
    undo = {"before": {"name": "Old", "options": {"send_to": ["slack"]}}, "at": "x"}
    sends = add_routine(engine, "rajan", BOTH, undo)
    quiet = add_routine(engine, "rajan", {"send_to": ["telegram"]})
    bare = add_routine(engine, "rajan", {})

    assert migration.apply(engine) == {"ag_routine": 1, "ag_routine.undo": 1}

    assert options_of(engine, sends) == {
        **BOTH,
        "send_places": {"slack": "webhook", "discord": "webhook"},
    }
    assert options_of(engine, quiet) == {"send_to": ["telegram"]}
    assert options_of(engine, bare) == {}
    assert saved(engine, sends, "undo") == {
        "before": {
            "name": "Old",
            "options": {"send_to": ["slack"], "send_places": {"slack": "webhook"}},
        },
        "at": "x",
    }


def test_a_second_run_changes_nothing_and_a_choice_already_made_is_kept(engine: Engine) -> None:
    chosen = {"send_to": ["slack", "discord"], "send_places": {"slack": "direct"}}
    row = add_routine(engine, "rajan", chosen)

    first = migration.apply(engine)
    after = options_of(engine, row)

    assert first == {"ag_routine": 1}
    assert after["send_places"] == {"slack": "direct", "discord": "webhook"}
    assert migration.apply(engine) == {}
    assert options_of(engine, row) == after


def test_a_paired_trader_gets_the_direct_message_and_an_unpaired_one_is_left_to_choose(
    engine: Engine,
) -> None:
    with Session(engine) as session:
        session.add(agent_db.AgSetting(key="chat_app_slack", value="{}"))
        session.add(agent_db.AgChannel(user_id="rajan", kind="slack", external_id="U", chat_id="D"))
        session.commit()
    paired = add_routine(engine, "rajan", {"send_to": ["slack"]})
    unpaired = add_routine(engine, "asha", {"send_to": ["slack", "discord"]})

    migration.apply(engine)

    assert options_of(engine, paired)["send_places"] == {"slack": "direct"}
    assert options_of(engine, unpaired)["send_places"] == {"discord": "webhook"}


def test_a_token_left_behind_also_means_it_cannot_be_told(engine: Engine) -> None:
    with Session(engine) as session:
        session.add(agent_db.AgSecret(name="chat_app:discord:bot_token", ciphertext="x"))
        session.commit()
    row = add_routine(engine, "rajan", {"send_to": ["discord"]})

    assert migration.apply(engine) == {}
    assert options_of(engine, row) == {"send_to": ["discord"]}


def test_a_dry_run_changes_nothing(engine: Engine) -> None:
    row = add_routine(engine, "rajan", BOTH)

    assert migration.apply(engine, dry_run=True) == {"ag_routine": 1}
    assert options_of(engine, row) == BOTH


def test_it_runs_as_a_script_on_a_database_without_the_agent_s_tables(tmp_path: Path) -> None:
    path = tmp_path / "older.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE auth (id INTEGER PRIMARY KEY, name TEXT)")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{path.as_posix()}"}

    result = subprocess.run(
        [sys.executable, str(ROOT / "upgrade" / "migrate_agent_send_places.py")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Nothing to change" in result.stdout


def test_migrate_all_runs_it_after_the_tables_it_reads_and_requires_it() -> None:
    sys.path.insert(0, str(ROOT))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _label in migrate_all.MIGRATIONS]
    assert names.count("migrate_agent_send_places.py") == 1
    for earlier in ("migrate_agent.py", "migrate_agent_needs_you.py"):
        assert names.index("migrate_agent_send_places.py") > names.index(earlier)
    assert "migrate_agent_send_places.py" in migrate_all.REQUIRED_MIGRATIONS
