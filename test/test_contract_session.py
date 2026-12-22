"""An index contract stops at 15:30 on its expiry day; everything else to 15:45.

From 7 December 2026 (SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026,
NSE circular NSE/FAOP/77356, BSE notice 20261125-25) NFO and BFO close at
15:45, stock futures and options on their expiry day included, while an index
future or option stops trading at 15:30 on its own expiry day. The exchange
close lives in the market calendar; the 15:30 rule depends on the contract, so
services.contract_session reads the contract from the symbol master and every
place that decides whether one contract still trades asks it.

The calendar is a real one, on its own tables, seeded by its own functions.
Only the symbol master lookup is replaced, because it reads a broker's download.
"""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import scoped_session, sessionmaker

import database.market_calendar_db as mc
import sandbox.position_manager as position_manager
import services.contract_session as contract_session
import services.openscript_instrument_service as facts_service
from database.engine_factory import create_db_engine
from database.token_db_enhanced import SymbolData
from utils.constants import INDEX_DERIVATIVE_UNDERLYINGS

IST = mc.IST

NIFTY_EXPIRY = date(2026, 12, 8)  # Tuesday
SENSEX_EXPIRY = date(2026, 12, 10)  # Thursday
MONTH_END = date(2026, 12, 29)  # last Tuesday: monthly index and stock expiry
CHRISTMAS = date(2026, 12, 25)  # every equity exchange closed in the seed


def at(day, hour, minute):
    return IST.localize(datetime(day.year, day.month, day.day, hour, minute))


