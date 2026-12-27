"""An existing strategy book learns which of its rows were Live and which Sandbox.

Tested against the tables as they shipped before the mode was stored, holding
rows, beside the order logs and the sandbox orders the decision is read from.
A row goes to a mode only when every record of it agrees. The others are
undecided, and count in both modes as they did before.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.strategy_book_db as book
import database.strategy_book_migration as migration
from database.analyzer_db import AnalyzerLog
from database.apilog_db import OrderLog
from database.sandbox_db import SandboxOrders

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "upgrade"))
import migrate_strategy_book_modes as script  # noqa: E402  (upgrade/ is not a package)

OLD_SCHEMA = """
CREATE TABLE strategy_order_tags (
    id INTEGER NOT NULL, orderid VARCHAR(64) NOT NULL, user_id VARCHAR(64) NOT NULL,
    strategy VARCHAR(120) NOT NULL, symbol VARCHAR(64) NOT NULL, exchange VARCHAR(20) NOT NULL,
    product VARCHAR(20) NOT NULL, applied_quantity FLOAT NOT NULL,
    created_at DATETIME NOT NULL, PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_strategy_order_tags_orderid ON strategy_order_tags (orderid);
CREATE INDEX ix_strategy_order_tags_strategy ON strategy_order_tags (strategy);
CREATE INDEX ix_strategy_order_tags_user_id ON strategy_order_tags (user_id);
CREATE TABLE strategy_pending_fills (
    id INTEGER NOT NULL, orderid VARCHAR(64) NOT NULL, filled_quantity FLOAT NOT NULL,
    average_price FLOAT NOT NULL, action VARCHAR(10) NOT NULL, created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
);
CREATE INDEX ix_strategy_pending_fills_orderid ON strategy_pending_fills (orderid);
CREATE TABLE strategy_positions (
    id INTEGER NOT NULL, user_id VARCHAR(64) NOT NULL, strategy VARCHAR(120) NOT NULL,
    symbol VARCHAR(64) NOT NULL, exchange VARCHAR(20) NOT NULL, product VARCHAR(20) NOT NULL,
    quantity FLOAT NOT NULL, average_price FLOAT NOT NULL, realized_pnl FLOAT NOT NULL,
    today_realized_pnl FLOAT NOT NULL, trade_date VARCHAR(10), updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_strategy_leg UNIQUE (user_id, strategy, symbol, exchange, product)
);
CREATE INDEX ix_strategy_positions_user_id ON strategy_positions (user_id);
CREATE INDEX ix_strategy_positions_strategy ON strategy_positions (strategy);
CREATE INDEX ix_strategy_positions_symbol ON strategy_positions (symbol);
"""
STAMP = "2026-12-20 10:15:00.000000"
SANDBOX_ID = "26122036900000"
#: The form Noren brokers use, which is the sandbox's own.
NOREN_ID = "26122000329676"
BROKER_ID = "261220000989443"


class Install:
    """An installation from before the modes were kept apart."""

    def __init__(self, folder):
        self.url = f"sqlite:///{(folder / 'openalgo.db').as_posix()}"
        self.sandbox_url = f"sqlite:///{(folder / 'sandbox.db').as_posix()}"
        self.engine = create_engine(self.url, poolclass=NullPool)
        self.sandbox = create_engine(self.sandbox_url, poolclass=NullPool)
        with self.engine.begin() as conn:
            for statement in OLD_SCHEMA.split(";"):
                if statement.strip():
                    conn.exec_driver_sql(statement)
        OrderLog.__table__.create(self.engine)
        AnalyzerLog.__table__.create(self.engine)
        SandboxOrders.__table__.create(self.sandbox)

    def leg(self, strategy, quantity=10.0, average=100.0, realized=0.0):
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO strategy_positions (id, user_id, strategy, symbol, exchange, "
                "product, quantity, average_price, realized_pnl, today_realized_pnl, trade_date, "
                "updated_at) VALUES ((SELECT COALESCE(MAX(id), 40) + 1 FROM strategy_positions), "
                "'u', ?, 'SBIN', 'NSE', 'CNC', ?, ?, ?, 0, '2026-12-20', ?)",
                (strategy, quantity, average, realized, STAMP),
            )

    def tag(self, strategy, orderid, filled=10.0):
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO strategy_order_tags (orderid, user_id, strategy, symbol, exchange, "
                "product, applied_quantity, created_at) VALUES (?, 'u', ?, 'SBIN', 'NSE', 'CNC', "
                "?, ?)",
                (orderid, strategy, filled, STAMP),
            )

    def sandbox_order(self, strategy, orderid):
        with self.sandbox.begin() as conn:
            conn.execute(
                SandboxOrders.__table__.insert().values(
                    orderid=orderid,
                    user_id="u",
                    strategy=strategy,
                    symbol="SBIN",
                    exchange="NSE",
                    action="BUY",
                    quantity=10,
                    price_type="MARKET",
                    product="CNC",
                    order_status="complete",
                    pending_quantity=0,
                )
            )

    def logged(self, model, strategy, orderid, api_type="placeorder"):
        with self.engine.begin() as conn:
            conn.execute(
                model.__table__.insert().values(
                    api_type=api_type,
                    request_data=json.dumps({"strategy": strategy, "symbol": "SBIN"}),
                    response_data=json.dumps({"status": "success", "orderid": orderid}),
                )
            )

    def separate(self):
        return migration.separate_modes(self.engine, self.sandbox)

    def rows(self, table):
        with self.engine.connect() as conn:
            found = conn.exec_driver_sql(f"SELECT * FROM {table} ORDER BY id")  # noqa: S608  (a table name written in this file)
            return [dict(row) for row in found.mappings()]

    def leg_modes(self):
        return {row["strategy"]: row["mode"] for row in self.rows("strategy_positions")}

    def tag_modes(self):
        return {row["orderid"]: row["mode"] for row in self.rows("strategy_order_tags")}

    def schema(self):
        with self.engine.connect() as conn:
            return conn.exec_driver_sql(
                "SELECT name, sql FROM sqlite_master WHERE name LIKE '%strategy%' ORDER BY name"
            ).fetchall()


@pytest.fixture
def install(tmp_path):
    made = Install(tmp_path)
    yield made
    made.engine.dispose()
    made.sandbox.dispose()


def test_a_row_goes_to_the_mode_every_record_of_it_names(install):
    install.leg("Sandbox only")
    install.tag("Sandbox only", SANDBOX_ID)
    install.sandbox_order("Sandbox only", SANDBOX_ID)
    install.leg("Live only")
    install.tag("Live only", BROKER_ID)

    outcome = install.separate()

    assert install.leg_modes() == {"Sandbox only": "sandbox", "Live only": "live"}
    assert install.tag_modes() == {SANDBOX_ID: "sandbox", BROKER_ID: "live"}
    assert dict(outcome.legs) == {"sandbox": 1, "live": 1}


def test_a_leg_traded_in_both_modes_is_undecided(install):
    install.leg("Both")
    install.tag("Both", SANDBOX_ID)
    install.sandbox_order("Both", SANDBOX_ID)
    install.tag("Both", BROKER_ID)

    install.separate()

    assert install.leg_modes() == {"Both": "undecided"}
    assert install.tag_modes() == {SANDBOX_ID: "sandbox", BROKER_ID: "live"}


def test_a_leg_with_no_record_left_is_undecided(install):
    install.leg("Unknown")

    install.separate()

    assert install.leg_modes() == {"Unknown": "undecided"}


def test_a_noren_order_is_live_by_the_order_log_and_undecided_without_it(install):
    """Its id has the sandbox's form, so the id alone proves nothing."""
    install.leg("Logged")
    install.tag("Logged", NOREN_ID)
    install.logged(OrderLog, "Logged", NOREN_ID)
    install.leg("Not logged")
    install.tag("Not logged", "26122000329677")

    install.separate()

    assert install.leg_modes() == {"Logged": "live", "Not logged": "undecided"}
    assert install.tag_modes() == {NOREN_ID: "live", "26122000329677": "undecided"}


def test_sandbox_trades_wiped_by_a_reset_are_still_known_from_the_analyzer_log(install):
    install.leg("Reset since")
    install.tag("Reset since", BROKER_ID)
    install.logged(AnalyzerLog, "Reset since", SANDBOX_ID)

    install.separate()

    assert install.leg_modes() == {"Reset since": "undecided"}


def test_a_leg_whose_tags_have_expired_is_decided_by_the_order_log(install):
    install.leg("Held for months")
    install.logged(OrderLog, "Held for months", BROKER_ID)

    install.separate()

    assert install.leg_modes() == {"Held for months": "live"}


def test_a_status_query_is_no_evidence_of_the_mode_an_order_was_sent_in(install):
    install.leg("Asked about")
    install.tag("Asked about", NOREN_ID)
    install.logged(OrderLog, "Asked about", NOREN_ID, api_type="orderstatus")

    install.separate()

    assert install.leg_modes() == {"Asked about": "undecided"}


def test_an_order_that_never_filled_does_not_put_its_leg_in_doubt(install):
    install.leg("One rejected")
    install.tag("One rejected", BROKER_ID)
    install.tag("One rejected", NOREN_ID, filled=0.0)

    install.separate()

    assert install.leg_modes() == {"One rejected": "live"}


def test_ids_and_figures_are_kept(install):
    install.leg("Live only", quantity=-7.5, average=431.25, realized=1234.5)
    install.tag("Live only", BROKER_ID)
    before = {table: install.rows(table) for table in ("strategy_positions", "strategy_order_tags")}

    install.separate()

    for table, rows in before.items():
        assert install.rows(table) == [{**row, "mode": "live"} for row in rows], table


def test_a_second_run_changes_nothing(install):
    install.leg("Live only")
    install.tag("Live only", BROKER_ID)
    install.leg("Unknown")
    install.separate()
    rows, schema = install.rows("strategy_positions"), install.schema()
    install.logged(OrderLog, "Unknown", BROKER_ID)

    assert install.separate() is None

    assert (install.rows("strategy_positions"), install.schema()) == (rows, schema)


def test_an_interrupted_run_leaves_the_old_book_and_the_next_one_finishes(install, monkeypatch):
    install.leg("Live only")
    install.tag("Live only", BROKER_ID)
    rows, schema = install.rows("strategy_positions"), install.schema()

    def killed(_conn):
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(migration, "_widen_leg_key", killed)
        with pytest.raises(KeyboardInterrupt):
            install.separate()
    assert (install.rows("strategy_positions"), install.schema()) == (rows, schema)

    install.separate()

    assert install.leg_modes() == {"Live only": "live"}


def test_the_upgraded_tables_are_the_ones_a_new_install_gets(install, tmp_path):
    install.leg("Live only")
    book.Base.metadata.create_all(install.engine)
    install.separate()
    new = create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}", poolclass=NullPool)
    book.Base.metadata.create_all(new)

    def shape(engine):
        found = migration.inspect(engine)
        return {
            table: (
                {column["name"] for column in found.get_columns(table)},
                {
                    (index["name"], tuple(index["column_names"]), index["unique"])
                    for index in found.get_indexes(table)
                },
                {tuple(key["column_names"]) for key in found.get_unique_constraints(table)},
            )
            for table in found.get_table_names()
            if table.startswith("strategy")
        }

    upgraded, fresh = shape(install.engine), shape(new)
    new.dispose()
    # Added at startup by _migrate_add_columns, which this script does not run.
    fresh["strategy_order_tags"][0].discard("applied_notional")
    assert upgraded == fresh


