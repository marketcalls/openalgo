"""Freeze quantity symbol resolution and BFO index defaults.

Covers two gaps in ``database/qty_freeze_db.py``:

1. ``get_freeze_qty_for_option`` used a leading-letters regex (``^[A-Z&-]+``)
   that failed on digit-starting symbols (``360ONE``) and let shorter prefixes
   (``SILVER``, ``SENSEX``, ``NIFTY``, ``GOLD``, ``CRUDEOIL``) shadow longer
   underlyings (``SILVER100``, ``SENSEX50``, ``NIFTYNXT50``, ``GOLDM``).
2. Fresh installs seeded NFO from ``data/qtyfreeze.csv`` only, leaving official
   BFO index freeze limits (``SENSEX`` 1,000 and ``BANKEX`` 900) unseeded on
   both new and upgraded installs.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import scoped_session, sessionmaker

import database.qty_freeze_db as qf
from database.engine_factory import create_db_engine
from upgrade import migrate_qty_freeze_bfo_2026 as migration

ROOT = Path(__file__).resolve().parents[1]

EXISTING_ROWS = {
    ("NFO", "NIFTY"): 1800,
    ("NFO", "BANKNIFTY"): 900,
    ("NFO", "360ONE"): 20000,
    ("NFO", "RELIANCE"): 15000,
    ("MCX", "CRUDEOIL"): 10000,
}


def _scratch_engine(tmp_path: Path, rows: dict[tuple[str, str], int]):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    qf.Base.metadata.create_all(engine, tables=[qf.QtyFreeze.__table__])
    with engine.begin() as conn:
        for (exchange, symbol), qty in rows.items():
            conn.execute(
                text("INSERT INTO qty_freeze (exchange, symbol, freeze_qty) VALUES (:e, :s, :q)"),
                {"e": exchange, "s": symbol, "q": qty},
            )
    return engine


def _read_rows(engine) -> dict[tuple[str, str], int]:
    with engine.connect() as conn:
        result = conn.execute(text("SELECT exchange, symbol, freeze_qty FROM qty_freeze"))
        return {(exchange, symbol): qty for exchange, symbol, qty in result}


@pytest.fixture
def isolated_qty_freeze_db(tmp_path, monkeypatch):
    """Bind ``database.qty_freeze_db`` to a scratch SQLite database."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(qf, "engine", engine)
    monkeypatch.setattr(qf, "db_session", session)
    monkeypatch.setattr(qf, "_freeze_qty_cache", {})
    monkeypatch.setattr(qf, "_cache_loaded", False)
    previous_query = qf.Base.__dict__["query"]
    qf.Base.query = session.query_property()
    try:
        yield engine, session
    finally:
        session.remove()
        qf.Base.query = previous_query
        engine.dispose()


