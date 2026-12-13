"""The OpenAlgo updates group ticked once on alert channels saved before it existed.

A saved channel that is on gets the group once. A second run, or a run after
the trader unticks it, changes nothing; a channel that is off, or one saved
since the group existed, is left alone; a new install has nothing to change.
"""

import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session, scoped_session, sessionmaker

import database.alert_channels_db as alert_channels_db
from database.alert_channels_db import AlertChannelOffer, AlertChannelRow
from database.engine_factory import create_db_engine
from services.alerts import settings
from services.alerts.categories import CATEGORY_IDS, OPENALGO_UPDATES
from services.alerts.registry import get_channel

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))

import migrate_alert_openalgo_updates as migration

BEFORE = "orders_placed,orders_cancelled,needs_you"
SAVED_AT = alert_channels_db._now()


@pytest.fixture
def db_path(tmp_path) -> Path:
    return tmp_path / "openalgo.db"


@pytest.fixture
def engine(db_path):
    """A database as an install before this change has it: no offers table yet."""
    made = create_db_engine(f"sqlite:///{db_path.as_posix()}")
    AlertChannelRow.__table__.create(made)
    yield made
    made.dispose()


@pytest.fixture
def app_session(engine, monkeypatch):
    """The app's own writes, on the test database, once the app has made its tables."""
    alert_channels_db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(alert_channels_db, "db_session", session)
    yield session
    session.remove()


def saved(engine, name: str, categories: str = BEFORE, *, enabled: bool = True) -> None:
    with Session(engine) as session:
        session.add(
            AlertChannelRow(
                channel=name, enabled=enabled, categories=categories, updated_at=SAVED_AT
            )
        )
        session.commit()


def groups(engine) -> dict[str, str]:
    with Session(engine) as session:
        return {str(row.channel): str(row.categories) for row in session.query(AlertChannelRow)}


def dumped(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


def test_every_saved_channel_that_is_on_gets_the_group_once(engine):
    for name in ("telegram", "whatsapp", "slack", "discord"):
        saved(engine, name)

    planned = migration.migrate(engine)

    assert planned["add"] == ["discord", "slack", "telegram", "whatsapp"]
    assert set(groups(engine).values()) == {f"{BEFORE},{OPENALGO_UPDATES}"}


def test_a_second_run_changes_nothing(engine, db_path):
    saved(engine, "telegram")
    migration.migrate(engine)
    before = dumped(db_path)

    planned = migration.migrate(engine)

    assert planned == {"add": [], "record": []}
    assert dumped(db_path) == before


def test_a_group_the_trader_unticks_afterwards_stays_unticked(engine, app_session):
    saved(engine, "telegram")
    migration.migrate(engine)

    alert_channels_db.save_channel(
        "telegram",
        enabled=True,
        categories=("orders_placed",),
        offered=CATEGORY_IDS,
    )
    planned = migration.migrate(engine)

    assert planned["add"] == []
    assert groups(engine) == {"telegram": "orders_placed"}


def test_a_channel_that_is_off_is_left_alone(engine):
    saved(engine, "slack", enabled=False)

    planned = migration.migrate(engine)

    assert planned == {"add": [], "record": []}
    assert groups(engine) == {"slack": BEFORE}


def test_a_channel_saved_since_the_group_existed_keeps_its_choice(engine, app_session):
    settings.clear_cache()
    whatsapp = get_channel("whatsapp")
    assert whatsapp is not None
    settings.update_settings(whatsapp, categories=["orders_placed"])
    settings.clear_cache()

    planned = migration.migrate(engine)

    assert planned["add"] == []
    assert groups(engine) == {"whatsapp": "orders_placed"}


def test_a_webhook_saved_since_the_group_existed_counts_as_offered(engine, app_session):
    settings.clear_cache()
    discord = get_channel("discord")
    assert discord is not None
    settings.save_webhook(discord, "https://discord.com/api/webhooks/123/abc")
    settings.clear_cache()
    with Session(engine) as session:
        session.query(AlertChannelRow).filter(AlertChannelRow.channel == "discord").update(
            {"categories": "orders_placed"}
        )
        session.commit()

    planned = migration.migrate(engine)

    assert planned["add"] == []
    assert groups(engine) == {"discord": "orders_placed"}


def test_a_channel_that_has_the_group_already_is_only_recorded(engine):
    saved(engine, "telegram", f"orders_placed,{OPENALGO_UPDATES}")

    planned = migration.migrate(engine)

    assert planned == {"add": [], "record": ["telegram"]}
    assert groups(engine) == {"telegram": f"orders_placed,{OPENALGO_UPDATES}"}
    with Session(engine) as session:
        assert session.get(AlertChannelOffer, ("telegram", OPENALGO_UPDATES)) is not None


def test_a_new_install_has_nothing_to_change(engine):
    assert migration.migrate(engine) == {"add": [], "record": []}

    assert groups(engine) == {}
    with Session(engine) as session:
        assert session.query(AlertChannelOffer).count() == 0


def test_a_database_without_the_channels_table_is_left_alone(tmp_path):
    bare = create_db_engine(f"sqlite:///{(tmp_path / 'bare.db').as_posix()}")
    try:
        assert migration.migrate(bare) == {"add": [], "record": []}
        assert inspect(bare).get_table_names() == []
    finally:
        bare.dispose()


def test_status_reports_without_changing_anything(engine, db_path):
    saved(engine, "telegram")
    saved(engine, "slack", enabled=False)
    before = dumped(db_path)

    planned = migration.migrate(engine, status=True)

    assert planned == {"add": ["telegram"], "record": ["telegram"]}
    assert dumped(db_path) == before


def test_the_script_ticks_once_then_says_nothing_to_do(engine, db_path, monkeypatch, capsys):
    saved(engine, "telegram")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr(sys, "argv", ["migrate_alert_openalgo_updates.py"])

    assert migration.main() == 0
    first = capsys.readouterr().out
    assert "Ticked OpenAlgo updates on: telegram" in first
    assert "[OK] Applied" in first
    before = dumped(db_path)

    assert migration.main() == 0
    assert "Nothing to do" in capsys.readouterr().out
    assert dumped(db_path) == before


def test_the_script_ticks_the_group_the_alerts_page_names():
    assert migration.GROUP == OPENALGO_UPDATES


def test_the_migration_runs_once_after_the_alert_channels_table_exists():
    # On win32 the runner replaces sys.stdout at import, which breaks pytest's capture.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _description in migrate_all.MIGRATIONS]

    assert names.count("migrate_alert_openalgo_updates.py") == 1
    assert names.index("migrate_alert_openalgo_updates.py") > names.index(
        "migrate_alert_channels.py"
    )
    assert names.index("migrate_alert_openalgo_updates.py") > names.index(
        "migrate_agent_needs_you.py"
    )
