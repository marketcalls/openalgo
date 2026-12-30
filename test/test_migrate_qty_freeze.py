"""Revised NSE freeze limits reach new and existing installs.

The startup hook seeds qty_freeze from data/qtyfreeze.csv only when the table is
empty, so a new CSV reaches a new install and nothing else. Without the migration an
install would keep sending BANKNIFTY orders of up to 900 when the exchange takes 600.
"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.orm import scoped_session, sessionmaker

import database.qty_freeze_db as qf
from database.engine_factory import create_db_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "upgrade"))

import migrate_qty_freeze as migration  # noqa: E402

#: Rows the migration must never touch: an admin's own limit, one of another exchange
#: and one of a stock that has left F&O.
OTHERS = {
    ("NFO", "RELIANCE"): 25000,
    ("BFO", "NIFTY"): 3510,
    ("MCX", "CRUDEOIL"): 10000,
    ("NFO", "IRCTC"): 35000,
}

#: An install that applied the 5 October revision, or was seeded from its CSV.
OCTOBER = {
    ("NFO", "NIFTY"): 3510,
    ("NFO", "BANKNIFTY"): 1440,
    ("NFO", "FINNIFTY"): 3240,
    ("NFO", "MIDCPNIFTY"): 5760,
    ("NFO", "NIFTYNXT50"): 1125,
    ("NFO", "NIFTYFPI"): 53900,
    **OTHERS,
}

#: An install that applied the 2 November revision, or was seeded from its CSV.
NOVEMBER = {
    ("NFO", "NIFTY"): 1800,
    ("NFO", "BANKNIFTY"): 900,
    ("NFO", "FINNIFTY"): 1800,
    ("NFO", "MIDCPNIFTY"): 2800,
    ("NFO", "NIFTYNXT50"): 600,
    ("NFO", "NIFTYFPI"): 8500,
    ("NFO", "SBIN"): 30000,
    ("NFO", "TCS"): 7000,
    ("NFO", "ADANIENT"): 9270,
    **OTHERS,
}

#: An install still on the seed OpenAlgo shipped before October, which never
#: carried a NIFTYFPI row.
BEFORE_OCTOBER = {
    ("NFO", "NIFTY"): 1800,
    ("NFO", "BANKNIFTY"): 600,
    ("NFO", "FINNIFTY"): 1200,
    ("NFO", "MIDCPNIFTY"): 2800,
    ("NFO", "NIFTYNXT50"): 600,
    **OTHERS,
}

#: NSE/FAOP/77683, as published.
CIRCULAR = {
    "NIFTY": 1800,
    "BANKNIFTY": 600,
    "FINNIFTY": 1200,
    "MIDCPNIFTY": 2800,
    "NIFTYNXT50": 600,
    "NIFTYFPI": 8500,
}

LIMITS = migration.seeded_limits()

#: Underlyings OpenAlgo has a limit for since its first seed.
ADDED = set(LIMITS) - set(migration.FIRST_LIMITS)


def _engine(tmp_path, rows):
    """A scratch database with the qty_freeze table holding ``rows``."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    qf.Base.metadata.create_all(engine, tables=[qf.QtyFreeze.__table__])
    with engine.begin() as connection:
        for (exchange, symbol), qty in rows.items():
            connection.execute(
                text("INSERT INTO qty_freeze (exchange, symbol, freeze_qty) VALUES (:e, :s, :q)"),
                {"e": exchange, "s": symbol, "q": qty},
            )
    return engine


def _rows(engine):
    with engine.connect() as connection:
        result = connection.execute(text("SELECT exchange, symbol, freeze_qty FROM qty_freeze"))
        return {(exchange, symbol): qty for exchange, symbol, qty in result}


def _delete(engine, symbol):
    """What Delete on the Freeze Quantities page does."""
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM qty_freeze WHERE symbol = :s"), {"s": symbol})


def _migrated(tmp_path, rows):
    engine = _engine(tmp_path, rows)
    try:
        assert migration.apply(engine)
        return _rows(engine)
    finally:
        engine.dispose()


def test_the_seed_holds_the_circular_and_a_limit_for_every_underlying():
    assert {symbol: LIMITS[symbol] for symbol in CIRCULAR} == CIRCULAR
    assert len(LIMITS) == 230
    assert all(limit > 0 for limit in LIMITS.values())
    assert {"ADANIPOWER", "SWIGGY", "GROWW", "GVT&D"} <= ADDED


@pytest.mark.parametrize("before", [NOVEMBER, OCTOBER, BEFORE_OCTOBER])
def test_every_shipped_state_lands_on_the_circular(tmp_path, before):
    rows = _migrated(tmp_path, before)

    assert {symbol: rows[("NFO", symbol)] for symbol in CIRCULAR} == CIRCULAR
    assert {key: rows[key] for key in OTHERS} == OTHERS
    assert {symbol for _exchange, symbol in set(rows) - set(before)} == ADDED - {
        symbol for _exchange, symbol in before
    }