def ms(day, hour, minute):
    return int(at(day, hour, minute).timestamp() * 1000)


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    """The market calendar on its own tables, seeded by its own functions."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    # update_market_timing also writes the module's defaults for the session.
    monkeypatch.setattr(mc, "DEFAULT_MARKET_TIMINGS", dict(mc.DEFAULT_MARKET_TIMINGS))
    # Swapped by hand: monkeypatch reads the old value with getattr, and a
    # query property read on the declarative base itself raises.
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_holidays_2026()
        mc.seed_market_timings()
        facts_service.clear_instrument_facts_cache()
        yield mc
    finally:
        facts_service.clear_instrument_facts_cache()
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


class Master:
    """Stands in for the symbol master, counting what it is asked."""

    def __init__(self):
        self.rows = {}
        self.calls = []

    def add(self, symbol, exchange, underlying, expiry, instrumenttype="CE"):
        self.rows[(symbol, exchange)] = SymbolData(
            symbol=symbol,
            brsymbol=symbol,
            name=underlying,
            exchange=exchange,
            brexchange=exchange,
            token="1",
            expiry=expiry,
            instrumenttype=instrumenttype,
        )

    def __call__(self, symbol, exchange):
        self.calls.append((symbol, exchange))
        return self.rows.get((symbol, exchange))


@pytest.fixture
def master(monkeypatch):
    symbols = Master()
    monkeypatch.setattr(contract_session, "get_symbol_info", symbols)
    symbols.add("NIFTY08DEC2624500CE", "NFO", "NIFTY", "08-DEC-26")
    symbols.add("NIFTY15DEC2624500CE", "NFO", "NIFTY", "15-DEC-26")
    symbols.add("NIFTY29DEC26FUT", "NFO", "NIFTY", "29-DEC-26", "FUT")
    symbols.add("BANKNIFTY29DEC2652000PE", "NFO", "BANKNIFTY", "29-DEC-26", "PE")
    symbols.add("RELIANCE29DEC261500CE", "NFO", "RELIANCE", "29-DEC-26")
    symbols.add("RELIANCE29DEC26FUT", "NFO", "RELIANCE", "29-DEC-26", "FUT")
    symbols.add("SENSEX10DEC2680000CE", "BFO", "SENSEX", "10-DEC-26")
    symbols.add("SENSEX17DEC2680000CE", "BFO", "SENSEX", "17-DEC-26")
    return symbols


def window(symbol, exchange, day):
    return contract_session.contract_session_window(symbol, exchange, day)


def trades_at(symbol, exchange, moment):
    session = window(symbol, exchange, moment.date())
    now = int(moment.timestamp() * 1000)
    return session is not None and session["start_ms"] <= now <= session["end_ms"]


# ---------------------------------------------------------------------------
# The helper
# ---------------------------------------------------------------------------


def test_the_index_underlyings_are_the_listed_ones():
    assert {
        "NIFTY",
        "BANKNIFTY",
        "FINNIFTY",
        "MIDCPNIFTY",
        "NIFTYNXT50",
        "SENSEX",
        "BANKEX",
        "SENSEX50",
    } <= INDEX_DERIVATIVE_UNDERLYINGS
    assert "RELIANCE" not in INDEX_DERIVATIVE_UNDERLYINGS


def test_an_expiring_nifty_option_is_closed_at_1535_on_its_expiry_day(calendar, master):
    session = window("NIFTY08DEC2624500CE", "NFO", NIFTY_EXPIRY)

    assert session == {
        "start_ms": ms(NIFTY_EXPIRY, 9, 15),
        "end_ms": ms(NIFTY_EXPIRY, 15, 30),
        "is_special": True,
    }
    assert trades_at("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 29)) is True
    assert trades_at("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 35)) is False


def test_the_next_nifty_expiry_trades_to_1545_that_day(calendar, master):
    session = window("NIFTY15DEC2624500CE", "NFO", NIFTY_EXPIRY)

    assert session == {
        "start_ms": ms(NIFTY_EXPIRY, 9, 15),
        "end_ms": ms(NIFTY_EXPIRY, 15, 45),
        "is_special": False,
    }
    assert trades_at("NIFTY15DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 35)) is True


def test_an_expiring_contract_trades_to_1545_on_days_before_its_expiry(calendar, master):
    assert window("NIFTY15DEC2624500CE", "NFO", date(2026, 12, 14))["end_ms"] == ms(
        date(2026, 12, 14), 15, 45
    )


def test_a_stock_option_on_its_expiry_day_trades_until_1545(calendar, master):
    session = window("RELIANCE29DEC261500CE", "NFO", MONTH_END)

    assert session["end_ms"] == ms(MONTH_END, 15, 45)
    assert session["is_special"] is False
    assert trades_at("RELIANCE29DEC261500CE", "NFO", at(MONTH_END, 15, 44)) is True
    assert trades_at("RELIANCE29DEC261500CE", "NFO", at(MONTH_END, 15, 46)) is False
    assert window("RELIANCE29DEC26FUT", "NFO", MONTH_END)["end_ms"] == ms(MONTH_END, 15, 45)


def test_index_futures_and_puts_stop_at_1530_on_their_expiry_day(calendar, master):
    for symbol in ("NIFTY29DEC26FUT", "BANKNIFTY29DEC2652000PE"):
        assert window(symbol, "NFO", MONTH_END)["end_ms"] == ms(MONTH_END, 15, 30), symbol


def test_a_sensex_option_on_bfo_behaves_like_nifty(calendar, master):
    expiring = window("SENSEX10DEC2680000CE", "BFO", SENSEX_EXPIRY)
    later = window("SENSEX17DEC2680000CE", "BFO", SENSEX_EXPIRY)

    assert expiring["end_ms"] == ms(SENSEX_EXPIRY, 15, 30)
    assert expiring["is_special"] is True
    assert later["end_ms"] == ms(SENSEX_EXPIRY, 15, 45)
    assert trades_at("SENSEX10DEC2680000CE", "BFO", at(SENSEX_EXPIRY, 15, 35)) is False
    assert trades_at("SENSEX17DEC2680000CE", "BFO", at(SENSEX_EXPIRY, 15, 35)) is True


def test_a_broker_index_code_marks_an_index_the_list_does_not_name(calendar, master):
    master.add("BSEFOCIT10DEC2610000CE", "BFO", "BSEFOCIT", "10-DEC-26", "OPTIDX")
    master.add("NIFTY10DEC2624500CE", "BFO", "NIFTY", "10-DEC-26", "OPTSTK")

    assert window("BSEFOCIT10DEC2610000CE", "BFO", SENSEX_EXPIRY)["end_ms"] == ms(
        SENSEX_EXPIRY, 15, 30
    )
    assert window("NIFTY10DEC2624500CE", "BFO", SENSEX_EXPIRY)["end_ms"] == ms(
        SENSEX_EXPIRY, 15, 45
    )


def test_both_master_expiry_spellings_are_read(calendar, master):
    master.add("NIFTY08DEC2624000CE", "NFO", "nifty", "08-Dec-2026")

    assert window("NIFTY08DEC2624000CE", "NFO", NIFTY_EXPIRY)["end_ms"] == ms(NIFTY_EXPIRY, 15, 30)


def test_an_unreadable_expiry_or_an_unknown_contract_gets_the_exchange_session(calendar, master):
    master.add("NIFTY08DEC2623000CE", "NFO", "NIFTY", "")

    assert window("NIFTY08DEC2623000CE", "NFO", NIFTY_EXPIRY)["end_ms"] == ms(NIFTY_EXPIRY, 15, 45)
    assert window("NIFTY08DEC2622000CE", "NFO", NIFTY_EXPIRY)["end_ms"] == ms(NIFTY_EXPIRY, 15, 45)


def test_an_earlier_close_set_by_an_admin_still_ends_the_session(calendar, master):
    calendar.update_market_timing("NFO", "09:15", "15:20")

    assert window("NIFTY08DEC2624500CE", "NFO", NIFTY_EXPIRY)["end_ms"] == ms(NIFTY_EXPIRY, 15, 20)
    assert window("NIFTY15DEC2624500CE", "NFO", NIFTY_EXPIRY)["end_ms"] == ms(NIFTY_EXPIRY, 15, 20)


def test_a_holiday_closes_every_contract(calendar, master):
    assert window("NIFTY29DEC26FUT", "NFO", CHRISTMAS) is None
    assert window("RELIANCE29DEC26FUT", "NFO", CHRISTMAS) is None


def test_other_exchanges_get_their_session_without_a_master_read(calendar, master):
    session = window("CRUDEOIL17DEC26FUT", "MCX", date(2026, 12, 17))

    assert session["end_ms"] == ms(date(2026, 12, 17), 23, 55)
    assert master.calls == []


# ---------------------------------------------------------------------------
# Sandbox expiry settlement and the cancel of orders on expired contracts
# ---------------------------------------------------------------------------


@pytest.fixture
def settles_on_expiry_day(monkeypatch):
    monkeypatch.setattr(
        position_manager, "get_config", lambda key, default=None: "expiry_day_close"
    )


def expired(symbol, exchange, moment):
    expiry = position_manager.get_contract_expiry(symbol, exchange)
    return position_manager.is_contract_expired_now(symbol, exchange, expiry, now=moment)


def test_sandbox_settles_an_expiring_index_option_at_1530(calendar, master, settles_on_expiry_day):
    assert expired("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 29)) is False
    assert expired("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 30)) is True
    assert expired("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 35)) is True
    assert expired("SENSEX10DEC2680000CE", "BFO", at(SENSEX_EXPIRY, 15, 35)) is True


def test_sandbox_keeps_the_next_expiry_and_a_stock_option_open_past_1530(
    calendar, master, settles_on_expiry_day
):
    assert expired("NIFTY15DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 35)) is False
    assert expired("RELIANCE29DEC261500CE", "NFO", at(MONTH_END, 15, 35)) is False
    assert expired("RELIANCE29DEC261500CE", "NFO", at(MONTH_END, 15, 45)) is True


def test_sandbox_keeps_its_own_expiry_time_on_other_exchanges(
    calendar, master, settles_on_expiry_day
):
    day = date(2026, 12, 17)
    expiry = position_manager.get_contract_expiry("CRUDEOIL17DEC26FUT", "MCX")

    assert (
        position_manager.is_contract_expired_now(
            "CRUDEOIL17DEC26FUT", "MCX", expiry, now=at(day, 23, 0)
        )
        is False
    )
    assert (
        position_manager.is_contract_expired_now(
            "CRUDEOIL17DEC26FUT", "MCX", expiry, now=at(day, 23, 30)
        )
        is True
    )
    assert master.calls == []


def test_sandbox_settles_a_crypto_contract_at_1730(calendar, master, settles_on_expiry_day):
    day = date(2026, 12, 17)

    assert expired("BTC17DEC2690000CE", "CRYPTO", at(day, 15, 30)) is False
    assert expired("BTC17DEC2690000CE", "CRYPTO", at(day, 17, 29)) is False
    assert expired("BTC17DEC2690000CE", "CRYPTO", at(day, 17, 30)) is True


def test_sandbox_next_day_setting_still_waits_for_the_day_after(calendar, master, monkeypatch):
    monkeypatch.setattr(position_manager, "get_config", lambda key, default=None: "next_day")

    assert expired("NIFTY08DEC2624500CE", "NFO", at(NIFTY_EXPIRY, 15, 35)) is False
    assert expired("NIFTY08DEC2624500CE", "NFO", at(date(2026, 12, 9), 9, 0)) is True


@pytest.fixture
def at_1535_on_month_end(monkeypatch, settles_on_expiry_day):
    """Every expiry check in the sandbox runs at 15:35 on 29 December 2026."""
    real = position_manager.is_contract_expired_now

    def at_1535(symbol, exchange, expiry_date, now=None):
        return real(symbol, exchange, expiry_date, now=at(MONTH_END, 15, 35))

    monkeypatch.setattr(position_manager, "is_contract_expired_now", at_1535)


MONTH_END_BOOK = (
    ("NIFTY29DEC26FUT", "NFO"),
    ("BANKNIFTY29DEC2652000PE", "NFO"),
    ("RELIANCE29DEC261500CE", "NFO"),
    ("NIFTY05JAN2724500CE", "NFO"),
)


def test_the_position_book_settles_only_the_index_contracts_at_1535(
    calendar, master, at_1535_on_month_end, monkeypatch
):
    manager = position_manager.PositionManager.__new__(position_manager.PositionManager)
    manager.user_id = "trader"
    settled = []
    monkeypatch.setattr(
        manager, "_settle_expired_position", lambda position: settled.append(position.symbol)
    )
    book = [
        SimpleNamespace(symbol=symbol, exchange=exchange, quantity=75, user_id="trader")
        for symbol, exchange in MONTH_END_BOOK
    ]

    shown = manager._check_and_close_expired_positions(book)

    assert settled == ["NIFTY29DEC26FUT", "BANKNIFTY29DEC2652000PE"]
    assert [position.symbol for position in shown] == [symbol for symbol, _ in MONTH_END_BOOK]


class _Column:
    def in_(self, values):
        return values


def test_the_expiry_sweep_settles_only_the_index_contracts_at_1535(
    calendar, master, at_1535_on_month_end, monkeypatch
):
    import sandbox.fund_manager

    rows = [
        SimpleNamespace(symbol=symbol, exchange=exchange, quantity=75, user_id="trader")
        for symbol, exchange in MONTH_END_BOOK
    ]
    positions = SimpleNamespace(
        exchange=_Column(),
        quantity=None,
        query=SimpleNamespace(filter=lambda *_: SimpleNamespace(all=lambda: rows)),
    )
    claimed = []

    def claim(position, quantity):
        claimed.append(position.symbol)
        return False

    monkeypatch.setattr(position_manager, "SandboxPositions", positions)
    monkeypatch.setattr(position_manager, "claim_position_for_settlement", claim)
    monkeypatch.setattr(sandbox.fund_manager, "FundManager", lambda user_id: None)

    position_manager.cleanup_expired_contracts()

    assert claimed == ["NIFTY29DEC26FUT", "BANKNIFTY29DEC2652000PE"]


def test_square_off_cancels_only_orders_on_contracts_that_stopped_trading(
    calendar, master, at_1535_on_month_end, monkeypatch
):
    import database.sandbox_db
    import sandbox.order_manager
    from sandbox.squareoff_manager import SquareOffManager

    orders = [
        SimpleNamespace(orderid=f"order-{n}", user_id="trader", symbol=symbol, exchange=exchange)
        for n, (symbol, exchange) in enumerate(MONTH_END_BOOK)
    ]
    book = SimpleNamespace(
        order_status=_Column(),
        query=SimpleNamespace(filter=lambda *_: SimpleNamespace(all=lambda: orders)),
    )
    cancelled = []

    class Orders:
        def __init__(self, user_id):
            self.user_id = user_id

        def cancel_order(self, orderid):
            cancelled.append(orderid)
            return True, {"status": "success"}, 200

    monkeypatch.setattr(database.sandbox_db, "SandboxOrders", book)
    monkeypatch.setattr(sandbox.order_manager, "OrderManager", Orders)

    count = SquareOffManager.__new__(SquareOffManager)._cancel_expired_contract_orders()

    assert cancelled == ["order-0", "order-1"]
    assert count == 2


# ---------------------------------------------------------------------------
# The OpenScript instrument record
# ---------------------------------------------------------------------------


@pytest.fixture
def contracts(monkeypatch):
    rows = {
        ("NIFTY08DEC2624500CE", "NFO"): {"name": "NIFTY", "expiry": "08-DEC-26"},
        ("NIFTY15DEC2624500CE", "NFO"): {"name": "NIFTY", "expiry": "15-DEC-26"},
    }

    def lookup(symbol, exchange, **_ignored):
        row = rows.get((symbol, exchange))
        if row is None:
            return False, {"status": "error", "message": "not found"}, 404
        data = {"instrumenttype": "CE", "lotsize": 65, "tick_size": 0.05, **row}
        return True, {"status": "success", "data": data}, 200

    monkeypatch.setattr(facts_service, "get_symbol_info", lookup)


def test_openscript_states_1530_for_an_index_option_on_its_expiry_day(calendar, contracts):
    facts = facts_service.get_instrument_facts("NIFTY08DEC2624500CE", "NFO", NIFTY_EXPIRY)

    assert facts["instrument"]["session"] == {
        "start": "09:15",
        "end": "15:45",
        "days": [1, 2, 3, 4, 5],
    }
    assert facts["today"] == {
        "date": "2026-12-08",
        "open": True,
        "isSpecial": True,
        "session": {"start": "09:15", "end": "15:30", "days": [2]},
    }


def test_openscript_states_1545_for_the_next_expiry_the_same_day(calendar, contracts):
    facts = facts_service.get_instrument_facts("NIFTY15DEC2624500CE", "NFO", NIFTY_EXPIRY)

    assert facts["today"] == {
        "date": "2026-12-08",
        "open": True,
        "isSpecial": False,
        "session": {"start": "09:15", "end": "15:45", "days": [2]},
    }
