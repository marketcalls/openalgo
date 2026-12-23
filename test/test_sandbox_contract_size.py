"""The size of a crypto contract is kept with the position, for when the broker stops listing it.

A list holds the contracts that still trade. An expired one is gone at the next download, and a
position that then settles at a size of 1 books its profit a thousand times too large.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sandbox_ledger import Ledger, close_account, open_account
from test_gthread_sandbox_support import (
    CAPITAL,
    quote,
    remove_symbols,
    run_in_thread,
    seed_symbols,
)

ROOT = Path(__file__).resolve().parents[1]
USER = "sandbox_contract_size"
EXPIRED = "LEDGERBTC12OCT26FUT"
SIZE = 0.001
CONTRACT: dict[str, Any] = {
    "symbol": EXPIRED,
    "brsymbol": EXPIRED,
    "name": "LEDGERBTC",
    "exchange": "CRYPTO",
    "brexchange": "CRYPTO",
    "token": "9990021",
    "lotsize": 1,
    "instrumenttype": "FUT",
    "tick_size": 0.5,
    "contract_value": SIZE,
    "expiry": "12-OCT-26",
}
PERPETUAL = {**CONTRACT, "symbol": "LEDGERBTCUSD.P", "brsymbol": "LEDGERBTCUSD.P", "expiry": ""}
WHERE = {"symbol": EXPIRED, "exchange": "CRYPTO", "product": "NRML"}


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Iterator[Ledger]:
    from sandbox.position_manager import PositionManager

    open_account(monkeypatch, USER)
    remove_symbols([CONTRACT, PERPETUAL])
    seed_symbols([CONTRACT, PERPETUAL])
    monkeypatch.setattr(PositionManager, "_fetch_quotes_from_websocket", lambda *_: {})
    monkeypatch.setattr(PositionManager, "_fetch_quotes_batch", lambda *_: {})
    yield Ledger(USER)
    close_account()
    remove_symbols([CONTRACT, PERPETUAL])


def _change(**columns: Any) -> None:
    from database.sandbox_db import SandboxPositions, db_session

    def change() -> None:
        SandboxPositions.query.filter_by(user_id=USER).update(columns)
        db_session.commit()

    run_in_thread(change)


def _read(*columns: str) -> tuple[Any, ...]:
    from database.sandbox_db import SandboxPositions

    def read() -> tuple[Any, ...]:
        row = SandboxPositions.query.filter_by(user_id=USER).one()
        return tuple(getattr(row, column) for column in columns)

    values: tuple[Any, ...] = run_in_thread(read)
    return values


def _settle() -> None:
    from sandbox.position_manager import cleanup_expired_contracts

    run_in_thread(cleanup_expired_contracts)


def _download(*listed: dict[str, Any]) -> None:
    """A contract download, with the sandbox catch-up that follows each."""
    from sandbox.catch_up_processor import run_catch_up_tasks

    remove_symbols([CONTRACT])
    seed_symbols(listed)
    run_in_thread(run_catch_up_tasks)


def _book() -> dict[str, Any]:
    from sandbox.position_manager import PositionManager

    ok, response, _ = run_in_thread(lambda: PositionManager(USER).get_open_positions())
    assert ok, response
    row: dict[str, Any] = response["data"][0]
    return row


@pytest.mark.parametrize(("action", "profit"), [("BUY", "2.00"), ("SELL", "-2.00")])
def test_a_contract_the_broker_dropped_settles_at_its_own_size(
    ledger: Ledger, action: str, profit: str
) -> None:
    ledger.trade(action, 20, 100, **WHERE)
    _change(ltp=200)
    _download()
    _settle()
    assert ledger.position(EXPIRED) == (0, 0)
    ledger.assert_books(used="0", realized=profit)


def test_a_settled_position_is_dated_to_its_expiry_day(ledger: Ledger) -> None:
    ledger.trade("BUY", 20, 100, **WHERE)
    _settle()
    assert _read("quantity", "updated_at") == (0, datetime(2026, 10, 12))


def test_a_position_from_before_gets_its_size_at_the_start_and_keeps_its_time(
    ledger: Ledger,
) -> None:
    from sandbox.contract_size import keep_contract_sizes

    ledger.trade("BUY", 20, 100, **WHERE)
    _change(ltp=200, contract_value=None, updated_at=datetime(2026, 10, 11, 9))
    run_in_thread(keep_contract_sizes)
    assert _read("contract_value", "updated_at") == (SIZE, datetime(2026, 10, 11, 9))
    _download()
    _settle()
    ledger.assert_books(used="0", realized="2.00")


def test_a_size_known_nowhere_is_never_guessed(
    ledger: Ledger, caplog: pytest.LogCaptureFixture
) -> None:
    from sandbox.contract_size import SIZE_UNKNOWN_MESSAGE

    ledger.trade("BUY", 20, 100, **WHERE)
    _change(ltp=200, contract_value=None)
    before = ledger.position(EXPIRED)
    with caplog.at_level(logging.WARNING, logger="sandbox.contract_size"):
        _download()
    assert SIZE_UNKNOWN_MESSAGE in caplog.text
    _settle()

    row = _book()
    assert (row["message"], row["waiting"], row["lot_size"]) == (SIZE_UNKNOWN_MESSAGE, True, None)
    assert ledger.position(EXPIRED) == before
    ledger.assert_books(used=str(before[1]))

    _download(CONTRACT)
    _settle()
    assert ledger.position(EXPIRED) == (0, 0)
    ledger.assert_books(used="0", realized="2.00")


def test_a_closing_fill_and_the_mark_use_the_kept_size(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox.position_manager import PositionManager

    where = {**WHERE, "symbol": PERPETUAL["symbol"]}
    here = (PERPETUAL["symbol"], "CRYPTO")
    ledger.trade("BUY", 20, 100, **where)
    remove_symbols([PERPETUAL])
    seed_symbols([{**PERPETUAL, "contract_value": 1.0}])
    monkeypatch.setattr(PositionManager, "_fetch_quotes_batch", lambda *_: {here: quote(200)})

    row = _book()
    assert (row["pnl"], row["pnlpercent"], row["lot_size"], row["message"]) == (2, 100, SIZE, "")
    ledger.trade("SELL", 5, 200, **where)
    assert ledger.funds()["realized"] == Decimal("0.50")
    ledger.trade("SELL", 25, 200, **where)
    assert ledger.funds()["realized"] == Decimal("2.00")
    assert _read("quantity", "contract_value") == (-10, 1.0)


def test_an_indian_position_has_no_size_and_books_as_before(ledger: Ledger) -> None:
    from sandbox.contract_size import keep_contract_sizes

    ledger.trade("BUY", 10, 100, product="CNC")
    run_in_thread(keep_contract_sizes)
    assert _read("contract_value") == (None,)
    row = _book()
    assert (row["lot_size"], row["message"], row["waiting"]) == (1.0, "", False)
    ledger.trade("SELL", 10, 110, product="CNC")
    assert ledger.funds()["available"] == CAPITAL + 100


# ---------------------------------------------------------------------------
# The column, in a database from an earlier release
# ---------------------------------------------------------------------------


def _upgrade(database: Path, *arguments: str) -> str:
    done = subprocess.run(  # noqa: S603  # our own script
        [sys.executable, "upgrade/migrate_sandbox_contract_value.py", *arguments],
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
    return done.stdout


def test_the_upgrade_adds_an_empty_column_once_and_changes_no_row(tmp_path: Path) -> None:
    from sqlalchemy import create_engine

    from database.sandbox_db import Base, add_contract_value_column

    database = tmp_path / "sandbox.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("ALTER TABLE sandbox_positions DROP COLUMN contract_value")
        conn.execute(
            "INSERT INTO sandbox_positions (user_id, symbol, exchange, product, quantity, "
            "average_price, created_at, updated_at) VALUES "
            "('one', 'SBIN', 'NSE', 'CNC', 5, 812.35, '2026-01-02', '2026-01-03')"
        )
        conn.commit()
        rows = conn.execute("SELECT * FROM sandbox_positions").fetchall()

    assert "Would add" in _upgrade(database, "--status")
    for _ in range(2):
        _upgrade(database)
        with closing(sqlite3.connect(database)) as conn:
            now = conn.execute("SELECT * FROM sandbox_positions").fetchall()
        assert now == [(*row, None) for row in rows]
    assert "Nothing to do" in _upgrade(database, "--status")
    assert not add_contract_value_column(engine)
    engine.dispose()
