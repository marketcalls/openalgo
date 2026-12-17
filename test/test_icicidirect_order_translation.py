"""OpenAlgo order -> Breeze order: MARKET and SL-M emulation, refusals, and the contract fields."""

import pytest

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import (
    Instrument,
    build_instrument,
    derivative_symbol,
    format_strike,
)
from broker.icicidirect.mapping.numbers import parse_number
from broker.icicidirect.mapping.transform_data import (
    Plan,
    build_modify_body,
    build_place_body,
    market_limit,
    plan_order,
    protected_stop_limit,
    sanitise_remark,
    validity_text,
    whole_quantity,
)

EQUITY = Instrument("ALFALAVAL", "NSE", "ALFLAV", "EQ", "", None, 0.05, 1)
FUTURE = Instrument("SUZLON23FEB27FUT", "NFO", "SUZENE", "FUT", "23-FEB-27", None, 1.0, 12700)
CALL = Instrument("BANKNIFTY29DEC2669400CE", "NFO", "CNXBAN", "CE", "29-DEC-26", 69400.0, 5.0, 30)


def test_market_buy_is_a_limit_one_percent_above_the_last_price():
    plan = plan_order("MARKET", "BUY", None, None, EQUITY, 100.0)
    assert plan == Plan("limit", 101.0, None)


def test_market_sell_is_a_limit_one_percent_below_the_last_price():
    assert market_limit(100.0, "SELL", EQUITY) == 99.0


def test_market_order_without_a_price_is_refused_not_sent_at_zero():
    with pytest.raises(BreezeError):
        market_limit(None, "BUY", EQUITY)
    with pytest.raises(BreezeError):
        market_limit(0.0, "BUY", EQUITY)


def test_sl_m_sell_limit_sits_below_the_trigger_on_the_tick():
    assert protected_stop_limit(100.0, "SELL", EQUITY) == 99.0


def test_sl_m_buy_limit_sits_above_the_trigger_and_snaps_up_to_the_tick():
    assert protected_stop_limit(100.02, "BUY", EQUITY) == 101.05


def test_sl_m_plan_is_a_stop_limit_with_the_trigger_as_stoploss():
    plan = plan_order("SL-M", "SELL", None, 100.0, EQUITY, None)
    assert plan == Plan("stoploss", 99.0, 100.0)


def test_sl_limit_keeps_its_own_price_and_trigger():
    plan = plan_order("SL", "BUY", 101.5, 101.0, EQUITY, None)
    assert plan == Plan("stoploss", 101.5, 101.0)


def test_limit_price_must_be_positive():
    with pytest.raises(BreezeError):
        plan_order("LIMIT", "BUY", 0, None, EQUITY, None)
    with pytest.raises(BreezeError):
        plan_order("LIMIT", "BUY", "not a number", None, EQUITY, None)


def test_unsupported_price_type_is_refused():
    with pytest.raises(BreezeError):
        plan_order("IOC", "BUY", 100, None, EQUITY, None)


def test_tick_size_missing_refuses_the_stop_limit():
    no_tick = Instrument("X", "NSE", "X", "EQ", "", None, None, 1)
    with pytest.raises(BreezeError):
        protected_stop_limit(100.0, "SELL", no_tick)


def test_place_body_for_equity_has_no_derivative_fields():
    body = build_place_body(EQUITY, "BUY", 10, Plan("limit", 101.0, None), "day", "")
    assert body == {
        "stock_code": "ALFLAV",
        "exchange_code": "NSE",
        "product": "cash",
        "action": "buy",
        "order_type": "limit",
        "quantity": "10",
        "price": "101.00",
        "validity": "day",
    }


def test_place_body_for_an_option_carries_expiry_right_and_strike():
    body = build_place_body(CALL, "SELL", 30, Plan("stoploss", 120.0, 125.0), "ioc", "Strat1")
    assert body["product"] == "options"
    assert body["right"] == "call"
    assert body["strike_price"] == "69400"
    assert body["expiry_date"] == "2026-12-29T06:00:00.000Z"
    assert body["stoploss"] == "125.00"
    assert body["validity"] == "ioc"
    assert body["user_remark"] == "Strat1"


