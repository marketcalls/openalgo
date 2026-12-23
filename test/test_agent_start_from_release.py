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
from agent_engines_harness import agent_app
from sqlalchemy import event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, scoped_session, sessionmaker

import blueprints.agent as agent_routes
import database
from database import agent_db, agent_start_db, agent_vault
from database.agent_vault import Vault
from database.engine_factory import create_db_engine
from services.agent import approval_levels as al
from services.agent import report_delivery, usage_ledger
from utils.logging import get_logger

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


KEY = "sk-saved-before-the-start-0123456789"
DONE = "everything the start could not do is done now"


class OtherProgram:
    """Another program that holds the store, until a start has waited ``frees_after`` times."""

    def __init__(self, engine: Engine, monkeypatch: pytest.MonkeyPatch, frees_after: int) -> None:
        self.waits: list[float] = []
        self.frees_after = frees_after
        event.listen(engine, "do_connect", self.connects_without_waiting)
        self.held = sqlite3.connect(str(engine.url.database), isolation_level=None)
        self.held.execute("PRAGMA journal_mode=DELETE")
        monkeypatch.setattr(database, "LOCK_RETRY_BUDGET_S", 0.0)
        monkeypatch.setattr(database, "LOCK_RETRY_POLL_S", 0.0)
        monkeypatch.setattr(database, "BUSY_TIMEOUT_MS", 0)
        monkeypatch.setattr(agent_start_db, "time", SimpleNamespace(sleep=self.waited))

    @staticmethod
    def connects_without_waiting(_dialect: Any, _record: Any, _args: Any, options: Any) -> None:
        options["timeout"] = 0

    def hold(self, how: str) -> None:
        self.held.execute(f"BEGIN {how}")

    def waited(self, seconds: float) -> None:
        self.waits.append(seconds)
        if len(self.waits) == self.frees_after:
            self.held.execute("ROLLBACK")


@pytest.fixture
def new_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], None]:
    """Forget the keys the mask holds, as a restart does."""
    monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(tmp_path / "vault", None))
    return lambda: monkeypatch.setattr(agent_vault, "_held", agent_vault._Held())


class Keychain:
    """A system key store that may stop answering."""

    where = "keychain"
    label = "a test keychain"

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.answers = True
        self.reads = 0

    def get(self, account: str) -> str | None:
        self.reads += 1
        if not self.answers:
            raise OSError("locked")
        return self.entries.get(account)

    def set(self, account: str, value: str) -> None:
        self.entries[account] = value


def said_by_the_start(caplog: pytest.LogCaptureFixture) -> list[Any]:
    return [r for r in caplog.records if r.name.endswith("agent_start_db") and r.levelno > 20]


def turn_refused() -> int | None:
    with agent_app().test_request_context():
        _key, error = agent_routes._preconditions_for(USER, api_model=False)
        return None if error is None else error[1]


@pytest.mark.parametrize("how", ["EXCLUSIVE", "IMMEDIATE"])
def test_a_store_held_through_the_whole_start_is_given_everything_once_it_is_free(
    engine: Engine,
    later: list[Callable[[], None]],
    new_process: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    how: str,
) -> None:
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _user: "k")
    assert agent_db.set_secret("provider:openai", KEY) == (True, None)
    steered = agent_db.AgQueuedMessage(
        conversation_id=1, user_id=USER, content="Mid answer", steer_group="last-run"
    )
    agent_db.db_session.add(steered)
    agent_db.db_session.commit()
    agent_db.db_session.remove()
    engine.dispose()
    other = OtherProgram(engine, monkeypatch, frees_after=2)
    new_process()
    other.hold(how)

    agent_db.init_db()

    assert len(said_by_the_start(caplog)) == 1
    assert turn_refused() == (503 if how == "EXCLUSIVE" else None)
    caplog.clear()

    (work,) = later
    work()

    assert other.waits == list(agent_start_db.RETRY_SECONDS[:2])
    assert said_by_the_start(caplog) == []
    assert [DONE in r.getMessage() for r in caplog.records].count(True) == 1
    assert agent_start_db.missing_approval_levels(engine) == []
    assert agent_start_db.unplaced_sends(engine) == {}
    assert agent_vault.mask(f"Bearer {KEY}") == "Bearer [redacted]"
    assert turn_refused() is None
    assert agent_db.create_conversation(USER, title="t", bot_id=1)[0] is not None
    assert usage_ledger.book(
        {"input_tokens": 1, "output_tokens": 1, "model": "m", "billing": "engine"},
        kind=usage_ledger.TURN,
        conversation_id=1,
        source="you",
    )
    assert [item["steering"] for item in agent_db.list_queued(1)] == [False]


