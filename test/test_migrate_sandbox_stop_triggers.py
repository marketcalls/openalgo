"""upgrade/migrate_sandbox_stop_triggers.py, run as migrate_all.py runs it: in its own process."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "upgrade" / "migrate_sandbox_stop_triggers.py"
TOUCHED = datetime(2026, 11, 2, 10, 15)


def _command(database: Path, *args: str) -> dict[str, Any]:
    url = f"sqlite:///{database.as_posix()}"
    return {
        "args": [sys.executable, str(SCRIPT), *args],
        "cwd": ROOT,
        "env": {**os.environ, "SANDBOX_DATABASE_URL": url, "PYTHONIOENCODING": "utf-8"},
        "text": True,
    }


def _run(database: Path, *args: str) -> str:
    done = subprocess.run(  # noqa: S603  # our own script
        **_command(database, *args), capture_output=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _rows(database: Path, query: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(database)) as conn:
        return conn.execute(query).fetchall()


def _records(database: Path) -> list[tuple[Any, ...]]:
    return _rows(database, "SELECT orderid, trigger_price FROM sandbox_stop_triggers ORDER BY 1")


def _settings(database: Path) -> list[tuple[Any, ...]]:
    return _rows(database, "SELECT config_key FROM sandbox_config")


@pytest.fixture
def old_database(tmp_path: Path) -> Path:
    """A sandbox from before the table, with open, waiting and finished orders."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool

    from database.sandbox_db import Base, SandboxOrders, SandboxStopTrigger

    path = tmp_path / "sandbox.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}", poolclass=NullPool)
    Base.metadata.create_all(engine)
    SandboxStopTrigger.__table__.drop(engine)
    with Session(engine) as session:
        for name, kind, status in (
            ("OPEN-1", "SL", "open"),
            ("OPEN-2", "SL", "open"),
            ("WAITING", "SL", "trigger pending"),
            ("DONE", "SL", "complete"),
            ("MARKET-STOP", "SL-M", "open"),
            ("LIMIT", "LIMIT", "open"),
        ):
            session.add(
                SandboxOrders(
                    orderid=name,
                    user_id="trader",
                    symbol="USDINR29DEC26FUT",
                    exchange="CDS",
                    action="BUY",
                    quantity=1000,
                    pending_quantity=1000,
                    price=Decimal("84.1300"),
                    trigger_price=Decimal("84.1275"),
                    price_type=kind,
                    product="NRML",
                    order_status=status,
                    order_timestamp=TOUCHED,
                    update_timestamp=TOUCHED,
                )
            )
        session.commit()
    engine.dispose()
    return path


def _from_the_build_that_sent_untouched_stops_back(database: Path) -> None:
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "INSERT INTO sandbox_config (config_key, config_value, updated_at) "
            "VALUES ('open_stop_orders_requeued', '1', CURRENT_TIMESTAMP)"
        )
        conn.commit()


ORDERS = "SELECT * FROM sandbox_orders ORDER BY id"


def test_from_2_0_4_4_no_open_stop_counts_as_touched(old_database: Path) -> None:
    orders = _rows(old_database, ORDERS)
    assert "create sandbox_stop_triggers" in _run(old_database, "--status")
    assert _rows(old_database, "SELECT 1 FROM sqlite_master WHERE name LIKE '%stop_trig%'") == []

    _run(old_database)
    assert _records(old_database) == []
    assert _rows(old_database, ORDERS) == orders
    assert "Nothing to do" in _run(old_database, "--status")
    assert "Already done" in _run(old_database)


def test_the_stops_a_later_build_left_open_are_recorded_once_with_their_exact_trigger(
    old_database: Path,
) -> None:
    _from_the_build_that_sent_untouched_stops_back(old_database)
    orders = _rows(old_database, ORDERS)
    assert "record 2 open stop-limit order(s)" in _run(old_database, "--status")
    assert len(_settings(old_database)) == 1

    assert "2 open stop-limit order(s) recorded" in _run(old_database)
    expected = [("OPEN-1", 84.1275), ("OPEN-2", 84.1275)]
    assert (_records(old_database), _settings(old_database)) == (expected, [])
    _run(old_database)
    assert _records(old_database) == expected
    assert _rows(old_database, ORDERS) == orders


def test_programs_that_start_together_do_it_once(old_database: Path) -> None:
    _from_the_build_that_sent_untouched_stops_back(old_database)
    together = [
        subprocess.Popen(  # noqa: S603  # our own script
            **_command(old_database), stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        for _ in range(2)
    ]
    output = [process.communicate(timeout=120)[0] for process in together]
    assert [process.returncode for process in together] == [0, 0], output
    assert _records(old_database) == [("OPEN-1", 84.1275), ("OPEN-2", 84.1275)]


def test_a_fresh_install_gets_no_empty_database(tmp_path: Path) -> None:
    assert "No sandbox database yet" in _run(tmp_path / "none.db")
    assert list(tmp_path.iterdir()) == []


def test_the_master_script_runs_it_after_the_orders_table_is_complete() -> None:
    from test_migrate_all import migrate_all

    names = [name for name, _description in migrate_all.MIGRATIONS]
    assert names.count(SCRIPT.name) == 1
    assert names.index(SCRIPT.name) > names.index("migrate_sandbox_trigger_pending.py")
