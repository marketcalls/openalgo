"""Market timings are IST wall-clock times whatever zone the server's clock is in.

A native install on a cloud server often runs in UTC, where a naive midnight is
5 hours 30 minutes after India's.
"""

import inspect
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from flask import Flask
from sqlalchemy.orm import scoped_session, sessionmaker

import database.market_calendar_db as mc
from blueprints import admin
from database.engine_factory import create_db_engine
from services import market_calendar_service

INDIA = ZoneInfo("Asia/Kolkata")
A_TUESDAY = date(2026, 12, 15)
A_SATURDAY = date(2026, 12, 19)


class UtcServerTime(datetime):
    """A ``datetime`` that reads a naive time as UTC, as a server whose zone is UTC does."""

    def timestamp(self) -> float:
        if self.tzinfo is None:
            return self.replace(tzinfo=UTC).timestamp()
        return super().timestamp()

    @classmethod
    def fromtimestamp(cls, t, tz=None):
        if tz is None:
            moved = datetime.fromtimestamp(t, UTC)
            return cls.combine(moved.date(), moved.time())
        return super().fromtimestamp(t, tz)

    @classmethod
    def now(cls, tz=None):
        instant = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
        if tz is None:
            return cls.combine(instant.date(), instant.time())
        moved = instant.astimezone(tz)
        return cls.combine(moved.date(), moved.timetz())


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    """The calendar on its own tables, seeded, read on a server whose zone is UTC."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_holidays_2026()
        monkeypatch.setattr(mc, "datetime", UtcServerTime)
        yield mc
    finally:
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


def india_ms(day: date, hour: int, minute: int) -> int:
    return int(
        datetime(day.year, day.month, day.day, hour, minute, tzinfo=INDIA).timestamp() * 1000
    )


def by_exchange(rows: list[dict]) -> dict[str, tuple[int, int]]:
    return {row["exchange"]: (row["start_time"], row["end_time"]) for row in rows}


def test_a_regular_day_opens_and_closes_on_india_s_clock(calendar):
    timings = by_exchange(calendar.get_market_timings_for_date(A_TUESDAY))

    assert timings["NSE"] == (india_ms(A_TUESDAY, 9, 15), india_ms(A_TUESDAY, 15, 30))
    assert timings["MCX"] == (india_ms(A_TUESDAY, 9, 0), india_ms(A_TUESDAY, 23, 55))


def test_a_weekend_s_crypto_day_starts_at_india_s_midnight(calendar):
    timings = by_exchange(calendar.get_market_timings_for_date(A_SATURDAY))

    assert list(timings) == ["CRYPTO"]
    assert timings["CRYPTO"][0] == india_ms(A_SATURDAY, 0, 0)


def test_the_timings_and_the_session_window_agree(calendar):
    timings = by_exchange(calendar.get_market_timings_for_date(A_TUESDAY))

    for exchange in ("NSE", "NFO", "CDS", "MCX"):
        window = calendar.get_effective_session_window(A_TUESDAY, exchange)
        assert window is not None
        assert timings[exchange] == (window["start_ms"], window["end_ms"]), exchange


def test_the_holidays_of_the_year_it_is_in_india(monkeypatch):
    asked: list[int] = []

    def holidays_of(year: int) -> list:
        asked.append(year)
        return []

    monkeypatch.setattr(market_calendar_service, "datetime", UtcServerTime)
    monkeypatch.setattr(market_calendar_service, "get_holidays_by_year", holidays_of)

    market_calendar_service.get_holidays()

    assert asked == [2027]


NSE_OPEN_MS = int(datetime(2027, 1, 1, 9, 15, tzinfo=INDIA).timestamp() * 1000)
NSE_CLOSE_MS = int(datetime(2027, 1, 1, 15, 30, tzinfo=INDIA).timestamp() * 1000)


@pytest.fixture
def admin_on_a_utc_server(monkeypatch: pytest.MonkeyPatch) -> list[date]:
    """The admin timings routes on a UTC server; the days they read timings for."""
    days: list[date] = []

    def timings_for(day: date) -> list[dict[str, Any]]:
        days.append(day)
        return [{"exchange": "NSE", "start_time": NSE_OPEN_MS, "end_time": NSE_CLOSE_MS}]

    monkeypatch.setattr(admin, "datetime", UtcServerTime)
    monkeypatch.setattr(admin, "get_market_timings_for_date", timings_for)
    monkeypatch.setattr(admin, "get_all_market_timings", lambda: [])
    return days


def test_the_admin_page_shows_today_s_timings_on_india_s_clock(
    admin_on_a_utc_server: list[date],
) -> None:
    with Flask(__name__).test_request_context():
        response = inspect.unwrap(admin.api_timings_list)()

    assert admin_on_a_utc_server == [date(2027, 1, 1)]
    [shown] = response.get_json()["today_timings"]
    assert (shown["start_time"], shown["end_time"]) == ("09:15", "15:30")


def test_the_admin_date_check_shows_timings_on_india_s_clock(
    admin_on_a_utc_server: list[date],
) -> None:
    with Flask(__name__).test_request_context(json={"date": "2027-01-01"}):
        response = inspect.unwrap(admin.api_timings_check)()

    [shown] = response.get_json()["timings"]
    assert (shown["start_time"], shown["end_time"]) == ("09:15", "15:30")
