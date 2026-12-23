"""A store made by release 2.0.4.4, started by this version with no upgrade script run: chats
open, bots keep their levels, and every Slack or Discord report goes on to its alert channel.

``fixtures/agent_store/release_2_0_4_4.sql`` is what that release's own code wrote.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_report_delivery as delivery_tests
import test_agent_report_places as place_tests
from sqlalchemy import event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, scoped_session, sessionmaker

from database import agent_db, agent_start_db
from database.engine_factory import create_db_engine
from services.agent import approval_levels as al
from services.agent import report_delivery

ROOT = Path(__file__).resolve().parents[1]
RELEASED = Path(__file__).parent / "fixtures" / "agent_store" / "release_2_0_4_4.sql"
USER = bot_tests.USER
WEBHOOK = report_delivery.WEBHOOK
FULL_DESK, AUTO_DESK = 2, 3
CHATS = {None: 1, 1: 2, FULL_DESK: 3, AUTO_DESK: 4}

channels = delivery_tests.channels


@pytest.fixture
def path(tmp_path: Path) -> Path:
    made = tmp_path / "openalgo.db"
    with sqlite3.connect(made) as connection:
        connection.executescript(RELEASED.read_text(encoding="utf-8"))
    connection.close()
    return made


@pytest.fixture
def engine(path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    from services.agent import settings as agent_settings

    made = create_db_engine(f"sqlite:///{path.as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=made))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db, "engine", made)
    agent_settings.invalidate_cache()
    agent_db.clear_agent_cache()
    yield made
    report_delivery.forget_waiting()
    agent_settings.invalidate_cache()
    agent_db.clear_agent_cache()
    session.remove()
    made.dispose()


@pytest.fixture(autouse=True)
def later(monkeypatch: pytest.MonkeyPatch) -> list[Callable[[], None]]:
    """What a start leaves for the background, run by the test instead."""
    left: list[Callable[[], None]] = []
    monkeypatch.setattr(agent_start_db, "spawn_background", lambda work, _name: left.append(work))
    return left


def pair_first(engine: Engine) -> None:
    with Session(engine) as session:
        for kind, who in place_tests.WHO.items():
            session.add(
                agent_db.AgChannel(user_id=USER, kind=kind, external_id=who[0], chat_id=who[1])
            )
        session.commit()


def options_of(engine: Engine, model: Any) -> list[Any]:
    with Session(engine) as session:
        return [found for (found,) in session.query(model.options).order_by(model.id)]


def reports_arrive(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, str]]:
    """Every saved automation reports once: how each of its channels took it."""
    took: dict[str, dict[str, str]] = {}
    routines = [
        routine
        for bot_id in (None, 1, FULL_DESK, AUTO_DESK)
        for routine in agent_db.list_routines(USER, bot_id) or []
    ]
    for routine in routines:
        took[routine["name"]] = place_tests.run_reports(routine["options"], monkeypatch)
    waiting: list[Any] = [
        agent_db.db_session.query(agent_db.AgCheckBack).one(),
        agent_db.db_session.query(agent_db.AgWatch).one(),
    ]
    for row in waiting:
        sent: dict[str, str] = {}
        monkeypatch.setattr(
            agent_db, "record_check_back_sent", lambda _id, how, sent=sent: sent.update(how)
        )
        also = report_delivery.also_send_of(
            {**row.options, report_delivery.CHECK_BACK_OPTION: row.id}
        )
        assert also is not None
        report_delivery.deliver_answer(
            row.id, USER, also.send_to, "Desk", "It crossed.", places=also.places
        )
        assert report_delivery.drain(10)
        took[str(row.note)] = sent
    return took


def test_the_store_really_is_the_released_one(engine: Engine) -> None:
    assert agent_start_db.missing_approval_levels(engine) == [
        "ag_bot.approval_level",
        "ag_builtin_bot.approval_level",
        "ag_conversation.approval_level",
    ]
    assert "send_places" not in RELEASED.read_text(encoding="utf-8")


def test_the_start_gives_it_every_column_this_version_reads(engine: Engine) -> None:
    agent_db.init_db()

    schema = inspect(engine)
    lacking = {
        f"{table.name}.{column.name}"
        for table in agent_db.Base.metadata.sorted_tables
        for column in table.columns
        if column.name not in {held["name"] for held in schema.get_columns(table.name)}
    }
    assert lacking == set()


@pytest.mark.parametrize("bot_id", [None, 1, FULL_DESK, AUTO_DESK])
def test_a_new_chat_opens_and_the_old_one_is_there(engine: Engine, bot_id: int | None) -> None:
    agent_db.init_db()

    created, failure = agent_db.create_conversation(USER, title="Today", bot_id=bot_id)

    assert created is not None, failure
    assert agent_db.get_conversation(CHATS[bot_id], USER) is not None
    assert len(agent_db.list_bots(USER)) == 3


def test_every_bot_and_chat_keeps_the_level_it_had(engine: Engine) -> None:
    agent_db.init_db()

    assert {bot: al.current(USER, bot, chat) for bot, chat in CHATS.items()} == {
        None: al.Levels(al.ASK, al.ASK),
        1: al.Levels(al.ASK, al.ASK),
        FULL_DESK: al.Levels(al.ASK, al.ASK),
        AUTO_DESK: al.Levels(al.ASK, al.AUTO),
    }
    assert al.current(USER, FULL_DESK, None) == al.Levels(al.ASK, al.FULL)


@pytest.mark.parametrize("paired", [False, True])
def test_every_report_goes_on_to_its_alert_channel_even_once_the_app_is_paired(
    engine: Engine, channels: Any, monkeypatch: pytest.MonkeyPatch, paired: bool
) -> None:
    monkeypatch.setattr(
        report_delivery, "_telegram", lambda _user, _text, _label: report_delivery.DELIVERED
    )
    if paired:
        pair_first(engine)

    agent_db.init_db()
    took = reports_arrive(monkeypatch)

    delivered = report_delivery.DELIVERED
    assert took == {
        "Slack team report": {"slack": delivered},
        "Discord team report": {"discord": delivered},
        "Everywhere": {"telegram": delivered},
        "Telegram only": {"telegram": delivered},
        "Look at SBIN again": {"slack": delivered},
        "SBIN over 900": {"discord": delivered, "telegram": delivered},
    }
    assert len(channels["slack"].sent) == 2 and len(channels["discord"].sent) == 2


def test_undoing_an_old_change_brings_its_alert_channels_back(engine: Engine) -> None:
    agent_db.init_db()

    with Session(engine) as session:
        (undo,) = [found for (found,) in session.query(agent_db.AgRoutine.undo) if found]
    assert undo["before"]["options"]["send_to"] == ["telegram", "slack", "discord"]
    assert undo["before"]["options"]["send_places"] == {"slack": WEBHOOK, "discord": WEBHOOK}


def test_a_later_start_leaves_a_place_missing_since_and_says_so(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    agent_db.init_db()
    before = [options_of(engine, model) for model in (agent_db.AgCheckBack, agent_db.AgWatch)]
    with Session(engine) as session:
        for row_id, options in ((1, {"send_to": ["slack"]}), (2, {"send_to": ["telegram"]})):
            session.query(agent_db.AgRoutine).filter_by(id=row_id).update({"options": options})
        session.commit()
    caplog.clear()

    agent_db.init_db()

    assert options_of(engine, agent_db.AgRoutine)[0] == {"send_to": ["slack"]}
    assert before == [
        options_of(engine, model) for model in (agent_db.AgCheckBack, agent_db.AgWatch)
    ]
    assert agent_start_db.unplaced_sends(engine) == {"routine": [1]}
    (said,) = [
        record.getMessage()
        for record in caplog.records
        if "not on record" in record.msg % record.args
    ]
    assert "routine 1." in said and "nothing is sent there" in said


def test_a_start_that_could_not_record_them_tries_again_at_the_next(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationalError("update", {}, Exception("database is locked"))

    with monkeypatch.context() as patch:
        patch.setattr(agent_start_db, "_SETTLED", ((agent_db.AgRoutine, "options", locked),))
        agent_db.init_db()
    assert agent_start_db.missing_approval_levels(engine) == []
    assert agent_start_db.unplaced_sends(engine) == {
        "routine": [1, 2],
        "check-back": [1],
        "watch": [1],
    }

    agent_db.init_db()

    assert agent_start_db.unplaced_sends(engine) == {}


class Busy:
    """A store that stays locked until ``frees_after`` further tries, and what the tries waited."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, frees_after: int | None) -> None:
        self.waits: list[float] = []
        self.frees_after = frees_after
        for name in ("add_approval_levels", "settle_send_places"):
            real = getattr(agent_start_db, name)
            monkeypatch.setattr(agent_start_db, name, self.locked(real))
        monkeypatch.setattr(agent_start_db, "time", SimpleNamespace(sleep=self.waits.append))

    def locked(self, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(engine: Engine) -> Any:
            if self.frees_after is None or len(self.waits) < self.frees_after:
                raise OperationalError("ALTER", {}, Exception("database is locked"))
            return real(engine)

        return call


@pytest.mark.parametrize("tables_too", [False, True])
def test_a_store_locked_through_the_whole_start_is_brought_forward_once_it_is_free(
    engine: Engine,
    later: list[Callable[[], None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tables_too: bool,
) -> None:
    busy = Busy(monkeypatch, frees_after=2)
    if tables_too:

        def locked(*_args: Any) -> None:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        monkeypatch.setattr("database.db_init_helper.init_db_with_logging", locked)
    agent_db.init_db()
    assert len(agent_start_db.missing_approval_levels(engine)) == 3
    said_at_start = [r for r in caplog.records if "brought forward" in r.getMessage()]
    caplog.clear()

    (work,) = later
    work()

    assert busy.waits == list(agent_start_db.RETRY_SECONDS[:2])
    assert agent_start_db.missing_approval_levels(engine) == []
    assert agent_start_db.unplaced_sends(engine) == {}
    assert len(said_at_start) == (0 if tables_too else 1)
    told = [r for r in caplog.records if "brought forward" in r.getMessage()]
    assert [r.levelname for r in told] == ["INFO"]
    assert agent_db.create_conversation(USER, title="t", bot_id=1)[0] is not None


def test_a_store_that_never_frees_is_given_up_with_one_line_that_says_what_to_do(
    engine: Engine,
    later: list[Callable[[], None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    busy = Busy(monkeypatch, frees_after=None)
    agent_db.init_db()
    caplog.clear()

    (work,) = later
    work()

    assert busy.waits == list(agent_start_db.RETRY_SECONDS)
    (line,) = [r for r in caplog.records if r.name.endswith("agent_start_db")]
    assert line.levelname == "ERROR" and "restart OpenAlgo" in line.getMessage()


def test_a_start_that_finds_nothing_locked_leaves_nothing_for_later(
    engine: Engine, later: list[Callable[[], None]]
) -> None:
    agent_db.init_db()

    assert later == []


def test_two_workers_starting_at_once_each_finish(path: Path) -> None:
    gate, outcomes = threading.Barrier(4), []

    def start() -> None:
        made = create_db_engine(f"sqlite:///{path.as_posix()}")
        try:
            gate.wait(10)
            outcomes.append(
                (agent_start_db.add_approval_levels(made), agent_start_db.settle_send_places(made))
            )
        finally:
            made.dispose()

    workers = [threading.Thread(target=start) for _ in range(4)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)

    assert len(outcomes) == 4
    added = [part for columns, _changed in outcomes for part in columns]
    assert sorted(added) == [
        "ag_bot.approval_level",
        "ag_builtin_bot.approval_level",
        "ag_conversation.approval_level",
    ]
    changed = [found for _columns, found in outcomes if found]
    assert changed == [{"ag_routine": 2, "ag_check_back": 1, "ag_watch": 1, "ag_routine.undo": 1}]


def test_a_worker_that_finishes_first_leaves_the_other_nothing_to_record(
    engine: Engine, path: Path
) -> None:
    first = create_db_engine(f"sqlite:///{path.as_posix()}")
    did: list[dict[str, int]] = []

    def the_first_finishes(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if statement.startswith("INSERT INTO ag_setting") and not did:
            did.append(agent_start_db.settle_send_places(first))

    event.listen(engine, "before_cursor_execute", the_first_finishes)
    try:
        assert agent_start_db.settle_send_places(engine) == {}
    finally:
        first.dispose()

    assert did == [{"ag_routine": 2, "ag_check_back": 1, "ag_watch": 1, "ag_routine.undo": 1}]


def test_a_column_another_worker_added_first_is_no_failure(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = agent_start_db.missing_approval_levels
    asked: list[list[str]] = []

    def then_the_other_worker_adds_them(found: Engine) -> list[str]:
        missing = real(found)
        asked.append(missing)
        if len(asked) == 1:
            with engine.begin() as connection:
                for ddl in agent_start_db.ADD_APPROVAL_LEVEL.values():
                    connection.exec_driver_sql(ddl)
        return missing

    monkeypatch.setattr(agent_start_db, "missing_approval_levels", then_the_other_worker_adds_them)

    assert agent_start_db.add_approval_levels(engine) == []
    assert len(asked[0]) == 3 and real(engine) == []


@pytest.mark.parametrize("script_first", [False, True])
def test_the_upgrade_scripts_and_the_start_may_run_in_either_order(
    engine: Engine, path: Path, script_first: bool
) -> None:
    def scripts() -> str:
        said = ""
        for name in ("migrate_agent_approval_levels.py", "migrate_agent_send_places.py"):
            run = subprocess.run(
                [sys.executable, str(ROOT / "upgrade" / name)],
                cwd=ROOT,
                env={**os.environ, "DATABASE_URL": f"sqlite:///{path.as_posix()}"},
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            assert run.returncode == 0, run.stdout + run.stderr
            said += run.stdout
        return said

    if script_first:
        assert "[OK] Changed 2 in ag_routine" in scripts()
    agent_db.init_db()
    after = options_of(engine, agent_db.AgRoutine)

    said = scripts()

    assert "[SKIP] The columns already exist" in said and "Nothing to change" in said
    assert options_of(engine, agent_db.AgRoutine) == after
    assert after[0]["send_places"] == {"slack": WEBHOOK}
    assert after[1]["send_places"] == {"discord": WEBHOOK}
