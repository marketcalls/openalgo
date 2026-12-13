"""MCX and NCO close at 23:30 while the US is on daylight saving time, and at 23:55 otherwise.

SEBI circular SEBI/HO/CDMRD/DMP/CIR/P/2018/146 of 30 November 2018 lets
internationally referenceable non-agricultural commodities trade to 23:30
after US daylight saving time starts in spring and to 23:55 after it ends in
autumn, and SEBI/HO/CDMRD/DMP/CIR/P/2017/55 of 13 June 2017 (annexure, item 6)
gives an option on a commodity future the future's hours. MCX states it in
every contract specification, for example circular MCX/TRD/241/2024 of
19 April 2024: "9.00 a.m. to 11.30 / 11.55 p.m. Based on US daylight saving
time". MCX and NSE switch on the Monday after the US does: 23:30 from
11 March 2024 (MCX circular 082/2024), 23:55 from 4 November 2024 (643/2024),
23:30 from 9 March 2026 (MCX 068/2026, NSE COM72699), 23:55 from
2 November 2026 (MCX 550/2026, NSE COM76446).

The calendar had 23:55 for every date, so for eight months of the year every
reader of the MCX close was 25 minutes late: the trading session of flows and
strategies, the sandbox's square-off and expiry settlement, and the Greeks
cut-off, which read summer IV low by up to 47 percent at 23:20.
"""

import importlib.util
import os
import sys
from datetime import date, datetime, time
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy.orm import scoped_session, sessionmaker  # noqa: E402

import database.market_calendar_db as mc  # noqa: E402
import services.openscript_instrument_service as instrument_service  # noqa: E402
import services.option_greeks_service as greeks_service  # noqa: E402
from database.engine_factory import create_db_engine  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")

WINTER_FRIDAY = date(2027, 3, 12)
SATURDAY_BEFORE_THE_SWITCH = date(2027, 3, 13)
US_SWITCH_SUNDAY = date(2027, 3, 14)
FIRST_SUMMER_MONDAY = date(2027, 3, 15)
SUMMER_TUESDAY = date(2027, 3, 16)
LAST_SUMMER_FRIDAY_2026 = date(2026, 10, 30)
FIRST_WINTER_MONDAY_2026 = date(2026, 11, 2)
LAST_SUMMER_FRIDAY_2027 = date(2027, 11, 5)
FIRST_WINTER_MONDAY_2027 = date(2027, 11, 8)
AMBEDKAR_JAYANTI_2026 = date(2026, 4, 14)  # NSE shut, MCX evening session only
BALIPRATIPADA_2026 = date(2026, 11, 10)  # the same, in winter
MUHURAT_2026 = date(2026, 11, 8)