def test_a_leg_can_exist_once_in_each_mode_afterwards(install):
    install.leg("Live only")
    install.tag("Live only", BROKER_ID)
    install.separate()
    copy = (
        "INSERT INTO strategy_positions (user_id, strategy, symbol, exchange, product, mode, "
        "quantity, average_price, realized_pnl, today_realized_pnl, updated_at) SELECT user_id, "
        "strategy, symbol, exchange, product, 'sandbox', 0, 0, 0, 0, updated_at "
        "FROM strategy_positions WHERE mode = 'live'"
    )
    with install.engine.begin() as conn:
        conn.exec_driver_sql(copy)

    with pytest.raises(IntegrityError), install.engine.begin() as conn:
        conn.exec_driver_sql(copy)


def test_a_sandbox_that_cannot_be_read_leaves_live_undecided_and_upgrades(install, monkeypatch):
    """No trace of Sandbox proves nothing then, while a trace in the logs still does."""
    warned: list[str] = []
    monkeypatch.setattr(migration.logger, "warning", warned.append)
    install.leg("Live only")
    install.tag("Live only", BROKER_ID)
    install.leg("Sandbox only")
    install.logged(AnalyzerLog, "Sandbox only", SANDBOX_ID)
    install.engine.dispose()
    install.sandbox.dispose()
    Path(install.sandbox.url.database).write_bytes(b"not a database" * 100)

    install.separate()

    assert install.leg_modes() == {"Live only": "undecided", "Sandbox only": "sandbox"}
    (message,) = warned
    assert "sandbox database could not be read" in message