class TestOptionFreezeLookup:
    @pytest.fixture(autouse=True)
    def _cache(self, monkeypatch):
        monkeypatch.setattr(qf, "_cache_loaded", True)
        monkeypatch.setattr(
            qf,
            "_freeze_qty_cache",
            {
                "NFO:NIFTY": 1800,
                "NFO:NIFTYNXT50": 600,
                "NFO:NIFTYFPI": 8500,
                "NFO:BANKNIFTY": 900,
                "NFO:360ONE": 20000,
                "NFO:M&M": 6000,
                "NFO:BAJAJ-AUTO": 3000,
                "NFO:LT": 7000,
                "NFO:LTF": 90000,
                "NFO:LTIM": 4500,
                "NFO:VEDL": 46000,
                "BFO:SENSEX": 1000,
                "BFO:SENSEX50": 1500,
                "BFO:BANKEX": 900,
                "MCX:SILVER": 30,
                "MCX:SILVER100": 100,
                "MCX:SILVERM": 60,
                "MCX:SILVERMIC": 150,
                "MCX:CRUDEOIL": 10000,
                "MCX:CRUDEOILM": 20000,
                "MCX:GOLD": 50,
                "MCX:GOLDM": 100,
                "MCX:GOLDPETAL": 500,
                "CDS:USDINR": 10000,
            },
        )

    @pytest.mark.parametrize(
        "symbol,exchange,expected",
        [
            # Digit-starting underlyings (row 6 of data/qtyfreeze.csv).
            ("360ONE29SEP26FUT", "NFO", 20000),
            ("360ONE27OCT261040CE", "NFO", 20000),
            ("360ONE", "NFO", 20000),
            ("360one29sep26fut", "nfo", 20000),
            # Prefix-colliding MCX commodities (configured explicitly).
            ("SILVER30NOV26FUT", "MCX", 30),
            ("SILVER10030NOV26FUT", "MCX", 100),
            ("SILVER10026NOVFUT", "MCX", 100),
            ("SILVER10025NOV26100000CE", "MCX", 100),
            ("SILVERM04SEP30FUT", "MCX", 60),
            ("SILVERM23APR27173000PE", "MCX", 60),
            ("SILVERMIC04SEP30FUT", "MCX", 150),
            ("CRUDEOIL20MAY24FUT", "MCX", 10000),
            ("CRUDEOILM20MAY24FUT", "MCX", 20000),
            ("CRUDEOILM16DEC267700PE", "MCX", 20000),
            ("GOLD05JAN27FUT", "MCX", 50),
            ("GOLDM05JAN27FUT", "MCX", 100),
            ("GOLDPETAL05JAN27FUT", "MCX", 500),
            # NFO and BFO indices and prefix-colliding stocks.
            ("NIFTY24DEC2424000CE", "NFO", 1800),
            ("NIFTY24DEC24000CE", "NFO", 1800),
            ("NIFTYNXT5030SEP26FUT", "NFO", 600),
            ("NIFTYFPI24NOV2618000CE", "NFO", 8500),
            ("BANKNIFTY30SEP2652000PE", "NFO", 900),
            ("SENSEX25DEC2680000CE", "BFO", 1000),
            ("SENSEX5028JAN27FUT", "BFO", 1500),
            ("BANKEX25DEC2655000PE", "BFO", 900),
            # Punctuation, short-prefix stocks, and decimal strikes.
            ("M&M27OCT262800CE", "NFO", 6000),
            ("BAJAJ-AUTO27OCT2610000CE", "NFO", 3000),
            ("LT27OCT263500CE", "NFO", 7000),
            ("LTF27OCT26150CE", "NFO", 90000),
            ("LTIM27OCT266000PE", "NFO", 4500),
            ("VEDL25APR24292.5CE", "NFO", 46000),
            ("USDINR28NOV2483.50CE", "CDS", 10000),
            # Non-standard weekly formats fall back to longest digit-bounded prefix.
            ("SENSEX26O2280000CE", "BFO", 1000),
            ("NIFTY2641524000CE", "NFO", 1800),
            ("SILVER1002641590000CE", "MCX", 100),
        ],
    )
    def test_resolves_underlying_unambiguously(self, symbol, exchange, expected):
        assert qf.get_freeze_qty_for_option(symbol, exchange) == expected

    @pytest.mark.parametrize(
        "symbol,exchange",
        [
            ("SENSEX25DEC2680000CE", "NFO"),
            ("NIFTY24DEC2424000CE", "BFO"),
            ("UNKNOWN29SEP26FUT", "NFO"),
            ("RELIANCE", "NSE"),
            ("", "NFO"),
            ("NIFTY24DEC24FUT", ""),
        ],
    )
    def test_unconfigured_and_cross_exchange_return_zero(self, symbol, exchange):
        assert qf.get_freeze_qty_for_option(symbol, exchange) == 0

    @pytest.mark.parametrize(
        "symbol,exchange",
        [
            ("SILVER10030NOV26FUT", "MCX"),
            ("SILVER100", "MCX"),
            ("SILVERM04SEP30FUT", "MCX"),
            ("SILVERMIC04SEP30FUT", "MCX"),
            ("CRUDEOILM20MAY24FUT", "MCX"),
            ("GOLDM05JAN27FUT", "MCX"),
            ("GOLDPETAL05JAN27FUT", "MCX"),
            ("SENSEX5028JAN27FUT", "BFO"),
            ("SENSEX50", "BFO"),
            ("NIFTYNXT5030SEP26FUT", "NFO"),
            ("NIFTYFPI24NOV2618000CE", "NFO"),
            ("360ONE29SEP26FUT", "NFO"),
        ],
    )
    def test_unconfigured_longer_sibling_never_borrows_shorter_prefix(
        self, monkeypatch, symbol, exchange
    ):
        """A shorter cached prefix must not shadow an unconfigured longer underlying."""
        monkeypatch.setattr(
            qf,
            "_freeze_qty_cache",
            {
                "NFO:NIFTY": 1800,
                "BFO:SENSEX": 1000,
                "MCX:SILVER": 30,
                "MCX:CRUDEOIL": 10000,
                "MCX:GOLD": 50,
            },
        )
        assert qf.get_freeze_qty_for_option(symbol, exchange) == 0