SUMMER_DAYS = [
    FIRST_SUMMER_MONDAY,
    SUMMER_TUESDAY,
    LAST_SUMMER_FRIDAY_2026,
    LAST_SUMMER_FRIDAY_2027,
]
WINTER_DAYS = [WINTER_FRIDAY, FIRST_WINTER_MONDAY_2026, FIRST_WINTER_MONDAY_2027]


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    """The calendar on its own tables, seeded the way a new install is."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    monkeypatch.setattr(mc, "DEFAULT_MARKET_TIMINGS", dict(mc.DEFAULT_MARKET_TIMINGS))
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_holidays_2026()
        mc.seed_market_timings()
        yield mc
    finally:
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _clock(epoch_ms: int, on: date) -> str:
    moment = datetime.fromtimestamp(epoch_ms / 1000, tz=IST)
    assert moment.date() == on
    return moment.strftime("%H:%M")


def _window(exchange: str, on: date) -> tuple[str, str]:
    window = mc.get_effective_session_window(on, exchange)
    assert window is not None, f"{exchange} has no session on {on}"
    return _clock(window["start_ms"], on), _clock(window["end_ms"], on)


def _listed(exchange: str, on: date) -> tuple[str, str]:
    """The window get_market_timings_for_date lists, against the midnight it counts from.

    It counts a regular day from the server's own midnight and a holiday window
    from IST midnight; the two are the same on an IST server.
    """
    (row,) = [row for row in mc.get_market_timings_for_date(on) if row["exchange"] == exchange]
    midnight = int(datetime.combine(on, time.min).timestamp() * 1000)

    def clock(epoch_ms: int) -> str:
        minutes = (epoch_ms - midnight) // 60000
        return f"{minutes // 60:02d}:{minutes % 60:02d}"

    return clock(row["start_time"]), clock(row["end_time"])


# ---------------------------------------------------------------------------
# The season
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("on", "summer"),
    [
        (date(2024, 3, 8), False),
        (date(2024, 3, 11), True),  # MCX circular 082/2024: 23:30 from this Monday
        (date(2024, 11, 1), True),
        (date(2024, 11, 4), False),  # MCX circular 643/2024: 23:55 from this Monday
        (date(2026, 3, 6), False),
        (date(2026, 3, 9), True),  # MCX 068/2026, NSE COM72699
        (LAST_SUMMER_FRIDAY_2026, True),
        (date(2026, 11, 1), False),
        (FIRST_WINTER_MONDAY_2026, False),  # MCX 550/2026, NSE COM76446
        (WINTER_FRIDAY, False),
        (SATURDAY_BEFORE_THE_SWITCH, False),
        (US_SWITCH_SUNDAY, True),
        (FIRST_SUMMER_MONDAY, True),
        (SUMMER_TUESDAY, True),
        (LAST_SUMMER_FRIDAY_2027, True),
        (date(2027, 11, 7), False),
        (FIRST_WINTER_MONDAY_2027, False),
        (date(2027, 1, 15), False),
        (date(2027, 7, 15), True),
    ],
)
def test_the_season_runs_from_the_second_sunday_of_march_to_the_first_sunday_of_november(
    on, summer
):
    assert mc.us_daylight_saving(on) is summer


# ---------------------------------------------------------------------------
# The calendar's windows
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("exchange", ["MCX", "NCO"])
@pytest.mark.parametrize("on", SUMMER_DAYS)
def test_a_summer_day_closes_at_2330(calendar, exchange, on):
    assert _window(exchange, on) == ("09:00", "23:30")
    assert _listed(exchange, on) == ("09:00", "23:30")


@pytest.mark.parametrize("exchange", ["MCX", "NCO"])
@pytest.mark.parametrize("on", WINTER_DAYS)
def test_a_winter_day_keeps_its_2355_close(calendar, exchange, on):
    assert _window(exchange, on) == ("09:00", "23:55")
    assert _listed(exchange, on) == ("09:00", "23:55")


@pytest.mark.parametrize("on", SUMMER_DAYS + WINTER_DAYS)
def test_the_other_exchanges_keep_their_hours(calendar, on):
    assert _window("NSE", on) == ("09:15", "15:30")
    assert _window("CDS", on) == ("09:00", "17:00")
    assert _listed("NFO", on) == ("09:15", "15:45")


def test_the_weekend_of_the_switch_has_no_session(calendar):
    assert mc.get_effective_session_window(SATURDAY_BEFORE_THE_SWITCH, "MCX") is None
    assert mc.get_effective_session_window(US_SWITCH_SUNDAY, "MCX") is None


def test_an_evening_session_on_an_equity_holiday_ends_at_the_seasons_close(calendar):
    """The 2026 calendar has MCX's 14 April evening to 23:55; MCX ran it to 23:30."""
    assert _window("MCX", AMBEDKAR_JAYANTI_2026) == ("17:00", "23:30")
    (listed,) = [
        row
        for row in mc.get_market_timings_for_date(AMBEDKAR_JAYANTI_2026)
        if row["exchange"] == "MCX"
    ]
    assert _clock(listed["end_time"], AMBEDKAR_JAYANTI_2026) == "23:30"
    evening = mc.get_holiday_exchange_window(AMBEDKAR_JAYANTI_2026, "MCX")
    assert evening is not None and evening["end_ms"] == listed["end_time"]
    assert _window("MCX", BALIPRATIPADA_2026) == ("17:00", "23:55")
    assert mc.get_effective_session_window(AMBEDKAR_JAYANTI_2026, "NSE") is None


