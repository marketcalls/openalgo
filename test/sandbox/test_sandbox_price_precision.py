"""Regression coverage for fractional instrument prices in the sandbox book."""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest


TEST_USER = "TEST_SB_INSTRUMENT_PRICE_PRECISION"


@pytest.fixture(autouse=True)
def clean_price_precision_rows():
    from sqlalchemy import select

    from database.sandbox_db import (
        SandboxFunds,
        SandboxGTT,
        SandboxGTTLeg,
        SandboxOrders,
        SandboxPositions,
        SandboxTrades,
        db_session,
    )

    def cleanup():
        gtt_ids = select(SandboxGTT.gtt_id).where(SandboxGTT.user_id == TEST_USER)
        SandboxGTTLeg.query.filter(SandboxGTTLeg.gtt_id.in_(gtt_ids)).delete(
            synchronize_session=False
        )
        SandboxGTT.query.filter_by(user_id=TEST_USER).delete()
        SandboxTrades.query.filter_by(user_id=TEST_USER).delete()
        SandboxPositions.query.filter_by(user_id=TEST_USER).delete()
        SandboxOrders.query.filter_by(user_id=TEST_USER).delete()
        SandboxFunds.query.filter_by(user_id=TEST_USER).delete()
        db_session.commit()
        db_session.remove()

    cleanup()
    yield
    db_session.rollback()
    cleanup()


def _add_modify_api_order(orderid, price_type):
    from database.sandbox_db import SandboxFunds, SandboxOrders, db_session

    db_session.add(
        SandboxFunds(
            user_id=TEST_USER,
            total_capital=Decimal("100.00"),
            available_balance=Decimal("99.99"),
            used_margin=Decimal("0.01"),
            realized_pnl=Decimal("0.00"),
            today_realized_pnl=Decimal("0.00"),
            unrealized_pnl=Decimal("0.00"),
            total_pnl=Decimal("0.00"),
            total_charges=Decimal("0.00"),
            today_charges=Decimal("0.00"),
        )
    )
    db_session.add(
        SandboxOrders(
            orderid=orderid,
            user_id=TEST_USER,
            symbol="PRICEUNIT",
            exchange="NSE",
            action="BUY",
            quantity=1,
            price=Decimal("0.000123"),
            trigger_price=(Decimal("0.000124") if price_type in ("SL", "SL-M") else None),
            price_type=price_type,
            product="CNC",
            order_status="open",
            pending_quantity=1,
            margin_blocked=Decimal("0.01"),
        )
    )
    db_session.commit()

def _add_cancel_race_funds_and_order(orderid):
    from database.sandbox_db import SandboxFunds, SandboxOrders, db_session

    db_session.add(
        SandboxFunds(
            user_id=TEST_USER,
            total_capital=Decimal("100.00"),
            available_balance=Decimal("99.99"),
            used_margin=Decimal("0.01"),
            realized_pnl=Decimal("0.00"),
            today_realized_pnl=Decimal("0.00"),
            unrealized_pnl=Decimal("0.00"),
            total_pnl=Decimal("0.00"),
            total_charges=Decimal("0.00"),
            today_charges=Decimal("0.00"),
        )
    )
    db_session.add(
        SandboxOrders(
            orderid=orderid,
            user_id=TEST_USER,
            symbol="PRICEUNIT",
            exchange="NSE",
            action="BUY",
            quantity=1,
            price=Decimal("0.000123"),
            price_type="LIMIT",
            product="CNC",
            order_status="open",
            pending_quantity=1,
            margin_blocked=Decimal("0.01"),
            update_timestamp=datetime(2026, 1, 1, 10, 0, 0),
        )
    )
    db_session.commit()