class TestFreshInstallSeeding:
    def test_empty_table_seeds_nfo_csv_and_bfo_defaults_without_mcx(self, isolated_qty_freeze_db):
        qf.ensure_qty_freeze_tables_exists()

        assert qf.get_freeze_qty("SENSEX", "BFO") == 1000
        assert qf.get_freeze_qty("BANKEX", "BFO") == 900
        assert qf.get_freeze_qty_for_option("SENSEX25DEC2680000CE", "BFO") == 1000
        assert qf.get_freeze_qty_for_option("BANKEX25DEC2655000PE", "BFO") == 900
        # Unconfigured BFO index returns 0 rather than borrowing SENSEX.
        assert qf.get_freeze_qty_for_option("SENSEX5028JAN27FUT", "BFO") == 0
        # NFO CSV is still loaded alongside BFO defaults, including 360ONE.
        assert qf.get_freeze_qty("NIFTY", "NFO") == 1800
        assert qf.get_freeze_qty_for_option("360ONE29SEP26FUT", "NFO") == 20000
        # MCX limits are never fabricated.
        assert qf.get_all_freeze_qty("MCX") == {}

    def test_restart_preserves_admin_edits_and_deletions(self, isolated_qty_freeze_db):
        engine, session = isolated_qty_freeze_db
        qf.ensure_qty_freeze_tables_exists()

        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE qty_freeze SET freeze_qty = 600 "
                    "WHERE exchange = 'BFO' AND symbol = 'SENSEX'"
                )
            )
            conn.execute(
                text("DELETE FROM qty_freeze WHERE exchange = 'BFO' AND symbol = 'BANKEX'")
            )
        session.remove()

        qf.ensure_qty_freeze_tables_exists()

        assert qf.get_freeze_qty("SENSEX", "BFO") == 600
        assert qf.get_freeze_qty("BANKEX", "BFO") == 0