def test_modify_body_carries_only_what_breeze_modifies():
    body = build_modify_body("123", FUTURE, 25700, Plan("limit", 100.0, None), "day")
    assert set(body) == {
        "order_id",
        "exchange_code",
        "order_type",
        "quantity",
        "price",
        "validity",
        "expiry_date",
        "right",
        "strike_price",
    }
    assert body["quantity"] == "25700"


def test_quantity_must_be_a_whole_number_above_zero():
    assert whole_quantity("10") == 10
    assert whole_quantity(7) == 7
    assert whole_quantity(3.0) == 3
    for refused in (True, 1.5, "0", "", "1.5", "-2", None, 0):
        with pytest.raises(BreezeError):
            whole_quantity(refused)


def test_validity_accepts_only_day_and_ioc():
    assert validity_text("DAY") == "day"
    assert validity_text(None) == "day"
    assert validity_text("IOC") == "ioc"
    with pytest.raises(BreezeError):
        validity_text("GTC")


def test_remark_keeps_letters_and_digits_only_up_to_thirty():
    assert sanitise_remark("Alpha-1 #2!") == "Alpha12"
    assert len(sanitise_remark("A" * 80)) == 30


def test_expiry_forms_convert_to_master_breeze_and_suffix():
    assert expiry.to_master("27-Feb-2025") == "27-FEB-25"
    assert expiry.to_breeze_iso("27-Feb-2025") == "2025-02-27T06:00:00.000Z"
    assert expiry.suffix("27-Feb-2025") == "27FEB25"


def test_expiry_in_an_unknown_form_is_refused():
    with pytest.raises(BreezeError):
        expiry.to_master("2025/02/27")


def test_strike_text_drops_trailing_zeros_and_keeps_decimals():
    assert format_strike(24800.0) == "24800"
    assert format_strike(187.5) == "187.5"


def test_derivative_symbols_match_the_openalgo_form():
    assert derivative_symbol("NIFTY", "27FEB25", 24800.0, "CE") == "NIFTY27FEB2524800CE"
    assert derivative_symbol("NIFTY", "27FEB25", None, "FUT") == "NIFTY27FEB25FUT"


def test_option_without_strike_cannot_be_named():
    with pytest.raises(BreezeError):
        derivative_symbol("NIFTY", "27FEB25", None, "PE")


def test_build_instrument_refuses_what_the_api_cannot_place():
    with pytest.raises(BreezeError):
        build_instrument(
            symbol="X",
            exchange="BSE",
            stock_code="X",
            instrument_type="EQ",
            expiry="",
            strike=None,
            tick_size=0.05,
            lotsize=1,
        )
    with pytest.raises(BreezeError):
        build_instrument(
            symbol="X",
            exchange="NSE",
            stock_code="X",
            instrument_type="GS",
            expiry="",
            strike=None,
            tick_size=0.05,
            lotsize=1,
        )
    with pytest.raises(BreezeError):
        build_instrument(
            symbol="X",
            exchange="NFO",
            stock_code="X",
            instrument_type="FUT",
            expiry="",
            strike=None,
            tick_size=1.0,
            lotsize=1,
        )
    with pytest.raises(BreezeError):
        build_instrument(
            symbol="X",
            exchange="NFO",
            stock_code="X",
            instrument_type="CE",
            expiry="29-DEC-26",
            strike=0.0,
            tick_size=1.0,
            lotsize=1,
        )


def test_numbers_none_for_blank_placeholders_and_non_finite():
    assert parse_number(None) is None
    assert parse_number(True) is None
    assert parse_number("") is None
    assert parse_number("-") is None
    assert parse_number("NA") is None
    assert parse_number("nan") is None
    assert parse_number("inf") is None
    assert parse_number("12.5") == 12.5
    assert parse_number(0) == 0.0
