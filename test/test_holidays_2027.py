"""The 2027 holidays, on every exchange and through every reader of the calendar."""

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database.market_calendar_db as mc
from database.engine_factory import create_db_engine
from utils import trading_calendar

INDIA = ZoneInfo("Asia/Kolkata")
SHARES = ("NSE", "BSE", "NFO", "BFO")
CURRENCY = ("CDS", "BCD")
COMMODITY = ("MCX", "NCO")

#: Weekday: shares, currency, commodity morning, commodity evening.
#: https://www.marketcalls.in/stock-market-holidays, read on 27 December 2026.
DAYS = {
    "2027-01-01": ("open", "open", "open", "closed"),
    "2027-01-26": ("closed", "closed", "closed", "closed"),
    "2027-02-19": ("open", "closed", "open", "open"),
    "2027-03-10": ("closed", "closed", "closed", "open"),
    "2027-03-22": ("closed", "closed", "closed", "open"),
    "2027-03-26": ("closed", "closed", "closed", "closed"),
    "2027-04-01": ("open", "closed", "open", "open"),
    "2027-04-07": ("open", "closed", "open", "open"),
    "2027-04-14": ("closed", "closed", "closed", "open"),
    "2027-04-15": ("closed", "closed", "closed", "open"),
    "2027-04-19": ("closed", "closed", "closed", "open"),
    "2027-05-17": ("closed", "closed", "closed", "open"),
    "2027-05-20": ("open", "closed", "open", "open"),
    "2027-06-16": ("closed", "closed", "closed", "open"),
    # The Muhurat session's timings are not announced yet.
    "2027-10-29": ("closed", "closed", "closed", "closed"),
}
SESSIONS = {
    ("open", "open"): ("09:00", "23:55"),
    ("open", "closed"): ("09:00", "17:00"),
    ("closed", "open"): ("17:00", "23:55"),
    ("closed", "closed"): None,
}
HOURS = {
    "NSE": ("09:15", "15:30"),
    "BSE": ("09:15", "15:30"),
    "NFO": ("09:15", "15:45"),
    "BFO": ("09:15", "15:45"),
    "CDS": ("09:00", "17:00"),
    "BCD": ("09:00", "17:00"),
}


def _hours_on(day: date, exchange: str) -> tuple[str, str] | None:
    """What the published list says ``exchange`` trades on ``day``."""
    if day.weekday() >= 5:
        return None
    shares, currency, morning, evening = DAYS.get(day.isoformat(), ("open",) * 4)
    if exchange in COMMODITY:
        return SESSIONS[morning, evening]
    return HOURS[exchange] if (shares if exchange in SHARES else currency) == "open" else None


def _clock(start_ms: int, end_ms: int) -> tuple[str, str]:
    start, end = (
        datetime.fromtimestamp(ms / 1000, INDIA).strftime("%H:%M") for ms in (start_ms, end_ms)
    )
    return start, end


