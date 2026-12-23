"""upgrade/migrate_sandbox_trigger_pending.py rebuilds the orders table and loses nothing of it.

It replaces the table, so a run that is killed must leave every order where the next run finds it.
"""

from __future__ import annotations

import importlib
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_sandbox_trigger_pending.py"
OLD = """
CREATE TABLE sandbox_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    orderid VARCHAR(50) UNIQUE NOT NULL,
    user_id VARCHAR(50) NOT NULL,
    symbol VARCHAR(50) NOT NULL,
    exchange VARCHAR(20) NOT NULL,
    order_status VARCHAR(20) NOT NULL DEFAULT 'open'
        CHECK(order_status IN ('open', 'complete', 'cancelled', 'rejected')),
    price DECIMAL(10, 2)
);
ALTER TABLE sandbox_orders ADD COLUMN "desk note" TEXT;
CREATE INDEX idx_orderid ON sandbox_orders(orderid);
CREATE INDEX desk_notes ON sandbox_orders("desk note");
INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status, price, "desk note")
VALUES ('A', 'one', 'SBIN', 'NSE', 'open', 812.35, 'first'), ('B', 'two', 'TCS', 'NSE', 'complete', NULL, NULL);
"""
INSERT = (
    "INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status) "
    "VALUES ('C', 'one', 'SBIN', 'NSE', 'trigger pending')"
)


def _run(database: Path) -> None:
    done = subprocess.run(  # noqa: S603  # our own script
        [sys.executable, str(SCRIPT)],
        cwd=ROOT,
        env={
            **os.environ,
            "SANDBOX_DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "PYTHONIOENCODING": "utf-8",
        },
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_every_row_column_and_index_is_kept(tmp_path: Path) -> None:
    database = tmp_path / "sandbox.db"
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(OLD)
        columns = conn.execute("PRAGMA table_info(sandbox_orders)").fetchall()
        rows = conn.execute("SELECT * FROM sandbox_orders").fetchall()

    for _ in range(2):
        _run(database)
        with closing(sqlite3.connect(database)) as conn:
            assert conn.execute("PRAGMA table_info(sandbox_orders)").fetchall() == columns
            assert conn.execute("SELECT * FROM sandbox_orders").fetchall() == rows
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
            assert {"idx_orderid", "desk_notes"} <= names
            assert "sandbox_orders_old" not in names

    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute(INSERT).rowcount == 1


# ---------------------------------------------------------------------------
# A run that is killed
# ---------------------------------------------------------------------------

#: What a kill of the earlier version of the script could leave behind.
RENAMED = "ALTER TABLE sandbox_orders RENAME TO sandbox_orders_old;"
RECREATED = (
    RENAMED
    + """
CREATE TABLE sandbox_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    orderid VARCHAR(50) UNIQUE NOT NULL,
    user_id VARCHAR(50) NOT NULL,
    symbol VARCHAR(50) NOT NULL,
    exchange VARCHAR(20) NOT NULL,
    order_status VARCHAR(20) NOT NULL DEFAULT 'open'
        CHECK(order_status IN ('open', 'trigger pending', 'complete', 'cancelled', 'rejected')),
    price DECIMAL(10, 2),
    margin_blocked DECIMAL(10, 2)
);
"""
)
USED = (
    RECREATED
    + """
INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status, price, margin_blocked)
VALUES ('NEW1', 'one', 'INFY', 'NSE', 'trigger pending', 1500.5, 100),
       ('NEW2', 'two', 'ITC', 'NSE', 'open', 400, NULL), ('NEW3', 'two', 'ITC', 'NSE', 'open', 401, 5);
"""
)
OLD_ORDERS = [
    ("A", "one", "SBIN", "NSE", "open", 812.35, "first"),
    ("B", "two", "TCS", "NSE", "complete", None, None),
]
NEW_ORDERS = [
    ("NEW1", "one", "INFY", "NSE", "trigger pending", 1500.5, None),
    ("NEW2", "two", "ITC", "NSE", "open", 400, None),
    ("NEW3", "two", "ITC", "NSE", "open", 401, None),
]


class _Killed(BaseException):
    """Ends the run the way a kill does: nothing after it runs, nothing open is committed."""


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    yield importlib.import_module(SCRIPT.stem)
    sys.modules.pop(SCRIPT.stem, None)


def _migrate(script: Any, database: Path, *, kill_before: int = 0) -> bool:
    """Run the migration, killed before its nth statement; whether it got to its end."""
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    seen = 0

    @event.listens_for(engine, "before_cursor_execute")
    def count(*_: Any) -> None:
        nonlocal seen
        seen += 1
        if seen == kill_before:
            raise _Killed

    try:
        with engine.connect() as conn:
            script.widen_order_status_constraint(conn)
    except _Killed:
        return False
    else:
        return True
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("left_behind", "orders"),
    [
        ("", OLD_ORDERS),
        (RENAMED, OLD_ORDERS),
        (RECREATED, OLD_ORDERS),
        (USED, OLD_ORDERS + NEW_ORDERS),
    ],
    ids=["untouched", "renamed", "recreated", "used since"],
)
def test_a_run_killed_at_any_step_loses_no_order(
    tmp_path: Path, script: Any, left_behind: str, orders: list[tuple[Any, ...]]
) -> None:
    finished, step = False, 0
    while not finished:
        step += 1
        database = tmp_path / f"{step}.db"
        with closing(sqlite3.connect(database)) as conn:
            conn.executescript(OLD + left_behind)
        finished = _migrate(script, database, kill_before=step)
        assert _migrate(script, database)
        with closing(sqlite3.connect(database)) as conn:
            columns = 'orderid, user_id, symbol, exchange, order_status, price, "desk note"'
            kept = conn.execute(f"SELECT {columns} FROM sandbox_orders ORDER BY id").fetchall()
            assert kept == orders, f"killed before statement {step}"
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
            assert {"idx_orderid", "desk_notes"} <= names
            assert "sandbox_orders_old" not in names
            assert conn.execute(INSERT).rowcount == 1
    assert step > 10


def test_the_status_names_orders_left_aside(
    tmp_path: Path, script: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "sandbox.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    monkeypatch.setattr(script, "get_sandbox_db_engine", lambda: engine)
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(OLD + RECREATED)
    assert script.status() is False
    assert _migrate(script, database)
    assert script.status() is True
    engine.dispose()


def test_an_order_brought_back_by_hand_is_not_doubled(tmp_path: Path, script: Any) -> None:
    database = tmp_path / "sandbox.db"
    by_hand = """
    INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status)
    VALUES ('A', 'one', 'SBIN', 'NSE', 'cancelled');
    """
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(OLD + RECREATED + by_hand)
    assert _migrate(script, database)
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute("SELECT orderid, order_status FROM sandbox_orders").fetchall()
    assert sorted(rows) == [("A", "cancelled"), ("B", "complete")]
