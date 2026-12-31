"""Short options block notional margin, not the premium."""

from decimal import Decimal

import pytest

from database.sandbox_db import (
    SandboxConfig,
    SandboxFunds,
    SandboxOrders,
    SandboxPositions,
    SandboxTrades,
    db_session,
)
from sandbox.fund_manager import FundManager
from sandbox.margins import (
    DEFAULT_OPTION_SELL_MARGIN_PERCENT,
    OPTION_SELL_MARGIN_PERCENT_KEY,
    parse_margin_percent,
    short_option_margin,
    validate_margin_percent,
)
from sandbox.order_manager import OrderManager

USER = "option_margin_test_user"

OPTION_SPEC = {
    "symbol": "NIFTY05JAN2725350PE",
    "brsymbol": "NIFTY 25350 PE 05 JAN 27",
    "name": "NIFTY",
    "exchange": "NFO",
    "brexchange": "NSE_FO",
    "token": "TEST_NIFTY_25350_PE",
    "expiry": "05-JAN-27",
    "strike": 25350.0,
    "lotsize": 65,
    "instrumenttype": "PE",
    "tick_size": 0.05,
    "contract_value": 1.0,
}


@pytest.fixture
def option_symbol():
    """Seed one option symbol, bypassing the symbol cache, and remove it after."""
    from database.symbol import SymToken
    from database.symbol import db_session as symbol_session
    from database.token_db_enhanced import clear_cache

    SymToken.query.filter_by(
        symbol=OPTION_SPEC["symbol"], exchange=OPTION_SPEC["exchange"]
    ).delete()
    symbol_session.commit()
    symbol_session.add(SymToken(**OPTION_SPEC))
    symbol_session.commit()
    symbol_session.remove()
    clear_cache()
    try:
        yield OPTION_SPEC
    finally:
        SymToken.query.filter_by(
            symbol=OPTION_SPEC["symbol"], exchange=OPTION_SPEC["exchange"]
        ).delete()
        symbol_session.commit()
        symbol_session.remove()
        clear_cache()


@pytest.fixture
def margin_setting():
    """Run with the default short-option percentage and put the table back after."""
    existing = SandboxConfig.query.filter_by(config_key=OPTION_SELL_MARGIN_PERCENT_KEY).first()
    previous = existing.config_value if existing else None
    _set_setting(DEFAULT_OPTION_SELL_MARGIN_PERCENT)
    try:
        yield
    finally:
        if previous is None:
            SandboxConfig.query.filter_by(config_key=OPTION_SELL_MARGIN_PERCENT_KEY).delete()
            db_session.commit()
        else:
            _set_setting(previous)


def _set_setting(value, key=OPTION_SELL_MARGIN_PERCENT_KEY):
    row = SandboxConfig.query.filter_by(config_key=key).first()
    if row is None:
        row = SandboxConfig(
            config_key=key,
            config_value=value,
            description="test setting",
        )
        db_session.add(row)
    else:
        row.config_value = value
    db_session.commit()


def _funds(available):
    SandboxOrders.query.filter_by(user_id=USER).delete()
    SandboxTrades.query.filter_by(user_id=USER).delete()
    SandboxPositions.query.filter_by(user_id=USER).delete()
    SandboxFunds.query.filter_by(user_id=USER).delete()
    db_session.add(
        SandboxFunds(
            user_id=USER,
            total_capital=Decimal(available),
            available_balance=Decimal(available),
            used_margin=Decimal("0.00"),
            realized_pnl=Decimal("0.00"),
            today_realized_pnl=Decimal("0.00"),
            unrealized_pnl=Decimal("0.00"),
            total_pnl=Decimal("0.00"),
        )
    )
    db_session.commit()


@pytest.fixture
def no_op_quote(monkeypatch):
    """Price LIMIT orders without a broker session."""
    quote = {"ltp": 2.0, "bid": 1.9, "ask": 2.1, "high": 3.0, "low": 1.0}
    monkeypatch.setattr(
        "sandbox.execution_engine.ExecutionEngine._fetch_quote",
        lambda self, symbol, exchange: dict(quote),
    )


def test_short_option_margin_is_percentage_of_notional():
    margin = short_option_margin(
        quantity=65,
        reference=Decimal("25350"),
        margin_percent=Decimal("11.5"),
    )
    assert margin == Decimal("189491.25")