def test_instrument_price_columns_use_twelve_decimal_places():
    from database.sandbox_db import (
        SandboxDailyPnL,
        SandboxFunds,
        SandboxHoldings,
        SandboxGTT,
        SandboxGTTLeg,
        SandboxOrders,
        SandboxPositions,
        SandboxTrades,
    )

    assert SandboxOrders.__table__.c.price.type.scale == 12
    assert SandboxOrders.__table__.c.trigger_price.type.scale == 12
    assert SandboxOrders.__table__.c.average_price.type.scale == 12
    assert SandboxTrades.__table__.c.price.type.scale == 12
    assert SandboxPositions.__table__.c.average_price.type.scale == 12
    assert SandboxPositions.__table__.c.ltp.type.scale == 12
    assert SandboxGTT.__table__.c.last_price.type.scale == 12
    assert SandboxGTTLeg.__table__.c.trigger_price.type.scale == 12
    assert SandboxGTTLeg.__table__.c.price.type.scale == 12
    assert SandboxGTT.__table__.c.margin_blocked.type.scale == 2
    assert SandboxGTTLeg.__table__.c.leg_margin.type.scale == 2

    # Account, margin, P&L, holdings and daily-snapshot currency fields retain
    # their original precision. Holdings prices are outside this scoped change.
    for name in (
        "total_capital",
        "available_balance",
        "used_margin",
        "realized_pnl",
        "unrealized_pnl",
    ):
        assert SandboxFunds.__table__.c[name].type.scale == 2
    assert SandboxFunds.__table__.c.today_realized_pnl.type.scale == 2
    assert SandboxPositions.__table__.c.pnl.type.scale == 2
    assert SandboxPositions.__table__.c.pnl_percent.type.scale == 4
    assert SandboxPositions.__table__.c.margin_blocked.type.scale == 2
    assert SandboxOrders.__table__.c.margin_blocked.type.scale == 2
    assert SandboxHoldings.__table__.c.average_price.type.scale == 2
    assert SandboxHoldings.__table__.c.ltp.type.scale == 2
    assert SandboxHoldings.__table__.c.pnl.type.scale == 2
    assert SandboxHoldings.__table__.c.pnl_percent.type.scale == 4
    assert SandboxDailyPnL.__table__.c.realized_pnl.type.scale == 2
    assert SandboxDailyPnL.__table__.c.positions_unrealized_pnl.type.scale == 2
    assert SandboxDailyPnL.__table__.c.holdings_unrealized_pnl.type.scale == 2

def test_order_instrument_prices_survive_database_round_trip():
    from database.sandbox_db import SandboxOrders, db_session

    price = Decimal("0.000123")
    trigger_price = Decimal("0.000124")
    db_session.add(
        SandboxOrders(
            orderid="SB-PRICE-ORDER-ROUNDTRIP-1",
            user_id=TEST_USER,
            symbol="PRICEUNIT",
            exchange="NSE",
            action="BUY",
            quantity=1,
            price=price,
            trigger_price=trigger_price,
            price_type="SL",
            product="CNC",
            order_status="open",
            pending_quantity=1,
            margin_blocked=Decimal("0.00"),
        )
    )
    db_session.commit()
    db_session.remove()

    stored = SandboxOrders.query.filter_by(
        orderid="SB-PRICE-ORDER-ROUNDTRIP-1"
    ).one()
    assert stored.price == price
    assert stored.trigger_price == trigger_price

def test_gtt_instrument_prices_survive_database_round_trip():
    from database.sandbox_db import SandboxGTT, SandboxGTTLeg, db_session

    last_price = Decimal("0.000123")
    trigger_price = Decimal("0.000124")
    leg_price = Decimal("0.000125")
    gtt = SandboxGTT(
        gtt_id="SB-PRICE-GTT-ROUNDTRIP-1",
        user_id=TEST_USER,
        trigger_type="single",
        symbol="PRICEUNIT",
        exchange="NSE",
        last_price=last_price,
        gtt_status="active",
        margin_blocked=Decimal("0.00"),
    )
    db_session.add(gtt)
    db_session.flush()
    db_session.add(
        SandboxGTTLeg(
            gtt_id=gtt.gtt_id,
            leg_number=1,
            trigger_price=trigger_price,
            trigger_direction="below",
            action="BUY",
            quantity=1,
            price=leg_price,
            pricetype="LIMIT",
            product="CNC",
            leg_status="pending",
            leg_margin=Decimal("0.00"),
        )
    )
    db_session.commit()
    db_session.remove()

    stored_gtt = SandboxGTT.query.filter_by(
        gtt_id="SB-PRICE-GTT-ROUNDTRIP-1"
    ).one()
    stored_leg = SandboxGTTLeg.query.filter_by(
        gtt_id="SB-PRICE-GTT-ROUNDTRIP-1", leg_number=1
    ).one()
    assert stored_gtt.last_price == last_price
    assert stored_leg.trigger_price == trigger_price
    assert stored_leg.price == leg_price

