"""The NFO and BFO close reaches 15:45 on new and existing installs.

From 7 December 2026 (SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026,
NSE circular NSE/FAOP/77356, BSE notice 20261125-25) equity derivatives trade
to 15:45. OpenAlgo seeded 15:30 until August 2026 and 15:40 until this change,
and the seed loads only into an empty table, so an existing install keeps the
old close unless a migration moves it. A close an admin set to anything else
is theirs and stays.
"""

import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy.orm import scoped_session, sessionmaker

import database.market_calendar_db as mc
from database.engine_factory import create_db_engine

ROOT = Path(__file__).resolve().parents[1]
MONDAY = date(2026, 12, 7)

H0915 = 9 * 3_600_000 + 15 * 60_000
H1530 = 15 * 3_600_000 + 30 * 60_000
H1535 = 15 * 3_600_000 + 35 * 60_000
H1540 = 15 * 3_600_000 + 40 * 60_000
H1545 = 15 * 3_600_000 + 45 * 60_000


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    """The calendar on its own tables, seeded by its own functions."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    # Swapped by hand: monkeypatch reads the old value with getattr, and a
    # query property read on the declarative base itself raises.
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_market_timings()
        yield mc
    finally:
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


def _store(calendar, exchange, end_offset, end_time):
    row = calendar.MarketTiming.query.filter_by(exchange_code=exchange).one()
    row.end_offset = end_offset
    row.end_time = end_time
    calendar.db_session.commit()
    calendar.clear_market_calendar_cache()


def _closes(calendar):
    calendar.db_session.remove()
    return {
        row.exchange_code: (row.end_time, row.end_offset)
        for row in calendar.MarketTiming.query.filter(
            calendar.MarketTiming.exchange_code.in_(("NSE", "BSE", "NFO", "BFO"))
        )
    }


def test_derivatives_close_at_1545_and_cash_at_1530_by_default():
    assert mc.FO_CLOSE == H1545
    for exchange in ("NFO", "BFO"):
        assert mc.DEFAULT_MARKET_TIMINGS[exchange] == {"start_offset": H0915, "end_offset": H1545}
    for exchange in ("NSE", "BSE"):
        assert mc.DEFAULT_MARKET_TIMINGS[exchange] == {"start_offset": H0915, "end_offset": H1530}


def test_the_closes_seeded_before_are_the_ones_the_migration_moves():
    assert set(mc.SHIPPED_FO_CLOSES) == {H1530, H1540}


def test_a_new_install_is_seeded_with_1545(calendar):
    assert _closes(calendar) == {
        "NSE": ("15:30", H1530),
        "BSE": ("15:30", H1530),
        "NFO": ("15:45", H1545),
        "BFO": ("15:45", H1545),
    }
    assert calendar.plan_fo_close_dec_2026() == [("NFO", "current"), ("BFO", "current")]


def test_an_untouched_1540_moves_to_1545(calendar):
    _store(calendar, "NFO", H1540, "15:40")
    _store(calendar, "BFO", H1540, "15:40")
    window = calendar.get_effective_session_window(MONDAY, "NFO")
    assert window["end_ms"] - window["start_ms"] == H1540 - H0915

    assert calendar.migrate_fo_close_dec_2026() == [("NFO", "update"), ("BFO", "update")]

    closes = _closes(calendar)
    assert closes["NFO"] == closes["BFO"] == ("15:45", H1545)
    # The cached window read above is dropped, so the next read has the new close.
    window = calendar.get_effective_session_window(MONDAY, "NFO")
    assert window["end_ms"] - window["start_ms"] == H1545 - H0915


def test_an_untouched_1530_from_before_august_moves_to_1545(calendar):
    _store(calendar, "BFO", H1530, "15:30")

    calendar.migrate_fo_close_dec_2026()

    assert _closes(calendar)["BFO"] == ("15:45", H1545)


def test_a_close_an_admin_set_is_left_alone(calendar):
    _store(calendar, "NFO", H1535, "15:35")
    _store(calendar, "BFO", H1540, "15:40")

    assert calendar.migrate_fo_close_dec_2026() == [("NFO", "custom"), ("BFO", "update")]

    closes = _closes(calendar)
    assert closes["NFO"] == ("15:35", H1535)
    assert closes["BFO"] == ("15:45", H1545)


def test_running_it_twice_changes_nothing_more(calendar):
    _store(calendar, "NFO", H1540, "15:40")
    _store(calendar, "BFO", H1535, "15:35")
    calendar.migrate_fo_close_dec_2026()
    first = _closes(calendar)

    assert calendar.migrate_fo_close_dec_2026() == [("NFO", "current"), ("BFO", "custom")]
    assert _closes(calendar) == first
    assert first["NFO"] == ("15:45", H1545)
    assert first["BFO"] == ("15:35", H1535)


def test_the_cash_close_is_not_touched(calendar):
    _store(calendar, "NFO", H1540, "15:40")

    calendar.migrate_fo_close_dec_2026()

    closes = _closes(calendar)
    assert closes["NSE"] == closes["BSE"] == ("15:30", H1530)


def test_an_empty_table_is_left_to_the_seed(calendar):
    calendar.MarketTiming.query.delete()
    calendar.db_session.commit()

    assert calendar.plan_fo_close_dec_2026() is None
    assert calendar.migrate_fo_close_dec_2026() is None
    assert calendar.MarketTiming.query.count() == 0


def test_an_admin_edit_landing_during_the_migration_wins(calendar, monkeypatch):
    """The update is guarded on the old close, not only the plan read before it."""
    _store(calendar, "NFO", H1540, "15:40")
    # update_market_timing also writes the module's defaults for the session.
    monkeypatch.setattr(calendar, "DEFAULT_MARKET_TIMINGS", dict(calendar.DEFAULT_MARKET_TIMINGS))
    plan = calendar.plan_fo_close_dec_2026

    def admin_edits_after_the_plan():
        steps = plan()
        calendar.update_market_timing("NFO", "09:15", "15:35")
        return steps

    monkeypatch.setattr(calendar, "plan_fo_close_dec_2026", admin_edits_after_the_plan)
    calendar.migrate_fo_close_dec_2026()

    assert _closes(calendar)["NFO"] == ("15:35", H1535)


def test_the_app_applies_it_at_startup(calendar, monkeypatch):
    """Restarting is enough; migrate_all is not required."""
    _store(calendar, "NFO", H1540, "15:40")
    monkeypatch.setattr(calendar, "init_db", lambda: None)

    calendar.ensure_market_calendar_tables_exists()

    assert _closes(calendar)["NFO"] == ("15:45", H1545)


def test_the_migration_is_registered_and_the_old_step_is_gone():
    # On Windows migrate_all rewraps stdout at import, which closes pytest's capture.
    with patch.object(sys, "platform", "test"):
        from upgrade import migrate_all

    names = [script for script, _description in migrate_all.MIGRATIONS]
    assert names.count("migrate_fo_close_dec_2026.py") == 1
    # The 15:30 to 15:40 step would run first on every upgrade; its guard
    # value is covered by the new script instead.
    sandbox_script = (ROOT / "upgrade" / "migrate_gtt_sandbox.py").read_text(encoding="utf-8")
    assert "market_timings" not in sandbox_script


def _script(db_file, *args):
    """Run the real script from the project root, as migrate_all.py runs it."""
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_file.as_posix()}"}
    return subprocess.run(
        [sys.executable, str(Path("upgrade") / "migrate_fo_close_dec_2026.py"), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_the_upgrade_script_reports_then_applies(calendar, tmp_path):
    _store(calendar, "NFO", H1540, "15:40")
    _store(calendar, "BFO", H1535, "15:35")
    db_file = tmp_path / "calendar.db"
    before = _closes(calendar)

    status = _script(db_file, "--status")
    assert status.returncode == 0, status.stdout + status.stderr
    assert "NFO  15:40 -> 15:45" in status.stdout
    assert "BFO  15:35, set by an admin, left alone" in status.stdout
    assert "Would change 1 exchange(s)." in status.stdout
    assert _closes(calendar) == before

    applied = _script(db_file)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert "[OK] Moved 1 exchange(s)." in applied.stdout
    closes = _closes(calendar)
    assert closes["NFO"] == ("15:45", H1545)
    assert closes["BFO"] == ("15:35", H1535)

    again = _script(db_file)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "[OK] Nothing to change." in again.stdout


def test_the_upgrade_script_creates_no_database(tmp_path):
    missing = tmp_path / "absent.db"
    result = _script(missing)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not missing.exists()
