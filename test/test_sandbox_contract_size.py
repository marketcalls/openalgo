"""The size of a crypto contract is kept with the position, for when the broker stops listing it.

A list holds the contracts that still trade. An expired one is gone at the next download, and a
position that then settles at a size of 1 books its profit a thousand times too large.
"""

from __future__ import annotations

import ast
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
from types import CodeType
from typing import Any
from zoneinfo import ZoneInfo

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


def _traded(column: str) -> list[tuple[Any, ...]]:
    from database.sandbox_db import SandboxTrades, db_session

    def read() -> list[tuple[Any, ...]]:
        rows = db_session.query(getattr(SandboxTrades, column)).filter_by(user_id=USER)
        return [tuple(row) for row in rows]

    values: list[tuple[Any, ...]] = run_in_thread(read)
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


def test_the_start_of_the_app_gives_sizes_with_analyzer_mode_off(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from database import agent_db, settings_db

    monkeypatch.setattr(agent_db, "any_paper_bot", lambda: False)
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: False)
    ledger.trade("BUY", 20, 100, **WHERE)
    _change(contract_value=None)
    start = _sandbox_start()
    run_in_thread(lambda: exec(start, {"logger": logging.getLogger("app")}))  # noqa: S102  # app.py's own lines
    assert _read("contract_value") == (SIZE,)


def _sandbox_start() -> CodeType:
    """The block of app.py that starts the sandbox, as it is written there."""
    source = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    [block] = [
        node
        for node in ast.walk(source)
        if isinstance(node, ast.Try)
        and any(
            isinstance(line, ast.ImportFrom) and line.names[0].name == "any_paper_bot"
            for line in node.body
        )
    ]
    return compile(ast.Module([block], []), "app.py", "exec")