def test_a_stock_moves_either_way_and_one_that_stands_is_kept(tmp_path):
    rows = _migrated(tmp_path, NOVEMBER)

    assert rows[("NFO", "SBIN")] == 22500
    assert rows[("NFO", "TCS")] == 10000
    assert rows[("NFO", "ADANIENT")] == 9270


def test_an_install_seeded_in_november_ends_like_a_new_one(tmp_path):
    seeded = {("NFO", symbol): max(held) for symbol, held in migration.EARLIER.items()}
    rows = _migrated(tmp_path, seeded)

    assert {symbol: rows[("NFO", symbol)] for symbol in LIMITS} == LIMITS
    left_f_and_o = {symbol for _exchange, symbol in rows} - set(LIMITS)
    assert len(left_f_and_o) == 20
    assert "IRCTC" in left_f_and_o


def test_an_admin_value_is_left_alone(tmp_path, capsys):
    rows = dict(NOVEMBER)
    rows[("NFO", "BANKNIFTY")] = 750  # never published by NSE
    del rows[("NFO", "SBIN")]  # an admin deleted it
    engine = _engine(tmp_path, rows)
    try:
        steps = {symbol: action for symbol, _v, _n, action in migration.plan(engine)}
        assert steps["BANKNIFTY"] == steps["RELIANCE"] == "custom"
        assert steps["SBIN"] == "deleted"
        assert migration.apply(engine)
        after = _rows(engine)
    finally:
        engine.dispose()

    assert after[("NFO", "BANKNIFTY")] == 750
    assert ("NFO", "SBIN") not in after
    assert after[("NFO", "FINNIFTY")] == 1200
    out = capsys.readouterr().out
    assert "set by an admin, left alone (NSE limit is 600)" in out
    assert "deleted by an admin, left out (NSE limit is 22500)" in out


def test_a_new_stock_an_admin_deletes_stays_deleted(tmp_path):
    engine = _engine(tmp_path, NOVEMBER)
    try:
        assert migration.apply(engine)
        _delete(engine, "ADANIPOWER")
        assert migration.apply(engine)
        assert ("NFO", "ADANIPOWER") not in _rows(engine)
        steps = {symbol: action for symbol, _v, _n, action in migration.plan(engine)}
        assert steps["ADANIPOWER"] == "deleted"
    finally:
        engine.dispose()


def test_a_stock_added_after_the_last_upgrade_is_offered_once(tmp_path, monkeypatch):
    engine = _engine(tmp_path, NOVEMBER)
    try:
        assert migration.apply(engine)
        monkeypatch.setattr(migration, "seeded_limits", lambda: {**LIMITS, "MEESHO": 9000})
        assert migration.apply(engine)
        assert _rows(engine)[("NFO", "MEESHO")] == 9000
        _delete(engine, "MEESHO")
        assert migration.apply(engine)
        assert ("NFO", "MEESHO") not in _rows(engine)
    finally:
        engine.dispose()