def test_execution_price_survives_trade_storage_and_tradebook_output():
    from database.sandbox_db import SandboxTrades, db_session
    from sandbox.position_manager import PositionManager

    price = Decimal("0.000123")
    db_session.add(
        SandboxTrades(
            tradeid="SB-PRICE-TRADE-1",
            orderid="SB-PRICE-ORDER-1",
            user_id=TEST_USER,
            symbol="PRICEUNIT",
            exchange="NSE",
            action="BUY",
            quantity=1,
            price=price,
            product="CNC",
            trade_timestamp=datetime.now(),
        )
    )
    db_session.commit()
    db_session.remove()

    stored = SandboxTrades.query.filter_by(tradeid="SB-PRICE-TRADE-1").one()
    assert stored.price == price

    success, response, status = PositionManager(TEST_USER).get_tradebook()
    assert success and status == 200
    trade = next(row for row in response["data"] if row["tradeid"] == "SB-PRICE-TRADE-1")
    assert trade["price"] == pytest.approx(0.000123)
    assert trade["average_price"] == pytest.approx(0.000123)
    # Trade value is monetary and intentionally remains paise-rounded.
    assert trade["trade_value"] == 0.00

def test_execution_price_survives_position_creation_and_weighted_average(monkeypatch):
    import sandbox.execution_engine as execution_engine
    from database.sandbox_db import SandboxPositions, db_session

    monkeypatch.setattr(
        execution_engine.ExecutionEngine,
        "_position_feed_change",
        staticmethod(lambda order: None),
    )
    monkeypatch.setattr(
        execution_engine,
        "validate_margin_consistency",
        lambda user_id: (True, Decimal("0.00")),
    )

    engine = execution_engine.ExecutionEngine()
    first_price = Decimal("0.000123")
    second_price = Decimal("0.000124")

    first_order = SimpleNamespace(
        orderid="SB-PRICE-ORDER-1",
        user_id=TEST_USER,
        symbol="PRICEUNIT",
        exchange="NSE",
        product="CNC",
        action="BUY",
        quantity=1,
        margin_blocked=Decimal("0.00"),
    )
    engine._update_position(first_order, first_price)
    db_session.remove()

    position = SandboxPositions.query.filter_by(
        user_id=TEST_USER, symbol="PRICEUNIT", exchange="NSE", product="CNC"
    ).one()
    assert position.average_price == first_price
    assert position.ltp == first_price

    second_order = SimpleNamespace(
        orderid="SB-PRICE-ORDER-2",
        user_id=TEST_USER,
        symbol="PRICEUNIT",
        exchange="NSE",
        product="CNC",
        action="BUY",
        quantity=1,
        margin_blocked=Decimal("0.00"),
    )
    engine._update_position(second_order, second_price)
    db_session.remove()

    position = SandboxPositions.query.filter_by(
        user_id=TEST_USER, symbol="PRICEUNIT", exchange="NSE", product="CNC"
    ).one()
    # (1 * 0.000123 + 1 * 0.000124) / 2 = 0.0001235
    assert position.average_price == Decimal("0.000123500000")
    assert position.ltp == second_price

def test_existing_sqlite_numeric_columns_keep_fractional_values(monkeypatch):
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.orm import sessionmaker

    import database.sandbox_db as sandbox_db

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE sandbox_orders (price DECIMAL(10,2), "
                "trigger_price DECIMAL(10,2), average_price DECIMAL(10,2))"
            )
        )
        connection.execute(text("CREATE TABLE sandbox_trades (price DECIMAL(10,2))"))
        connection.execute(
            text("CREATE TABLE sandbox_positions (average_price DECIMAL(10,2), ltp DECIMAL(10,2))")
        )
        connection.execute(text("INSERT INTO sandbox_trades(price) VALUES (0.000123)"))

    monkeypatch.setattr(sandbox_db, "engine", engine)
    sandbox_db._migrate_instrument_price_precision()

    # SQLite does not enforce the declared DECIMAL scale, so rebuilding its
    # tables is unnecessary; the current ORM Numeric(24,12) mapping reads the
    # existing value at the required scale.
    session = sessionmaker(bind=engine)()
    try:
        stored_price = session.query(sandbox_db.SandboxTrades.price).one()[0]
    finally:
        session.close()
        engine.dispose()
    assert stored_price == Decimal("0.000123000000")