# The upgrade script.


@pytest.fixture
def run(install, monkeypatch, capsys):
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=install.engine))
    monkeypatch.setattr(book, "db_session", session)
    monkeypatch.setattr(script, "install_databases", lambda: (install.url, install.sandbox_url))

    def command(*args):
        monkeypatch.setattr(sys, "argv", ["migrate_strategy_book_modes.py", *args])
        code = script.main()
        return code, capsys.readouterr().out

    yield command
    session.remove()


def test_status_reports_without_changing_anything(install, run):
    install.leg("Unknown")
    schema = install.schema()

    code, said = run("--status")

    assert code == 0 and "Migration needed" in said
    assert install.schema() == schema


def test_the_script_names_the_undecided_legs_and_settles_them(install, run):
    install.leg("Unknown")

    code, said = run()
    assert code == 0
    assert "Unknown: SBIN, open 10" in said

    code, said = run("--strategy", "Unknown", "--mode", "live")
    assert code == 0
    assert install.leg_modes() == {"Unknown": "live"}

    code, said = run("--status")
    assert "Up to date" in said and "Unknown" not in said


@pytest.mark.parametrize("missing", ["strategy_positions", "strategy_order_tags"])
def test_the_script_has_nothing_to_do_for_a_table_that_is_not_there(install, run, missing):
    with install.engine.begin() as conn:
        conn.exec_driver_sql(f"DROP TABLE {missing}")

    assert run("--status")[0] == 0
    assert run()[0] == 0
    assert "already kept apart" in run()[1]


def test_settling_a_strategy_with_nothing_undecided_fails(install, run):
    code, said = run("--strategy", "Mistyped", "--mode", "live")

    assert code == 1 and "Mistyped" in said


def test_a_strategy_is_never_settled_without_its_mode(run):
    with pytest.raises(SystemExit):
        run("--strategy", "Unknown")


def test_the_script_reads_the_databases_the_app_uses_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///db/openalgo.db")

    assert script.install_databases()[0] == "sqlite:///db/openalgo.db"
    assert Path(os.getcwd()) == Path(script.PROJECT_ROOT)


def test_migrate_all_runs_it():
    # On Windows the module replaces sys.stdout when it is imported.
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    assert [name for name, _ in migrate_all.MIGRATIONS].count("migrate_strategy_book_modes.py") == 1
