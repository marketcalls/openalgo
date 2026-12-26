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
    price DECIMAL(10, 2),
    margin_blocked DECIMAL(10, 2),
    rejection_reason TEXT,
    order_timestamp DATETIME NOT NULL
);
ALTER TABLE sandbox_orders ADD COLUMN "desk note" TEXT;
CREATE INDEX idx_orderid ON sandbox_orders(orderid);
CREATE INDEX desk_notes ON sandbox_orders("desk note");
INSERT INTO sandbox_orders
    (orderid, user_id, symbol, exchange, order_status, price, margin_blocked, "desk note", order_timestamp)
VALUES ('A', 'one', 'SBIN', 'NSE', 'open', 812.35, 900, 'first', '2026-07-01 10:00:00.000000'),
       ('B', 'two', 'TCS', 'NSE', 'complete', NULL, 0, NULL, '2026-07-01 11:00:00.000000');
"""
INSERT = (
    "INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status, order_timestamp) "
    "VALUES ('C', 'one', 'SBIN', 'NSE', 'trigger pending', '2026-07-20 10:00:00.000000')"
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
    margin_blocked DECIMAL(10, 2),
    rejection_reason TEXT,
    order_timestamp DATETIME NOT NULL
);
"""
)
USED = (
    RECREATED
    + """
INSERT INTO sandbox_orders
    (orderid, user_id, symbol, exchange, order_status, price, margin_blocked, order_timestamp)
VALUES ('NEW1', 'one', 'INFY', 'NSE', 'trigger pending', 1500.5, 100, '2026-07-15 10:00:00.000000'),
       ('NEW2', 'two', 'ITC', 'NSE', 'open', 400, NULL, '2026-07-15 10:00:00.000000'),
       ('NEW3', 'two', 'ITC', 'NSE', 'open', 401, 5, '2026-07-15 10:00:00.000000');
"""
)
NO_MARGIN_COLUMN = "ALTER TABLE sandbox_orders DROP COLUMN margin_blocked;" + RECREATED
#: orderid, user_id, symbol, exchange, order_status, price, margin_blocked, desk note
OPEN = ("A", "one", "SBIN", "NSE", "open", 812.35, 900, "first")
CANCELLED = ("A", "one", "SBIN", "NSE", "cancelled", 812.35, 0, "first")
FILLED = ("B", "two", "TCS", "NSE", "complete", None, 0, None)
NEW_ORDERS = [
    ("NEW1", "one", "INFY", "NSE", "trigger pending", 1500.5, 100, None),
    ("NEW2", "two", "ITC", "NSE", "open", 400, None, None),
    ("NEW3", "two", "ITC", "NSE", "open", 401, 5, None),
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


def _database(folder: Path, name: str, contents: str) -> Path:
    database = folder / f"{name}.db"
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(contents)
    return database


def _everything(database: Path) -> list[str]:
    """The whole database as SQL: every table, index and row."""
    with closing(sqlite3.connect(database)) as conn:
        return list(conn.iterdump())


@pytest.mark.parametrize(
    ("left_behind", "orders"),
    [
        ("", [OPEN, FILLED]),
        (RENAMED, [CANCELLED, FILLED]),
        (RECREATED, [CANCELLED, FILLED]),
        (NO_MARGIN_COLUMN, [(*CANCELLED[:6], None, "first"), (*FILLED[:6], None, None)]),
        (USED, [CANCELLED, FILLED, *NEW_ORDERS]),
    ],
    ids=["untouched", "renamed", "recreated", "no margin column", "used since"],
)
def test_a_run_killed_at_any_step_changes_nothing_and_the_next_one_loses_no_order(
    tmp_path: Path, script: Any, left_behind: str, orders: list[tuple[Any, ...]]
) -> None:
    before = _everything(_database(tmp_path, "before", OLD + left_behind))
    migrated = _database(tmp_path, "migrated", OLD + left_behind)
    assert _migrate(script, migrated)
    after = _everything(migrated)
    assert after != before

    finished, step = False, 0
    while not finished:
        step += 1
        database = _database(tmp_path, str(step), OLD + left_behind)
        finished = _migrate(script, database, kill_before=step)
        assert _everything(database) in (before, after), f"half done before statement {step}"
        assert _migrate(script, database)
        assert _everything(database) == after, f"killed before statement {step}"
    assert step > 10

    with closing(sqlite3.connect(migrated)) as conn:
        columns = (
            'orderid, user_id, symbol, exchange, order_status, price, margin_blocked, "desk note"'
        )
        kept = conn.execute(f"SELECT {columns} FROM sandbox_orders ORDER BY id").fetchall()
        assert kept == orders
        reasons = conn.execute(
            "SELECT DISTINCT rejection_reason FROM sandbox_orders WHERE order_status = 'cancelled'"
        ).fetchall()
        assert reasons == ([(script.SET_ASIDE_REASON,)] if left_behind else [])
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert {"idx_orderid", "desk_notes"} <= names
        assert "sandbox_orders_old" not in names
        assert conn.execute(INSERT).rowcount == 1


@pytest.mark.parametrize(
    ("reset_count", "returned"),
    [
        (0, {"A": "cancelled", "B": "complete", "LATER": "cancelled", "NO-FUNDS": "cancelled"}),
        (1, {"B": "complete", "LATER": "cancelled", "NO-FUNDS": "cancelled"}),
    ],
    ids=["without a reset", "after a reset"],
)
def test_an_order_a_reset_deleted_stays_deleted_and_no_other_comes_back_working(
    tmp_path: Path, script: Any, reset_count: int, returned: dict[str, str]
) -> None:
    funds = f"""
    CREATE TABLE sandbox_funds (user_id VARCHAR(50), reset_count INTEGER, last_reset_date DATETIME);
    INSERT INTO sandbox_funds VALUES ('one', {reset_count}, '2026-07-10 12:00:00.000000'),
                                     ('two', 0, '2026-07-10 12:00:00.000000');
    INSERT INTO sandbox_orders
        (orderid, user_id, symbol, exchange, order_status, margin_blocked, order_timestamp)
    VALUES ('LATER', 'one', 'SBIN', 'NSE', 'open', 50, '2026-07-10 12:00:00.000001'),
           ('NO-FUNDS', 'three', 'SBIN', 'NSE', 'open', 50, '2026-07-01 10:00:00.000000');
    """
    database = _database(tmp_path, "sandbox", OLD + funds + RECREATED)
    assert _migrate(script, database)
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute("SELECT orderid, order_status FROM sandbox_orders").fetchall()
        held = conn.execute("SELECT SUM(margin_blocked) FROM sandbox_orders").fetchone()
    assert dict(rows) == returned
    assert held == (0,)


def test_the_status_names_orders_left_aside(
    tmp_path: Path, script: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(tmp_path, "sandbox", OLD + RECREATED)
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    monkeypatch.setattr(script, "get_sandbox_db_engine", lambda: engine)
    assert script.status() is False
    assert _migrate(script, database)
    assert script.status() is True
    engine.dispose()


def test_an_order_brought_back_by_hand_is_not_doubled(tmp_path: Path, script: Any) -> None:
    by_hand = """
    INSERT INTO sandbox_orders (orderid, user_id, symbol, exchange, order_status, order_timestamp)
    VALUES ('A', 'one', 'SBIN', 'NSE', 'rejected', '2026-07-01 10:00:00.000000');
    """
    database = _database(tmp_path, "sandbox", OLD + RECREATED + by_hand)
    assert _migrate(script, database)
    with closing(sqlite3.connect(database)) as conn:
        rows = conn.execute("SELECT orderid, order_status FROM sandbox_orders").fetchall()
    assert sorted(rows) == [("A", "rejected"), ("B", "complete")]