@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "mariadb"])
def test_server_database_migration_emits_backend_specific_alter_statements(
    monkeypatch, dialect
):
    from contextlib import contextmanager
    from types import SimpleNamespace

    import sqlalchemy
    import database.sandbox_db as sandbox_db

    statements = []

    class ExistingType:
        precision = 10
        scale = 2

    class FakeInspector:
        def has_table(self, table):
            return True

        def get_columns(self, table):
            return [
                {
                    "name": name,
                    "type": ExistingType(),
                    "nullable": not (table == "sandbox_trades" and name == "price"),
                }
                for name in sandbox_db.INSTRUMENT_PRICE_COLUMNS[table]
            ]

    class FakeConnection:
        def execute(self, statement):
            statements.append(str(statement))

    class FakeEngine:
        @contextmanager
        def begin(self):
            yield FakeConnection()

    fake_engine = FakeEngine()
    fake_engine.dialect = SimpleNamespace(name=dialect)
    monkeypatch.setattr(sandbox_db, "engine", fake_engine)
    monkeypatch.setattr(sqlalchemy, "inspect", lambda connection: FakeInspector())

    sandbox_db._migrate_instrument_price_precision()

    assert len(statements) == sum(
        len(columns) for columns in sandbox_db.INSTRUMENT_PRICE_COLUMNS.values()
    )
    assert any("ALTER TABLE sandbox_gtt " in sql and "last_price" in sql for sql in statements)
    assert any(
        "ALTER TABLE sandbox_gtt_legs " in sql and "trigger_price" in sql
        for sql in statements
    )
    assert any(
        "ALTER TABLE sandbox_gtt_legs " in sql and " price " in sql
        for sql in statements
    )
    if dialect == "postgresql":
        assert "TYPE NUMERIC(24, 12)" in statements[0]
        assert "USING price::NUMERIC(24, 12)" in statements[0]
    else:
        assert "MODIFY COLUMN price DECIMAL(24, 12) NULL" in statements[0]
        trade_price = next(sql for sql in statements if "sandbox_trades" in sql)
        assert "DECIMAL(24, 12) NOT NULL" in trade_price

def test_server_database_migration_failure_is_fatal(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    import sqlalchemy
    import database.sandbox_db as sandbox_db

    class ExistingType:
        precision = 10
        scale = 2

    class FakeInspector:
        def has_table(self, table):
            return True

        def get_columns(self, table):
            return [
                {"name": name, "type": ExistingType(), "nullable": True}
                for name in sandbox_db.INSTRUMENT_PRICE_COLUMNS[table]
            ]

    class FakeConnection:
        def execute(self, statement):
            raise RuntimeError("simulated DDL failure")

    class FakeEngine:
        @contextmanager
        def begin(self):
            yield FakeConnection()

    fake_engine = FakeEngine()
    fake_engine.dialect = SimpleNamespace(name="postgresql")
    monkeypatch.setattr(sandbox_db, "engine", fake_engine)
    monkeypatch.setattr(sqlalchemy, "inspect", lambda connection: FakeInspector())

    with pytest.raises(RuntimeError, match="refusing to continue startup"):
        sandbox_db._migrate_instrument_price_precision()

def test_gtt_manager_keeps_fractional_prices_as_decimal_until_response_boundary():
    from sandbox.gtt_manager import GTTManager, _pricing_basis

    manager = GTTManager(TEST_USER)
    legs = manager._build_legs(
        {
            "trigger_type": "SINGLE",
            "action": "BUY",
            "quantity": 1,
            "pricetype": "LIMIT",
            "price": "0.000123",
            "triggerprice_sl": "0.000124",
            "triggerprice_tg": "0",
        }
    )

    assert len(legs) == 1
    assert legs[0]["price"] == Decimal("0.000123")
    assert legs[0]["trigger_price"] == Decimal("0.000124")
    assert isinstance(legs[0]["price"], Decimal)
    assert isinstance(legs[0]["trigger_price"], Decimal)
    assert _pricing_basis(legs[0], Decimal("0.000125")) == Decimal("0.000123")

    # MARKET-style GTTs size against the trigger, then placement LTP fallback,
    # without converting either instrument price through binary float.
    market_leg = {"price": Decimal("0"), "trigger_price": Decimal("0.000126")}
    assert _pricing_basis(market_leg, Decimal("0.000127")) == Decimal("0.000126")
    assert _pricing_basis({"price": 0, "trigger_price": 0}, "0.000128") == Decimal(
        "0.000128"
    )

    serialized = manager._serialize(
        SimpleNamespace(
            gtt_id="SB-PRICE-GTT-SERIALIZE-1",
            trigger_type="single",
            gtt_status="active",
            symbol="PRICEUNIT",
            exchange="NSE",
            legs=[
                SimpleNamespace(
                    trigger_price=Decimal("0.000124"),
                    price=Decimal("0.000123"),
                    action="BUY",
                    quantity=1,
                    pricetype="LIMIT",
                    product="CNC",
                    triggered_order_id=None,
                )
            ],
            last_price=Decimal("0.000125"),
            created_at=None,
            updated_at=None,
            expires_at=None,
            strategy=None,
            margin_blocked=Decimal("0.00"),
        )
    )
    assert Decimal(str(serialized["last_price"])) == Decimal("0.000125")
    assert Decimal(str(serialized["trigger_prices"][0])) == Decimal("0.000124")
    assert Decimal(str(serialized["legs"][0]["price"])) == Decimal("0.000123")