def test_short_option_margin_validation():
    assert parse_margin_percent("11.5") == Decimal("11.5")
    assert parse_margin_percent("0") is None
    assert parse_margin_percent("100.1") is None
    assert parse_margin_percent("nope") is None
    assert validate_margin_percent("11.5") is None
    assert validate_margin_percent("0") is not None
    assert validate_margin_percent("100.1") is not None


def test_short_option_uses_notional_and_long_option_keeps_premium(option_symbol, margin_setting):
    fm = FundManager(USER)

    margin, _ = fm.calculate_margin_required(
        OPTION_SPEC["symbol"], "NFO", "MIS", 65, Decimal("2"), "SELL"
    )
    assert margin == Decimal("189491.25")

    margin_with_underlying, _ = fm.calculate_margin_required(
        OPTION_SPEC["symbol"],
        "NFO",
        "MIS",
        65,
        Decimal("2"),
        "SELL",
        underlying_price=25200,
    )
    assert margin_with_underlying == Decimal("188370.00")

    long_margin, _ = fm.calculate_margin_required(
        OPTION_SPEC["symbol"], "NFO", "MIS", 65, Decimal("2.50"), "BUY"
    )
    assert long_margin == Decimal("162.50")

    _set_setting("10")
    changed, _ = fm.calculate_margin_required(
        OPTION_SPEC["symbol"], "NFO", "MIS", 65, Decimal("2"), "SELL"
    )
    assert changed == Decimal("164775.00")

    _set_setting("0")
    refused, message = fm.calculate_margin_required(
        OPTION_SPEC["symbol"], "NFO", "MIS", 65, Decimal("2"), "SELL"
    )
    assert refused is None
    assert "option_sell_margin_percent" in message


def test_short_option_premium_no_longer_buys_a_lot(option_symbol, margin_setting, no_op_quote):
    """A 1 lot OTM short at premium 2 cannot pass with Rs 1 lakh."""
    _funds("100000")
    om = OrderManager(USER)

    success, response, status = om.place_order(
        {
            "symbol": OPTION_SPEC["symbol"],
            "exchange": "NFO",
            "action": "SELL",
            "quantity": 65,
            "price": 2.0,
            "price_type": "LIMIT",
            "product": "NRML",
            "strategy": "margin-test",
        }
    )

    assert not success
    assert status == 400
    assert "Insufficient funds" in response["message"]
    assert SandboxOrders.query.filter_by(user_id=USER).count() == 0
    funds = SandboxFunds.query.filter_by(user_id=USER).first()
    assert funds.used_margin == Decimal("0.00")
    assert funds.available_balance == Decimal("100000.00")


def test_short_option_round_trip_blocks_and_releases_notional_margin(
    option_symbol, margin_setting, no_op_quote
):
    _funds("1000000")
    om = OrderManager(USER)

    success, response, status = om.place_order(
        {
            "symbol": OPTION_SPEC["symbol"],
            "exchange": "NFO",
            "action": "SELL",
            "quantity": 65,
            "price": 2.0,
            "price_type": "LIMIT",
            "product": "NRML",
            "strategy": "margin-test",
            "underlying_ltp": 25200,
        }
    )
    assert success, response
    assert status == 200

    order = SandboxOrders.query.filter_by(user_id=USER).first()
    assert order.order_status == "complete"
    assert order.margin_blocked == Decimal("188370.00")

    position = SandboxPositions.query.filter_by(user_id=USER, symbol=OPTION_SPEC["symbol"]).first()
    assert position.quantity == -65
    assert position.margin_blocked == Decimal("188370.00")

    funds = SandboxFunds.query.filter_by(user_id=USER).first()
    assert funds.used_margin == Decimal("188370.00")
    assert funds.available_balance == Decimal("811630.00")

    success, response, _ = om.place_order(
        {
            "symbol": OPTION_SPEC["symbol"],
            "exchange": "NFO",
            "action": "BUY",
            "quantity": 65,
            "price": 3.0,
            "price_type": "LIMIT",
            "product": "NRML",
            "strategy": "margin-test",
        }
    )
    assert success, response

    db_session.expire_all()
    position = SandboxPositions.query.filter_by(user_id=USER, symbol=OPTION_SPEC["symbol"]).first()
    assert position.quantity == 0
    assert position.margin_blocked == Decimal("0.00")
    funds = SandboxFunds.query.filter_by(user_id=USER).first()
    assert funds.used_margin == Decimal("0.00")
    assert funds.available_balance == Decimal("1000000.00")
