"""upgrade/migrate_sandbox_trigger_pending.py rebuilds the orders table and loses nothing of it."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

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