class TestBfoFreezeMigration:
    def test_populated_db_receives_bfo_defaults_without_touching_existing_rows(self, tmp_path):
        engine = _scratch_engine(tmp_path, EXISTING_ROWS)
        try:
            assert migration.apply(engine)
            after = _read_rows(engine)
        finally:
            engine.dispose()

        assert after[("BFO", "SENSEX")] == 1000
        assert after[("BFO", "BANKEX")] == 900
        assert len(after) == len(EXISTING_ROWS) + 2
        for key, qty in EXISTING_ROWS.items():
            assert after[key] == qty
        assert [sym for exch, sym in after if exch == "MCX"] == ["CRUDEOIL"]

    def test_admin_customized_bfo_row_is_never_overwritten(self, tmp_path):
        rows = {**EXISTING_ROWS, ("BFO", "SENSEX"): 600}
        engine = _scratch_engine(tmp_path, rows)
        try:
            steps = {sym: action for sym, _v, _d, action in migration.plan(engine) or []}
            assert steps == {"SENSEX": "custom", "BANKEX": "insert"}
            assert migration.apply(engine)
            after = _read_rows(engine)
        finally:
            engine.dispose()

        assert after[("BFO", "SENSEX")] == 600
        assert after[("BFO", "BANKEX")] == 900

    def test_rerunning_migration_is_idempotent(self, tmp_path):
        engine = _scratch_engine(tmp_path, EXISTING_ROWS)
        try:
            assert migration.apply(engine)
            first = _read_rows(engine)
            steps = migration.plan(engine)
            assert steps is not None
            assert all(action == "current" for *_rest, action in steps)
            assert migration.apply(engine)
            assert _read_rows(engine) == first
        finally:
            engine.dispose()

    def test_status_is_read_only_before_and_after_apply(self, tmp_path, capsys):
        engine = _scratch_engine(tmp_path, EXISTING_ROWS)
        try:
            assert migration.status(engine)
            assert _read_rows(engine) == EXISTING_ROWS
            assert "Would add 2 row(s)." in capsys.readouterr().out

            assert migration.apply(engine)
            capsys.readouterr()

            assert migration.status(engine)
            assert "Nothing to change." in capsys.readouterr().out
        finally:
            engine.dispose()

    @pytest.mark.parametrize("make_table", [True, False])
    def test_empty_or_missing_table_is_left_for_startup_seed(self, tmp_path, make_table):
        """Inserting BFO rows into an empty table would stop startup from seeding NFO CSV."""
        engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
        try:
            if make_table:
                qf.Base.metadata.create_all(engine, tables=[qf.QtyFreeze.__table__])
            assert migration.plan(engine) is None
            assert migration.apply(engine)
            if make_table:
                assert _read_rows(engine) == {}
        finally:
            engine.dispose()

    def test_migration_is_registered_once_in_migrate_all(self):
        with patch.object(sys, "platform", "test"):
            from upgrade import migrate_all

        registered = [script for script, _desc in migrate_all.MIGRATIONS]
        assert registered.count("migrate_qty_freeze_bfo_2026.py") == 1

    def test_admin_insert_between_plan_and_apply_is_preserved(self, tmp_path, monkeypatch):
        """A concurrent admin insert after plan() must not be overwritten or fail."""
        engine = _scratch_engine(tmp_path, EXISTING_ROWS)
        real_plan = migration.plan

        def insert_during_plan(eng):
            steps = real_plan(eng)
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO qty_freeze (exchange, symbol, freeze_qty) "
                        "VALUES ('BFO', 'SENSEX', 777)"
                    )
                )
            return steps

        monkeypatch.setattr(migration, "plan", insert_during_plan)
        try:
            assert migration.apply(engine)
            after = _read_rows(engine)
        finally:
            engine.dispose()

        assert after[("BFO", "SENSEX")] == 777
        assert after[("BFO", "BANKEX")] == 900

    def test_cli_runs_for_status_and_apply(self, tmp_path):
        db_file = tmp_path / "openalgo.db"
        engine = _scratch_engine(tmp_path, EXISTING_ROWS)
        engine.dispose()

        env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_file.as_posix()}"}
        script = str(Path("upgrade") / "migrate_qty_freeze_bfo_2026.py")

        status_proc = subprocess.run(
            [sys.executable, script, "--status"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        assert status_proc.returncode == 0, status_proc.stderr
        assert "Would add 2 row(s)." in status_proc.stdout

        apply_proc = subprocess.run(
            [sys.executable, script],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        assert apply_proc.returncode == 0, apply_proc.stderr
        assert "Added 2 row(s)." in apply_proc.stdout

        verify_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
        try:
            rows = _read_rows(verify_engine)
        finally:
            verify_engine.dispose()
        assert rows[("BFO", "SENSEX")] == 1000
        assert rows[("BFO", "BANKEX")] == 900

    def test_cli_status_does_not_create_missing_sqlite_file(self, tmp_path):
        missing_db = tmp_path / "does_not_exist.db"
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{missing_db.as_posix()}"}
        script = str(Path("upgrade") / "migrate_qty_freeze_bfo_2026.py")

        proc = subprocess.run(
            [sys.executable, script, "--status"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert not missing_db.exists()