@pytest.fixture
def new_install(tmp_path, monkeypatch):
    """The app's own engine and session on a database that does not exist yet."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    session = scoped_session(sessionmaker(bind=engine))
    monkeypatch.setattr(qf, "engine", engine)
    monkeypatch.setattr(qf, "db_session", session)
    monkeypatch.setattr(qf.QtyFreeze, "query", session.query_property())
    monkeypatch.setattr(qf, "_freeze_qty_cache", {})
    monkeypatch.setattr(qf, "_cache_loaded", False)
    yield engine
    session.remove()
    engine.dispose()


def test_a_new_install_remembers_what_it_was_seeded_with(new_install, monkeypatch):
    qf.ensure_qty_freeze_tables_exists()
    qf.db_session.remove()
    assert _rows(new_install) == {("NFO", symbol): limit for symbol, limit in LIMITS.items()}

    _delete(new_install, "ADANIPOWER")
    monkeypatch.setattr(migration, "seeded_limits", lambda: {**LIMITS, "IRCTC": 36000})
    assert migration.apply(new_install)
    rows = _rows(new_install)
    assert ("NFO", "ADANIPOWER") not in rows
    assert rows[("NFO", "IRCTC")] == 36000  # new to this install


def test_the_limits_are_known_when_the_record_cannot_be_written(new_install, monkeypatch):
    def refused(session, _exchange, _limits):
        session.add(qf.QtyFreezeShipped(exchange="NFO", symbol="NIFTY", freeze_qty=None))
        session.flush()

    monkeypatch.setattr(qf, "record_shipped", refused)
    qf.ensure_qty_freeze_tables_exists()

    assert qf.get_freeze_qty("BANKNIFTY", "NFO") == 600


def _set(engine, symbol, limit):
    """What Edit on the Freeze Quantities page does."""
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE qty_freeze SET freeze_qty = :q WHERE symbol = :s AND exchange = 'NFO'"),
            {"q": limit, "s": symbol},
        )


def test_a_limit_an_admin_sets_back_to_an_older_one_stays(tmp_path):
    engine = _engine(tmp_path, NOVEMBER)
    try:
        assert migration.apply(engine)
        _set(engine, "TCS", 7000)
        assert migration.apply(engine)
        assert _rows(engine)[("NFO", "TCS")] == 7000
    finally:
        engine.dispose()


def test_the_next_revision_needs_only_the_new_list(tmp_path, monkeypatch):
    engine = _engine(tmp_path, NOVEMBER)
    try:
        assert migration.apply(engine)
        _set(engine, "TCS", 9000)
        revised = {**LIMITS, "BANKNIFTY": 900, "SBIN": 21000, "TCS": 11000, "IRCTC": 36000}
        monkeypatch.setattr(migration, "seeded_limits", lambda: revised)
        assert migration.apply(engine)
        rows = _rows(engine)
    finally:
        engine.dispose()

    assert rows[("NFO", "BANKNIFTY")] == 900
    assert rows[("NFO", "SBIN")] == 21000
    assert rows[("NFO", "TCS")] == 9000
    assert rows[("NFO", "IRCTC")] == 36000  # back in F&O


def test_a_change_made_while_it_runs_is_not_overwritten(tmp_path, monkeypatch):
    engine = _engine(tmp_path, NOVEMBER)
    try:
        steps = migration.plan(engine)
        _set(engine, "TCS", 9000)
        monkeypatch.setattr(migration, "plan", lambda _engine: steps)
        assert migration.apply(engine)
        assert _rows(engine)[("NFO", "TCS")] == 9000
    finally:
        engine.dispose()


def test_the_first_shipped_limits_are_as_they_were():
    assert len(migration.FIRST_LIMITS) == 213
    assert sum(migration.FIRST_LIMITS.values()) == 13_275_520


def test_rerunning_changes_nothing(tmp_path):
    engine = _engine(tmp_path, OCTOBER)
    try:
        assert migration.apply(engine)
        first = _rows(engine)
        assert not {"update", "insert"} & {action for *_rest, action in migration.plan(engine)}
        assert migration.apply(engine)
        assert _rows(engine) == first
    finally:
        engine.dispose()


def test_status_changes_nothing(tmp_path, capsys):
    engine = _engine(tmp_path, OCTOBER)
    try:
        assert migration.status(engine)
        assert _rows(engine) == OCTOBER
        assert "qty_freeze_shipped" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()
    assert f"Would change {len(ADDED) + 5} row(s)." in capsys.readouterr().out


@pytest.mark.parametrize("make_table", [True, False])
def test_an_empty_or_missing_table_is_left_for_the_startup_seed(tmp_path, make_table):
    """A row inserted here would stop the CSV seed, which runs only when empty."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    try:
        if make_table:
            qf.Base.metadata.create_all(engine, tables=[qf.QtyFreeze.__table__])
        assert migration.plan(engine) is None
        assert migration.apply(engine)
        if make_table:
            assert _rows(engine) == {}
    finally:
        engine.dispose()


def _registered():
    # On Windows migrate_all rewraps stdout at import, which closes pytest's capture.
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    return [script for script, _description in migrate_all.MIGRATIONS]


def test_the_migration_is_registered():
    assert _registered().count("migrate_qty_freeze.py") == 1


def test_no_second_freeze_migration_stands_beside_it():
    """PINNED DEFECT. migrate_all runs every script on every upgrade, in order. An
    older script treats a limit NSE has moved back to as stale and would undo this
    revision each time, listed or run by hand."""
    assert [name for name in _registered() if "freeze" in name] == ["migrate_qty_freeze.py"]
    scripts = [path.name for path in (ROOT / "upgrade").glob("migrate_*freeze*.py")]
    assert scripts == ["migrate_qty_freeze.py"]


def test_niftyfpi_options_resolve_their_own_limit(monkeypatch):
    """NIFTYFPI starts with NIFTY, so it must be matched before NIFTY."""
    monkeypatch.setattr(qf, "_cache_loaded", True)
    monkeypatch.setattr(qf, "_freeze_qty_cache", {"NFO:NIFTY": 1800, "NFO:NIFTYFPI": 8500})
    assert qf.get_freeze_qty_for_option("NIFTYFPI24NOV2618000CE", "NFO") == 8500
    assert qf.get_freeze_qty_for_option("NIFTYFPI24NOV26FUT", "NFO") == 8500
    assert qf.get_freeze_qty_for_option("NIFTY24NOV2625000CE", "NFO") == 1800