@pytest.fixture
def empty(tmp_path, monkeypatch):
    """The calendar on its own tables, with nothing stored."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    trading_calendar._HOLIDAY_CACHE.clear()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        yield mc
    finally:
        trading_calendar._HOLIDAY_CACHE.clear()
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


@pytest.fixture
def calendar(empty):
    """As an install that was seeded before 2027 was known, after one start."""
    empty.seed_holidays_2025()
    empty.seed_holidays_2026()
    empty.ensure_market_calendar_tables_exists()
    return empty


def _stored_2027(calendar) -> dict[str, str]:
    rows = calendar.Holiday.query.filter(calendar.Holiday.year == 2027)
    return {row.holiday_date.isoformat(): row.description for row in rows}


def _enter(calendar, day: str, description: str, closed: list[str]) -> None:
    calendar._add_holiday(
        {"date": day, "description": description, "closed": closed, "open": []}, 2027
    )
    calendar.db_session.commit()
    calendar.clear_market_calendar_cache()


def _delete(calendar, day: str) -> None:
    row = calendar.Holiday.query.filter_by(holiday_date=date.fromisoformat(day)).one()
    calendar.HolidayExchange.query.filter_by(holiday_id=row.id).delete()
    calendar.db_session.delete(row)
    calendar.db_session.commit()
    calendar.clear_market_calendar_cache()


def test_every_day_of_2027_on_every_exchange(calendar):
    day = date(2027, 1, 1)
    wrong: list[tuple] = []
    while day.year == 2027:
        timings = {row["exchange"]: row for row in calendar.get_market_timings_for_date(day)}
        for exchange in SHARES + CURRENCY + COMMODITY:
            expected = _hours_on(day, exchange)
            window = calendar.get_effective_session_window(day, exchange)
            row = timings.get(exchange)
            answers = {
                "window": window and _clock(window["start_ms"], window["end_ms"]),
                "timings": row and _clock(row["start_time"], row["end_time"]),
            }
            wrong += [(day, exchange, k, v, expected) for k, v in answers.items() if v != expected]
            if calendar.is_market_holiday(day, exchange) != (expected is None):
                wrong.append((day, exchange, "is_market_holiday"))
        closed = _hours_on(day, "NSE") is None
        if calendar.is_market_holiday(day) != closed:
            wrong.append((day, "is_market_holiday without an exchange"))
        if trading_calendar.is_trading_day(day) == closed:
            wrong.append((day, "Flow's trading day"))
        day += timedelta(days=1)

    assert wrong == []


def test_a_day_nse_is_closed_lists_only_what_the_holiday_opens(calendar):
    """Scripts read an empty list as a full holiday."""
    for entry in calendar.shipped_holidays_2026() + calendar.shipped_holidays_2027():
        day = date.fromisoformat(entry["date"])
        if "NSE" in entry["closed"]:
            assert calendar.get_market_timings_for_date(day) == entry["open"], day


def test_a_partial_holiday_on_a_weekend_opens_nothing(calendar):
    _enter(calendar, "2027-07-03", "Settlement run", ["CDS"])

    assert calendar.get_market_timings_for_date(date(2027, 7, 3)) == []


def test_a_new_install_has_all_three_years(empty):
    empty.ensure_market_calendar_tables_exists()

    years = [year for (year,) in empty.db_session.query(empty.Holiday.year).distinct()]
    assert sorted(years) == [2025, 2026, 2027]
    assert set(_stored_2027(empty)) == set(DAYS)


def test_a_second_start_changes_nothing(calendar):
    before = calendar.Holiday.query.count(), calendar.HolidayExchange.query.count()

    assert calendar.plan_2027_calendar() == []
    calendar.ensure_market_calendar_tables_exists()

    assert (calendar.Holiday.query.count(), calendar.HolidayExchange.query.count()) == before


def test_a_holiday_the_admin_deletes_stays_deleted(calendar):
    _delete(calendar, "2027-03-22")
    calendar.ensure_market_calendar_tables_exists()
    assert set(_stored_2027(calendar)) == set(DAYS) - {"2027-03-22"}

    for day in _stored_2027(calendar):
        _delete(calendar, day)
    calendar.ensure_market_calendar_tables_exists()
    assert _stored_2027(calendar) == {}


def test_one_entry_typed_as_shipped_does_not_stop_the_others(empty):
    empty.seed_holidays_2026()
    _enter(empty, "2027-04-01", "Annual Bank Closing", ["CDS", "BCD"])

    empty.ensure_market_calendar_tables_exists()

    assert set(_stored_2027(empty)) == set(DAYS)
    assert empty.Holiday.query.filter_by(year=2027).count() == len(DAYS)


def test_a_year_the_admin_filled_completely_stays_theirs(empty):
    empty.seed_holidays_2026()
    for day in DAYS:
        _enter(empty, day, "Entered by hand", ["NSE"])
    empty.ensure_market_calendar_tables_exists()

    _delete(empty, "2027-03-22")
    empty.ensure_market_calendar_tables_exists()

    assert set(_stored_2027(empty)) == set(DAYS) - {"2027-03-22"}
    assert set(_stored_2027(empty).values()) == {"Entered by hand"}


def test_a_calendar_seeded_again_gets_2027_again(calendar):
    calendar.HolidayExchange.query.delete()
    calendar.Holiday.query.delete()
    calendar.db_session.commit()

    calendar.ensure_market_calendar_tables_exists()

    assert set(_stored_2027(calendar)) == set(DAYS)


def test_two_starts_at_the_same_moment_add_it_once(empty):
    empty.seed_holidays_2026()
    together = threading.Barrier(2)

    def start() -> object:
        try:
            together.wait(timeout=20)
            return empty.add_2027_calendar()
        finally:
            empty.db_session.remove()

    with ThreadPoolExecutor(2) as pool:
        answers = [work.result() for work in [pool.submit(start) for _ in range(2)]]

    assert None not in answers
    assert empty.Holiday.query.filter_by(year=2027).count() == len(DAYS)


def test_new_year_s_day_is_an_ordinary_day_for_nse(calendar):
    assert date(2027, 1, 1) not in trading_calendar.special_sessions(2027)
    assert date(2027, 1, 1) not in trading_calendar.trading_holidays(2027)


def test_what_the_admin_entered_for_2027_is_kept(empty):
    empty.seed_holidays_2026()
    _enter(empty, "2027-01-26", "Republic Day", ["NSE", "BSE"])
    _enter(empty, "2027-12-31", "Office closed", ["NSE"])

    empty.ensure_market_calendar_tables_exists()

    stored = _stored_2027(empty)
    assert set(stored) == set(DAYS) | {"2027-12-31"}
    assert stored["2027-12-31"] == "Office closed"
    assert empty.is_market_holiday(date(2027, 1, 26), "NFO") is False


def test_a_calendar_the_admin_emptied_is_left_for_the_seed(empty):
    assert empty.plan_2027_calendar() is None
    assert empty.add_2027_calendar() is None
    assert empty.Holiday.query.count() == 0


@pytest.mark.parametrize(
    "error", [OSError("disk full"), IntegrityError("refused", None, Exception())]
)
def test_a_failed_addition_stores_nothing_and_does_not_stop_the_start(empty, monkeypatch, error):
    empty.seed_holidays_2026()
    real, added = empty._add_holiday, []
    logged: list[str] = []
    monkeypatch.setattr(empty.logger, "exception", logged.append)

    def fails_on_the_fifth(entry, year):
        added.append(entry["date"])
        if len(added) == 5:
            raise error
        real(entry, year)

    monkeypatch.setattr(empty, "_add_holiday", fails_on_the_fifth)
    empty.ensure_market_calendar_tables_exists()
    assert _stored_2027(empty) == {}
    assert len(logged) == 1

    monkeypatch.setattr(empty, "_add_holiday", real)
    empty.ensure_market_calendar_tables_exists()
    assert set(_stored_2027(empty)) == set(DAYS)