def test_chats_stay_shut_until_the_saved_keys_can_be_hidden(
    engine: Engine,
    later: list[Callable[[], None]],
    new_process: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _user: "k")
    monkeypatch.setattr(agent_start_db, "time", SimpleNamespace(sleep=lambda _seconds: None))
    agent_db.set_secret("provider:openai", KEY)
    new_process()
    with monkeypatch.context() as patch:
        patch.setattr(agent_db, "hold_secrets_for_masking", agent_vault.note_unread)
        agent_db.init_db()
        (work,) = later
        work()

        assert agent_start_db.missing_approval_levels(engine) == []
        assert turn_refused() == 503
        assert DONE not in caplog.text

    assert turn_refused() is None
    assert agent_vault.mask(KEY) == "[redacted]"


def test_a_turn_before_the_start_has_read_the_saved_keys_reads_them_itself(
    engine: Engine, new_process: Callable[[], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _user: "k")
    assert agent_db.set_secret("provider:openai", KEY) == (True, None)
    new_process()
    assert agent_vault.mask(KEY) == KEY

    assert turn_refused() is None

    assert agent_vault.mask(f"Bearer {KEY}") == "Bearer [redacted]"


def test_a_process_that_starts_no_turn_is_told_nothing_about_saved_keys(
    engine: Engine,
    new_process: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(agent_db, "db_session", None)
    new_process()

    get_logger("a_tool_without_the_agent").warning("order %s placed", 7)

    assert [record.getMessage() for record in caplog.records] == ["order 7 placed"]


def test_keys_left_closed_by_a_silent_key_store_are_hidden_once_it_answers(
    engine: Engine,
    later: list[Callable[[], None]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def new_process() -> None:
        monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(tmp_path / "vault", keychain))
        monkeypatch.setattr(agent_vault, "_held", agent_vault._Held())

    keychain = Keychain()
    monkeypatch.setattr(agent_vault, "RETRY_AFTER_S", 0.0)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _user: "k")
    new_process()
    assert agent_db.set_secret("provider:openai", KEY) == (True, None)
    new_process()
    keychain.answers = False
    agent_db.init_db()

    assert later == []
    assert [turn_refused(), turn_refused()] == [None, None]
    assert agent_vault.mask(KEY) == KEY

    keychain.answers = True
    assert turn_refused() is None
    assert agent_vault.mask(KEY) == "[redacted]"
    reads = keychain.reads
    assert turn_refused() is None
    assert keychain.reads == reads


def test_a_new_install_held_at_its_first_start_gets_its_tables_and_no_word_of_an_older_release(
    tmp_path: Path,
    later: list[Callable[[], None]],
    new_process: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fresh = tmp_path / "fresh.db"
    made = create_db_engine(f"sqlite:///{fresh.as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=made))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db, "engine", made)
    other = OtherProgram(made, monkeypatch, frees_after=1)
    new_process()
    other.hold("EXCLUSIVE")
    try:
        agent_db.init_db()
        (work,) = later
        work()

        assert agent_db.create_conversation(USER, title="t")[0] is not None
        said = " ".join(r.getMessage() for r in caplog.records)
        assert DONE in said and "release" not in said and "forward" not in said
    finally:
        session.remove()
        made.dispose()


def test_a_store_that_never_frees_is_given_up_with_one_line_that_says_what_to_do(
    engine: Engine,
    later: list[Callable[[], None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def locked(*_args: Any) -> None:
        raise OperationalError("ALTER", {}, Exception("database is locked"))

    waits: list[float] = []
    monkeypatch.setattr(agent_start_db, "add_approval_levels", locked)
    monkeypatch.setattr(agent_start_db, "time", SimpleNamespace(sleep=waits.append))
    agent_db.init_db()
    caplog.clear()

    (work,) = later
    work()

    assert waits == list(agent_start_db.RETRY_SECONDS)
    (line,) = said_by_the_start(caplog)
    assert line.levelname == "ERROR" and "restart OpenAlgo" in line.getMessage()


@pytest.mark.parametrize("where", ["a step", "between the tries"])
def test_an_unexpected_error_in_the_background_ends_with_what_to_do(
    engine: Engine,
    later: list[Callable[[], None]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    where: str,
) -> None:
    def broken(*_args: Any) -> None:
        raise KeyError("unexpected")

    monkeypatch.setattr(agent_start_db, "add_approval_levels", broken)
    waits = broken if where == "between the tries" else lambda _seconds: None
    monkeypatch.setattr(agent_start_db, "time", SimpleNamespace(sleep=waits))
    agent_db.init_db()
    caplog.clear()

    (work,) = later
    work()

    (line,) = said_by_the_start(caplog)
    assert line.levelname == "ERROR" and "restart OpenAlgo" in line.getMessage()
    assert line.exc_info is not None and line.exc_info[0] is KeyError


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