def test_a_price_does_not_mark_a_position_whose_size_is_not_known(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox.contract_size import SIZE_UNKNOWN_MESSAGE
    from sandbox.position_manager import PositionManager

    symbol = PERPETUAL["symbol"]
    ledger.trade("BUY", 20, 100, **{**WHERE, "symbol": symbol})
    _change(contract_value=None)
    remove_symbols([PERPETUAL])
    price = {(symbol, "CRYPTO"): quote(200)}
    monkeypatch.setattr(PositionManager, "_fetch_quotes_batch", lambda *_: price)
    monkeypatch.setattr(PositionManager, "_fetch_quotes_from_websocket", lambda *_: price)

    row = _book()
    assert (row["pnl"], row["ltp"], row["message"]) == (0, 100, SIZE_UNKNOWN_MESSAGE)
    run_in_thread(lambda: PositionManager(USER).get_position_for_symbol(symbol, "CRYPTO", "NRML"))
    assert _read("pnl", "pnl_percent", "ltp") == (0, 0, 100)


def test_closing_by_hand_says_why_a_size_that_is_not_known_keeps_it_open(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sandbox.contract_size import SIZE_UNKNOWN_MESSAGE
    from sandbox.position_manager import PositionManager
    from services import order_router_service, place_smart_order_service, sandbox_service

    at_once = order_router_service.OrderMode.AUTO
    monkeypatch.setattr(order_router_service, "order_mode_for_api_key", lambda _key: at_once)
    monkeypatch.setattr(place_smart_order_service, "get_analyze_mode", lambda: True)
    monkeypatch.setattr(
        place_smart_order_service, "get_auth_token_broker", lambda _key: ("token", "deltaexchange")
    )
    monkeypatch.setattr(place_smart_order_service.bus, "publish", lambda _event: None)
    monkeypatch.setattr(sandbox_service, "get_user_id_from_apikey", lambda _key: USER)
    ledger.trade("BUY", 20, 100, **WHERE)
    _change(contract_value=None)
    remove_symbols([CONTRACT])
    before = ledger.position(EXPIRED)

    exit_order = {
        **WHERE,
        "strategy": "UI Exit Position",
        "action": "BUY",
        "product_type": "NRML",
        "pricetype": "MARKET",
        "quantity": "0",
        "position_size": "0",
    }
    by_page = run_in_thread(
        lambda: place_smart_order_service.place_smart_order(order_data=exit_order, api_key="key")
    )
    by_api = run_in_thread(lambda: PositionManager(USER).close_position(EXPIRED, "CRYPTO", "NRML"))
    for ok, response, status in (by_page, by_api):
        assert (ok, response["message"], status) == (False, SIZE_UNKNOWN_MESSAGE, 400)
    assert "A sandbox reset closes it and frees the margin" in SIZE_UNKNOWN_MESSAGE
    assert ledger.position(EXPIRED) == before

    ok, response, _ = run_in_thread(
        lambda: PositionManager(USER).close_position("NOSUCHUSDFUT", "CRYPTO", "NRML")
    )
    assert not ok
    assert response["message"] != SIZE_UNKNOWN_MESSAGE


# ---------------------------------------------------------------------------
# The cost report
# ---------------------------------------------------------------------------


def _report() -> dict[str, Any]:
    from sandbox.charge_manager import cost_report

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    report: dict[str, Any] = run_in_thread(lambda: cost_report(USER, today, today))
    return report


def test_the_turnover_counts_the_contract_size_and_keeps_it(ledger: Ledger) -> None:
    from sandbox.contract_size import keep_contract_sizes

    ledger.trade("BUY", 20, 500, **WHERE)
    ledger.trade("BUY", 10, 100, product="CNC")
    _download()

    report = _report()
    assert {row["symbol"]: row["turnover"] for row in report["trades"]} == {
        EXPIRED: 10.0,
        "RELIANCE": 1000.0,
    }
    assert sorted(row["turnover"] for row in report["by_segment"]) == [10.0, 1000.0]
    assert [row["turnover"] for row in report["by_day"]] == [1010.0]
    assert (report["totals"]["turnover"], report["trades_without_turnover"]) == (1010.0, 0)

    _forget_traded_sizes()
    report = _report()
    assert {row["symbol"]: row["turnover"] for row in report["trades"]} == {
        EXPIRED: None,
        "RELIANCE": 1000.0,
    }
    assert (report["totals"]["turnover"], report["trades_without_turnover"]) == (1000.0, 1)

    seed_symbols([CONTRACT])
    run_in_thread(keep_contract_sizes)
    assert (_report()["totals"]["turnover"], _report()["trades_without_turnover"]) == (1010.0, 0)


def _forget_traded_sizes() -> None:
    """Make every trade one from before sizes were kept."""
    from database.sandbox_db import SandboxTrades, db_session

    def forget() -> None:
        SandboxTrades.query.filter_by(user_id=USER).update({"contract_value": None})
        db_session.commit()

    run_in_thread(forget)


def test_an_indian_position_has_no_size_and_books_as_before(ledger: Ledger) -> None:
    from sandbox.contract_size import keep_contract_sizes

    ledger.trade("BUY", 10, 100, product="CNC")
    run_in_thread(keep_contract_sizes)
    assert _read("contract_value") == (None,)
    assert _traded("contract_value") == [(None,)]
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

    from database.sandbox_db import Base, add_contract_value_columns

    database = tmp_path / "sandbox.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}")
    Base.metadata.create_all(engine)
    tables = ("sandbox_positions", "sandbox_trades")

    def rows() -> list[list[tuple[Any, ...]]]:
        with closing(sqlite3.connect(database)) as conn:
            return [conn.execute(f"SELECT * FROM {table}").fetchall() for table in tables]

    with closing(sqlite3.connect(database)) as conn:
        for table in tables:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN contract_value")
        conn.execute(
            "INSERT INTO sandbox_positions (user_id, symbol, exchange, product, quantity, "
            "average_price, created_at, updated_at) VALUES "
            "('one', 'SBIN', 'NSE', 'CNC', 5, 812.35, '2026-01-02', '2026-01-03')"
        )
        conn.execute(
            "INSERT INTO sandbox_trades (tradeid, orderid, user_id, symbol, exchange, action, "
            "quantity, price, product, trade_timestamp) VALUES "
            "('T', 'O', 'one', 'SBIN', 'NSE', 'BUY', 5, 812.35, 'CNC', '2026-01-02')"
        )
        conn.commit()
    before = rows()

    assert _upgrade(database, "--status").count("Would add") == len(tables)
    for _ in range(2):
        _upgrade(database)
        assert rows() == [[(*row, None) for row in table] for table in before]
    assert "Nothing to do" in _upgrade(database, "--status")
    assert add_contract_value_columns(engine) == []
    engine.dispose()