def test_a_special_session_keeps_its_published_hours(calendar):
    assert _window("MCX", MUHURAT_2026) == ("14:20", "15:30")


def test_a_close_an_admin_set_earlier_than_the_season_stays(calendar):
    assert calendar.update_market_timing("MCX", "09:00", "23:00")

    assert _window("MCX", SUMMER_TUESDAY) == ("09:00", "23:00")
    assert _window("MCX", WINTER_FRIDAY) == ("09:00", "23:00")


def test_a_winter_close_an_admin_set_later_keeps_the_summer_close(calendar):
    assert calendar.update_market_timing("MCX", "09:00", "23:59")

    assert _window("MCX", SUMMER_TUESDAY) == ("09:00", "23:30")
    assert _window("MCX", WINTER_FRIDAY) == ("09:00", "23:59")


def test_the_regular_timing_on_a_date_carries_the_season(calendar):
    summer = mc.get_market_timing_on("MCX", SUMMER_TUESDAY)
    winter = mc.get_market_timing_on("MCX", WINTER_FRIDAY)
    equity = mc.get_market_timing_on("NSE", SUMMER_TUESDAY)

    assert summer is not None and winter is not None and equity is not None
    assert (summer["end_time"], summer["end_offset"]) == ("23:30", 84_600_000)
    assert (winter["end_time"], winter["end_offset"]) == ("23:55", 86_100_000)
    assert equity["end_time"] == "15:30"
    assert mc.get_market_timing_on("NOPE", SUMMER_TUESDAY) is None


# ---------------------------------------------------------------------------
# Seeded rows and the migration
# ---------------------------------------------------------------------------


def _season_rows(calendar) -> dict[str, str]:
    return {
        row.exchange_code: row.end_time
        for row in calendar.MarketTimingSeason.query.filter_by(season=calendar.US_DAYLIGHT_SAVING)
    }


def test_a_new_install_stores_the_summer_close_of_mcx_and_nco(calendar):
    assert calendar.plan_season_closes() == [("MCX", "insert"), ("NCO", "insert")]

    assert calendar.seed_season_closes() == [("MCX", "insert"), ("NCO", "insert")]

    assert _season_rows(calendar) == {"MCX": "23:30", "NCO": "23:30"}
    assert calendar.plan_season_closes() == [("MCX", "current"), ("NCO", "current")]


def test_storing_it_again_changes_nothing(calendar):
    calendar.seed_season_closes()

    assert calendar.seed_season_closes() == [("MCX", "current"), ("NCO", "current")]
    assert calendar.MarketTimingSeason.query.count() == 2


def test_a_summer_close_an_admin_stored_is_read_and_left_alone(calendar):
    calendar.seed_season_closes()
    row = calendar.MarketTimingSeason.query.filter_by(exchange_code="MCX").one()
    row.end_time, row.end_offset = "23:15", 83_700_000
    calendar.db_session.commit()
    calendar.clear_market_calendar_cache()

    assert calendar.seed_season_closes() == [("MCX", "custom"), ("NCO", "current")]
    assert _season_rows(calendar)["MCX"] == "23:15"
    assert _window("MCX", SUMMER_TUESDAY) == ("09:00", "23:15")


def test_the_app_stores_it_at_startup(calendar, monkeypatch):
    monkeypatch.setattr(calendar, "init_db", lambda: None)

    calendar.ensure_market_calendar_tables_exists()

    assert _season_rows(calendar) == {"MCX": "23:30", "NCO": "23:30"}


def test_the_migration_reports_then_stores(calendar, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(ROOT / "upgrade"))
    migration = _load("migrate_mcx_summer_close", ROOT / "upgrade" / "migrate_mcx_summer_close.py")

    assert migration._apply(calendar) == 0
    assert "MCX  23:30" in capsys.readouterr().out
    assert _season_rows(calendar) == {"MCX": "23:30", "NCO": "23:30"}
    assert migration._apply(calendar) == 0
    assert "Nothing to change" in capsys.readouterr().out


HAND_SET_MCX = (
    "MCX close set by hand to 23:30: this now holds in winter too; set it back to 23:55 "
    "under Admin, Market Timings to follow the season"
)


