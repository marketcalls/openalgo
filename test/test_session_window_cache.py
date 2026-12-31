"""The market calendar's session window is read once per date and exchange, not once a leg.

Since the MCX and NCO expiry cut-off is the close of that day's session in the
market calendar, every MCX option symbol parsed reads the calendar: a special
session (cached already), a trading holiday and the exchange timings, three
queries for the first leg and two for each after it. GEX, the volatility
surface and the option chain parse one symbol a leg. The window is now cached
per (date, exchange) for a minute, and an admin's edit of the timings or
holidays clears it at once.
"""

import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlalchemy.orm import scoped_session, sessionmaker  # noqa: E402

import database.market_calendar_db as mc  # noqa: E402
import services.option_greeks_service as greeks_service  # noqa: E402
from database.engine_factory import create_db_engine  # noqa: E402
from utils.thread_safe_cache import LockedTTLCache  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
WEDNESDAY = date(2026, 12, 16)
THURSDAY = date(2026, 12, 17)
MUHURAT_SUNDAY = date(2026, 11, 8)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    """The window cache on a clock the test moves."""
    ticking = Clock()
    monkeypatch.setattr(mc, "_session_windows", LockedTTLCache(maxsize=1000, ttl=60, timer=ticking))
    return ticking


@pytest.fixture
def statements(tmp_path, monkeypatch, clock):
    """The calendar on its own tables, and the SQL statements it runs."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    monkeypatch.setattr(mc, "DEFAULT_MARKET_TIMINGS", dict(mc.DEFAULT_MARKET_TIMINGS))
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    run: list[str] = []
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_holidays_2026()
        mc.seed_market_timings()
        event.listen(engine, "before_cursor_execute", lambda *args: run.append(args[2]))
        yield run
    finally:
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


def _close(exchange: str, on: date) -> datetime:
    window = mc.get_effective_session_window(on, exchange)
    assert window is not None
    return datetime.fromtimestamp(window["end_ms"] / 1000, tz=IST)


def test_forty_mcx_legs_read_the_calendar_once(statements):
    """Main read it for every leg: 81 statements for 40 legs."""
    for strike in range(9000, 11000, 50):
        greeks_service.parse_option_symbol(f"CRUDEOIL16DEC26{strike}CE", "MCX")
    first_parse = len(statements)

    assert 0 < first_parse <= 3
    for strike in range(9000, 11000, 50):
        _, expiry, _, _ = greeks_service.parse_option_symbol(f"CRUDEOIL16DEC26{strike}PE", "MCX")
    assert len(statements) == first_parse
    assert (expiry.hour, expiry.minute) == (23, 55)


def test_each_date_and_exchange_is_read_on_its_own(statements):
    counts = []
    for exchange, on in (
        ("MCX", WEDNESDAY),
        ("MCX", WEDNESDAY),
        ("NFO", WEDNESDAY),
        ("MCX", THURSDAY),
    ):
        _close(exchange, on)
        counts.append(len(statements))

    assert counts[0] > 0
    assert counts[1] == counts[0]
    assert counts[0] < counts[2] < counts[3]


def test_an_admin_edit_of_the_close_is_read_at_once(statements):
    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:55"

    assert mc.update_market_timing("MCX", "09:00", "23:30")

    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:30"


def test_an_admin_holiday_is_read_at_once(statements):
    assert mc.get_effective_session_window(WEDNESDAY, "NFO") is not None

    holiday = mc.Holiday(
        holiday_date=WEDNESDAY,
        description="Exchange holiday added by an admin",
        holiday_type="TRADING_HOLIDAY",
        year=2026,
    )
    mc.db_session.add(holiday)
    mc.db_session.flush()
    mc.db_session.add(mc.HolidayExchange(holiday_id=holiday.id, exchange_code="NFO", is_open=False))
    mc.db_session.commit()
    mc.clear_market_calendar_cache()

    assert mc.get_effective_session_window(WEDNESDAY, "NFO") is None


def test_a_window_is_read_again_after_a_minute(statements, clock):
    _close("MCX", WEDNESDAY)
    once = len(statements)

    clock.now = 59.0
    _close("MCX", WEDNESDAY)
    assert len(statements) == once

    clock.now = 61.0
    _close("MCX", WEDNESDAY)
    assert len(statements) > once


def test_a_failed_read_is_not_kept(statements, monkeypatch):
    read = mc._session_window_from_db

    def fails(*args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(mc, "_session_window_from_db", fails)
    assert mc.get_effective_session_window(WEDNESDAY, "MCX") is None

    monkeypatch.setattr(mc, "_session_window_from_db", read)
    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:55"


def _fails_once(monkeypatch, reads: str) -> list[str]:
    """The next statement that reads this fails, as a locked or missing table does."""
    failed: list[str] = []

    def fail(conn, cursor, statement, parameters, *_):
        if not failed and reads in f"{statement} {parameters}":
            failed.append(statement)
            raise RuntimeError("database is locked")

    event.listen(mc.engine, "before_cursor_execute", fail)
    return failed


def test_a_failed_special_session_read_does_not_close_a_sunday_session(statements, monkeypatch):
    """The special session reader answers None on a failed read, which on a
    Sunday is the answer for a closed exchange; the window must not keep it."""
    failed = _fails_once(monkeypatch, reads="SPECIAL_SESSION")

    assert mc.get_effective_session_window(MUHURAT_SUNDAY, "MCX") is None
    assert failed

    window = mc.get_effective_session_window(MUHURAT_SUNDAY, "MCX")
    assert window is not None
    assert window["is_special"] is True
    assert datetime.fromtimestamp(window["end_ms"] / 1000, tz=IST).strftime("%H:%M") == "15:30"


def test_a_failed_timings_read_does_not_keep_the_default_close(statements, monkeypatch):
    """The timings reader answers the defaults on a failed read, 23:55 for MCX,
    where the admin set 23:30; the window must not keep it."""
    assert mc.update_market_timing("MCX", "09:00", "23:30")
    failed = _fails_once(monkeypatch, reads="market_timings")

    assert mc.get_effective_session_window(WEDNESDAY, "MCX") is None
    assert failed

    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:30"


def test_with_no_stored_timings_the_window_takes_the_defaults(statements):
    """An empty timings table is a read that worked, not a failed one."""
    mc.MarketTiming.query.delete()
    mc.db_session.commit()
    mc.clear_market_calendar_cache()

    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:55"


def test_the_readers_still_answer_their_other_callers_on_a_failed_read(statements, monkeypatch):
    _fails_once(monkeypatch, reads="SPECIAL_SESSION")
    assert mc.get_special_session(MUHURAT_SUNDAY, "MCX") is None
    assert mc.get_special_session(MUHURAT_SUNDAY, "MCX") is not None

    _fails_once(monkeypatch, reads="market_timings")
    assert mc._get_timing_offsets() is mc.DEFAULT_MARKET_TIMINGS


def test_a_caller_cannot_change_the_cached_window(statements):
    window = mc.get_effective_session_window(WEDNESDAY, "MCX")
    assert window is not None
    window["end_ms"] = 0

    assert _close("MCX", WEDNESDAY).strftime("%H:%M") == "23:55"