def test_the_migration_names_a_2330_close_an_admin_set_by_hand(calendar, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(ROOT / "upgrade"))
    migration = _load("migrate_mcx_summer_close", ROOT / "upgrade" / "migrate_mcx_summer_close.py")
    assert calendar.update_market_timing("MCX", "09:00", "23:30")

    assert migration._status(calendar) == 0
    status = capsys.readouterr().out
    assert migration._apply(calendar) == 0
    applied = capsys.readouterr().out

    assert HAND_SET_MCX in status
    assert HAND_SET_MCX in applied
    assert "NCO close set by hand" not in status + applied
    assert calendar.get_market_timing_on("MCX", WINTER_FRIDAY)["end_time"] == "23:30"


def test_the_migration_names_no_close_left_at_the_exchanges_own(calendar, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(ROOT / "upgrade"))
    migration = _load("migrate_mcx_summer_close", ROOT / "upgrade" / "migrate_mcx_summer_close.py")
    assert calendar.update_market_timing("NCO", "09:00", "23:00")

    assert migration._status(calendar) == 0

    assert "set by hand" not in capsys.readouterr().out


def test_migrate_all_runs_the_migration():
    text = (ROOT / "upgrade" / "migrate_all.py").read_text(encoding="utf-8")

    assert '("migrate_mcx_summer_close.py",' in text


# ---------------------------------------------------------------------------
# Readers of the close
# ---------------------------------------------------------------------------


def test_the_greeks_cut_off_on_a_summer_day_is_2330(calendar):
    assert greeks_service.session_close("MCX", SUMMER_TUESDAY) == datetime(
        2027, 3, 16, 23, 30, tzinfo=greeks_service.INDIA_TZ
    )
    _, expiry, _, _ = greeks_service.parse_option_symbol("CRUDEOIL16MAR276000CE", "MCX")
    assert (expiry.hour, expiry.minute) == (23, 30)


def test_the_greeks_cut_off_on_a_summer_day_without_a_session_is_2330(calendar):
    sunday = date(2027, 3, 21)

    assert greeks_service.session_close("MCX", sunday) == datetime(
        2027, 3, 21, 23, 30, tzinfo=greeks_service.INDIA_TZ
    )


@pytest.fixture
def no_contract(monkeypatch):
    monkeypatch.setattr(instrument_service, "_contract", lambda *_args: (None, False))


SUMMER_WINDOW = {"start": "09:00", "end": "23:30", "days": [1, 2, 3, 4, 5]}
YEAR_ROUND_WINDOW = {"start": "09:00", "end": "23:55", "days": [1, 2, 3, 4, 5]}


@pytest.mark.parametrize("on_date", [SUMMER_TUESDAY, WINTER_FRIDAY])
def test_an_openscript_instrument_states_a_window_that_holds_the_bars_of_both_seasons(
    calendar, no_contract, on_date
):
    """History crosses seasons and the engine holds one window for a run, so a
    summer request date must not put a winter evening's 23:30 to 23:55 bars
    outside the session."""
    facts = instrument_service.get_instrument_facts("CRUDEOIL", "MCX", on_date)

    assert facts["instrument"]["session"] == YEAR_ROUND_WINDOW


@pytest.mark.parametrize(("on_date", "in_force"), [(SUMMER_TUESDAY, True), (WINTER_FRIDAY, False)])
@pytest.mark.parametrize("exchange", ["MCX", "NCO"])
def test_an_openscript_instrument_states_the_summer_window_beside_it(
    calendar, no_contract, on_date, in_force, exchange
):
    facts = instrument_service.get_instrument_facts("CRUDEOIL", exchange, on_date)

    assert facts["seasons"] == [
        {"season": mc.US_DAYLIGHT_SAVING, "session": SUMMER_WINDOW, "inForce": in_force}
    ]


def test_an_openscript_instrument_states_today_at_the_close_in_force_that_day(
    calendar, no_contract
):
    summer = instrument_service.get_instrument_facts("CRUDEOIL", "MCX", SUMMER_TUESDAY)
    winter = instrument_service.get_instrument_facts("CRUDEOIL", "MCX", WINTER_FRIDAY)

    assert summer["today"]["session"]["end"] == "23:30"
    assert winter["today"]["session"]["end"] == "23:55"


def test_an_exchange_whose_close_does_not_move_states_no_season(calendar, no_contract):
    assert instrument_service.get_instrument_facts("BHEL", "NSE", SUMMER_TUESDAY)["seasons"] == []


def test_a_close_set_by_hand_to_2330_states_no_season_since_none_moves_it(calendar, no_contract):
    assert mc.update_market_timing("MCX", "09:00", "23:30")

    facts = instrument_service.get_instrument_facts("CRUDEOIL", "MCX", WINTER_FRIDAY)

    assert facts["instrument"]["session"] == SUMMER_WINDOW
    assert facts["seasons"] == []


@pytest.fixture
def sandbox_config(monkeypatch):
    from sandbox import squareoff_manager

    values = {"mcx_square_off_time": "23:30", "nse_bse_square_off_time": "15:15"}
    monkeypatch.setattr(
        squareoff_manager, "get_config", lambda key, default=None: values.get(key, default)
    )
    return values


def test_the_sandbox_squares_mcx_off_ten_minutes_before_a_summer_close(calendar, sandbox_config):
    from sandbox.squareoff_manager import SquareOffManager

    manager = SquareOffManager()

    assert manager.square_off_time("MCX", SUMMER_TUESDAY) == time(23, 20)
    assert manager.square_off_time("MCX", WINTER_FRIDAY) == time(23, 30)
    assert manager.square_off_time("NSE", SUMMER_TUESDAY) == time(15, 15)


def test_an_earlier_sandbox_square_off_stays(calendar, sandbox_config):
    from sandbox.squareoff_manager import SquareOffManager

    sandbox_config["mcx_square_off_time"] = "23:00"

    assert SquareOffManager().square_off_time("MCX", SUMMER_TUESDAY) == time(23, 0)


@pytest.mark.parametrize("exchange", ["MCX", "NCO"])
@pytest.mark.parametrize(
    ("moment", "expired"),
    [
        (datetime(2027, 3, 16, 16, 0, tzinfo=IST), False),
        (datetime(2027, 3, 16, 23, 29, tzinfo=IST), False),
        (datetime(2027, 3, 16, 23, 30, tzinfo=IST), True),
        (datetime(2027, 3, 12, 23, 40, tzinfo=IST), False),
        (datetime(2027, 3, 12, 23, 55, tzinfo=IST), True),
    ],
)
def test_the_sandbox_settles_a_commodity_expiry_at_that_days_close(
    calendar, monkeypatch, exchange, moment, expired
):
    from sandbox import position_manager

    monkeypatch.setattr(position_manager, "get_config", lambda key, default=None: default)

    assert (
        position_manager.is_contract_expired_now(
            "CRUDEOIL16MAR27FUT", exchange, moment.date(), now=moment
        )
        is expired
    )


def _kit() -> ModuleType:
    return _load("strategy_kit", ROOT / ".claude" / "skills" / "python-strategy" / "kit.py")


@pytest.mark.parametrize(
    ("moment", "forming"),
    [
        (datetime(2027, 3, 12, 23, 40, tzinfo=IST), True),
        (datetime(2027, 3, 12, 23, 56, tzinfo=IST), False),
        (datetime(2027, 3, 16, 23, 25, tzinfo=IST), True),
        (datetime(2027, 3, 16, 23, 31, tzinfo=IST), False),
    ],
)
def test_a_strategys_daily_mcx_bar_is_forming_until_that_days_close(moment, forming):
    kit = _kit()
    day = pd.Timestamp(moment.date(), tz=IST)
    bars = pd.DataFrame({"close": [6000.0, 6010.0]}, index=[day - pd.Timedelta(days=1), day])

    kept = kit.closed_bars(bars, "D", moment, exchange="MCX")

    assert len(kept) == (1 if forming else 2)


def test_the_strategy_kit_and_the_calendar_agree_on_the_season():
    kit = _kit()
    day = date(2024, 1, 1)
    while day < date(2031, 1, 1):
        assert kit.us_daylight_saving(day) is mc.us_daylight_saving(day), day
        day = date.fromordinal(day.toordinal() + 1)
